#Requires -Version 5.1
<#
.SYNOPSIS
    Jarwes Windows watchdog: keeps bridge.py running independently of IDE/terminal sessions,
    rotates data/bridge.log (clean UTF-8), and automatically restarts on crash or transient failures.
#>

$ErrorActionPreference = "Continue"
$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonExe = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$BridgeScript = Join-Path $ProjectDir "bridge.py"
$DataDir = Join-Path $ProjectDir "data"
$LogFile = Join-Path $DataDir "bridge.log"
$WatchdogPidFile = Join-Path $DataDir "watchdog.pid"
$MaxLogBytes = 5 * 1024 * 1024

New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

# Prevent duplicate watchdogs
if (Test-Path $WatchdogPidFile) {
    $oldPidRaw = (Get-Content $WatchdogPidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($oldPidRaw -match '^\d+$') {
        $oldPid = [int]$oldPidRaw
        if ($oldPid -ne $PID -and (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) {
            exit 0
        }
    }
}
Set-Content -Path $WatchdogPidFile -Value $PID -Encoding ASCII

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Write-WatchdogLog([string]$Message) {
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $line = "$ts [WATCHDOG] $Message`r`n"
    [System.IO.File]::AppendAllText($LogFile, $line, $Utf8NoBom)
}

function Rotate-LogIfNeeded {
    if (Test-Path $LogFile) {
        $len = (Get-Item $LogFile).Length
        if ($len -ge $MaxLogBytes) {
            $backup = "$LogFile.1"
            if (Test-Path $backup) { Remove-Item $backup -Force -ErrorAction SilentlyContinue }
            Move-Item -Path $LogFile -Destination $backup -Force -ErrorAction SilentlyContinue
        }
    }
}

if (-not (Test-Path $PythonExe)) {
    Write-WatchdogLog "Python venv not found at $PythonExe; falling back to system python."
    $PythonExe = "python"
}

$backoff = 3
Write-WatchdogLog "Jarwes watchdog started (PID=$PID, dir=$ProjectDir)."

try {
    while ($true) {
        Rotate-LogIfNeeded
        $startTime = Get-Date
        Write-WatchdogLog "Launching bridge.py..."

        $env:PYTHONIOENCODING = "utf-8"
        $env:PYTHONUTF8 = "1"

        # Use cmd.exe redirection so Python stdout+stderr are written directly as raw UTF-8
        # without PowerShell 5.1 UTF-16LE transcoding or NativeCommandError wrappers.
        $cmdLine = "`"`"$PythonExe`" -u `"$BridgeScript`" >> `"$LogFile`" 2>&1`""
        $p = Start-Process -FilePath "cmd.exe" `
            -ArgumentList @("/d", "/c", $cmdLine) `
            -WorkingDirectory $ProjectDir `
            -WindowStyle Hidden `
            -PassThru `
            -Wait
        $exitCode = $p.ExitCode

        $uptime = ((Get-Date) - $startTime).TotalSeconds
        Write-WatchdogLog "bridge.py exited with code $exitCode after $([int]$uptime)s."

        # Exit code 42 means another Jarwes instance already holds the PID lock
        if ($exitCode -eq 42) {
            Write-WatchdogLog "Another Jarwes instance is already active; watchdog exiting cleanly."
            break
        }

        if ($uptime -ge 60) {
            $backoff = 3
        } else {
            $backoff = [Math]::Min($backoff * 2, 30)
        }

        Write-WatchdogLog "Restarting bridge.py in ${backoff}s..."
        Start-Sleep -Seconds $backoff
    }
} finally {
    if (Test-Path $WatchdogPidFile) {
        $cur = (Get-Content $WatchdogPidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
        if ($cur -eq "$PID") {
            Remove-Item $WatchdogPidFile -Force -ErrorAction SilentlyContinue
        }
    }
}
