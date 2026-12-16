"""Cross-platform background autostart manager (Windows Task Scheduler, Linux systemd, macOS launchd)."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from mirrorbrain.config import default_caddyfile_path

WIN_TASK_MCP = "MirrorBrain-MCP"
WIN_TASK_CADDY = "MirrorBrain-Caddy"


def _find_mirrorbrain_exe() -> str:
    found = shutil.which("mirrorbrain")
    if found:
        return found
    candidates = [
        Path.home() / ".local" / "bin" / "mirrorbrain.exe",
        Path.home() / ".local" / "bin" / "mirrorbrain",
        Path(sys.executable).parent / "mirrorbrain.exe",
        Path(sys.executable).parent / "mirrorbrain",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return "mirrorbrain"


def render_windows_mcp_ps1(mb_exe: str, config_path: Path, log_path: Path) -> str:
    """Render PowerShell runner script for MirrorBrain MCP server with log rotation header."""
    return (
        "$ErrorActionPreference = 'Continue'\n"
        f"$logFile = '{log_path}'\n"
        "$logDir = Split-Path -Parent $logFile\n"
        "New-Item -ItemType Directory -Force -Path $logDir | Out-Null\n"
        "$ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'\n"
        "Add-Content -Path $logFile -Value \"`n=== [$ts] Starting MirrorBrain MCP ===\" -Encoding UTF8\n"
        f"& '{mb_exe}' serve --config '{config_path}' *>> $logFile\n"
        "exit $LASTEXITCODE\n"
    )


def render_windows_caddy_ps1(caddy_exe: str, caddyfile: Path, env_file: Path, log_path: Path) -> str:
    """Render PowerShell runner script for Caddy HTTPS proxy loading caddy.env."""
    return (
        "$ErrorActionPreference = 'Continue'\n"
        f"$logFile = '{log_path}'\n"
        "$logDir = Split-Path -Parent $logFile\n"
        "New-Item -ItemType Directory -Force -Path $logDir | Out-Null\n"
        f"$envFile = '{env_file}'\n"
        "if (Test-Path $envFile) {\n"
        "    Get-Content $envFile | ForEach-Object {\n"
        "        $s = $_.Trim()\n"
        "        if ($s -and -not $s.StartsWith('#') -and $s.Contains('=')) {\n"
        "            $kv = $s.Split('=', 2)\n"
        "            [Environment]::SetEnvironmentVariable($kv[0].Trim(), $kv[1].Trim(), 'Process')\n"
        "        }\n"
        "    }\n"
        "}\n"
        "$ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'\n"
        "Add-Content -Path $logFile -Value \"`n=== [$ts] Starting MirrorBrain Caddy HTTPS ===\" -Encoding UTF8\n"
        f"& '{caddy_exe}' run --config '{caddyfile}' --adapter caddyfile *>> $logFile\n"
        "exit $LASTEXITCODE\n"
    )


def render_windows_hidden_vbs(ps1_path: Path) -> str:
    """Render zero-window VBScript launcher that waits on PowerShell so Task Scheduler tracks process life."""
    escaped = str(ps1_path).replace('"', '""')
    return (
        'Set sh = CreateObject("WScript.Shell")\n'
        f'rc = sh.Run("powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden '
        f'-ExecutionPolicy Bypass -File ""{escaped}""", 0, True)\n'
        "WScript.Quit rc\n"
    )


def render_systemd_unit(description: str, exec_start: str, env_file: Path | None = None) -> str:
    """Render a Linux systemd --user service unit."""
    env_line = f"EnvironmentFile=-{env_file}\n" if env_file else ""
    return (
        "[Unit]\n"
        f"Description={description}\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"{env_line}"
        f"ExecStart={exec_start}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def render_launchd_plist(label: str, args: list[str], log_path: Path) -> str:
    """Render a macOS LaunchAgent plist."""
    arg_xml = "\n".join(f"        <string>{a}</string>" for a in args)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        "<dict>\n"
        f"    <key>Label</key><string>{label}</string>\n"
        "    <key>ProgramArguments</key>\n"
        "    <array>\n"
        f"{arg_xml}\n"
        "    </array>\n"
        "    <key>RunAtLoad</key><true/>\n"
        "    <key>KeepAlive</key><true/>\n"
        f"    <key>StandardOutPath</key><string>{log_path}</string>\n"
        f"    <key>StandardErrorPath</key><string>{log_path}</string>\n"
        "</dict>\n"
        "</plist>\n"
    )


def _run_ps(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
    )


