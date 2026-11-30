$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"

Write-Host "=== 微信 Claw (iLink) 扫码登录 ===" -ForegroundColor Cyan
& $Python (Join-Path $Root "login.py") @args
