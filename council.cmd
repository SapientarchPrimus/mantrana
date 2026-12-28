@echo off
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Mantrana isn't set up yet. Run .\setup.cmd first and wait for "Setup finished".
  exit /b 1
)
if "%~1"=="" (
  start "" "%~dp0.venv\Scripts\pythonw.exe" -m council
  exit /b 0
)
"%~dp0.venv\Scripts\python.exe" -m council %*
