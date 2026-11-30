# 参与贡献

欢迎提交 Issue 或 Pull Request 一起改进 Jarwes。

## 开发环境

```bash
git clone https://github.com/XiaoCow666/Jarwes.git
cd Jarwes
python -m venv .venv
# Windows
.\.venv\Scripts\pip.exe install -e .
# macOS / Linux
.venv/bin/pip install -e .
```

安装完成后可以直接用 `jarwes-login` / `jarwes`，或者继续通过 `python login.py` / `python bridge.py` 调试。

## 提交规范

- 提交代码前，确认 `git status` 里不包含 `data/`、`tasks/`、`.env` 或任何个人微信凭证、聊天附件。
- 保持单次 PR 聚焦一个问题或功能，并在描述里说明验证方式（比如在 Windows 或 Linux 上实测过的场景）。
- 不接受任何引入非官方微信 Hook、内存读取、协议逆向或群发营销功能的改动。
