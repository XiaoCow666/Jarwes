#Requires -Version 5.1
<#
.SYNOPSIS
    Registers a Windows Scheduled Task (current user, no admin required) to start
    Jarwes automatically at Windows logon with background watchdog recovery.
#>

$ErrorActionPreference = "Stop"
$TaskName = "JarwesWeChatBridge"
$WatchdogScript = (Resolve-Path (Join-Path $PSScriptRoot "watchdog.ps1")).Path
$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$WatchdogScript`"" `
    -WorkingDirectory $ProjectDir

$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Days 0) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description "Jarwes WeChat <-> Antigravity AI Bridge Watchdog" `
    -Force | Out-Null

Write-Host "Registered Windows logon autostart task '$TaskName'." -ForegroundColor Green
Write-Host "To uninstall later, run: .\scripts\uninstall_autostart.ps1"
