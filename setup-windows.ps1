# Cyno Bot - one-time setup for Windows. Safe to re-run.
# Easiest: double-click setup-windows.bat (it runs this file).
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

Step "1/5  uv (Python manager)"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
uv --version

Step "2/5  Python 3.12 environment (.venv)"
if (-not (Test-Path ".venv")) { uv venv --python 3.12 .venv }

Step "3/5  Python packages"
uv pip install --python .venv -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Package install failed" }

Step "4/5  Gemini API key (.env)"
.\.venv\Scripts\python.exe -m cyno.setup_env

Step "5/5  Download lightweight wake-word listener (~75 MB)"
.\.venv\Scripts\python.exe -c "from cyno import wake; wake.get_whisper(); wake.make_vad(); print('[ok] Wake-word listener ready')"

.\.venv\Scripts\python.exe -m cyno.control.install_icons

Write-Host "`nSetup complete. Open 'Cyno Control' from your Desktop (or double-click 'Cyno Control.bat')" -ForegroundColor Green
