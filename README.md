<div align="center">

<img src="docs/assets/banner.jpg" alt="Jarwes Banner" width="100%" />

# Jarwes

**你的微信原生 Personal AI Agent（Jarvis × WeChat，由 Google Antigravity 驱动）**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Protocol](https://img.shields.io/badge/WeChat-Official%20iLink%20(ClawBot)-07C160?style=flat-square&logo=wechat&logoColor=white)](https://pypi.org/project/weixin-ilink-client/)
[![Engine](https://img.shields.io/badge/Agent-Antigravity%20CLI%20(agy)-4F46E5?style=flat-square)](https://antigravity.google/)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-64748B?style=flat-square)](#快速开始)
[![License](https://img.shields.io/badge/License-MIT-10B981?style=flat-square)](LICENSE)

*取名自钢铁侠的 **Jarvis** × **WeChat** — 不 Hook 微信客户端 · 不逆向协议 · 不用裸大模型 API · 在手机微信里随手发截图/文件，Antigravity 直接干活并实时回传成品文件与完成截图*

</div>

---

## 为什么做这个项目？

很多同学想把 AI 接入微信，但常常踩进两个坑：

1. **封号坑**：用了非官方的 PC Hook、DLL 注入、iPad 协议逆向工具，轻则限制登录，重则喜提封号。
2. **弱智坑**：只接了一个裸大模型文本 API，只能陪聊，不能看你本地文件、不能写脚本、不能跑浏览器、不能帮你整理表格并把成品发回微信。

**Jarwes** 采用 **腾讯官方 iLink（ClawBot）协议** + **Google Antigravity CLI（`agy`）本体**，零套娃、无需公网域名和备案，让你直接在**手机微信**里拥有一个“随叫随到、能真干活、像真人搭档一样自然聊天”的 **Personal Agent**：

- 随手发一张 GitHub 报错截图 → 看图分析定位问题并修好代码
- 连续转发一堆发票图片、PDF、表格 → 合并为一轮自动对账、整理汇总并把 Excel 成品发回微信
- 干到一半觉得路子不对 → **直接插话或长按引用它的思考过程纠偏**，秒停并顺着你的新思路继续做
- 直接说一句“每天早上 7 点给我推 10 条 AI 热点” → 自动落盘定时任务，到点主动推送

---

## 核心特性一览

<div align="center">
  <img src="docs/assets/features-showcase.jpg" alt="Core Features Showcase" width="100%" />
</div>

| 能力模块 | 解决的真实痛点 | 实现细节 |
| :--- | :--- | :--- |
| **官方合规通道** | 告别非官方 Hook 封号风险 | 基于 `weixin-ilink-client` 直连腾讯官方 iLink 长轮询接口，**默认锁定仅响应扫码者本人**，不碰微信本地数据库 |
| **真·Antigravity 执行大脑** | 不再是只能干聊的裸 API | 驱动本机/云端的真实 `agy` CLI（默认 `gemini-4-neon-low`，可自由切换），具备文件读写、命令执行、联网搜索、浏览器操作等完整 Agent 能力 |
| **智能合包 & `/pack` 攒包** | 连续发多张图 + 文件 + 文字被拆成多轮 | 纯媒体自动等待 12s、含文字等待 4s 自动合并；大批量材料可发 `/pack` 慢慢攒齐，回 `开干` 或 `/go` 一次性打包执行 |
| **真人感实时进度播报** | 不知道 AI 是在干活还是卡死了 | 解析 `agy --output-format stream-json` 事件流，像真人搭档一样口语化同步关键阶段（如“先看下这张图”“搜一下核实”），去重防刷屏；发 `进度` 秒查详情 |
| **中途随时插话打断** | 发现漏说条件或 AI 跑偏只能干等 | 任务执行中发新消息**立刻中止旧进程**，保留会话缓存与已做进度，通过 `agy --resume` 无损切入新方向继续执行 |
| **全类型引用纠错** | 想针对某句思考或某张旧图精准修改 | 支持长按引用**文字、思考气泡、图片、文件**；内置本地 `SentMediaIndex`，即便会话已清理也能找回历史产物继续改 |
| **边干边发多图/多文件** | 长任务只能等到最后才发一张图 | 每个工具步骤完成后自动扫描 `outbox/`（按 SHA-256 去重），单次任务可**实时分多次回传多张截图与多个成品文件** |
| **自动清上下文 + 隔离记忆** | 长聊 token 爆炸 / 污染全局配置 | 任务确认完成后自动清理短期会话；称呼、性格、偏好悄悄写入项目内 `data/wechat_memory.md`，**严格隔离、不修改 Antigravity 全局设置** |
| **自然语言定时任务** | 像 Muse / Grok Bot 一样定时办事 | 对话里直接说“每天 7:00 发 AI 热点”或“每周五下午 5 点提醒写周报”，自动持久化到 `data/schedules.json` 定时触发 |

---

## 系统架构

<div align="center">
  <img src="docs/assets/architecture.jpg" alt="System Architecture" width="100%" />
</div>

### 消息流转与中途打断时序

```mermaid
sequenceDiagram
    actor User as 手机微信
    participant iLink as 腾讯官方 iLink 网关
    participant Bridge as Bridge Service (bridge.py)
    participant Agy as Antigravity CLI (agy stream-json)

    User->>iLink: 连续发送多张截图 / PDF / 文字 (或 /pack ... /go)
    iLink-->>Bridge: 长轮询 getupdates + 下载解密附件到 inbox/
    Bridge->>Agy: 启动 agy --output-format stream-json (注入微信专属记忆)
    Agy-->>Bridge: 实时输出口语化阶段进展
    Bridge-->>User: 同步自然进度气泡 + 刷新「正在输入…」
    Agy-->>Bridge: 工具完成，outbox/ 写入新截图/文件
    Bridge-->>User: 立刻流式回传图片 / 成品文件 (SHA-256 去重)

    Note over User,Agy: 若中途发现方向不对，用户直接插话或引用某句进度
    User->>Bridge: 「等一下，按部门拆表，别按日期」
    Bridge->>Agy: 立刻中止旧进程，并携带进度 --resume 原会话
    Agy-->>Bridge: 输出最终答复 + 隐藏 <bridge_meta> (task_done / memory / schedule)
    Bridge-->>User: 剥离隐藏标记，发送干净答复与剩余成品，任务完成自动清上下文
```

---

## 快速开始

### 前置条件

1. **Python 3.11+**
2. **已安装并登录 Google Antigravity CLI（`agy`）**
   - **Windows (PowerShell)**：
     ```powershell
     irm https://antigravity.google/cli/install.ps1 | iex
     ```
   - **macOS / Linux**：
     ```bash
     curl -fsSL https://antigravity.google/cli/install.sh | sh
     ```
   - 安装后在终端运行一次 `agy --version`（若尚未登录，运行 `agy` 按提示完成 Google 账号认证，**无需额外配置裸大模型 API Key**）。
3. **微信端已支持 ClawBot（iLink）扫码绑定**（如果你之前在微信绑定过 WorkBuddy 等其他 Claw 后端，扫码时按提示解绑旧通道即可无缝切换）。

---

### 安装与运行

#### 1. 克隆仓库并安装依赖

```bash
git clone https://github.com/XiaoCow666/Jarwes.git
cd Jarwes
```

**Windows (PowerShell)：**
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

**macOS / Linux：**
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

#### 2. 微信扫码绑定 Claw 通道（首次运行）

- **Windows**：
  ```powershell
  .\1_登录微信.ps1
  ```
- **macOS / Linux**：
  ```bash
  bash scripts/login.sh
  ```

终端会打印二维码，同时在 `data/wechat_login_qr.png` 生成高清二维码图片（Windows/macOS 会自动弹出窗口）。用手机微信扫码确认后，凭证自动保存在本地 `data/credentials.json`。

> 如需强制重新扫码替换旧绑定，附加 `--force` 参数即可：`.\1_登录微信.ps1 --force`

#### 3. 启动桥接服务

- **Windows**：
  ```powershell
  .\2_启动桥接.ps1
  ```
- **macOS / Linux**：
  ```bash
  bash scripts/start.sh
  ```

看到如下日志即代表上线成功，现在打开手机微信直接开聊：

```text
Antigravity CLI 就绪: .../agy v1.5.20
微信 ↔ Antigravity 桥接已启动！account=xxx@im.bot, owner=xxx@im.wechat
默认模型: gemini-4-neon-low | 合并防抖: 纯媒体 12s / 含文字 4s | 攒包模式: /pack ... /go
HTTP Request: POST https://ilinkai.weixin.qq.com/ilink/bot/msg/notifystart "HTTP/1.1 200 OK"
定时任务调度器已启动（每 20 秒检查一次 schedules.json）
```

---

## 手机微信常用指令速查

平时**不需要记任何命令**，直接像跟真人聊天一样发文字、发语音、发图片、发文件即可。需要精细控制时可用以下快捷指令：

| 指令（支持中文别名） | 作用说明 |
| :--- | :--- |
| `/pack` / `攒包` / `/攒` | 进入**攒包模式**：慢慢连续发多张图、多个文件和多段说明，不会中途拆成多轮 |
| `/go` / `开干` / `开始干活` | 结束攒包（或跳过防抖等待），立刻合并为一轮开干 |
| `/drop` / `清空暂存` | 放弃当前暂存包并退出攒包模式 |
| `/progress` / `进度` / `/p` | 干活期间**不排队秒回**当前进度、已做步骤、最近活跃时间与已生成文件 |
| `/cancel` / `取消` / `/stop` | 立刻中止当前正在运行的任务 |
| `/new` / `/reset` | 手动清空当前短期上下文（微信专属长期记忆会保留） |
| `/memory` / `记忆` | 查看微信 Claw 悄悄记录的专属长期记忆 |
| `/forget <关键词\|all>` | 删掉指定关键词的记忆，或 `/forget all` 清空微信专属记忆 |
| `/schedule` / `定时任务` | 查看当前已开启的所有定时任务 |
| `/unschedule <关键词\|all>` | 取消指定或全部定时任务 |
| `/status` | 检查本机 Antigravity CLI 状态、默认模型与当前会话状态 |
| `/help` / `帮助` | 在微信里查看快捷帮助 |

> **提示**：任务执行过程中，直接发任意普通消息（或长按**引用**它刚发的某条思考过程/图片）即可直接**中途打断并纠偏**，无需先发 `/cancel`。

---

## 典型实战玩法

- **GitHub / 代码排错**：手机随手拍一张报错图或转一张截图过去，Antigravity 直接看图查仓库、定位原因、修改代码并回传结果。
- **批量报销与对账（零封号查微信账单神技）**：
  - 手机微信点 `我 → 服务 → 钱包 → 账单 → 常见问题 → 下载账单（用于个人对账）`，把导出的官方账单 CSV/Excel 连同发票截图一起 `/pack` 发给它，回一句 `开干`，自动筛选报销项、汇总金额并把整理好的 `.xlsx` 发回你微信。
- **引用改图 / 改表**：对它刚发回来的某张图表或某份 Excel 长按点「引用」，回复“把总计那行标红再给我一版”，精准定位原文件修改后发回新版。
- **每日情报早报**：直接跟它说“每天早上 7:30 帮我搜集 10 条最新 AI 行业动态并总结发我”，自动创建定时任务按时推送。

---

## 环境变量配置（可选）

复制 `.env.example` 为 `.env` 按需调整：

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `AGY_MODEL` | `gemini-4-neon-low` | 默认使用的 Antigravity 模型（可运行 `agy models` 查看全部可用模型） |
| `AGY_BIN` | 自动探测 | 自定义 `agy` 可执行文件路径 |
| `AGY_TIMEOUT_SECONDS` | `600` | 单次任务最长执行时间（秒） |
| `AGY_SKIP_PERMISSIONS` | `true` | 无头模式下自动放行工具权限（无需终端人工回车确认） |
| `DEBOUNCE_MEDIA_SECONDS` | `12.0` | 先发图片/文件时的自动合并等待秒数 |
| `DEBOUNCE_TEXT_SECONDS` | `4.0` | 发文字后的短合并等待秒数 |
| `SESSION_IDLE_MINUTES` | `30` | 空闲超过该分钟数自动开启干净新会话 |
| `SEND_ACK` | `false` | 是否每条消息先回“收到啦”（默认关闭，只显示微信「对方正在输入…」，更自然） |
| `ALLOWED_USER_IDS` | 扫码者本人 | 白名单用户 ID（逗号分隔），留空默认仅允许扫码绑定者本人操控 |

---

## 24×7 海外云服务器部署（Linux）

本项目完全跨平台且依赖主动长轮询（**无需公网域名、无需备案、无需暴露端口**）。若希望合上电脑也能 24 小时随时微信遥控：

1. 准备一台能连通 Google / Antigravity 服务的 Linux 云服务器（如香港/新加坡/海外 VPS）。
2. 安装 `agy` 并完成一次登录认证，克隆本仓库并安装 `requirements.txt`。
3. 在服务器上运行 `bash scripts/login.sh --no-open`，扫描终端二维码绑定微信。
4. 使用 `tmux` 或 `systemd` 常驻运行 `bash scripts/start.sh` 即可：

```ini
# /etc/systemd/system/jarwes.service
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

---

## 安全与防封边界说明（FAQ）

<details>
<summary><b>1. 这个项目会封微信账号吗？</b></summary>

本项目全程基于腾讯官方开放的 **iLink（ClawBot）协议**，不注入微信进程、不读取微信内存/本地数据库、不逆向 iPad/Web 协议。建议仅用于**自己私聊机器人给自己干活**，切勿拿来做高频群发或灰黑产营销。
</details>

<details>
<summary><b>2. 为什么不支持自动翻看我和别人的聊天记录、或替我给好友发消息？</b></summary>

这是腾讯官方 iLink 协议刻意设计的安全沙盒边界。任何号称能直读个人微信历史库或代个人号给别人群发的工具，底层均依赖 Hook / 逆向协议，属于微信严打封号红线。为了保号安全，本项目坚持**零侵入**：个人微信内由你转发/截图给机器人，AI 完成所有重活并回传成品。
</details>

<details>
<summary><b>3. 微信的“合并转发聊天记录”卡片为什么有时展不开？</b></summary>

官方 iLink 协议当前主要完整支持文本、图片、语音、文件、视频 5 类基础消息，对“合并转发”富文本卡片支持有限。遇到大段聊天记录时，建议先发 `/pack` 再在微信里多选 **「逐条转发」**（或截长图），最后回 `开干` 即可合并为一轮处理。
</details>

<details>
<summary><b>4. 开源或自部署时，我的微信凭证和隐私数据安全吗？</b></summary>

所有敏感运行数据（`data/credentials.json`、`data/wechat_memory.md`、`data/schedules.json`、`tasks/`、`.env`）均已写入 `.gitignore` 并在本地保存，且记忆模块内置了密码/身份证/银行卡/API Key 过滤规则，不会落盘、不会上传、也不会污染 Antigravity 全局配置。
</details>

---

## 项目结构

```text
Jarwes/
├── bridge.py               # 微信 iLink 主服务：收发、合包/攒包、中途打断、引用解析、定时调度
├── antigravity_runner.py   # Antigravity CLI (agy) 流式执行器：口语化进度播报、流式 outbox、元标记解析
├── login.py                # 微信 Claw (iLink) 二维码登录工具
├── config.py               # 配置与环境加载
├── memory_store.py         # 微信专属隔离长期记忆（含敏感信息过滤）
├── schedule_store.py       # 持久化定时任务引擎（每日 / 每周 / 一次性）
├── 1_登录微信.ps1           # Windows 扫码登录脚本
├── 2_启动桥接.ps1           # Windows 一键启动脚本
├── scripts/
│   ├── login.sh            # macOS / Linux 扫码登录脚本
│   └── start.sh            # macOS / Linux 启动脚本
├── docs/assets/            # README 配图资源
├── requirements.txt        # Python 依赖清单
├── .env.example            # 环境变量配置模板
├── .gitignore              # 严格排除本地凭证、任务记录、记忆与虚拟环境
└── LICENSE                 # MIT License
```

---

## License

本项目基于 [MIT License](LICENSE) 开源，欢迎 Star、Issue 与 PR！
