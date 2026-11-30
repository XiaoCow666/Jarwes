# 安全与隐私说明

## 协议与账号边界

- Jarwes 只使用腾讯官方开放的 iLink（ClawBot）接口收发消息，不注入微信客户端进程，不读取微信本地数据库，也不逆向协议。
- 默认情况下，桥接服务会自动锁定只响应扫码绑定者本人的 `user_id`。除非你主动在 `.env` 里配置 `ALLOWED_USER_IDS`，否则其他人的消息会被直接忽略。
- `AGY_SKIP_PERMISSIONS=true` 会让 `agy` 在无人值守模式下自动执行本机工具调用。请在受控的个人电脑或隔离的云服务器上运行，不要把自己的机器人通道开放给不信任的人。

## 敏感数据隔离

- 微信凭证（`data/credentials.json`）、游标状态（`data/ilink_state.json`）、微信专属记忆（`data/wechat_memory.md`）、定时任务（`data/schedules.json`）以及收发附件（`tasks/`）都只保存在本地，已在 `.gitignore` 中排除。
- 记忆模块内置了基础敏感信息过滤（密码、身份证号、银行卡号、API Key），命中时不会落盘。

## 漏洞反馈

如果你发现了安全漏洞或凭证泄露风险，请不要直接在公开 Issue 里贴出完整复现细节，可以通过 GitHub Security Advisory 或仓库作者主页联系反馈。
