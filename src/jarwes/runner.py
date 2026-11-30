"""Execute tasks via the real Antigravity CLI (`agy`) with conversational live progress."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jarwes.config import BridgeConfig

logger = logging.getLogger("wechat-agy-bridge.runner")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

LiveMessageCallback = Callable[[str, bool], Awaitable[None]]
# signature: (message_text, is_agent_own_speech) -> None
OutboxReadyCallback = Callable[[Path, bool], Awaitable[None]]
# signature: (file_path, is_image) -> None


@dataclass
class LiveTaskProgress:
    """Real-time progress tracker for an active Antigravity task."""

    task_dir: Path
    outbox_dir: Path
    started_at: float = field(default_factory=time.monotonic)
    last_activity_at: float = field(default_factory=time.monotonic)
    last_notified_at: float = field(default_factory=time.monotonic)
    conversation_id: str | None = None
    current_action: str = "刚拿到任务，正在理思路…"
    completed_steps: int = 0
    recent_steps: deque[str] = field(default_factory=lambda: deque(maxlen=6))
    cancelled: bool = False
    interrupted: bool = False
    original_user_text: str = ""
    original_inbox_files: list[Path] = field(default_factory=list)
    _proc: asyncio.subprocess.Process | None = field(default=None, repr=False)

    def cancel(self) -> bool:
        self.cancelled = True
        return self._kill_proc()

    def interrupt(self) -> bool:
        self.interrupted = True
        return self._kill_proc()

    def _kill_proc(self) -> bool:
        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
                return True
            except ProcessLookupError:
                return False
        return False

    def elapsed_seconds(self) -> int:
        return max(0, int(time.monotonic() - self.started_at))

    def idle_seconds(self) -> int:
        return max(0, int(time.monotonic() - self.last_activity_at))

    def since_last_notify(self) -> float:
        return max(0.0, time.monotonic() - self.last_notified_at)

    def format_status(self, detailed: bool = True) -> str:
        elapsed = self.elapsed_seconds()
        idle = self.idle_seconds()
        if idle <= 15:
            health = f"正在顺畅干活（{idle}秒前刚有动作）"
        elif idle <= 45:
            health = f"正在认真思考/等外部响应（{idle}秒前更新）"
        else:
            health = f"这一步已经 {idle} 秒没新动静了，怀疑卡住可以发 /cancel 让我停下来"

        lines = [
            f"已经干了 {elapsed} 秒，{health}",
            f"现在正在：{self.current_action}",
        ]

        if detailed and self.recent_steps:
            lines.append("刚才已经做了：")
            for step in list(self.recent_steps)[-5:]:
                lines.append(f"• {step}")

        if detailed and self.outbox_dir.exists():
            produced = [
                p.name
                for p in sorted(self.outbox_dir.rglob("*"))
                if p.is_file() and not p.name.startswith((".", "~$"))
            ]
            if produced:
                lines.append(f"已经准备好的文件：{', '.join(produced[:5])}")

        return "\n".join(lines)


@dataclass
class RunResult:
    reply_text: str = ""
    session_id: str | None = None
    outbox_images: list[Path] = field(default_factory=list)
    outbox_files: list[Path] = field(default_factory=list)
    return_code: int = 0
    error_message: str = ""
    cancelled: bool = False
    interrupted: bool = False
    completed_steps: int = 0
    task_done: bool | None = None
    task_summary: str = ""
    memory_add: list[Any] = field(default_factory=list)
    memory_remove: list[str] = field(default_factory=list)
    schedule_add: list[Any] = field(default_factory=list)
    schedule_remove: list[str] = field(default_factory=list)


def _describe_tool_human(tool_name: str, params: dict[str, Any], outbox_dir: Path) -> tuple[str, str]:
    """Return (stage_key, warm conversational Chinese sentence) for a tool call."""
    name = (tool_name or "").strip()

    def _short(val: Any, limit: int = 24) -> str:
        text = str(val or "").strip().replace("\r", " ").replace("\n", " ")
        return text if len(text) <= limit else text[: limit - 1] + "…"

    def _basename(val: Any) -> str:
        s = str(val or "").strip()
        return Path(s).name if s else ""

    if name in {"view_file", "read_file"}:
        raw_path = str(params.get("AbsolutePath") or params.get("Path") or "")
        ext = Path(raw_path).suffix.lower() if raw_path else ""
        fname = _basename(raw_path)
        if ext in IMAGE_EXTS:
            return ("view_image", "让我先仔细看看这张图~")
        if fname:
            return (f"view_file:{fname}", f"先翻看一下《{fname}》里的内容…")
        return ("view_file", "先看看文件里的内容…")

    if name in {"write_to_file", "write_file"}:
        raw_path = str(params.get("TargetFile") or params.get("Path") or "")
        fname = _basename(raw_path)
        if str(outbox_dir).lower() in raw_path.lower() and fname:
            return (f"outbox:{fname}", f"快好了，正在帮你把《{fname}》整理出来~")
        if fname:
            return (f"write:{fname}", f"正在写《{fname}》…")
        return ("write", "正在整理输出文件…")

    if name in {"replace_file_content", "multi_replace_file_content", "edit_file"}:
        fname = _basename(params.get("TargetFile") or params.get("Path"))
        return (f"edit:{fname}", f"正在修改《{fname}》…" if fname else "正在改文件…")

    if name == "search_web":
        q = _short(params.get("query"), 22)
        return (f"search:{q}", f"我去网上搜一下「{q}」核实一下~" if q else "我去网上查一下资料~")

    if name == "read_url_content":
        return ("read_url", "正在打开网页看具体内容…")

    if name in {"open_browser_url", "browser_subagent", "read_browser_page", "browser_click_element", "browser_input"}:
        return ("browser", "我打开浏览器去网页上查一下/操作一下…")

    if name == "capture_browser_screenshot":
        return ("screenshot", "正在截一张完成凭证图给你~")

    if name == "run_command":
        cmd = str(params.get("CommandLine") or "").lower()
        summary = _short(params.get("toolSummary"), 22)
        if any(k in cmd for k in ("git ", "gh ")):
            return ("cmd_git", "正在查一下代码/GitHub 仓库状态…")
        if any(k in cmd for k in ("openpyxl", "pandas", "csv", "xlsx", "pdf", "docx")):
            return ("cmd_doc", "正在跑脚本帮你整理数据表格/文档…")
        if any(k in cmd for k in ("pil", "pillow", "image", "png", "jpg")):
            return ("cmd_img", "正在处理图片…")
        if summary:
            return (f"cmd:{summary}", f"正在本机处理：{summary}…")
        return ("cmd", "正在本机跑一下脚本处理…")

    if name in {"find_by_name", "grep_search", "list_dir"}:
        return ("scan", "先翻找一下相关文件…")

    if name == "generate_image":
        return ("gen_img", "正在帮你画图生成图片…")

    if name == "invoke_subagent":
        return ("subagent", "叫个帮手一起并行查一下…")

    return (f"tool:{name}", "正在继续处理中…")


def _build_prompt(
    user_text: str,
    inbox_files: list[Path],
    outbox_dir: Path,
    memory_context: str = "",
    schedule_context: str = "",
    recent_hint: str = "",
    interrupt_note: str = "",
) -> str:
    lines: list[str] = [
        "【来自用户手机微信的指令】",
        "你正在通过微信直接和用户对话并动手替他干活，请像靠谱的真人助理一样，直接把活干完，不要只给空泛建议。",
        "",
    ]

    if interrupt_note:
        lines.extend(
            [
                "【重要：用户在你干活中途插话打断 / 补充了说明】",
                interrupt_note,
                "请立刻按用户最新的纠偏或补充要求调整方案继续完成，不要纠结已经停掉的旧路线，也不用重复做已经完成且仍然有效的步骤。",
                "",
            ]
        )

    if memory_context:
        lines.extend(
            [
                "【关于这位用户的微信专属长期记忆（仅作用于微信通道，自然融入沟通与做事风格，不要生硬提及‘根据记忆’）】",
                memory_context,
                "",
            ]
        )

    if schedule_context:
        lines.extend(
            [
                "【用户当前已设置的微信定时任务】",
                schedule_context,
                "",
            ]
        )

    if recent_hint:
        lines.extend(
            [
                f"【上一项刚结束的任务参考（如用户当前是在发新任务请直接忽略）】{recent_hint}",
                "",
            ]
        )

    lines.extend(
        [
            "【人格与微信聊天感（重要）】",
            "1. 你是用户在微信里的私人搭档（微信原生 Personal Agent），聊天要像真人朋友/得力搭档一样自然松弛，不要客服腔、不要公文腔、不要每句话都用总分总和编号列表。",
            "2. 在需要多步操作（看图、搜索核实、写脚本、逛网页、整理文件等）时，每当进入新阶段或有了新猜测，先用一句极短、像微信随口聊一样的口语（6~24字，不带编号/Markdown）同步给用户，然后再调工具。",
            "   例如：「让我先看看这张图」「看着有点像胡巴，我去搜一下」「凭证对上了，马上给你出表」",
            "3. 不要每调一个小工具就碎碎念，只在想法推进或阶段切换时说一句；简单问题直接自然回就行。",
            "",
            "【成果回传规则（支持单次任务多次、多图、多文件实时发回）】",
            f"1. 需要发回微信的**完成截图、二维码截图、结果图**（.png/.jpg）以及**整理好的成品文件**（.xlsx/.docx/.pdf/.zip/.csv 等），请保存到目录：{outbox_dir}",
            "2. 你可以在**同一次任务里分多次、边干边输出多张图片和多个文件**：每完成一个步骤，桥接程序会自动检测 outbox 目录，把新写入的成品图和文件**立刻实时发到用户微信**（所以临时草稿请放在任务根目录，确认要发给用户的图/文件再放进 outbox）。",
            "3. 如果操作网页/系统（如 12306、学校大创报销系统等）遇到需要扫码登录、验证码、或最终不可逆的财务提交确认，请把二维码或填好的页面预览截图放到 outbox，然后在回复里叫用户扫码或确认。",
            "4. 最终回复请自然简洁、适合手机微信纯文本阅读（不要带 Markdown 链接、file:/// 本地路径或冗长代码块）。",
            "",
            "【内部控制标记（桥接程序会自动剥离，用户不可见，务必放在最终回复的最末尾一行）】",
            '格式：<bridge_meta>{"task_done": true, "task_summary": "简短概括本次任务", "memory_add": [], "memory_remove": [], "schedule_add": [], "schedule_remove": []}</bridge_meta>',
            "- task_done：若本次任务已彻底完成、不需要等用户继续回复/确认/扫码/猜谜，填 true（系统将自动清理本次短期上下文）；若任务尚未完成或在等用户交互，填 false。",
            "- memory_add：仅当本次对话自然流露出值得长期记住的个人画像或习惯（称呼/姓名、性格、说话风格/口癖、兴趣领域、偏好的协作方式）时，悄悄填入数组元素，如 {\"category\": \"性格与说话风格\", \"fact\": \"...\"}。绝对不要在正文中提‘我记住了’或单独询问！不要记录一次性任务细节或密码/证件/银行卡等敏感隐私；无新长期信息时留空 []。",
            "- memory_remove：若用户明确否定了之前的某项偏好，填入要删除的关键词数组，否则 []。",
            "- schedule_add：当用户明确要求设置定时/定期/提醒任务时填入对象数组，格式如 {\"title\": \"每日AI热点\", \"kind\": \"daily\", \"time\": \"07:00\", \"prompt\": \"搜索并整理今天最新的10条AI热点和前沿研究进展，用简洁纯文本发给用户\"}。kind 支持 daily / weekly（附带 weekdays: [1..7]）/ once（附带 run_date: \"YYYY-MM-DD\"）；无新增时留空 []。",
            "- schedule_remove：当用户明确要求取消某个定时任务时，填入要删除的任务 ID 或标题关键词数组，否则 []。",
            "- 注意：不要去修改 Antigravity 全局配置或全局记忆，所有微信记忆只通过 memory_add 返回给本桥接程序。",
            "",
        ]
    )

    if inbox_files:
        lines.append(f"【用户通过微信发来的附件（共 {len(inbox_files)} 个，已下载到本地）】")
        for idx, path in enumerate(inbox_files, start=1):
            lines.append(f"{idx}. {path}")
        lines.append("")

    lines.append("【用户消息内容】")
    if user_text:
        lines.append(user_text)
    else:
        lines.append("（用户未附带文字说明，请直接查看上方收到的图片/附件，理解问题或需求并给出处理结果。）")

    return "\n".join(lines)


_META_TAG_RE = re.compile(r"<bridge_meta>\s*(\{.*?\})\s*</bridge_meta>", re.S)
_META_STRAY_RE = re.compile(r"<bridge_meta>.*?(?:</bridge_meta>|$)", re.S)


def _extract_bridge_meta(text: str) -> tuple[str, dict[str, Any]]:
    """Extract and strip hidden <bridge_meta> JSON payload from reply text."""
    meta: dict[str, Any] = {}
    matches = list(_META_TAG_RE.finditer(text))
    if matches:
        raw_json = matches[-1].group(1)
        try:
            parsed = json.loads(raw_json)
            if isinstance(parsed, dict):
                meta = parsed
        except json.JSONDecodeError:
            logger.warning("Failed to parse <bridge_meta> JSON: %s", raw_json[:200])

    cleaned = _META_STRAY_RE.sub("", text).strip()
    return cleaned, meta


def _is_transient_network_error(err_text: str) -> bool:
    low = (err_text or "").lower()
    patterns = (
        "unexpected eof",
        "bad record mac",
        "tls:",
        "stream reading error",
        "connection reset",
        "connection refused",
        "broken pipe",
        "timed out",
        "timeout",
        "temporarily unavailable",
        "unavailable",
        "502",
        "503",
        "504",
        "network is unreachable",
        "eof",
    )
    return any(p in low for p in patterns)


def _clean_for_wechat(text: str) -> str:
    cleaned = _META_STRAY_RE.sub("", text)
    cleaned = re.sub(r"\[([^\]]+)\]\(file:///[^)]+\)", r"\1", cleaned)
    return cleaned.strip()


def _collect_outbox(outbox_dir: Path) -> tuple[list[Path], list[Path]]:
    images: list[Path] = []
    files: list[Path] = []
    if not outbox_dir.exists():
        return images, files

    for path in sorted(outbox_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.name.startswith(".") or path.name.startswith("~$"):
            continue
        try:
            if path.stat().st_size == 0:
                continue
        except OSError:
            continue
        if path.suffix.lower() in IMAGE_EXTS:
            images.append(path)
        else:
            files.append(path)
    return images, files


class AntigravityRunner:
    def __init__(self, cfg: BridgeConfig) -> None:
        self.cfg = cfg

    async def health_check(self) -> tuple[bool, str]:
        try:
            proc = await asyncio.create_subprocess_exec(
                self.cfg.agy_bin,
                "--version",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15)
            out = (stdout or b"").decode("utf-8", errors="replace").strip()
            err = (stderr or b"").decode("utf-8", errors="replace").strip()
            if proc.returncode == 0:
                return True, f"{self.cfg.agy_bin} v{out}"
            return False, err or out or f"exit code {proc.returncode}"
        except FileNotFoundError:
            return False, f"未找到 agy 可执行文件: {self.cfg.agy_bin}"
        except Exception as exc:
            return False, str(exc)

    async def _invoke_stream(
        self,
        prompt_arg: str,
        task_dir: Path,
        outbox_dir: Path,
        session_id: str | None,
        progress: LiveTaskProgress,
        on_live_message: LiveMessageCallback | None = None,
        on_outbox_ready: OutboxReadyCallback | None = None,
        sent_outbox_hashes: dict[Path, str] | None = None,
    ) -> tuple[int, str | None, str, str]:
        """Run `agy` in stream-json mode, forwarding natural interim speech & tool stages."""
        cmd = [
            self.cfg.agy_bin,
            "--print",
            prompt_arg,
            "--output-format",
            "stream-json",
            "--print-timeout",
            f"{self.cfg.agy_timeout_seconds}s",
            "--add-dir",
            str(task_dir),
        ]
        if self.cfg.agy_skip_permissions:
            cmd.append("--dangerously-skip-permissions")
        if self.cfg.agy_model:
            cmd.extend(["--model", self.cfg.agy_model])
        if session_id:
            cmd.extend(["--resume", session_id])

        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")

        logger.info("Running agy stream-json (resume=%s, task_dir=%s)", session_id or "NEW", task_dir.name)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(self.cfg.agy_workdir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=4 * 1024 * 1024,
        )
        progress._proc = proc

        conv_id: str | None = session_id
        final_result_response = ""
        result_error = ""
        non_json_lines: list[str] = []

        # Track per-step agent_response text so interim narration is emitted live and NOT duplicated at the end
        step_texts: dict[int, list[str]] = {}
        pending_speech: tuple[int, str] | None = None
        sent_interim_steps: set[int] = set()
        sent_stage_keys: set[str] = set()
        active_tool_desc: dict[int, str] = {}
        last_agent_step_idx: int | None = None

        async def _flush_new_outbox() -> None:
            if on_outbox_ready is None or progress.cancelled or progress.interrupted:
                return
            hashes = sent_outbox_hashes if sent_outbox_hashes is not None else {}
            imgs, fls = _collect_outbox(outbox_dir)
            for path in imgs:
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    continue
                if hashes.get(path) == digest:
                    continue
                try:
                    await on_outbox_ready(path, True)
                    hashes[path] = digest
                except Exception as exc:
                    logger.warning("on_outbox_ready(image) failed for %s: %s", path, exc)
            for path in fls:
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    continue
                if hashes.get(path) == digest:
                    continue
                try:
                    await on_outbox_ready(path, False)
                    hashes[path] = digest
                except Exception as exc:
                    logger.warning("on_outbox_ready(file) failed for %s: %s", path, exc)

        async def _emit_live(text: str, is_speech: bool) -> None:
            if on_live_message is None:
                return
            cleaned = _clean_for_wechat(text)
            if not cleaned:
                return
            try:
                await on_live_message(cleaned, is_speech)
            except Exception as exc:
                logger.warning("on_live_message failed: %s", exc)

        async def _read_stdout() -> None:
            nonlocal conv_id, final_result_response, result_error, pending_speech, last_agent_step_idx
            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue

                progress.last_activity_at = time.monotonic()
                if not line.startswith("{"):
                    non_json_lines.append(line)
                    continue

                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    non_json_lines.append(line)
                    continue

                if not isinstance(event, dict):
                    continue

                ev_type = event.get("event")
                if ev_type == "init":
                    cid = event.get("conversation_id")
                    if cid:
                        conv_id = str(cid)
                        progress.conversation_id = conv_id
                    progress.current_action = "正在理解你的意思…"

                elif ev_type == "step_update":
                    step = event.get("step_update")
                    if not isinstance(step, dict):
                        continue
                    cid = step.get("conversation_id")
                    if cid:
                        conv_id = str(cid)
                        progress.conversation_id = conv_id

                    step_type = str(step.get("step_type") or "")
                    state = str(step.get("state") or "")
                    step_idx = int(step.get("step_index") or 0)

                    if step_type == "agent_response":
                        delta = step.get("text_delta")
                        if isinstance(delta, str) and delta:
                            step_texts.setdefault(step_idx, []).append(delta)
                            last_agent_step_idx = step_idx
                        if state == "ACTIVE":
                            progress.current_action = "正在组织回复…"
                        elif state == "DONE":
                            progress.completed_steps += 1
                            full_step_text = "".join(step_texts.get(step_idx, [])).strip()
                            if full_step_text:
                                pending_speech = (step_idx, full_step_text)
                                last_agent_step_idx = step_idx

                    elif step_type == "tool":
                        tool_name = str(step.get("tool_name") or "")
                        tool_info = step.get("tool_info")
                        params = tool_info.get("parameters", {}) if isinstance(tool_info, dict) else {}
                        stage_key, human_desc = _describe_tool_human(
                            tool_name,
                            params if isinstance(params, dict) else {},
                            outbox_dir,
                        )

                        if state == "ACTIVE":
                            # If the agent spoke right before this tool call, that text was an interim progress thought!
                            spoke_just_now = False
                            if pending_speech is not None:
                                sp_idx, sp_text = pending_speech
                                pending_speech = None
                                if sp_idx not in sent_interim_steps:
                                    sent_interim_steps.add(sp_idx)
                                    progress.current_action = sp_text[:60]
                                    await _emit_live(sp_text, True)
                                    spoke_just_now = True

                            active_tool_desc[step_idx] = human_desc
                            if not spoke_just_now:
                                progress.current_action = human_desc
                                if stage_key not in sent_stage_keys:
                                    sent_stage_keys.add(stage_key)
                                    await _emit_live(human_desc, False)

                        elif state == "DONE":
                            dur = step.get("duration_seconds")
                            dur_str = f"（{dur:.1f}s）" if isinstance(dur, (int, float)) else ""
                            label = active_tool_desc.pop(step_idx, human_desc)
                            progress.completed_steps += 1
                            progress.recent_steps.append(f"{label.rstrip('…~')}{dur_str}")
                            progress.current_action = "拿到结果了，正在想下一步…"
                            await _flush_new_outbox()

                elif ev_type == "result":
                    res = event.get("result")
                    if isinstance(res, dict):
                        cid = res.get("conversation_id") or event.get("conversation_id")
                        if cid:
                            conv_id = str(cid)
                            progress.conversation_id = conv_id
                        final_result_response = str(res.get("response") or res.get("result") or "")
                        status = str(res.get("status") or "")
                        if status and status.upper() not in {"SUCCESS", "OK"} and not final_result_response:
                            result_error = str(res.get("error") or res.get("message") or f"status={status}")

        async def _read_stderr() -> str:
            assert proc.stderr is not None
            data = await proc.stderr.read()
            return data.decode("utf-8", errors="replace").strip()

        stdout_task = asyncio.create_task(_read_stdout())
        stderr_task = asyncio.create_task(_read_stderr())

        try:
            await asyncio.wait_for(
                asyncio.gather(stdout_task, stderr_task, proc.wait()),
                timeout=self.cfg.agy_timeout_seconds + 30,
            )
            stderr_text = stderr_task.result()
        except TimeoutError:
            progress.cancel()
            stdout_task.cancel()
            stderr_task.cancel()
            try:
                await proc.wait()
            except Exception:
                pass
            return 124, conv_id, "", f"任务执行超过 {self.cfg.agy_timeout_seconds} 秒已超时中止。"

        rc = proc.returncode or 0

        # Build clean final reply WITHOUT repeating interim speech we already pushed live to WeChat
        unsent_parts = [
            "".join(chunks).strip()
            for idx, chunks in sorted(step_texts.items())
            if idx not in sent_interim_steps and "".join(chunks).strip()
        ]
        if unsent_parts:
            reply = "\n\n".join(unsent_parts).strip()
        elif last_agent_step_idx is not None and last_agent_step_idx not in sent_interim_steps:
            reply = "".join(step_texts.get(last_agent_step_idx, [])).strip()
        else:
            reply = final_result_response.strip()
            # Strip already-sent interim prefixes if fallback had to use concatenated result.response
            for idx in sorted(sent_interim_steps):
                prefix = "".join(step_texts.get(idx, [])).strip()
                if prefix and reply.startswith(prefix):
                    reply = reply[len(prefix) :].lstrip()

        if not reply and non_json_lines:
            reply = "\n".join(non_json_lines).strip()

        err = result_error
        if rc != 0 and not err and not progress.cancelled and not progress.interrupted:
            err = (stderr_text or reply or f"agy 退出码 {rc}")[-1200:]

        return rc, conv_id, reply, err

    async def run_turn(
        self,
        *,
        user_text: str,
        inbox_files: list[Path],
        outbox_dir: Path,
        task_dir: Path,
        session_id: str | None = None,
        memory_context: str = "",
        schedule_context: str = "",
        recent_hint: str = "",
        interrupt_note: str = "",
        progress: LiveTaskProgress | None = None,
        on_live_message: LiveMessageCallback | None = None,
        on_outbox_ready: OutboxReadyCallback | None = None,
        sent_outbox_hashes: dict[Path, str] | None = None,
    ) -> RunResult:
        tracker = progress or LiveTaskProgress(task_dir=task_dir, outbox_dir=outbox_dir)
        hashes = sent_outbox_hashes if sent_outbox_hashes is not None else {}
        full_prompt = _build_prompt(
            user_text,
            inbox_files,
            outbox_dir,
            memory_context=memory_context,
            schedule_context=schedule_context,
            recent_hint=recent_hint,
            interrupt_note=interrupt_note,
        )

        if len(full_prompt) > 8000:
            prompt_file = task_dir / "prompt.txt"
            prompt_file.write_text(full_prompt, encoding="utf-8")
            prompt_arg = f"请先完整读取并严格执行该文件中的微信任务说明与规则：{prompt_file}"
        else:
            prompt_arg = full_prompt

        rc, conv_id, reply_text, err_msg = await self._invoke_stream(
            prompt_arg,
            task_dir,
            outbox_dir,
            session_id,
            tracker,
            on_live_message=on_live_message,
            on_outbox_ready=on_outbox_ready,
            sent_outbox_hashes=hashes,
        )

        # Auto-retry transient TLS/EOF/network glitches with exponential backoff
        retry_delays = (3.0, 8.0)
        for attempt_idx, delay in enumerate(retry_delays, start=1):
            if rc == 0 or tracker.cancelled or tracker.interrupted:
                break
            if not _is_transient_network_error(err_msg):
                break
            logger.warning(
                "Transient network error from agy (rc=%d, attempt %d/%d): %s -> retrying in %.0fs",
                rc,
                attempt_idx,
                len(retry_delays),
                err_msg[:200],
                delay,
            )
            tracker.current_action = f"网络抖动，{int(delay)}秒后自动重试（第 {attempt_idx} 次）…"
            if on_live_message is not None and attempt_idx == 1:
                try:
                    await on_live_message("刚才网络抖了一下，正在自动重试，不用重发~", False)
                except Exception:
                    pass
            await asyncio.sleep(delay)
            if tracker.cancelled or tracker.interrupted:
                break
            retry_session = conv_id or session_id
            rc, conv_id, reply_text, err_msg = await self._invoke_stream(
                prompt_arg,
                task_dir,
                outbox_dir,
                retry_session,
                tracker,
                on_live_message=on_live_message,
                on_outbox_ready=on_outbox_ready,
                sent_outbox_hashes=hashes,
            )

        # Retry cleanly as a new conversation if resuming a stale session failed
        if rc != 0 and session_id and not tracker.cancelled and not tracker.interrupted:
            logger.warning(
                "agy --resume %s failed (rc=%d), retrying as new conversation: %s",
                session_id,
                rc,
                err_msg[:200],
            )
            tracker.current_action = "旧会话接续失败，正在重新起一个新会话继续做…"
            rc, conv_id, reply_text, err_msg = await self._invoke_stream(
                prompt_arg,
                task_dir,
                outbox_dir,
                None,
                tracker,
                on_live_message=on_live_message,
                on_outbox_ready=on_outbox_ready,
                sent_outbox_hashes=hashes,
            )

        images, files = _collect_outbox(outbox_dir)
        stripped_reply, meta = _extract_bridge_meta(reply_text)

        raw_done = meta.get("task_done")
        task_done = raw_done if isinstance(raw_done, bool) else None
        task_summary = str(meta.get("task_summary") or "").strip()[:80]
        raw_mem_add = meta.get("memory_add")
        memory_add = raw_mem_add if isinstance(raw_mem_add, list) else []
        raw_mem_rm = meta.get("memory_remove")
        memory_remove = (
            [str(x) for x in raw_mem_rm if str(x).strip()]
            if isinstance(raw_mem_rm, list)
            else []
        )
        raw_sch_add = meta.get("schedule_add")
        schedule_add = raw_sch_add if isinstance(raw_sch_add, list) else []
        raw_sch_rm = meta.get("schedule_remove")
        schedule_remove = (
            [str(x) for x in raw_sch_rm if str(x).strip()]
            if isinstance(raw_sch_rm, list)
            else []
        )

        return RunResult(
            reply_text=_clean_for_wechat(stripped_reply),
            session_id=conv_id or session_id,
            outbox_images=images,
            outbox_files=files,
            return_code=rc,
            error_message=err_msg,
            cancelled=tracker.cancelled,
            interrupted=tracker.interrupted,
            completed_steps=tracker.completed_steps,
            task_done=task_done,
            task_summary=task_summary,
            memory_add=memory_add,
            memory_remove=memory_remove,
            schedule_add=schedule_add,
            schedule_remove=schedule_remove,
        )
