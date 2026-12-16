# MirrorBrain One-Click Installer & Upgrader for Windows (PowerShell 5.1+)
#
# Default install (lightweight, 30s — installs global `mirrorbrain` CLI & ~/.mirrorbrain):
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Yes
#
# Optional flags:
#   -Autostart                   Enable silent background autostart on Windows logon
#   -WithCaddy                   Also install Caddy & generate ~/.mirrorbrain/caddy/Caddyfile
#   -Domain brain.example.com    Public domain (used with -WithCaddy)
#   -IndexUrl <url>              Custom PyPI mirror URL
#
# Upgrade anytime after `git pull` (preserves ~/.mirrorbrain/config.yaml & vault):
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Yes

param(
    [string]$HomeDir = "",
    [int]$Port = 8765,
    [switch]$Autostart,
    [switch]$WithCaddy,
    [string]$Domain = "",
    [int]$HttpsPort = 8443,
    [switch]$Yes,
    [string]$IndexUrl = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

function Refresh-SessionPath {
    $machine = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $localBin = Join-Path $env:USERPROFILE ".local\bin"
    $wingetLinks = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links"
    $env:Path = "$localBin;$wingetLinks;$machine;$user"
}

function Find-Executable([string]$Name, [string[]]$ExtraPaths) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in $ExtraPaths) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    return $null
}

function Invoke-Native([string]$Exe, [string[]]$ArgList, [switch]$AllowFail) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Exe @ArgList | Out-Host
        $script:LastNativeExitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    if (-not $AllowFail -and $script:LastNativeExitCode -ne 0) {
        throw "Command failed (exit $script:LastNativeExitCode): $Exe $($ArgList -join ' ')"
    }
}

Write-Host "=== MirrorBrain One-Click Installer (Windows) ===" -ForegroundColor Cyan

# Resolve user data home (~/.mirrorbrain or $env:MIRRORBRAIN_HOME)
if ($HomeDir) {
    $ResolvedHome = $HomeDir
} elseif ($env:MIRRORBRAIN_HOME) {
    $ResolvedHome = $env:MIRRORBRAIN_HOME
} else {
    $ResolvedHome = Join-Path $env:USERPROFILE ".mirrorbrain"
}
$env:MIRRORBRAIN_HOME = $ResolvedHome
$ConfigPath = Join-Path $ResolvedHome "config.yaml"
$VaultPath = Join-Path $ResolvedHome "vault"

Refresh-SessionPath

# [1/4] Locate or install uv
$uvExe = Find-Executable "uv" @(
    "$env:LOCALAPPDATA\Microsoft\WinGet\Links\uv.exe",
    "$env:USERPROFILE\.local\bin\uv.exe",
    "$env:USERPROFILE\.cargo\bin\uv.exe"
)
if (-not $uvExe) {
    Write-Host "[1/4] Installing uv..." -ForegroundColor Yellow
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Invoke-Native "winget" @("install", "--id", "astral-sh.uv", "--exact", "--source", "winget", "--accept-package-agreements", "--accept-source-agreements", "--silent") -AllowFail
        Refresh-SessionPath
        $uvExe = Find-Executable "uv" @("$env:LOCALAPPDATA\Microsoft\WinGet\Links\uv.exe", "$env:USERPROFILE\.local\bin\uv.exe")
    } else {
        irm https://astral.sh/uv/install.ps1 | iex
        Refresh-SessionPath
        $uvExe = Find-Executable "uv" @("$env:USERPROFILE\.local\bin\uv.exe")
    }
}
if (-not $uvExe) {
    throw "Failed to locate 'uv'. Please restart PowerShell and re-run install.ps1."
}
Write-Host "[1/4] Using uv: $uvExe" -ForegroundColor Green

