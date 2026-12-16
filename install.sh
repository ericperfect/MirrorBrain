#!/usr/bin/env bash
# MirrorBrain One-Click Installer & Upgrader for Linux / macOS
#
# Default install (lightweight — installs global `mirrorbrain` CLI & ~/.mirrorbrain):
#   ./install.sh
#   ./install.sh -y
#
# Optional flags:
#   --autostart                 Enable background user service (systemd / launchd)
#   --with-caddy                Also generate Caddyfile (and install Caddy if possible)
#   --domain brain.example.com  Public domain (used with --with-caddy)
#   --index-url <url>           Custom PyPI mirror URL
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOME_DIR="${MIRRORBRAIN_HOME:-$HOME/.mirrorbrain}"
DOMAIN=""
PORT=8765
HTTPS_PORT=8443
WITH_CADDY=0
AUTOSTART=0
YES=0
INDEX_URL=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --home) HOME_DIR="$2"; shift 2 ;;
    --domain) DOMAIN="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --https-port) HTTPS_PORT="$2"; shift 2 ;;
    --with-caddy) WITH_CADDY=1; shift ;;
    --autostart) AUTOSTART=1; shift ;;
    -y|--yes) YES=1; shift ;;
    --index-url) INDEX_URL="$2"; shift 2 ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

export MIRRORBRAIN_HOME="$HOME_DIR"
CONFIG_PATH="$HOME_DIR/config.yaml"

echo "=== MirrorBrain One-Click Installer (Linux / macOS) ==="

if ! command -v uv >/dev/null 2>&1; then
  echo "[1/4] Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
echo "[1/4] Using uv: $(command -v uv)"

echo "[2/4] Installing / upgrading global 'mirrorbrain' CLI (Python 3.11)..."
TOOL_ARGS=(tool install --python 3.11 --force "$REPO_ROOT")
if [[ -n "$INDEX_URL" ]]; then
  TOOL_ARGS+=(--index-url "$INDEX_URL")
fi
if ! uv "${TOOL_ARGS[@]}"; then
  if [[ -z "$INDEX_URL" ]]; then
    echo "Default PyPI failed; retrying with Tsinghua mirror..."
    uv "${TOOL_ARGS[@]}" --index-url https://pypi.tuna.tsinghua.edu.cn/simple
  else
    exit 1
  fi
fi
uv tool update-shell >/dev/null 2>&1 || true
export PATH="$HOME/.local/bin:$PATH"

if [[ ! -f "$CONFIG_PATH" ]]; then
  echo "[3/4] Initializing MirrorBrain home at $HOME_DIR ..."
  mirrorbrain init --config "$CONFIG_PATH" --port "$PORT"
else
  echo "[3/4] Existing config detected at $CONFIG_PATH (preserving data; reindexing)..."
  mirrorbrain reindex --config "$CONFIG_PATH"
fi

if [[ "$WITH_CADDY" -eq 1 ]]; then
  if ! command -v caddy >/dev/null 2>&1; then
    if command -v brew >/dev/null 2>&1; then
      brew install caddy
    elif command -v apt-get >/dev/null 2>&1 && [[ "$(id -u)" -eq 0 ]]; then
      apt-get update && apt-get install -y caddy
    else
      echo "Note: Install Caddy from https://caddyserver.com/docs/install (Caddyfile will still be generated)."
    fi
  fi
  CADDY_ARGS=(caddy init --config "$CONFIG_PATH" --https-port "$HTTPS_PORT")
  if [[ -n "$DOMAIN" ]]; then
    CADDY_ARGS+=(--domain "$DOMAIN")
  fi
  mirrorbrain "${CADDY_ARGS[@]}"
fi

if [[ "$AUTOSTART" -eq 0 && "$YES" -eq 0 ]]; then
  read -r -p "Enable background autostart on login? [y/N] " ans
  if [[ "${ans,,}" == "y" || "${ans,,}" == "yes" ]]; then
    AUTOSTART=1
  fi
fi
if [[ "$AUTOSTART" -eq 1 ]]; then
  AUTO_ARGS=(autostart enable --config "$CONFIG_PATH")
  if [[ "$WITH_CADDY" -eq 0 ]]; then
    AUTO_ARGS+=(--no-caddy)
  fi
  mirrorbrain "${AUTO_ARGS[@]}"
fi

echo "[4/4] Running doctor check..."
mirrorbrain doctor --config "$CONFIG_PATH"

echo ""
echo "Done!"
echo "  - User Data Home : $HOME_DIR"
echo "  - Obsidian Vault : $HOME_DIR/vault"
echo "  - Start MCP      : mirrorbrain serve"
echo "  - Autostart      : mirrorbrain autostart enable"
echo "  - Remote / HTTPS : see README.md"
