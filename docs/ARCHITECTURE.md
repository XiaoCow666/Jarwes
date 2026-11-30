# 架构与设计细节

<div align="center">
  <img src="assets/architecture.jpg" alt="Jarwes System Architecture" width="100%" />
</div>

Jarwes 的设计目标是尽量少套娃：只保留微信官方收发层与 `agy` 无头执行层两个核心进程边界，状态全部落盘在项目自身的 `data/` 和 `tasks/` 目录下。

## 1. 模块职责

- `src/jarwes/login.py`：封装 `weixin_ilink_client.QrLoginManager`，处理二维码生成、PNG 保存、扫码重定向、安全验证码输入与凭证落盘（`data/credentials.json`）。
- `src/jarwes/bridge.py`：核心异步事件循环，负责：
  - 长轮询接收微信消息，按文件头魔数修正扩展名（避免微信下发的 `.bin` 影响视觉识别）；
  - 智能防抖合包（纯媒体默认等 12s、含文字等 4s）与显式攒包模式（`/pack` … `/go`）；
  - 工作中途插话打断（发现 `active_progress` 存在时立即中止旧子进程，保留会话与原附件并接续新指令）；
  - 引用消息解析（支持文字、思考气泡、图片与文件，并提供 `SentMediaIndex` 本地索引兜底）；
  - 定时任务调度循环（每 20 秒检查一次 `data/schedules.json`）。
- `src/jarwes/runner.py`：以 `agy --print ... --output-format stream-json` 启动 Antigravity 本体：
  - 实时读取 NDJSON 事件流，把工具调用前的口语化思考同步发到微信，并在最终答复中自动剔除已播报过的中间句；
  - 每完成一个工具步骤就扫描 `outbox/`，通过 SHA-256 去重后实时把新产出的截图与文件发回微信；
  - 从回复末尾解析并彻底剥离 `<bridge_meta>` 隐藏控制块（驱动 `task_done` 自动清上下文、静默更新长期记忆与定时任务）。
- `src/jarwes/memory_store.py`：严格隔离在 `data/wechat_memory.md` 的微信专属长期记忆，不碰 Antigravity 全局设置；内置密码、身份证号、银行卡号和常见 API Key 过滤。
- `src/jarwes/schedule_store.py`：支持每日、每周和一次性定时任务持久化，支持自然语言增删。

## 2. 隐藏元标记协议（`<bridge_meta>`）

为了让“任务是否彻底结束”“是否有新长期记忆”“是否增删定时任务”在零额外 API 调用的前提下完成，runner 会在 prompt 末尾约定一段隐藏标记：

```json
{
  "task_done": true,
  "task_summary": "整理大创报销表",
  "memory_add": [{"category": "性格与说话风格", "fact": "偏好直接给结论"}],
  "memory_remove": [],
  "schedule_add": [],
  "schedule_remove": []
}
```

该标记在发送到微信前会被正则彻底剥离，用户端不会看到任何控制字符。