# [2/4] Install or upgrade global `mirrorbrain` CLI via uv tool (decoupled from repo)
Write-Host "[2/4] Installing / upgrading global 'mirrorbrain' CLI (Python 3.11)..." -ForegroundColor Yellow
$lockedProcs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    ($_.ExecutablePath -and $_.ExecutablePath -match 'uv\\tools\\mirrorbrain-mcp') -or
    ($_.Name -ieq 'mirrorbrain.exe')
}
if ($lockedProcs) {
    Write-Host "      Stopping running MirrorBrain process(es) before upgrade..." -ForegroundColor Yellow
    foreach ($p in $lockedProcs) {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 500
}

$toolArgs = @("tool", "install", "--python", "3.11", "--force", $RepoRoot)
if ($IndexUrl) { $toolArgs += @("--index-url", $IndexUrl) }

Invoke-Native $uvExe $toolArgs -AllowFail
if ($script:LastNativeExitCode -ne 0 -and -not $IndexUrl) {
    Write-Host "Default PyPI failed; retrying with Tsinghua mirror..." -ForegroundColor Yellow
    $fallbackArgs = $toolArgs + @("--index-url", "https://pypi.tuna.tsinghua.edu.cn/simple")
    Invoke-Native $uvExe $fallbackArgs
} elseif ($script:LastNativeExitCode -ne 0) {
    throw "uv tool install failed (exit $script:LastNativeExitCode)."
}

Invoke-Native $uvExe @("tool", "update-shell") -AllowFail
Refresh-SessionPath

$mbExe = Find-Executable "mirrorbrain" @("$env:USERPROFILE\.local\bin\mirrorbrain.exe")
if (-not $mbExe) {
    throw "Failed to locate installed 'mirrorbrain.exe' in $env:USERPROFILE\.local\bin."
}
Write-Host "[2/4] Installed CLI: $mbExe" -ForegroundColor Green

# [3/4] Initialize ~/.mirrorbrain (or preserve & reindex on upgrade)
if (-not (Test-Path $ConfigPath)) {
    Write-Host "[3/4] Initializing MirrorBrain home at $ResolvedHome ..." -ForegroundColor Yellow
    Invoke-Native $mbExe @("init", "--config", $ConfigPath, "--port", "$Port")
} else {
    Write-Host "[3/4] Existing data detected at $ResolvedHome (preserving config & vault; reindexing)..." -ForegroundColor Green
    Invoke-Native $mbExe @("reindex", "--config", $ConfigPath)
}

# Create convenient double-click launcher in ~/.mirrorbrain
$startMbBat = Join-Path $ResolvedHome "start-mirrorbrain.bat"
@"
@echo off
title MirrorBrain MCP Server
set "PATH=%USERPROFILE%\.local\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
mirrorbrain serve --config "$ConfigPath"
pause
"@ | Set-Content -Path $startMbBat -Encoding ASCII

# Optional Caddy setup (only when -WithCaddy is requested)
if ($WithCaddy) {
    $caddyExe = Find-Executable "caddy" @(
        (Join-Path $ResolvedHome "caddy\caddy.exe"),
        "$env:LOCALAPPDATA\Microsoft\WinGet\Links\caddy.exe",
        "C:\Program Files\Caddy\caddy.exe"
    )
    if (-not $caddyExe -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Host "[Optional] Installing Caddy via winget..." -ForegroundColor Yellow
        Invoke-Native "winget" @("install", "--id", "CaddyServer.Caddy", "--exact", "--source", "winget", "--accept-package-agreements", "--accept-source-agreements", "--silent") -AllowFail
        Refresh-SessionPath
    }
    $caddyInitArgs = @("caddy", "init", "--config", $ConfigPath, "--https-port", "$HttpsPort")
    if ($Domain) { $caddyInitArgs += @("--domain", $Domain) }
    Invoke-Native $mbExe $caddyInitArgs

    $startCaddyBat = Join-Path $ResolvedHome "start-caddy.bat"
    $caddyCfg = Join-Path $ResolvedHome "caddy\Caddyfile"
    @"
@echo off
title MirrorBrain Caddy HTTPS Proxy
set "PATH=%USERPROFILE%\.local\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
mirrorbrain caddy run --config "$ConfigPath"
pause
"@ | Set-Content -Path $startCaddyBat -Encoding ASCII
}

# Optional silent background autostart
$enableAuto = [bool]$Autostart
if (-not $enableAuto -and -not $Yes) {
    $ans = Read-Host "Enable silent background autostart on Windows logon? [y/N]"
    if ($ans -match '^(y|yes)$') { $enableAuto = $true }
}
if ($enableAuto) {
    $autoArgs = @("autostart", "enable", "--config", $ConfigPath)
    if (-not $WithCaddy) { $autoArgs += "--no-caddy" }
    Invoke-Native $mbExe $autoArgs
}

# [4/4] Run doctor verification
Write-Host "[4/4] Running MirrorBrain doctor..." -ForegroundColor Yellow
Invoke-Native $mbExe @("doctor", "--config", $ConfigPath)

Write-Host ""
Write-Host "Installation complete!" -ForegroundColor Green
Write-Host "  - User Data Home : $ResolvedHome"
Write-Host "  - Obsidian Vault : $VaultPath  (open this folder directly in Obsidian)"
Write-Host "  - Start MCP      : mirrorbrain serve   (or double-click $startMbBat)"
Write-Host "  - Autostart      : mirrorbrain autostart enable"
Write-Host "  - Remote / HTTPS : see README.md (Tailscale / Cloudflare Tunnel / Native TLS / Optional Caddy)"
Write-Host "  - Upgrade later  : git pull && powershell -ExecutionPolicy Bypass -File .\install.ps1 -Yes"
