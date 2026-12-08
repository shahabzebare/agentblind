@echo off
rem Start the AgentBlind MCP server (or its CLI) with uv on Windows, finding uv even
rem when it is not on the PATH Claude Code passes. The POSIX twin is run-server.
setlocal
set "AB_UV="
for %%U in (uv.exe) do set "AB_UV=%%~$PATH:U"
if not defined AB_UV if exist "%USERPROFILE%\.local\bin\uv.exe" set "AB_UV=%USERPROFILE%\.local\bin\uv.exe"
if not defined AB_UV if exist "%USERPROFILE%\.cargo\bin\uv.exe" set "AB_UV=%USERPROFILE%\.cargo\bin\uv.exe"
if not defined AB_UV if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\uv.exe" set "AB_UV=%LOCALAPPDATA%\Microsoft\WinGet\Links\uv.exe"
if not defined AB_UV (
  echo AgentBlind: uv was not found on PATH or in %%USERPROFILE%%\.local\bin. Install uv ^(https://docs.astral.sh/uv/getting-started/installation/^), then restart Claude Code. 1>&2
  exit /b 127
)
set "AGENTBLIND_UV=%AB_UV%"
"%AB_UV%" run --quiet --script "%~dp0agentblind.py" %*
