@echo off
setlocal
title MirrorBrain MCP Server
set "PATH=%USERPROFILE%\.local\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"

where mirrorbrain >nul 2>nul
if %ERRORLEVEL%==0 (
  mirrorbrain serve
  goto :end
)

cd /d "%~dp0"
if exist ".venv\Scripts\mirrorbrain.exe" (
  ".venv\Scripts\mirrorbrain.exe" serve
) else (
  uv run mirrorbrain serve
)

:end
pause
