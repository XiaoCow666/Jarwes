# 更新日志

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
