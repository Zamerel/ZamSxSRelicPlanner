@echo off
setlocal
cd /d "%~dp0"

rem Find Python: prefer "python", fall back to the "py" launcher.
set "PY=python"
where python >nul 2>nul
if errorlevel 1 (
  where py >nul 2>nul
  if errorlevel 1 (
    echo [!] Python 3 not found.
    echo     Install it from https://www.python.org/downloads/
    echo     and tick "Add python.exe to PATH" during setup.
    echo.
    pause
    exit /b 1
  )
  set "PY=py -3"
)

if "%~1"=="" (
  echo Running SxS Relic Extractor ^(full scan^)...
  echo.
  %PY% relic_tool.py all
) else (
  echo Running SxS Relic Extractor ^(%*^)...
  echo.
  %PY% relic_tool.py %*
)

echo.
echo Done. CSV/JSON files should be in this folder.
pause
