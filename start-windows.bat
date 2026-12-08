@echo off
setlocal
rem Cyno Bot - double-click to start the robot on Windows.
pushd "%~dp0" >nul 2>&1
set "PYTHONUTF8=1"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-windows.ps1" %*
set "RC=%ERRORLEVEL%"
popd
if not "%RC%"=="0" (
  echo.
  echo Cyno stopped with an error (code %RC%).
)
pause
exit /b %RC%
