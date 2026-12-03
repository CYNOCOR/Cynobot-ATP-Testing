# Cyno Bot - start everything on Windows. Easiest: double-click start-windows.bat
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$Port = if ($env:PORT) { $env:PORT } else { "7860" }

if (-not (Test-Path ".venv\Scripts\python.exe")) { Write-Host "Run setup-windows.bat first."; exit 1 }

# Open both displays once the server answers.
Start-Job -ArgumentList $Port -ScriptBlock {
    param($Port)
    for ($i = 0; $i -lt 60; $i++) {
        try { Invoke-RestMethod "http://localhost:$Port/api/state" -TimeoutSec 1 | Out-Null; break } catch { Start-Sleep 1 }
    }
    foreach ($page in "chest", "face") {
        $url = "http://localhost:$Port/$page/"
        try { Start-Process chrome $url -ErrorAction Stop } catch { Start-Process $url }
    }
} | Out-Null

$env:PYTHONUTF8 = "1"
$env:PYTHONUNBUFFERED = "1"
$Threads = [Math]::Min(4, [Math]::Max(2, [int]([Environment]::ProcessorCount / 2)))
$env:OMP_NUM_THREADS = "$Threads"
$env:OMP_WAIT_POLICY = "PASSIVE"
$env:OPENBLAS_NUM_THREADS = "$Threads"
$env:MKL_NUM_THREADS = "$Threads"
$env:ORT_NUM_THREADS = "$Threads"
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"

Write-Host "Starting Cyno on http://localhost:$Port  (close this window to stop)" -ForegroundColor Green
& .\.venv\Scripts\python.exe -m cyno.server
