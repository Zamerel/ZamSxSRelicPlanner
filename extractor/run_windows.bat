@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo [!] Python not found in PATH.
  echo     Install Python 3 from https://www.python.org/downloads/
  echo     and tick "Add Python to PATH".
  echo.
  pause
  exit /b 1
)

if "%~1"=="" (
  echo Running SxS Relic Extractor ^(full scan^)...
  echo.
  python relic_tool.py all
) else (
  echo Running SxS Relic Extractor ^(%*^)...
  echo.
  python relic_tool.py %*
)

echo.
echo Done. CSV/JSON files should be in this folder.
pause
