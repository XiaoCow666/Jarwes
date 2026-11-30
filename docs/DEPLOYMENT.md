# 部署与运维指南

Jarwes 走的是微信官方 iLink 主动长轮询，**不需要公网域名、不需要 HTTPS 回调，也不用开放任何入站端口**。只要机器能同时访问微信 iLink 网关和 Google Antigravity 服务，就可以直接跑起来。

## 一、Windows 本机日常运行

适合希望直接操作本机项目文件、使用本机校园网/国内网络环境（比如开 12306、进学校内网报销系统）的场景：

```powershell
git clone https://github.com/XiaoCow666/Jarwes.git
cd Jarwes
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt

# 首次扫码绑定
.\scripts\login.ps1

# 方式 A：前台调试运行
.\scripts\start.ps1

# 方式 B：推荐！脱离终端/IDE 独立后台常驻（带自动拉起看门狗与日志轮转）
.\scripts\start_detached.ps1

# 停止后台常驻进程
.\scripts\stop_jarwes.ps1
```

后台日志默认输出到 `data/bridge.log`（UTF-8 编码，超过 5MB 自动轮转）。如果希望每次登录 Windows 自动在后台静默拉起，直接运行一键注册脚本（当前用户权限即可，不需要管理员）：

```powershell
# 注册开机登录自启（Windows 任务计划程序）
.\scripts\install_autostart.ps1

# 取消开机自启
.\scripts\uninstall_autostart.ps1
```

> 即使服务在执行中途崩溃、重启或遇到短暂断网，已收到的消息都会先写入 `data/pending_tasks.json`，重新上线后会自动接着跑完，不需要在微信里重新发一遍。

## 二、Linux 海外云服务器 24×7 常驻

适合需要合上电脑也能随时在手机微信派活、或者每天固定时间收定时简报的场景（如中国香港、新加坡或海外 VPS）。

### 1. 安装 Antigravity CLI 与依赖

```bash
curl -fsSL https://antigravity.google/cli/install.sh | sh
agy --version
# 首次运行完成一次账号登录（或配置 ADC 凭据）
agy

git clone https://github.com/XiaoCow666/Jarwes.git /opt/Jarwes
cd /opt/Jarwes
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 2. 终端扫码登录微信

```bash
bash scripts/login.sh --no-open
```

用手机微信扫终端里打印出的二维码确认绑定。凭证会自动写入 `/opt/Jarwes/data/credentials.json`。

### 3. 用 systemd 托管后台运行

新建 `/etc/systemd/system/jarwes.service`：

```ini
[Unit]
Description=Jarwes - WeChat Native Antigravity Personal Agent
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/Jarwes
ExecStart=/opt/Jarwes/.venv/bin/python -u /opt/Jarwes/bridge.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

启动并设置开机自启：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now jarwes
sudo journalctl -u jarwes -f
```

## 三、常见问题排查

- **扫码提示已绑定旧通道**：如果之前在微信绑定过 WorkBuddy 或其他 OpenClaw 后端，先在手机微信 Claw 插件设置里解除旧绑定，再执行 `.\scripts\login.ps1 --force`（或 `bash scripts/login.sh --force`）。
- **找不到 `agy` 命令**：检查 `%LOCALAPPDATA%\agy\bin\agy.exe`（Windows）或 `~/.local/bin/agy`（Linux/macOS），也可以在 `.env` 里通过 `AGY_BIN=` 手动指定完整路径。
- **想换模型**：先运行 `agy models` 查看账号下可用的模型 ID，再写进 `.env` 的 `AGY_MODEL=`，重启桥接即可生效。
