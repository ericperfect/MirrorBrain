"""Configuration management and token hashing for MirrorBrain."""

from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from mirrorbrain.models import TokenPolicy


def hash_token(raw_token: str) -> str:
    """Return canonical sha256 hash string for a bearer token."""
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def generate_token(prefix: str = "mb_live_") -> str:
    """Generate a cryptographically secure random bearer token."""
    return f"{prefix}{secrets.token_hex(24)}"


def default_home_dir() -> Path:
    """Return MirrorBrain user data root (~/.mirrorbrain or $MIRRORBRAIN_HOME)."""
    env_home = os.environ.get("MIRRORBRAIN_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".mirrorbrain").resolve()


def default_config_path() -> Path:
    """Return default config.yaml path inside user home (~/.mirrorbrain/config.yaml)."""
    return default_home_dir() / "config.yaml"


def default_caddyfile_path(config_path: Path | None = None) -> Path:
    """Return Caddyfile path alongside config.yaml (~/.mirrorbrain/caddy/Caddyfile)."""
    base = config_path.expanduser().resolve().parent if config_path else default_home_dir()
    return base / "caddy" / "Caddyfile"


def render_caddyfile(
    *,
    upstream_host: str = "127.0.0.1",
    upstream_port: int = 8765,
    domain: str | None = None,
    local_https_port: int = 8443,
    https_port: int | None = None,
    dns_provider: str | None = None,
) -> tuple[str, str]:
    """Render a production-ready Caddyfile for MirrorBrain and return (content, public_url)."""
    upstream = f"{upstream_host}:{upstream_port}"
    clean_domain = domain.strip() if domain else ""
    provider = dns_provider.strip().lower() if dns_provider else ""
    if clean_domain:
        bare = clean_domain.removeprefix("https://").removeprefix("http://").rstrip("/")
        if ":" in bare:
            site = f"https://{bare}"
            public_url = site
        elif https_port and https_port != 443:
            site = f"https://{bare}:{https_port}"
            public_url = site
        else:
            site = bare
            public_url = f"https://{bare}"

        if provider == "cloudflare":
            global_block = "{\n    auto_https disable_redirects\n}\n\n" if (https_port and https_port != 443) else ""
            tls_block = (
                "    tls {\n"
                "        dns cloudflare {env.CF_API_TOKEN}\n"
                "        resolvers 1.1.1.1 223.5.5.5\n"
                "    }\n"
            )
            comment = (
                "# MirrorBrain Public HTTPS Reverse Proxy (Cloudflare DNS-01 Auto-TLS)\n"
                "# Works even when home ISP blocks ports 80/443. Set CF_API_TOKEN in caddy/caddy.env.\n"
            )
        else:
            global_block = "{\n    auto_https disable_redirects\n}\n\n" if (https_port and https_port != 443) else ""
            tls_block = ""
            comment = (
                "# MirrorBrain Public HTTPS Reverse Proxy (Automatic Let's Encrypt TLS)\n"
                "# Re-generate anytime: mirrorbrain caddy init --domain <your-domain>\n"
            )

        content = (
            f"{comment}"
            f"{global_block}"
            f"{site} {{\n"
            f"{tls_block}"
            "    encode gzip\n"
            f"    reverse_proxy {upstream} {{\n"
            "        flush_interval -1\n"
            "    }\n"
            "    header {\n"
            '        Strict-Transport-Security "max-age=31536000; includeSubDomains"\n'
            '        X-Content-Type-Options "nosniff"\n'
            "        -Server\n"
            "    }\n"
            "}\n"
        )
        return content, public_url

    port_local = https_port or local_https_port
    public_url = f"https://localhost:{port_local}"
    content = (
        "# MirrorBrain Local HTTPS Reverse Proxy (Caddy Automatic Local CA TLS)\n"
        f"# Ready immediately at: {public_url}/mcp\n"
        "# Optional: run `caddy trust` once if you want Windows/macOS to trust Caddy's local CA.\n"
        "# To switch to a public domain with automatic Let's Encrypt HTTPS, run:\n"
        "#   mirrorbrain caddy init --domain brain.your-domain.com\n"
        "{\n"
        "    skip_install_trust\n"
        "}\n\n"
        f"https://localhost:{port_local} {{\n"
        "    tls internal\n"
        "    encode gzip\n"
        f"    reverse_proxy {upstream} {{\n"
        "        flush_interval -1\n"
        "    }\n"
        "    header {\n"
        '        X-Content-Type-Options "nosniff"\n'
        "        -Server\n"
        "    }\n"
        "}\n"
    )
    return content, public_url


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    ssl_certfile: str | None = None
    ssl_keyfile: str | None = None
    public_url: str | None = None


class TokenConfig(BaseModel):
    name: str
    token_hash: str | None = None
    token: str | None = None  # optional plaintext fallback for quick local tests
    allowed_domains: list[str] = Field(default_factory=lambda: ["*"])
    permissions: list[str] = Field(default_factory=lambda: ["read", "write", "admin"])

    def matches(self, candidate: str) -> bool:
        if not candidate:
            return False
        if self.token_hash:
            return secrets.compare_digest(self.token_hash, hash_token(candidate))
        if self.token:
            return secrets.compare_digest(self.token, candidate)
        return False

    def to_policy(self) -> TokenPolicy:
        return TokenPolicy(
            name=self.name,
            allowed_domains=list(self.allowed_domains),
            permissions=list(self.permissions),
        )


class TriggerPolicyConfig(BaseModel):
    mode: Literal["strict", "balanced", "auto"] = "balanced"
    bootstrap_brief: Literal["always", "on_work_task", "manual"] = "on_work_task"
    keywords: list[str] = Field(
        default_factory=lambda: ["个人知识库", "个人数字智库", "镜像大脑", "MirrorBrain"]
    )
    write_keywords: list[str] = Field(
        default_factory=lambda: ["记到个人知识库", "存入个人知识库", "记住这个"]
    )


class SecretGuardConfig(BaseModel):
    mode: Literal["confirm", "warn", "block", "off"] = "confirm"


class RetrievalConfig(BaseModel):
    scorer: Literal["none", "local_reranker", "jev_api"] = "none"
    scorer_endpoint: str | None = None
    scorer_api_key_env: str | None = None
    default_brief_tokens: int = 850
    brief_knowledge_limit: int = 12
    default_search_tokens: int = 1000
    default_read_tokens: int = 1800
    watch_poll_seconds: float = 30.0


class GitConfig(BaseModel):
    auto_commit: bool = True
    author_name: str = "MirrorBrain"
    author_email: str = "mirrorbrain@local"
    snapshot_dirty_before_write: bool = True
    manual_snapshot_idle_seconds: float = 300.0


def default_domains() -> dict[str, str]:
    """Default domain taxonomy injected into MCP instructions and tool schemas."""
    return {
        "all": "通用规则与跨场景知识",
        "work": "本职工作",
        "side": "副业 / 私活",
        "self": "个人项目 / 开源 / 生活",
        "family": "家庭与亲友",
    }


class MirrorBrainConfig(BaseModel):
    vault_path: str = "vault"
    server: ServerConfig = Field(default_factory=ServerConfig)
    tokens: list[TokenConfig] = Field(default_factory=list)
    trigger_policy: TriggerPolicyConfig = Field(default_factory=TriggerPolicyConfig)
    secret_guard: SecretGuardConfig = Field(default_factory=SecretGuardConfig)
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    git: GitConfig = Field(default_factory=GitConfig)
    domains: dict[str, str] = Field(default_factory=default_domains)

    def resolve_vault_path(self, config_file: Path | None = None) -> Path:
        raw = Path(self.vault_path).expanduser()
        if raw.is_absolute():
            return raw.resolve()
        base = config_file.parent if config_file else Path.cwd()
        return (base / raw).resolve()

    def authenticate(self, raw_token: str | None) -> TokenPolicy | None:
        if not self.tokens:
            # Local-only unauthenticated fallback when user explicitly empties tokens list
            return TokenPolicy(name="local-dev", allowed_domains=["*"], permissions=["read", "write", "admin"])
        if not raw_token:
            return None
        for entry in self.tokens:
            if entry.matches(raw_token):
                return entry.to_policy()
        return None


def load_config(config_path: str | Path) -> tuple[MirrorBrainConfig, Path]:
    """Load MirrorBrainConfig from a YAML file."""
    path = Path(config_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    cfg = MirrorBrainConfig.model_validate(data)
    return cfg, path


def save_config(cfg: MirrorBrainConfig, config_path: str | Path) -> Path:
    """Persist MirrorBrainConfig to YAML atomically."""
    path = Path(config_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = cfg.model_dump(mode="python")
    # Remove null plaintext token fields to keep YAML tidy
    for tok in payload.get("tokens", []):
        if tok.get("token") is None:
            tok.pop("token", None)
    rendered = yaml.safe_dump(
        payload,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(rendered, encoding="utf-8", newline="\n")
    tmp.replace(path)
    return path
