# Cyno Bot - start server + native wrapped Chest & Face windows on Windows (no browser needed).
# Easiest: double-click start-windows.bat  (or run: powershell -File start-windows.ps1 --kiosk)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$Port = if ($env:PORT) { $env:PORT } else { "7860" }
$Kiosk = $args -contains "--kiosk"
$ServerOnly = $args -contains "--server-only"

if (-not (Test-Path ".venv\Scripts\python.exe")) { Write-Host "Run setup-windows.bat first."; exit 1 }

if (-not $ServerOnly) {
    Start-Job -ArgumentList $Port, $PSScriptRoot, $Kiosk -ScriptBlock {
        param($Port, $Root, $Kiosk)
        for ($i = 0; $i -lt 60; $i++) {
            try { Invoke-RestMethod "http://localhost:$Port/api/state" -TimeoutSec 1 | Out-Null; break } catch { Start-Sleep -Milliseconds 800 }
        }
        Start-Sleep -Milliseconds 400
        $kioskJson = Join-Path $Root "data\kiosk.json"
        $token = ""
        if (Test-Path $kioskJson) {
            try { $token = (Get-Content $kioskJson -Raw | ConvertFrom-Json).token } catch {}
        }
        if ($token) {
            $headers = @{ "Content-Type" = "application/json" }
            if ($Kiosk) {
                try {
                    Invoke-RestMethod -Method Post -Uri "http://localhost:$Port/api/kiosk/open" -Headers $headers -Body (@{ token = $token } | ConvertTo-Json) | Out-Null
                } catch {
                    try { Invoke-RestMethod -Method Post -Uri "http://localhost:$Port/api/displays/open" -Headers $headers -Body (@{ token = $token; page = "chest"; fullscreen = $true } | ConvertTo-Json) | Out-Null } catch {}
                }
                try { Invoke-RestMethod -Method Post -Uri "http://localhost:$Port/api/displays/open" -Headers $headers -Body (@{ token = $token; page = "face"; fullscreen = $true } | ConvertTo-Json) | Out-Null } catch {}
            } else {
                foreach ($page in "chest", "face") {
                    try { Invoke-RestMethod -Method Post -Uri "http://localhost:$Port/api/displays/open" -Headers $headers -Body (@{ token = $token; page = $page } | ConvertTo-Json) | Out-Null } catch {}
                }
            }
        }
    } | Out-Null
}

Write-Host "Starting Cyno on http://localhost:$Port  (close this window to stop)" -ForegroundColor Green
& .\.venv\Scripts\python.exe -m cyno.server
