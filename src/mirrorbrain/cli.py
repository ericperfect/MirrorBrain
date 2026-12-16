"""MirrorBrain CLI: init, serve, caddy, token, reindex, brief, search, doctor."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from mirrorbrain import __version__
from mirrorbrain.autostart import autostart_status, disable_autostart, enable_autostart
from mirrorbrain.config import (
    MirrorBrainConfig,
    TokenConfig,
    default_caddyfile_path,
    default_config_path,
    generate_token,
    hash_token,
    load_config,
    render_caddyfile,
    save_config,
)
from mirrorbrain.mcp_server import run_http_server, run_stdio_server
from mirrorbrain.service import MirrorBrainService
from mirrorbrain.vault import init_vault_structure
from mirrorbrain.versioning import GitVersionManager

app = typer.Typer(
    name="mirrorbrain",
    help="MirrorBrain — Self-Hosted Personal AI Digital Mirror & Second Brain MCP Server",
    no_args_is_help=True,
)
token_app = typer.Typer(help="Manage Bearer tokens in config.yaml")
caddy_app = typer.Typer(help="Configure and run Caddy HTTPS reverse proxy")
autostart_app = typer.Typer(help="Manage background boot/logon autostart (Scheduled Task / systemd / launchd)")
app.add_typer(token_app, name="token")
app.add_typer(caddy_app, name="caddy")
app.add_typer(autostart_app, name="autostart")

console = Console()


def _resolve_config_path(config: Path | None) -> Path:
    if config is not None:
        return config.expanduser().resolve()
    return default_config_path()


def _load_service(config: Path | None) -> tuple[MirrorBrainService, MirrorBrainConfig, Path]:
    cfg_path = _resolve_config_path(config)
    cfg, resolved = load_config(cfg_path)
    vault_root = cfg.resolve_vault_path(resolved)
    service = MirrorBrainService(cfg, vault_root)
    return service, cfg, resolved


def _find_caddy(config_path: Path | None = None) -> str | None:
    if config_path:
        local_caddy = config_path.expanduser().resolve().parent / "caddy" / "caddy.exe"
        if local_caddy.exists():
            return str(local_caddy)
        local_caddy_unix = config_path.expanduser().resolve().parent / "caddy" / "caddy"
        if local_caddy_unix.exists():
            return str(local_caddy_unix)
    home_caddy = default_caddyfile_path().parent / "caddy.exe"
    if home_caddy.exists():
        return str(home_caddy)
    found = shutil.which("caddy")
    if found:
        return found
    for candidate in (
        Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Links" / "caddy.exe",
        Path("C:/Program Files/Caddy/caddy.exe"),
    ):
        if candidate.exists():
            return str(candidate)
    return None


def _load_env_file(env_path: Path) -> dict[str, str]:
    env = dict(os.environ)
    if not env_path.exists():
        return env
    for line in env_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


@app.command()
def init(
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
    vault: Path = typer.Option(
        Path("vault"),
        "--vault",
        "-v",
        help="Vault path (relative to config dir or absolute; default: ~/.mirrorbrain/vault)",
    ),
    port: int = typer.Option(8765, "--port", "-p", help="HTTP MCP listen port"),
    no_samples: bool = typer.Option(False, "--no-samples", help="Skip creating starter 01_me/template files"),
) -> None:
    """Initialize MirrorBrain home (~/.mirrorbrain), Obsidian vault, and master Bearer token."""
    config_path = _resolve_config_path(config)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    vault_rel = str(vault)
    vault_abs = vault.expanduser().resolve() if vault.is_absolute() else (config_path.parent / vault).resolve()

    created_files = init_vault_structure(vault_abs, with_samples=not no_samples)
    git_mgr = GitVersionManager(vault_abs)
    git_mgr.ensure_repo()
    if created_files:
        git_mgr.commit_paths(created_files, "mirror(init): initialize MirrorBrain 5-folder vault")

    raw_token: str | None = None
    if config_path.exists():
        cfg, _ = load_config(config_path)
        console.print(f"[yellow]Config already exists:[/yellow] {config_path} (kept existing tokens)")
    else:
        raw_token = generate_token()
        cfg = MirrorBrainConfig(
            vault_path=vault_rel,
            tokens=[
                TokenConfig(
                    name="master",
                    token_hash=hash_token(raw_token),
                    allowed_domains=["*"],
                    permissions=["read", "write", "admin"],
                )
            ],
        )
        cfg.server.port = port
        save_config(cfg, config_path)

    service = MirrorBrainService(cfg, vault_abs)
    count = service.indexer.full_reindex()

    console.print(
        Panel.fit(
            f"[bold green]MirrorBrain v{__version__} initialized![/bold green]\n"
            f"Home   : [cyan]{config_path.parent}[/cyan]\n"
            f"Vault  : [cyan]{vault_abs}[/cyan] (open directly in Obsidian)\n"
            f"Config : [cyan]{config_path}[/cyan]\n"
            f"Indexed: [bold]{count}[/bold] document(s)",
            title="MirrorBrain Init",
        )
    )
    if raw_token:
        console.print(
            Panel.fit(
                f"[bold yellow]Master Bearer Token (shown ONCE — copy it into your AI clients):[/bold yellow]\n\n"
                f"[bold white]{raw_token}[/bold white]\n\n"
                f"Local MCP URL : http://127.0.0.1:{cfg.server.port}/mcp\n"
                f"Header        : Authorization: Bearer {raw_token}",
                title="Master Token",
                border_style="yellow",
            )
        )


@app.command()
def serve(
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
    transport: str = typer.Option("http", "--transport", "-t", help="Transport: http | stdio"),
    host: str | None = typer.Option(None, "--host", help="Override bind host"),
    port: int | None = typer.Option(None, "--port", "-p", help="Override bind port"),
    no_watch: bool = typer.Option(False, "--no-watch", help="Disable background File Watcher"),
) -> None:
    """Start the MirrorBrain MCP server (Streamable HTTP by default)."""
    service, cfg, cfg_path = _load_service(config)
    if transport == "stdio":
        run_stdio_server(service, enable_watcher=not no_watch)
        return

    bind_host = host or cfg.server.host
    bind_port = port or cfg.server.port
    scheme = "https" if (cfg.server.ssl_certfile and cfg.server.ssl_keyfile) else "http"
    stats = service.indexer.stats()
    public_line = f"\nHTTPS URL: [cyan]{cfg.server.public_url.rstrip('/')}/mcp[/cyan]" if cfg.server.public_url else ""
    console.print(
        Panel.fit(
            f"[bold green]MirrorBrain v{__version__} listening[/bold green]\n"
            f"Endpoint : [cyan]{scheme}://{bind_host}:{bind_port}/mcp[/cyan]"
            f"{public_line}\n"
            f"Health   : [cyan]{scheme}://{bind_host}:{bind_port}/health[/cyan]\n"
            f"Config   : {cfg_path}\n"
            f"Vault    : {service.vault_root} ({stats['active_documents']} active docs, {stats['aliases']} aliases)\n"
            f"Triggers : mode={cfg.trigger_policy.mode}, bootstrap={cfg.trigger_policy.bootstrap_brief}, "
            f"keywords={cfg.trigger_policy.keywords}",
            title="MirrorBrain MCP Server",
        )
    )
    run_http_server(service, host=bind_host, port=bind_port, enable_watcher=not no_watch)


@caddy_app.command("init")
def caddy_init(
    domain: str | None = typer.Option(
        None,
        "--domain",
        "-d",
        help="Public domain for automatic Let's Encrypt HTTPS (omit for local https://localhost:8443)",
    ),
    https_port: int | None = typer.Option(
        None,
        "--https-port",
        help="HTTPS port (default: 443 for public domain, 8443 for local or home broadband DNS-01)",
    ),
    dns_provider: str | None = typer.Option(
        None,
        "--dns-provider",
        help="DNS-01 provider when ISP blocks 80/443 (e.g. 'cloudflare' using CF_API_TOKEN)",
    ),
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
) -> None:
    """Generate and validate ~/.mirrorbrain/caddy/Caddyfile for HTTPS reverse proxy."""
    cfg_path = _resolve_config_path(config)
    cfg, resolved = load_config(cfg_path)
    upstream_host = "127.0.0.1" if cfg.server.host in ("0.0.0.0", "::", "") else cfg.server.host
    effective_port = https_port if https_port is not None else (8443 if (not domain or dns_provider) else 443)
    content, public_url = render_caddyfile(
        upstream_host=upstream_host,
        upstream_port=cfg.server.port,
        domain=domain,
        https_port=effective_port,
        dns_provider=dns_provider,
    )
    caddyfile = default_caddyfile_path(resolved)
    caddyfile.parent.mkdir(parents=True, exist_ok=True)
    caddyfile.write_text(content, encoding="utf-8", newline="\n")

    env_file = caddyfile.parent / "caddy.env"
    if dns_provider and dns_provider.strip().lower() == "cloudflare" and not env_file.exists():
        env_file.write_text(
            "# Paste your Cloudflare API Token (Zone:DNS:Edit for your domain only)\n"
            "CF_API_TOKEN=REPLACE_WITH_YOUR_CLOUDFLARE_API_TOKEN\n"
            "# Avoid Go outbound HTTP/2 header stall on home broadband / TUN proxies during ACME\n"
            "GODEBUG=http2client=0\n",
            encoding="utf-8",
            newline="\n",
        )

    cfg.server.public_url = public_url
    save_config(cfg, resolved)

    caddy_exe = _find_caddy(resolved)
    valid_msg = "[yellow]caddy not on PATH (skipped validation)[/yellow]"
    if caddy_exe:
        proc = subprocess.run(
            [caddy_exe, "validate", "--config", str(caddyfile), "--adapter", "caddyfile"],
            capture_output=True,
            text=True,
            env=_load_env_file(env_file),
        )
        if proc.returncode == 0:
            valid_msg = f"[green]VALID[/green] ({caddy_exe})"
        else:
            console.print(f"[red]Caddyfile validation failed:[/red]\n{proc.stderr or proc.stdout}")
            raise typer.Exit(1)

    env_line = f"\nEnv File  : [cyan]{env_file}[/cyan]" if env_file.exists() else ""
    console.print(
        Panel.fit(
            f"[bold green]Caddy HTTPS config ready![/bold green]\n"
            f"Caddyfile : [cyan]{caddyfile}[/cyan]"
            f"{env_line}\n"
            f"HTTPS MCP : [cyan]{public_url}/mcp[/cyan]\n"
            f"Upstream  : http://{upstream_host}:{cfg.server.port}\n"
            f"Validate  : {valid_msg}\n"
            f"Run Caddy : [bold]mirrorbrain caddy run[/bold]",
            title="MirrorBrain Caddy HTTPS",
        )
    )


@caddy_app.command("run")
def caddy_run(
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
) -> None:
    """Run Caddy reverse proxy using ~/.mirrorbrain/caddy/Caddyfile (auto-loads caddy.env)."""
    cfg_path = _resolve_config_path(config)
    caddyfile = default_caddyfile_path(cfg_path)
    if not caddyfile.exists():
        console.print(f"[red]Caddyfile not found:[/red] {caddyfile}. Run `mirrorbrain caddy init` first.")
        raise typer.Exit(1)
    caddy_exe = _find_caddy(cfg_path)
    if not caddy_exe:
        console.print("[red]Caddy executable not found on PATH.[/red] Install via `winget install CaddyServer.Caddy`.")
        raise typer.Exit(1)
    env = _load_env_file(caddyfile.parent / "caddy.env")
    console.print(f"[green]Starting Caddy ({caddy_exe}) with {caddyfile}...[/green]")
    proc = subprocess.run([caddy_exe, "run", "--config", str(caddyfile), "--adapter", "caddyfile"], env=env)
    raise typer.Exit(proc.returncode)


@autostart_app.command("enable")
def autostart_enable(
    no_caddy: bool = typer.Option(False, "--no-caddy", help="Only autostart MirrorBrain MCP (skip Caddy)"),
    no_start: bool = typer.Option(False, "--no-start", help="Register tasks without starting immediately"),
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
) -> None:
    """Register and start silent background autostart tasks (no console window)."""
    cfg_path = _resolve_config_path(config)
    if not cfg_path.exists():
        console.print(f"[red]Config not found:[/red] {cfg_path}. Run `mirrorbrain init` first.")
        raise typer.Exit(1)
    caddy_exe = None if no_caddy else _find_caddy(cfg_path)
    res = enable_autostart(
        config_path=cfg_path,
        caddy_exe=caddy_exe,
        with_caddy=not no_caddy,
        start_now=not no_start,
    )
    console.print(
        Panel.fit(
            f"[bold green]Autostart enabled ({res['platform']})![/bold green]\n"
            f"Tasks   : [cyan]{', '.join(res['tasks'])}[/cyan]\n"
            f"Started : [bold]{res['started']}[/bold]\n"
            f"Logs    : [cyan]{res['logs_dir']}[/cyan]\n"
            f"Check   : [bold]mirrorbrain autostart status[/bold]",
            title="MirrorBrain Autostart",
        )
    )


@autostart_app.command("disable")
def autostart_disable(
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
) -> None:
    """Stop and remove MirrorBrain background autostart tasks."""
    cfg_path = _resolve_config_path(config)
    res = disable_autostart(config_path=cfg_path)
    if res["removed"]:
        console.print(f"[green]Removed autostart task(s):[/green] {', '.join(res['removed'])}")
    else:
        console.print("[yellow]No MirrorBrain autostart tasks were installed.[/yellow]")


@autostart_app.command("status")
def autostart_show_status(
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
) -> None:
    """Show status of MirrorBrain background autostart tasks."""
    cfg_path = _resolve_config_path(config)
    rows = autostart_status(config_path=cfg_path)
    table = Table(title="MirrorBrain Autostart Status")
    table.add_column("Task / Service", style="cyan")
    table.add_column("State", style="green")
    table.add_column("Log Path")
    for r in rows:
        table.add_row(r["name"], r["state"], r["log"])
    console.print(table)


@app.command()
def reindex(
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
) -> None:
    """Rebuild the derived SQLite index from all Markdown files in the vault."""
    service, _, _ = _load_service(config)
    count = service.indexer.full_reindex()
    stats = service.indexer.stats()
    console.print(
        f"[green]Reindexed {count} file(s).[/green] Active={stats['active_documents']}, "
        f"Aliases={stats['aliases']}, Edges={stats['edges']}, ByCategory={stats['by_category']}"
    )


@app.command()
def brief(
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
    domain: str | None = typer.Option(None, "--domain", "-d", help="Optional domain hint: work|side|self|family"),
    project: str | None = typer.Option(None, "--project", "-p", help="Optional project name"),
) -> None:
    """Preview the Cloud AGENTS.md brief returned by mirror_brief."""
    service, _, _ = _load_service(config)
    res = service.brief(domain=domain, project=project)
    console.print_json(json.dumps(res, ensure_ascii=False))


@app.command()
def search(
    query: str = typer.Argument(..., help="Search query (Chinese/English)"),
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
    category: list[str] | None = typer.Option(
        None, "--category", help="Restrict to fixed bucket(s): 01_me|02_people|03_projects|04_assets|05_knowledge"
    ),
    path_prefix: str | None = typer.Option(None, "--path-prefix", help="Restrict to vault-relative subfolder"),
    tag: list[str] | None = typer.Option(None, "--tag", help="Restrict to document tag(s)"),
    domain: str | None = typer.Option(None, "--domain", "-d", help="Hard domain filter: work|side|self|family"),
    project: str | None = typer.Option(None, "--project", "-p", help="Filter by project slug"),
    limit: int = typer.Option(6, "--limit", "-n", help="Max hits"),
) -> None:
    """Run a quick local Chinese/SAG2 search against the vault."""
    service, _, _ = _load_service(config)
    res = service.search(
        queries=[query],
        categories=category,
        path_prefix=path_prefix,
        tags=tag,
        domain=domain,
        project=project,
        limit=limit,
    )
    console.print_json(json.dumps(res, ensure_ascii=False))


@app.command()
def doctor(
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
) -> None:
    """Diagnose MirrorBrain home, config, Vault, Git repo, index, Caddy HTTPS, and port."""
    service, cfg, cfg_path = _load_service(config)
    stats = service.indexer.stats()

    port_free = True
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((cfg.server.host, cfg.server.port))
        except OSError:
            port_free = False

    caddy_exe = _find_caddy(cfg_path)
    caddyfile = default_caddyfile_path(cfg_path)
    if caddy_exe and caddyfile.exists():
        vproc = subprocess.run([caddy_exe, "version"], capture_output=True, text=True)
        ver = (vproc.stdout.strip().split()[0] if vproc.returncode == 0 and vproc.stdout else "installed")
        caddy_status = "OK"
        caddy_detail = f"{ver}, config={caddyfile}, url={cfg.server.public_url or 'unset'}"
    elif caddy_exe:
        caddy_status = "INFO"
        caddy_detail = f"Installed ({caddy_exe}), run `mirrorbrain caddy init` to generate HTTPS config"
    else:
        caddy_status = "OPTIONAL"
        caddy_detail = "Not installed (direct HTTP or native TLS still works)"

    table = Table(title=f"MirrorBrain Doctor (v{__version__})")
    table.add_column("Check", style="cyan")
    table.add_column("Status", style="green")
    table.add_column("Details")

    table.add_row("Home Dir", "OK", str(cfg_path.parent))
    table.add_row("Config", "OK", str(cfg_path))
    table.add_row("Vault", "OK" if service.vault_root.exists() else "FAIL", str(service.vault_root))
    table.add_row("Git Repo", "OK" if service.git.is_repo() else "WARN", str(service.vault_root / ".git"))
    table.add_row(
        "SQLite Index",
        "OK",
        f"active={stats['active_documents']}, aliases={stats['aliases']}, edges={stats['edges']}, cats={stats['by_category']}",
    )
    table.add_row("Tokens", "OK" if cfg.tokens else "WARN", f"{len(cfg.tokens)} token(s) configured")
    table.add_row(
        "Trigger Policy",
        "OK",
        f"mode={cfg.trigger_policy.mode}, bootstrap={cfg.trigger_policy.bootstrap_brief}, kws={cfg.trigger_policy.keywords}",
    )
    table.add_row("Secret Guard", "OK", f"mode={cfg.secret_guard.mode}")
    table.add_row("Caddy HTTPS", caddy_status, caddy_detail)
    table.add_row(
        f"Port {cfg.server.host}:{cfg.server.port}",
        "FREE" if port_free else "IN USE",
        "Ready to bind" if port_free else "Already listening or occupied",
    )
    console.print(table)


@token_app.command("create")
def token_create(
    name: str = typer.Argument(..., help="Device or label name (e.g. phone, company-pc)"),
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
    domains: str = typer.Option("*", "--domains", help="Comma-separated allowed domains (default '*')"),
    permissions: str = typer.Option("read,write,admin", "--permissions", help="Comma-separated permissions"),
) -> None:
    """Create and save a new Bearer token (stored as SHA-256 hash)."""
    cfg, cfg_path = load_config(_resolve_config_path(config))
    if any(t.name == name for t in cfg.tokens):
        console.print(f"[red]Token name '{name}' already exists.[/red]")
        raise typer.Exit(1)
    raw = generate_token()
    cfg.tokens.append(
        TokenConfig(
            name=name,
            token_hash=hash_token(raw),
            allowed_domains=[d.strip() for d in domains.split(",") if d.strip()],
            permissions=[p.strip() for p in permissions.split(",") if p.strip()],
        )
    )
    save_config(cfg, cfg_path)
    console.print(f"[green]Created token '{name}'[/green] (copy now, shown once):\n[bold]{raw}[/bold]")


@token_app.command("list")
def token_list(
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
) -> None:
    """List configured token names and policies (never prints secrets)."""
    cfg, _ = load_config(_resolve_config_path(config))
    table = Table(title="MirrorBrain Tokens")
    table.add_column("Name", style="cyan")
    table.add_column("Allowed Domains")
    table.add_column("Permissions")
    for t in cfg.tokens:
        table.add_row(t.name, ", ".join(t.allowed_domains), ", ".join(t.permissions))
    console.print(table)


@token_app.command("revoke")
def token_revoke(
    name: str = typer.Argument(..., help="Token name to remove"),
    config: Path | None = typer.Option(
        None, "--config", "-c", help="Path to config.yaml (default: ~/.mirrorbrain/config.yaml)"
    ),
) -> None:
    """Revoke a token by name."""
    cfg, cfg_path = load_config(_resolve_config_path(config))
    before = len(cfg.tokens)
    cfg.tokens = [t for t in cfg.tokens if t.name != name]
    if len(cfg.tokens) == before:
        console.print(f"[red]Token '{name}' not found.[/red]")
        raise typer.Exit(1)
    save_config(cfg, cfg_path)
    console.print(f"[green]Revoked token '{name}'.[/green]")


if __name__ == "__main__":
    app()
