"""Unit tests for cross-platform autostart script/unit rendering."""

from pathlib import Path

from mirrorbrain.autostart import (
    render_launchd_plist,
    render_systemd_unit,
    render_windows_caddy_ps1,
    render_windows_hidden_vbs,
    render_windows_mcp_ps1,
)


def test_windows_autostart_renderers(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yaml"
    log = tmp_path / "logs" / "mirrorbrain.log"
    ps1 = render_windows_mcp_ps1("C:/Users/demo/.local/bin/mirrorbrain.exe", cfg, log)
    assert "serve --config" in ps1
    assert str(log) in ps1

    caddy_ps1 = render_windows_caddy_ps1(
        "C:/Users/demo/.mirrorbrain/caddy/caddy.exe",
        tmp_path / "caddy" / "Caddyfile",
        tmp_path / "caddy" / "caddy.env",
        tmp_path / "logs" / "caddy.log",
    )
    assert "caddy.env" in caddy_ps1
    assert "--adapter caddyfile" in caddy_ps1

    vbs = render_windows_hidden_vbs(tmp_path / "bin" / "run-mirrorbrain.ps1")
    assert "WindowStyle Hidden" in vbs
    assert ", 0, True)" in vbs


def test_linux_and_macos_autostart_renderers(tmp_path: Path) -> None:
    unit = render_systemd_unit(
        "MirrorBrain Caddy",
        "/usr/bin/caddy run --config /home/u/.mirrorbrain/caddy/Caddyfile",
        env_file=tmp_path / "caddy.env",
    )
    assert "EnvironmentFile=-" in unit
    assert "Restart=on-failure" in unit

    plist = render_launchd_plist(
        "io.mirrorbrain.mcp",
        ["/usr/local/bin/mirrorbrain", "serve"],
        tmp_path / "mirrorbrain.log",
    )
    assert "<key>RunAtLoad</key><true/>" in plist
    assert "<key>KeepAlive</key><true/>" in plist
