$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"

Write-Host "=== 启动 微信 <-> Antigravity 桥接服务 ===" -ForegroundColor Green
& $Python (Join-Path $Root "bridge.py") @args
