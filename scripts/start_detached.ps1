#Requires -Version 5.1
<#
.SYNOPSIS
    Starts the Jarwes watchdog as a fully detached hidden Windows background process
    via Win32_Process.Create (breaks out of terminal/IDE process trees and job objects).
#>

$ErrorActionPreference = "Stop"
$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$WatchdogScript = Join-Path $PSScriptRoot "watchdog.ps1"
$DataDir = Join-Path $ProjectDir "data"
$WatchdogPidFile = Join-Path $DataDir "watchdog.pid"
$BridgePidFile = Join-Path $DataDir "bridge.pid"

if (Test-Path $WatchdogPidFile) {
    $oldPid = (Get-Content $WatchdogPidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($oldPid -match '^\d+$' -and (Get-Process -Id ([int]$oldPid) -ErrorAction SilentlyContinue)) {
        Write-Host "Jarwes watchdog is already running (PID=$oldPid)." -ForegroundColor Yellow
        exit 0
    }
}

$cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$WatchdogScript`""
$watchdogPid = $null

try {
    $startup = New-CimInstance -ClassName Win32_ProcessStartup -Property @{ ShowWindow = [uint16]0 } -ClientOnly
    $res = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine = $cmd
        CurrentDirectory = $ProjectDir
        ProcessStartupInformation = $startup
    }
    if ($res.ReturnValue -eq 0 -and $res.ProcessId) {
        $watchdogPid = $res.ProcessId
    }
} catch {
    $watchdogPid = $null
}

if (-not $watchdogPid) {
    $proc = Start-Process -FilePath "powershell.exe" `
        -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", $WatchdogScript) `
        -WorkingDirectory $ProjectDir `
        -WindowStyle Hidden `
        -PassThru
    $watchdogPid = $proc.Id
}

Start-Sleep -Seconds 3
$bridgePid = if (Test-Path $BridgePidFile) { (Get-Content $BridgePidFile -ErrorAction SilentlyContinue | Select-Object -First 1) } else { "starting..." }
Write-Host "Jarwes detached watchdog started (Watchdog PID=$watchdogPid, Bridge PID=$bridgePid)." -ForegroundColor Green
Write-Host "Log file: $(Join-Path $DataDir 'bridge.log')"
