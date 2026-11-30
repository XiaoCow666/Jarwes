$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { $Python = "python" }

Write-Host "=== Jarwes: WeChat Claw (iLink) QR Login ===" -ForegroundColor Cyan
& $Python -u (Join-Path $Root "login.py") @args
