<div align="center">

<img src="docs/assets/banner.jpg" alt="Jarwes Banner" width="100%" />

# Jarwes

**把 Google Antigravity 装进手机微信的 Personal AI Agent**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Protocol](https://img.shields.io/badge/WeChat-Official%20iLink-07C160?style=flat-square&logo=wechat&logoColor=white)](https://pypi.org/project/weixin-ilink-client/)
[![Engine](https://img.shields.io/badge/Engine-Antigravity%20CLI-4F46E5?style=flat-square)](https://antigravity.google/)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-64748B?style=flat-square)](#快速开始)
[![License](https://img.shields.io/badge/License-MIT-10B981?style=flat-square)](LICENSE)

<p>
  <a href="#场景演示">场景演示</a> ·
  <a href="#为什么写-jarwes">为什么写它</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#微信快捷指令">微信指令</a> ·
  <a href="docs/DEPLOYMENT.md">云服务器部署</a> ·
  <a href="docs/ARCHITECTURE.md">架构细节</a> ·
  <a href="#安全与边界说明">安全边界</a>
</p>

</div>

---

Jarwes 的名字来自钢铁侠的 Jarvis 和 WeChat（把 `vi` 换成了 `we`）。

做这个项目的起因很直接：之前用非官方 `weixin-cli` 吃过一次微信封号，解封后不想再碰任何 Hook 或逆向协议；换到腾讯官方开放的 iLink（ClawBot）通道后，又不想只在后面挂一个只能聊天的裸大模型 API。干脆写一层轻桥接，把本机或云端的 **Google Antigravity CLI（`agy`）** 直接接进微信——在手机上随手丢截图、发票、PDF 或报错信息过去，Antigravity 直接动手跑脚本、查网页、整理表格，干完把截图凭证和成品文件发回微信。

---

## 场景演示

### 1. 多图/多文件攒包，边干边把成品发回微信

平时整理报销或材料，经常要一口气发好几张截图、几个 PDF，最后再打一段要求。Jarwes 支持 `/pack` 攒包（也支持纯媒体自动多等 12 秒），把这一堆材料合并成同一轮任务。Antigravity 干活时只要往 `outbox/` 写入新的表格或截图，桥接层会在当前步骤结束后立刻推回微信，不用憋到最后。

<div align="center">
  <img src="docs/assets/demo-pack-stream.gif" alt="攒包与边干边发演示" width="100%" />
</div>

### 2. 干活中途插话打断，引用某句思考直接纠偏

长任务跑偏了不用干等它跑完。任务执行期间，Antigravity 会把关键阶段的口语化想法实时同步到微信；只要你觉得方向不对，直接插话或者长按**引用那句思考气泡**纠错，Jarwes 会立刻中止旧进程，保留原会话缓存与已看过的图片，通过 `agy --resume` 换方向继续做。引用之前发过的图片或文件也能找回原文件继续改。

<div align="center">
  <img src="docs/assets/demo-interrupt-quote.gif" alt="中途打断与引用纠偏演示" width="100%" />
</div>

### 3. 微信专属静默长期记忆 + 自然语言定时任务

聊天时自然提到你的称呼、说话风格或做事偏好，Jarwes 会悄悄记在项目目录的 `data/wechat_memory.md` 里，不碰 Antigravity 全局配置，也不会在微信里念叨“我记住了”。任务做完后会自动清理短期上下文，避免 token 越滚越大。直接用人话说“每天早上 7:30 给我推 5 条 AI 热点”，就会自动落盘到 `data/schedules.json` 按时触发。

<div align="center">
  <img src="docs/assets/demo-memory-cron.gif" alt="静默记忆与定时任务演示" width="100%" />
</div>

---

## 为什么写 Jarwes

<div align="center">
  <img src="docs/assets/features-showcase.jpg" alt="Jarwes 核心能力概览" width="100%" />
</div>

和常见的微信机器人或裸 API 接入相比，Jarwes 主要解决四件具体的事：

- **走官方通道，不碰封号红线**：基于 `weixin-ilink-client` 直连腾讯官方 iLink 长轮询接口，不注入微信客户端进程，不读微信本地数据库，默认锁定只响应扫码绑定者本人。
- **后面站的是完整的 Antigravity 本体**：调用 `agy --print --output-format stream-json`，复用你本机的 Antigravity 登录态（不需要另接按量计费的裸 API），能读写文件、跑命令、查网页、操作浏览器截图，也能用你本机已装好的 Skills 和 MCP 工具。
- **按微信手机端的真实习惯打磨交互**：默认关闭机械的“收到啦”回执，只显示微信原生的“对方正在输入…”；自动识别微信下载图片变成 `.bin` 的问题并按文件头还原成 `.jpg`/`.png`；支持中途打断、引用历史图片/文件改稿、多图多文件流式回传。
- **不挑部署环境**：主动出站长轮询，不需要公网域名、HTTPS 回调和端口映射。跑在自己电脑上能直接访问本地仓库和国内/校园网（比如开 12306、进学校报销系统），迁到海外 Linux 云服务器就能 24 小时在线。

---

## 系统架构

<div align="center">
  <img src="docs/assets/architecture.jpg" alt="Jarwes 系统架构图" width="100%" />
</div>

更完整的内部模块划分、`stream-json` 事件流解析与 `<bridge_meta>` 隐藏控制协议见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

---

## 快速开始

### 1. 环境准备

- Python 3.11 及以上
- 已安装并登录 Google Antigravity CLI（`agy`）：
  - **Windows (PowerShell)**：`irm https://antigravity.google/cli/install.ps1 | iex`
  - **macOS / Linux**：`curl -fsSL https://antigravity.google/cli/install.sh | sh`
  - 安装后在终端运行一次 `agy --version`；如果还没登录，先运行一次 `agy` 完成 Google 账号认证。

### 2. 下载项目并安装依赖

```bash
git clone https://github.com/XiaoCow666/Jarwes.git
cd Jarwes
```

**Windows (PowerShell)**：

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

**macOS / Linux**：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

> 也支持直接 `pip install -e .`，安装后可在虚拟环境里直接运行 `jarwes-login` 和 `jarwes`（或 `python -m jarwes`）。

### 3. 扫码绑定微信 Claw 通道

```powershell
# Windows
.\scripts\login.ps1
```

```bash
# macOS / Linux
bash scripts/login.sh
```

程序会在终端打印二维码，同时把高清图片保存到 `data/wechat_login_qr.png`（Windows/macOS 会自动弹出窗口）。用手机微信扫码确认后，凭证会自动保存在 `data/credentials.json`。

如果此前在微信绑定过 WorkBuddy 或其他 OpenClaw 后端，先在手机微信 Claw 插件设置里解除旧绑定，再加 `--force` 重新扫码即可。

### 4. 启动服务

```powershell
# Windows（前台调试）
.\scripts\start.ps1

# Windows（推荐：脱离终端/IDE 独立后台常驻，自带崩溃拉起与断网续跑）
.\scripts\start_detached.ps1
```

```bash
# macOS / Linux
bash scripts/start.sh
# 或带看门狗常驻
bash scripts/watchdog.sh
```

看到 `HTTP Request: POST https://ilinkai.weixin.qq.com/ilink/bot/msg/notifystart "HTTP/1.1 200 OK"`（后台模式可看 `data/bridge.log`）就说明已经连上，直接在手机微信里发 `/status` 测试连通。

> 需要注册 Windows 开机登录自启（`.\scripts\install_autostart.ps1`），或挂在海外 Linux 服务器 24 小时运行（含 `systemd` 配置与排查步骤），请看 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

---

## 微信快捷指令

平时直接发文字、语音、图片或文件就行，不需要背命令。下面这些快捷指令在需要精细控制时才用得上：

| 指令（含中文别名） | 作用 |
| :--- | :--- |
| `/pack` / `攒包` / `/攒` | 进入攒包模式，连续发多张图、多个文件和多段文字都不会中途拆成多轮 |
| `/go` / `开干` / `开始干活` | 结束攒包（或跳过防抖等待），立刻合并成一轮开干 |
| `/drop` / `清空暂存` | 清空当前攒包内容并退出攒包模式 |
| `/progress` / `进度` / `/p` | 任务运行中不排队秒回：查看当前步骤、最近活跃时间与已产出文件 |
| `/cancel` / `取消` / `/stop` | 立刻中止当前正在运行的任务 |
| `/new` / `/reset` | 手动清空短期上下文（微信专属长期记忆会保留） |
| `/memory` / `记忆` | 查看当前微信专属长期记忆内容 |
| `/forget <关键词\|all>` | 删除包含该关键词的记忆，或 `/forget all` 全部清空 |
| `/schedule` / `定时任务` | 查看已设置的定时任务列表 |
| `/unschedule <关键词\|all>` | 取消指定或全部定时任务 |
| `/status` | 查看本机 `agy` 状态、默认模型与当前会话状态 |
| `/help` / `帮助` | 在微信里查看指令说明 |

---

## 环境变量配置

复制 `.env.example` 为 `.env` 后按需修改：

| 变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `AGY_MODEL` | `gemini-4-neon-low` | 默认模型，可运行 `agy models` 查看可用 ID |
| `AGY_BIN` | 自动查找 | 手动指定 `agy` 可执行文件路径 |
| `AGY_TIMEOUT_SECONDS` | `600` | 单次任务超时时间（秒） |
| `AGY_SKIP_PERMISSIONS` | `true` | 无头模式下自动放行工具调用权限 |
| `DEBOUNCE_MEDIA_SECONDS` | `12.0` | 先发图片/文件（尚未补文字）时的自动合包等待秒数 |
| `DEBOUNCE_TEXT_SECONDS` | `4.0` | 发文字后的短合包等待秒数 |
| `SESSION_IDLE_MINUTES` | `30` | 空闲超过该分钟数后自动开启新会话 |
| `SEND_ACK` | `false` | 是否每条消息先回“收到啦”（默认关闭，只亮“正在输入…”） |
| `ALLOWED_USER_IDS` | 扫码者本人 | 允许操控本机的微信 `user_id` 列表（逗号分隔） |

---

## 安全与边界说明

为了保号安全，Jarwes 严格停留在腾讯官方 iLink 的权限边界内，有几件事**故意不做**：

- **不支持自动翻看你和别人的聊天记录，也不支持替你的个人号给好友发消息**：任何声称能在个人微信上做到这些的工具都依赖进程 Hook、内存读库或协议逆向，属于微信高危封号红线。需要处理别人的聊天内容时，截图或复制转发给 Jarwes 即可。
- **不支持直接读取微信支付账单接口**：但有一个零风险替代做法——在手机微信点 `我 → 服务 → 钱包 → 账单 → 常见问题 → 下载账单（用于个人对账）`，把官方导出的 CSV/Excel 转发给 Jarwes，几秒钟就能帮你筛完报销项并汇总出表。
- **微信“合并转发聊天记录”卡片**：官方 iLink 协议暂不支持直接展开合并转发正文。遇到长聊天记录时，建议先发 `/pack`，再在微信里多选「逐条转发」（或截长图），最后回 `开干`。
- **本地数据隐私**：微信凭证（`data/credentials.json`）、专属记忆（`data/wechat_memory.md`）、定时任务（`data/schedules.json`）、收发附件（`tasks/`）和 `.env` 均保存在本地并在 `.gitignore` 中排除。更多安全细节见 [SECURITY.md](SECURITY.md)。

---

## 目录结构

```text
Jarwes/
├── src/jarwes/
│   ├── bridge.py           # 微信 iLink 主循环：合包、打断、引用解析、定时调度
│   ├── runner.py           # Antigravity CLI (agy) 流式执行器与流式 outbox 回传
│   ├── login.py            # 微信 Claw (iLink) 扫码登录
│   ├── config.py           # 配置与环境变量加载
│   ├── memory_store.py     # 微信专属隔离长期记忆（含敏感词过滤）
│   └── schedule_store.py   # 每日 / 每周 / 一次性定时任务持久化
├── scripts/                # Windows (.ps1) 与 macOS/Linux (.sh) 启动脚本
├── docs/
│   ├── assets/             # Banner、架构图、特性图与 3 张交互演示 GIF
│   ├── ARCHITECTURE.md     # 架构与协议细节
│   └── DEPLOYMENT.md       # 本机自启与 Linux 云服务器 systemd 部署指南
├── .github/                # Issue 与 Pull Request 模板
├── bridge.py / login.py    # 根目录兼容启动入口
├── pyproject.toml          # 标准 Python 包配置
├── requirements.txt        # 依赖清单
├── CHANGELOG.md            # 版本更新记录
├── CONTRIBUTING.md         # 贡献指南
├── SECURITY.md             # 安全与隐私说明
└── LICENSE                 # MIT License
```

---

## License

基于 [MIT License](LICENSE) 开源。更新记录见 [CHANGELOG.md](CHANGELOG.md)，参与开发请看 [CONTRIBUTING.md](CONTRIBUTING.md)。