def enable_autostart(
    *,
    config_path: Path,
    caddy_exe: str | None = None,
    with_caddy: bool = True,
    start_now: bool = True,
) -> dict[str, Any]:
    """Install and enable background autostart tasks/services for current OS."""
    cfg_abs = config_path.expanduser().resolve()
    home_dir = cfg_abs.parent
    bin_dir = home_dir / "bin"
    log_dir = home_dir / "logs"
    bin_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    mb_exe = _find_mirrorbrain_exe()
    caddyfile = default_caddyfile_path(cfg_abs)
    env_file = caddyfile.parent / "caddy.env"
    enable_caddy = bool(with_caddy and caddy_exe and caddyfile.exists())

    sys_name = platform.system().lower()
    if sys_name == "windows":
        mcp_ps1 = bin_dir / "run-mirrorbrain.ps1"
        mcp_vbs = bin_dir / "launch-mirrorbrain.vbs"
        mcp_log = log_dir / "mirrorbrain.log"
        mcp_ps1.write_text(render_windows_mcp_ps1(mb_exe, cfg_abs, mcp_log), encoding="utf-8")
        mcp_vbs.write_text(render_windows_hidden_vbs(mcp_ps1), encoding="utf-8")

        tasks: list[tuple[str, Path, str]] = [
            (WIN_TASK_MCP, mcp_vbs, "MirrorBrain Personal AI Knowledge Base MCP Server"),
        ]
        if enable_caddy and caddy_exe:
            caddy_ps1 = bin_dir / "run-caddy.ps1"
            caddy_vbs = bin_dir / "launch-caddy.vbs"
            caddy_log = log_dir / "caddy.log"
            caddy_ps1.write_text(
                render_windows_caddy_ps1(caddy_exe, caddyfile, env_file, caddy_log),
                encoding="utf-8",
            )
            caddy_vbs.write_text(render_windows_hidden_vbs(caddy_ps1), encoding="utf-8")
            tasks.append((WIN_TASK_CADDY, caddy_vbs, "MirrorBrain Caddy HTTPS Reverse Proxy"))

        registered: list[str] = []
        for task_name, vbs_path, desc in tasks:
            reg_script = (
                "$ErrorActionPreference = 'Stop'\n"
                "$uid = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name\n"
                f"$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '//B //Nologo \"{vbs_path}\"'\n"
                "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $uid\n"
                "$principal = New-ScheduledTaskPrincipal -UserId $uid -LogonType Interactive\n"
                "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
                "-DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) "
                "-RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) "
                "-MultipleInstances IgnoreNew\n"
                f"Register-ScheduledTask -TaskName '{task_name}' -Action $action -Trigger $trigger "
                f"-Principal $principal -Settings $settings -Description '{desc}' -Force | Out-Null\n"
            )
            if start_now:
                reg_script += f"Start-ScheduledTask -TaskName '{task_name}'\n"
            proc = _run_ps(reg_script)
            if proc.returncode != 0:
                raise RuntimeError(f"Failed to register Windows task {task_name}: {proc.stderr or proc.stdout}")
            registered.append(task_name)

        return {
            "platform": "windows",
            "tasks": registered,
            "logs_dir": str(log_dir),
            "started": start_now,
        }

    if sys_name == "linux":
        unit_dir = Path.home() / ".config" / "systemd" / "user"
        unit_dir.mkdir(parents=True, exist_ok=True)
        mcp_unit = unit_dir / "mirrorbrain-mcp.service"
        mcp_unit.write_text(
            render_systemd_unit("MirrorBrain MCP Server", f"{mb_exe} serve --config {cfg_abs}"),
            encoding="utf-8",
        )
        units = ["mirrorbrain-mcp.service"]
        if enable_caddy and caddy_exe:
            caddy_unit = unit_dir / "mirrorbrain-caddy.service"
            caddy_unit.write_text(
                render_systemd_unit(
                    "MirrorBrain Caddy HTTPS Proxy",
                    f"{caddy_exe} run --config {caddyfile} --adapter caddyfile",
                    env_file=env_file,
                ),
                encoding="utf-8",
            )
            units.append("mirrorbrain-caddy.service")
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        for u in units:
            cmd = ["systemctl", "--user", "enable"]
            if start_now:
                cmd.append("--now")
            cmd.append(u)
            subprocess.run(cmd, check=False)
        return {"platform": "linux", "tasks": units, "logs_dir": "journalctl --user", "started": start_now}

    if sys_name == "darwin":
        agents_dir = Path.home() / "Library" / "LaunchAgents"
        agents_dir.mkdir(parents=True, exist_ok=True)
        mcp_plist = agents_dir / "io.mirrorbrain.mcp.plist"
        mcp_plist.write_text(
            render_launchd_plist(
                "io.mirrorbrain.mcp",
                [mb_exe, "serve", "--config", str(cfg_abs)],
                log_dir / "mirrorbrain.log",
            ),
            encoding="utf-8",
        )
        plists = [mcp_plist]
        if enable_caddy and caddy_exe:
            caddy_plist = agents_dir / "io.mirrorbrain.caddy.plist"
            caddy_plist.write_text(
                render_launchd_plist(
                    "io.mirrorbrain.caddy",
                    [mb_exe, "caddy", "run", "--config", str(cfg_abs)],
                    log_dir / "caddy.log",
                ),
                encoding="utf-8",
            )
            plists.append(caddy_plist)
        for p in plists:
            if start_now:
                subprocess.run(["launchctl", "unload", str(p)], check=False)
                subprocess.run(["launchctl", "load", "-w", str(p)], check=False)
        return {"platform": "darwin", "tasks": [p.name for p in plists], "logs_dir": str(log_dir), "started": start_now}

    raise RuntimeError(f"Unsupported OS for autostart: {sys_name}")


