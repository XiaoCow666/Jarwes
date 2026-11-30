#Requires -Version 5.1
<#
.SYNOPSIS
    Cleanly stops the detached Jarwes watchdog and bridge.py processes.
#>

$ErrorActionPreference = "Continue"
$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$DataDir = Join-Path $ProjectDir "data"

foreach ($name in @("watchdog.pid", "bridge.pid")) {
    $pidFile = Join-Path $DataDir $name
    if (Test-Path $pidFile) {
        $raw = (Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
        if ($raw -match '^\d+$') {
            $targetPid = [int]$raw
            $p = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
            if ($p) {
                Write-Host "Stopping $name (PID=$targetPid)..."
                Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
            }
        }
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
    }
}
Write-Host "Jarwes stopped." -ForegroundColor Green
