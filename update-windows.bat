@echo off
setlocal
rem Cyno Bot - after pulling new code, install any new Python packages. Quick, safe to run any time.
pushd "%~dp0" >nul 2>&1
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\uv;%PATH%"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup-windows.bat first.
  popd
  pause
  exit /b 1
)
where uv >nul 2>nul
if errorlevel 1 (
  echo uv not found. Run setup-windows.bat first.
  popd
  pause
  exit /b 1
)
uv pip install --python .venv -r requirements.txt
set "RC=%ERRORLEVEL%"
popd
echo.
if "%RC%"=="0" (
  echo Done. Now open Cyno Control.
) else (
  echo Package update failed (code %RC%). Check your internet connection and try again.
)
pause
exit /b %RC%
