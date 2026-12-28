@echo off
setlocal
cd /d "%~dp0"
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo Python 3.11 or newer is needed. Install it from https://www.python.org/downloads/ and run setup.cmd again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip --version >nul 2>&1 || %PY% -m venv --clear .venv || goto failed
".venv\Scripts\python.exe" -m pip install --upgrade pip || goto failed
".venv\Scripts\python.exe" -m pip install -e ".[dev]" || goto failed
".venv\Scripts\python.exe" -m pytest -q || (
  echo.
  echo Some self-checks failed. Setup will carry on. Please send the lines above to Claude.
  echo.
)
".venv\Scripts\python.exe" -m council shortcut || goto failed
echo.
echo Setup finished. Open Mantrana from its desktop icon.
pause
exit /b 0
:failed
echo.
echo Setup stopped because of the error above.
pause
exit /b 1
