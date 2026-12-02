@echo off
setlocal
rem Cyno Control for Windows: double-click to open the control app (no console window).
pushd "%~dp0" >nul 2>&1 || (
  echo Could not switch to the Cyno folder: %~dp0
  pause
  exit /b 1
)

set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"

if exist ".venv\Scripts\pythonw.exe" (
  set "CYNO_PY=%~dp0.venv\Scripts\pythonw.exe"
) else if exist ".venv\Scripts\python.exe" (
  set "CYNO_PY=%~dp0.venv\Scripts\python.exe"
) else (
  echo Python environment (.venv) not found.
  echo Please double-click setup-windows.bat first.
  popd
  pause
  exit /b 1
)

if /I "%~1"=="--console" (
  "%~dp0.venv\Scripts\python.exe" -m cyno.control
  set "RC=%ERRORLEVEL%"
  popd
  if not "%RC%"=="0" pause
  exit /b %RC%
)

start "Cyno Control" /D "%~dp0" "%CYNO_PY%" -m cyno.control
popd
exit /b 0
