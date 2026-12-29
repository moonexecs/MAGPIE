@echo off
rem MAGPIE launcher. Double-click it (or use the desktop shortcut from
rem scripts\make-shortcut.ps1). It starts the app with pythonw (no console window)
rem from the project's own venv and returns at once.
rem If MAGPIE is already open, the running window comes to the front instead.
rem The app listens on 127.0.0.1 only. Logs (redacted): %LOCALAPPDATA%\MAGPIE\logs\magpie.log
setlocal
set "ROOT=%~dp0"
if not exist "%ROOT%.venv\Scripts\pythonw.exe" (
  echo MAGPIE is not set up yet. Run setup.ps1 first:
  echo   powershell -ExecutionPolicy Bypass -File "%ROOT%setup.ps1"
  pause
  exit /b 1
)
if not exist "%ROOT%frontend\dist\index.html" (
  echo The MAGPIE window is not built yet. Run setup.ps1 first:
  echo   powershell -ExecutionPolicy Bypass -File "%ROOT%setup.ps1"
  pause
  exit /b 1
)
cd /d "%ROOT%"
start "" "%ROOT%.venv\Scripts\pythonw.exe" -m magpie
endlocal
