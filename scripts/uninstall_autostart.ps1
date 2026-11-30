#Requires -Version 5.1
<#
.SYNOPSIS
    Removes the Jarwes Windows logon autostart Scheduled Task.
#>

$ErrorActionPreference = "Continue"
$TaskName = "JarwesWeChatBridge"

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task '$TaskName'." -ForegroundColor Green
} else {
    Write-Host "Scheduled task '$TaskName' was not found." -ForegroundColor Yellow
}