def disable_autostart(*, config_path: Path) -> dict[str, Any]:
    """Stop and remove MirrorBrain autostart tasks/services for current OS."""
    sys_name = platform.system().lower()
    removed: list[str] = []

    if sys_name == "windows":
        for task_name in (WIN_TASK_CADDY, WIN_TASK_MCP):
            script = (
                f"$t = Get-ScheduledTask -TaskName '{task_name}' -ErrorAction SilentlyContinue\n"
                "if ($t) {\n"
                f"    Stop-ScheduledTask -TaskName '{task_name}' -ErrorAction SilentlyContinue\n"
                f"    Unregister-ScheduledTask -TaskName '{task_name}' -Confirm:$false\n"
                "    Write-Output 'REMOVED'\n"
                "}\n"
            )
            proc = _run_ps(script)
            if "REMOVED" in proc.stdout:
                removed.append(task_name)
        # Also stop lingering mirrorbrain/caddy child processes launched from ~/.mirrorbrain
        home_escaped = str(config_path.expanduser().resolve().parent).replace("\\", "\\\\")
        cleanup = (
            "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { "
            f"($_.CommandLine -and $_.CommandLine -match '{home_escaped}') -and "
            "($_.Name -match 'mirrorbrain|caddy|powershell|wscript') -and "
            f"$_.ProcessId -ne {os.getpid()} "
            "} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
        )
        _run_ps(cleanup)
        return {"platform": "windows", "removed": removed}

    if sys_name == "linux":
        unit_dir = Path.home() / ".config" / "systemd" / "user"
        for name in ("mirrorbrain-caddy.service", "mirrorbrain-mcp.service"):
            p = unit_dir / name
            if p.exists():
                subprocess.run(["systemctl", "--user", "disable", "--now", name], check=False)
                p.unlink(missing_ok=True)
                removed.append(name)
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        return {"platform": "linux", "removed": removed}

    if sys_name == "darwin":
        agents_dir = Path.home() / "Library" / "LaunchAgents"
        for name in ("io.mirrorbrain.caddy.plist", "io.mirrorbrain.mcp.plist"):
            p = agents_dir / name
            if p.exists():
                subprocess.run(["launchctl", "unload", "-w", str(p)], check=False)
                p.unlink(missing_ok=True)
                removed.append(name)
        return {"platform": "darwin", "removed": removed}

    return {"platform": sys_name, "removed": []}


def autostart_status(*, config_path: Path) -> list[dict[str, str]]:
    """Return status rows for MirrorBrain autostart tasks/services."""
    home_dir = config_path.expanduser().resolve().parent
    log_dir = home_dir / "logs"
    sys_name = platform.system().lower()
    rows: list[dict[str, str]] = []

    if sys_name == "windows":
        for task_name, log_name in ((WIN_TASK_MCP, "mirrorbrain.log"), (WIN_TASK_CADDY, "caddy.log")):
            script = (
                f"$t = Get-ScheduledTask -TaskName '{task_name}' -ErrorAction SilentlyContinue\n"
                "if ($t) { Write-Output ($t.State.ToString()) } else { Write-Output 'NOT_INSTALLED' }\n"
            )
            proc = _run_ps(script)
            state = proc.stdout.strip() or "UNKNOWN"
            rows.append(
                {
                    "name": task_name,
                    "state": state,
                    "log": str(log_dir / log_name),
                }
            )
        return rows

    if sys_name == "linux":
        for name in ("mirrorbrain-mcp.service", "mirrorbrain-caddy.service"):
            proc = subprocess.run(["systemctl", "--user", "is-active", name], capture_output=True, text=True)
            rows.append({"name": name, "state": proc.stdout.strip() or "inactive", "log": f"journalctl --user -u {name}"})
        return rows

    if sys_name == "darwin":
        agents_dir = Path.home() / "Library" / "LaunchAgents"
        for name, log_name in (("io.mirrorbrain.mcp.plist", "mirrorbrain.log"), ("io.mirrorbrain.caddy.plist", "caddy.log")):
            state = "INSTALLED" if (agents_dir / name).exists() else "NOT_INSTALLED"
            rows.append({"name": name, "state": state, "log": str(log_dir / log_name)})
        return rows

    return rows
