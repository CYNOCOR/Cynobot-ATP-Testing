@echo off
setlocal
rem Cyno Bot - double-click to install everything on Windows.
pushd "%~dp0" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-windows.ps1"
set "RC=%ERRORLEVEL%"
popd
if not "%RC%"=="0" (
  echo.
  echo Setup finished with an error (code %RC%). Check the messages above.
)
pause
exit /b %RC%
