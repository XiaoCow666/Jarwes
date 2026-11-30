# 更新日志

## v0.2.1 (2026-11-30)

- 新增本地 WAL 任务队列（`data/pending_tasks.json`）：消息进防抖池即先落盘、回复完全发出后才清除；服务异常退出或重启后自动恢复未完成的消息任务，不再因重启或断网漏消息。
- 新增双向网络容错与自动重试：`agy` 遇到 `tls: bad record MAC` / `unexpected EOF` 等网络闪断时自动退避重试（保留同一 `conv_id`），微信回传文本/文件及长轮询断线均支持自动退避重连。
- 新增单实例 PID 锁（`data/bridge.pid`）与独立后台看门狗脚本（`scripts/start_detached.ps1`、`scripts/watchdog.ps1`、`scripts/stop_jarwes.ps1`、`scripts/install_autostart.ps1`、`scripts/watchdog.sh`），脱离终端/IDE 进程树常驻运行并自动轮转 `data/bridge.log`。
- 短期完成提示（10 分钟内）新增保留最近产出的本地文件路径，刚生成完 PDF/表格立刻追问改稿可直接定位原文件。

## v0.2.0 (2026-11-30)

- 目录重构为标准 `src/jarwes/` 包结构，补充 `pyproject.toml`（支持 `pip install -e .` 与 `python -m jarwes`），保留根目录 `bridge.py` / `login.py` 兼容入口。
- 新增工作中途插话打断与纠偏：运行中收到新消息立刻中止当前 `agy` 进程，保留进度并通过 `--resume` 接续新要求。
- 新增全类型引用解析：支持引用历史文字、实时思考气泡、图片与文件，并建立本地 `sent_media_index.json` 兜底找回历史成品。
- 新增流式 `outbox` 回传：单次任务每完成一个步骤就自动检测并实时发回新产出的图片与文件（SHA-256 去重）。
- 新增微信专属隔离长期记忆（`data/wechat_memory.md`）、任务结束自动清理短期上下文，以及自然语言定时任务（`schedule_store.py`）。

## v0.1.0 (2026-11-29)

- 完成微信官方 iLink 扫码登录与长轮询收发通道。
- 接入 Google Antigravity CLI（`agy`）无头流式执行，默认模型设为 `gemini-4-neon-low`。
- 支持智能防抖合并与 `/pack` … `/go` 攒包模式，修复微信图片下载默认 `.bin` 后缀问题。
