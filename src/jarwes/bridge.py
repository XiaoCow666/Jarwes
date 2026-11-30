"""WeChat Claw (iLink) <-> Antigravity (agy) Bridge Service.

Features:
- Smart multi-message batching (longer wait after media, shorter after text)
- Explicit pack mode (/pack ... /go) to bundle arbitrarily many screenshots/files/texts into ONE turn
- Real-time stream-json progress heartbeats + instant /progress & /cancel commands
- Fallback handling for WeChat merged-forward cards
"""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import json
import logging
import mimetypes
import os
import re
import signal
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from weixin_ilink_client import (
    AsyncWeixinIlinkClient,
    InboundMessage,
    JsonCredentialStore,
    JsonStateStore,
    MediaKind,
    MessageItem,
    MessageItemType,
)

from jarwes.config import BridgeConfig, load_config
from jarwes.memory_store import WeChatMemoryStore
from jarwes.runner import AntigravityRunner, LiveTaskProgress
from jarwes.schedule_store import ScheduleStore
from jarwes.task_queue import DurableTaskQueue

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("wechat-agy-bridge")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

PACK_START_CMDS = {"/pack", "/collect", "/攒", "攒包"}
PACK_GO_CMDS = {"/go", "/run", "/start", "开干", "开始干活"}
PACK_DROP_CMDS = {"/drop", "/clearpack", "清空暂存"}
PROGRESS_CMDS = {"/progress", "/p", "进度", "查看进度"}
CANCEL_CMDS = {"/cancel", "/stop", "取消", "停止任务"}
NEW_CMDS = {"/new", "/reset"}
MEMORY_CMDS = {"/memory", "/mem", "记忆", "查看记忆"}
FORGET_CMDS = {"/forget", "忘掉"}
SCHEDULE_CMDS = {"/schedule", "/cron", "定时", "定时任务", "查看定时"}
UNSCHEDULE_CMDS = {"/unschedule", "取消定时"}
STATUS_CMDS = {"/status"}
HELP_CMDS = {"/help", "帮助"}

NEW_TASK_CUES = (
    "新任务",
    "换个任务",
    "换个事",
    "换个人",
    "换个话题",
    "换一件事",
    "另外一件事",
    "另一件事",
    "另一个问题",
    "重新开始",
    "再帮我做个新",
)


def _looks_like_new_task(text: str) -> bool:
    cleaned = text.strip()
    if not cleaned:
        return False
    return any(cue in cleaned for cue in NEW_TASK_CUES)


def _safe_name(raw: str, fallback: str = "file") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw).strip(" .")
    return cleaned or fallback


def _guess_extension(content: bytes, content_type: str, kind: MediaKind | None) -> str:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return ".webp"
    if content.startswith(b"%PDF"):
        return ".pdf"
    if content.startswith(b"PK\x03\x04"):
        return ".zip"

    if content_type:
        guessed = mimetypes.guess_extension(content_type.split(";")[0].strip())
        if guessed:
            return ".jpg" if guessed == ".jpe" else guessed

    if kind is MediaKind.IMAGE:
        return ".jpg"
    if kind is MediaKind.VIDEO:
        return ".mp4"
    if kind is MediaKind.VOICE:
        return ".silk"
    return ".bin"


def _split_text(text: str, max_chars: int) -> list[str]:
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= max_chars:
            chunks.append(remaining)
            break
        cut = remaining.rfind("\n\n", 0, max_chars)
        if cut < max_chars // 3:
            cut = remaining.rfind("\n", 0, max_chars)
        if cut < max_chars // 3:
            cut = max_chars
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    return [c for c in chunks if c]


def _extract_unknown_item_text(raw: Any) -> str:
    """Best-effort text extraction for unsupported/merged-forward iLink item payloads."""
    found: list[str] = []

    def _walk(node: Any, depth: int = 0) -> None:
        if depth > 4:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if k in {"title", "des", "desc", "text", "content", "summary", "recordinfo", "datadesc"} and isinstance(v, str) and v.strip():
                    found.append(v.strip())
                elif isinstance(v, (dict, list)):
                    _walk(v, depth + 1)
        elif isinstance(node, list):
            for elem in node[:30]:
                _walk(elem, depth + 1)

    _walk(raw)
    # Deduplicate while preserving order
    unique: list[str] = []
    for item in found:
        if item not in unique:
            unique.append(item)
    return "\n".join(unique)


class SessionStore:
    """Persist per-peer short-term session state and recent task summary on disk."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, str) and v:
                        self._data[str(k)] = {"session_id": v, "last_active_at": time.time()}
                    elif isinstance(v, dict):
                        self._data[str(k)] = dict(v)
        except Exception as exc:
            logger.warning("Failed to load sessions.json: %s", exc)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, peer_id: str) -> str | None:
        entry = self._data.get(peer_id)
        if not entry:
            return None
        sid = str(entry.get("session_id") or "").strip()
        return sid or None

    def last_active_at(self, peer_id: str) -> float:
        entry = self._data.get(peer_id) or {}
        val = entry.get("last_active_at")
        return float(val) if isinstance(val, (int, float)) else 0.0

    def recent_completed_hint(self, peer_id: str, max_age_seconds: float = 600.0) -> str:
        entry = self._data.get(peer_id) or {}
        summary = str(entry.get("last_completed_summary") or "").strip()
        completed_at = entry.get("last_completed_at")
        if not isinstance(completed_at, (int, float)):
            return ""
        if time.time() - completed_at > max_age_seconds:
            return ""
        files = entry.get("last_completed_files")
        existing = [str(p) for p in files if Path(str(p)).exists()] if isinstance(files, list) else []
        if not summary and not existing:
            return ""
        if existing:
            base = summary or "上一个刚完成的任务"
            return f"{base}（刚发出的本地文件：{', '.join(existing[:4])}）"
        return summary

    def set(self, peer_id: str, session_id: str, summary: str = "") -> None:
        if not session_id:
            return
        entry = self._data.setdefault(peer_id, {})
        entry["session_id"] = session_id
        entry["last_active_at"] = time.time()
        if summary:
            entry["last_topic"] = summary
        self._save()

    def mark_task_done(
        self,
        peer_id: str,
        summary: str = "",
        produced_files: list[Path] | None = None,
    ) -> None:
        """Clear active short-term session_id while keeping a tiny recent summary & file paths for 10m."""
        entry = self._data.setdefault(peer_id, {})
        entry["session_id"] = ""
        entry["last_active_at"] = time.time()
        entry["last_completed_at"] = time.time()
        if summary:
            entry["last_completed_summary"] = summary
        if produced_files:
            entry["last_completed_files"] = [str(p.resolve()) for p in produced_files[:6]]
        self._save()

    def clear(self, peer_id: str) -> None:
        if peer_id in self._data:
            del self._data[peer_id]
            self._save()


class SentMediaIndex:
    """Keep a lightweight history of outbound images/files so quoted references resolve even without CDN media."""

    def __init__(self, path: Path, max_entries: int = 200) -> None:
        self.path = path
        self.max_entries = max_entries
        self._items: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                self._items = [it for it in raw if isinstance(it, dict)]
        except Exception as exc:
            logger.warning("Failed to load sent_media_index.json: %s", exc)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._items[-self.max_entries :], ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def record(self, *, client_id: str, file_path: Path, kind: MediaKind) -> None:
        self._items.append(
            {
                "client_id": client_id,
                "file_name": file_path.name,
                "path": str(file_path.resolve()),
                "kind": kind.value,
                "sent_at": time.time(),
            }
        )
        self._items = self._items[-self.max_entries :]
        self._save()

    def find_local(self, *, file_name: str = "", title: str = "", msg_id: str = "") -> Path | None:
        candidates = [s.strip() for s in (file_name, title) if s and s.strip()]
        for entry in reversed(self._items):
            p = Path(str(entry.get("path", "")))
            if not p.exists():
                continue
            if msg_id and entry.get("client_id") == msg_id:
                return p
            ename = str(entry.get("file_name", ""))
            for cand in candidates:
                if ename and (ename == cand or ename in cand or cand in ename):
                    return p
        return None


@dataclass
class PendingBatch:
    peer_id: str
    context_token: str = ""
    texts: list[str] = field(default_factory=list)
    files: list[Path] = field(default_factory=list)
    task_dir: Path | None = None
    pack_mode: bool = False
    is_interrupt: bool = False
    interrupt_resume_session: str | None = None
    interrupt_prev_steps: list[str] = field(default_factory=list)
    interrupt_orig_text: str = ""
    interrupt_orig_files: list[Path] = field(default_factory=list)
    wal_id: str = ""
    recovered: bool = False
    timer_task: asyncio.Task[None] | None = None
    pack_ack_task: asyncio.Task[None] | None = None

    def summary_counts(self) -> str:
        img_count = sum(1 for p in self.files if p.suffix.lower() in IMAGE_EXTS)
        file_count = len(self.files) - img_count
        parts: list[str] = []
        if img_count:
            parts.append(f"{img_count} 张图片")
        if file_count:
            parts.append(f"{file_count} 个文件")
        if self.texts:
            parts.append(f"{len(self.texts)} 段文字")
        return "、".join(parts) if parts else "暂无内容"


class WeChatAntigravityBridge:
    def __init__(self, cfg: BridgeConfig, owner_user_id: str) -> None:
        self.cfg = cfg
        self.owner_user_id = owner_user_id
        self.allowed_users = set(cfg.allowed_user_ids) if cfg.allowed_user_ids else {owner_user_id}
        self.sessions = SessionStore(cfg.sessions_path)
        self.memory = WeChatMemoryStore(cfg.memory_path)
        self.schedules = ScheduleStore(cfg.schedules_path)
        self.sent_media = SentMediaIndex(cfg.data_dir / "sent_media_index.json")
        self.queue = DurableTaskQueue(cfg.queue_path)
        self.runner = AntigravityRunner(cfg)

        self._peer_locks: dict[str, asyncio.Lock] = {}
        self._peer_context_tokens: dict[str, str] = {}
        self._pending: dict[str, PendingBatch] = {}
        self._active_progress: dict[str, LiveTaskProgress] = {}
        self._queued_count: dict[str, int] = {}
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._client: AsyncWeixinIlinkClient | None = None

    def _lock_for(self, peer_id: str) -> asyncio.Lock:
        lock = self._peer_locks.get(peer_id)
        if lock is None:
            lock = asyncio.Lock()
            self._peer_locks[peer_id] = lock
        return lock

    def _make_task_dir(self, peer_id: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:20]
        short_peer = _safe_name(peer_id[-12:], "user")
        task_dir = self.cfg.tasks_dir / short_peer / stamp
        (task_dir / "inbox").mkdir(parents=True, exist_ok=True)
        (task_dir / "outbox").mkdir(parents=True, exist_ok=True)
        return task_dir

    async def _download_item(
        self,
        client: AsyncWeixinIlinkClient,
        item: MessageItem,
        inbox_dir: Path,
        index: int,
    ) -> Path | None:
        if item.media is None:
            return None
        try:
            downloaded = await client.download_media(item)
        except Exception as exc:
            logger.error("Failed to download media (%s): %s", item.type.name, exc)
            return None

        raw_name = item.file_name or downloaded.file_name
        real_ext = _guess_extension(downloaded.content, downloaded.content_type, item.media_kind)
        if raw_name:
            name = _safe_name(raw_name, f"attachment_{index}")
            stem, ext = Path(name).stem, Path(name).suffix.lower()
            if not ext or ext in {".bin", ".dat", ".tmp", ".octet-stream"}:
                name = f"{stem}{real_ext}"
        else:
            prefix = "image" if item.media_kind is MediaKind.IMAGE else "file"
            name = f"{prefix}_{index}{real_ext}"

        target = inbox_dir / name
        counter = 1
        while target.exists():
            target = inbox_dir / f"{target.stem}_{counter}{target.suffix}"
            counter += 1

        target.write_bytes(downloaded.content)
        logger.info("Saved inbound media: %s (%d bytes)", target, len(downloaded.content))
        return target

    async def handle_message(self, message: InboundMessage) -> None:
        assert self._client is not None
        client = self._client
        peer_id = message.from_user_id.strip()
        if not peer_id:
            return

        if self.allowed_users and peer_id not in self.allowed_users:
            logger.warning("Ignored message from unauthorized peer: %s", peer_id)
            return

        if message.context_token:
            self._peer_context_tokens[peer_id] = message.context_token

        logger.info(
            "Inbound message from %s: %d item(s), types=%s, text=%r",
            peer_id,
            len(message.items),
            [it.type.name for it in message.items],
            message.text[:80],
        )

        raw_text = message.text.strip()
        has_media = any(it.media is not None for it in message.items)

        # Control commands execute immediately without waiting for debounce or task queue
        if raw_text and not has_media:
            handled = await self._handle_command(client, peer_id, raw_text, message.context_token)
            if handled:
                return

        # Mid-task interrupt / course-correction: immediately pause active task so user doesn't wait!
        active = self._active_progress.get(peer_id)
        just_interrupted = False
        interrupt_task_dir: Path | None = None
        interrupt_conv_id: str | None = None
        interrupt_steps: list[str] = []
        interrupt_orig_text = ""
        interrupt_orig_files: list[Path] = []
        if active is not None and not active.cancelled:
            if not active.interrupted:
                logger.info(
                    "Mid-task interrupt from %s -> pausing active agy process (conv=%s)",
                    peer_id,
                    active.conversation_id or "initializing",
                )
                active.interrupt()
                just_interrupted = True
                try:
                    await client.send_text(
                        peer_id,
                        "好，先停一下，听你说完我接着调~",
                        context_token=message.context_token,
                    )
                except Exception as exc:
                    logger.warning("Failed to send interrupt ack: %s", exc)
            interrupt_task_dir = active.task_dir
            interrupt_conv_id = active.conversation_id
            interrupt_steps = list(active.recent_steps)
            interrupt_orig_text = active.original_user_text
            interrupt_orig_files = list(active.original_inbox_files)

        batch = self._pending.get(peer_id)
        if batch is None:
            batch = PendingBatch(
                peer_id=peer_id,
                context_token=message.context_token,
                task_dir=interrupt_task_dir or self._make_task_dir(peer_id),
                is_interrupt=just_interrupted or (active is not None),
                interrupt_resume_session=interrupt_conv_id,
                interrupt_prev_steps=interrupt_steps,
                interrupt_orig_text=interrupt_orig_text,
                interrupt_orig_files=interrupt_orig_files,
            )
            self._pending[peer_id] = batch
        else:
            if message.context_token:
                batch.context_token = message.context_token
            if just_interrupted:
                batch.is_interrupt = True
                if interrupt_conv_id:
                    batch.interrupt_resume_session = interrupt_conv_id
                if interrupt_steps:
                    batch.interrupt_prev_steps = interrupt_steps
                if interrupt_orig_text:
                    batch.interrupt_orig_text = interrupt_orig_text
                if interrupt_orig_files:
                    batch.interrupt_orig_files = interrupt_orig_files

        assert batch.task_dir is not None
        inbox_dir = batch.task_dir / "inbox"

        added_anything = False
        saw_unknown_item = False

        for idx, item in enumerate(message.items, start=len(batch.files) + 1):
            if item.ref_msg is not None:
                ref_parts = []
                if item.ref_msg.title:
                    ref_parts.append(item.ref_msg.title)
                ref_item = item.ref_msg.message_item
                if ref_item is not None:
                    if ref_item.text.strip():
                        ref_parts.append(ref_item.text.strip())
                    elif ref_item.voice_transcript.strip():
                        ref_parts.append(f"[语音] {ref_item.voice_transcript.strip()}")

                    # Download quoted image/file/video/voice directly, or fall back to our local sent history
                    quoted_path: Path | None = None
                    if ref_item.media is not None:
                        quoted_path = await self._download_item(client, ref_item, inbox_dir, idx + 100)
                    if quoted_path is None and (ref_item.file_name or item.ref_msg.title or ref_item.msg_id):
                        quoted_path = self.sent_media.find_local(
                            file_name=ref_item.file_name,
                            title=item.ref_msg.title,
                            msg_id=ref_item.msg_id,
                        )
                    if quoted_path is not None:
                        if quoted_path not in batch.files:
                            batch.files.append(quoted_path)
                        ref_parts.append(f"引用的附件已定位: {quoted_path}")
                        added_anything = True

                if ref_parts:
                    batch.texts.append(f"[用户引用了这条历史消息/思考过程] {' | '.join(ref_parts)}")
                    added_anything = True

            if item.type is MessageItemType.TEXT and item.text.strip():
                batch.texts.append(item.text.strip())
                added_anything = True
            elif item.type is MessageItemType.VOICE:
                if item.voice_transcript.strip():
                    batch.texts.append(f"[语音转文字] {item.voice_transcript.strip()}")
                    added_anything = True
                else:
                    saved = await self._download_item(client, item, inbox_dir, idx)
                    if saved:
                        batch.files.append(saved)
                        added_anything = True
            elif item.media is not None:
                saved = await self._download_item(client, item, inbox_dir, idx)
                if saved:
                    batch.files.append(saved)
                    added_anything = True
            else:
                saw_unknown_item = True
                logger.info("Received non-standard iLink item raw=%s", json.dumps(item.raw, ensure_ascii=False)[:600])
                extracted = _extract_unknown_item_text(item.raw)
                if extracted:
                    batch.texts.append(f"[转发/卡片内容]\n{extracted}")
                    added_anything = True

        # Handle empty merged-forward card gracefully
        if not added_anything and (saw_unknown_item or not message.items):
            if not batch.texts and not batch.files and not batch.pack_mode:
                self._pending.pop(peer_id, None)
            await client.send_text(
                peer_id,
                "收到一条微信官方 Claw 通道暂无法直接展开的卡片/合并转发消息。\n"
                "解决办法：\n"
                "1. 先发 /pack 进入攒包模式\n"
                "2. 把聊天里的文字、截图、文件「逐条转发」或分批发过来\n"
                "3. 全部发完后回复「开干」或 /go，我就会合并成一轮完整处理！",
                context_token=message.context_token,
            )
            return

        # In explicit /pack mode: never auto-start; just send a quiet debounced count update
        if batch.pack_mode:
            if batch.pack_ack_task is not None and not batch.pack_ack_task.done():
                batch.pack_ack_task.cancel()
            batch.pack_ack_task = asyncio.create_task(self._send_pack_ack(peer_id))
            return

        # Smart auto-debounce: wait longer when only media has arrived so user can add text/more images
        # Persist to durable WAL *before* handle_message returns so even a crash mid-debounce never drops messages
        batch.wal_id = self.queue.enqueue(
            peer_id=batch.peer_id,
            context_token=batch.context_token,
            texts=batch.texts,
            files=batch.files,
            task_dir=batch.task_dir,
            pack_mode=False,
            is_interrupt=batch.is_interrupt,
            interrupt_resume_session=batch.interrupt_resume_session,
            interrupt_prev_steps=batch.interrupt_prev_steps,
            interrupt_orig_text=batch.interrupt_orig_text,
            interrupt_orig_files=batch.interrupt_orig_files,
            task_id=batch.wal_id or None,
        )

        if batch.timer_task is not None and not batch.timer_task.done():
            batch.timer_task.cancel()

        wait_seconds = (
            self.cfg.debounce_media_seconds
            if (batch.files and not batch.texts)
            else self.cfg.debounce_text_seconds
        )
        batch.timer_task = asyncio.create_task(self._flush_after_debounce(peer_id, wait_seconds))

    async def _send_pack_ack(self, peer_id: str) -> None:
        assert self._client is not None
        try:
            await asyncio.sleep(1.8)
        except asyncio.CancelledError:
            return
        batch = self._pending.get(peer_id)
        if batch is None or not batch.pack_mode:
            return
        try:
            await self._client.send_text(
                peer_id,
                f"📦 已攒入：{batch.summary_counts()}\n继续发送材料，发完回复「开干」或 /go 开始处理（/drop 可清空）。",
                context_token=batch.context_token,
            )
        except Exception as exc:
            logger.warning("Failed to send pack ack: %s", exc)

    async def _handle_command(
        self,
        client: AsyncWeixinIlinkClient,
        peer_id: str,
        cmd_text: str,
        context_token: str,
    ) -> bool:
        normalized = cmd_text.strip()
        first_token = normalized.split()[0].lower()
        rest_text = normalized[len(normalized.split()[0]) :].strip()

        # 1. Start pack mode
        if first_token in PACK_START_CMDS:
            batch = self._pending.get(peer_id)
            if batch is None:
                batch = PendingBatch(
                    peer_id=peer_id,
                    context_token=context_token,
                    task_dir=self._make_task_dir(peer_id),
                    pack_mode=True,
                )
                self._pending[peer_id] = batch
            else:
                batch.pack_mode = True
                batch.context_token = context_token
                if batch.timer_task is not None and not batch.timer_task.done():
                    batch.timer_task.cancel()
                    batch.timer_task = None
                if batch.wal_id:
                    self.queue.complete(batch.wal_id)
                    batch.wal_id = ""
            if rest_text:
                batch.texts.append(rest_text)
            await client.send_text(
                peer_id,
                "📦 已进入「攒包模式」！\n"
                "现在可以慢慢连续发多张截图、多个文件和多段说明（不会中途拆成多轮）。\n"
                "全部发完后回复「开干」或 /go，我再合并成一轮一次性干完。",
                context_token=context_token,
            )
            return True

        # 2. Trigger packed or pending batch immediately
        if first_token in PACK_GO_CMDS:
            batch = self._pending.pop(peer_id, None)
            if batch is not None:
                if batch.timer_task is not None and not batch.timer_task.done():
                    batch.timer_task.cancel()
                if batch.pack_ack_task is not None and not batch.pack_ack_task.done():
                    batch.pack_ack_task.cancel()
                if context_token:
                    batch.context_token = context_token
                if rest_text:
                    batch.texts.append(rest_text)
                if not batch.texts and not batch.files:
                    await client.send_text(
                        peer_id,
                        "当前暂存包是空的，先发点图片、文件或文字再说「开干」吧。",
                        context_token=context_token,
                    )
                    return True
                self._dispatch_batch(batch)
                return True
            if first_token.startswith("/"):
                await client.send_text(
                    peer_id,
                    "当前没有暂存中的材料。直接发任务给我，或先发 /pack 攒一堆材料再 /go。",
                    context_token=context_token,
                )
                return True
            return False

        # 3. Drop current pack buffer
        if first_token in PACK_DROP_CMDS:
            batch = self._pending.pop(peer_id, None)
            if batch is not None:
                if batch.timer_task is not None and not batch.timer_task.done():
                    batch.timer_task.cancel()
                if batch.pack_ack_task is not None and not batch.pack_ack_task.done():
                    batch.pack_ack_task.cancel()
            await client.send_text(
                peer_id,
                "已清空当前暂存包并退出攒包模式。",
                context_token=context_token,
            )
            return True

        # 4. Live task progress (works even while a task is actively running!)
        if first_token in PROGRESS_CMDS:
            active = self._active_progress.get(peer_id)
            if active is None:
                pending = self._pending.get(peer_id)
                if pending is not None and (pending.texts or pending.files):
                    mode = "攒包中（等你说「开干」或 /go）" if pending.pack_mode else "等待合并防抖中"
                    msg = f"当前没有正在执行的任务。\n暂存区状态：{mode}（{pending.summary_counts()}）"
                else:
                    msg = "当前空闲，没有正在执行的任务。"
                await client.send_text(peer_id, msg, context_token=context_token)
            else:
                queued = self._queued_count.get(peer_id, 0)
                status = active.format_status(detailed=True)
                if queued > 0:
                    status += f"\n队列中另有 {queued} 个待执行任务。"
                await client.send_text(peer_id, status, context_token=context_token)
            return True

        # 5. Cancel currently running task
        if first_token in CANCEL_CMDS:
            active = self._active_progress.get(peer_id)
            if active is None:
                await client.send_text(peer_id, "当前没有正在运行的任务需要取消。", context_token=context_token)
            else:
                active.cancel()
                await client.send_text(peer_id, "🛑 已发送中止信号，正在停止当前任务...", context_token=context_token)
            return True

        # 6. Reset conversation session
        if first_token in NEW_CMDS:
            self.sessions.clear(peer_id)
            await client.send_text(
                peer_id,
                "已开启全新对话，之前的短期上下文已清空（微信专属长期记忆会保留）。直接发任务给我吧！",
                context_token=context_token,
            )
            return True

        # 6b. View WeChat-only long-term memory
        if first_token in MEMORY_CMDS:
            await client.send_text(peer_id, self.memory.format_for_wechat(), context_token=context_token)
            return True

        # 6c. Forget specific WeChat-only long-term memory entry
        if first_token in FORGET_CMDS:
            if not rest_text:
                await client.send_text(
                    peer_id,
                    "用法：/forget 关键词（删掉包含该关键词的记忆），或 /forget all 清空微信专属记忆。",
                    context_token=context_token,
                )
                return True
            removed = self.memory.remove_matching(rest_text)
            msg = f"已从微信专属记忆里删掉 {removed} 条记录。" if removed > 0 else f"微信专属记忆里没找到包含「{rest_text}」的内容。"
            await client.send_text(peer_id, msg, context_token=context_token)
            return True

        # 6d. View scheduled jobs
        if first_token in SCHEDULE_CMDS:
            await client.send_text(peer_id, self.schedules.format_for_wechat(peer_id), context_token=context_token)
            return True

        # 6e. Remove scheduled job
        if first_token in UNSCHEDULE_CMDS:
            if not rest_text:
                await client.send_text(
                    peer_id,
                    "用法：/unschedule 任务ID或关键词（发 /schedule 可查看所有定时任务）。",
                    context_token=context_token,
                )
                return True
            _, removed = self.schedules.apply_updates(peer_id, add_items=[], remove_keywords=[rest_text])
            msg = f"已取消 {removed} 个定时任务。" if removed > 0 else f"没找到包含「{rest_text}」的定时任务。"
            await client.send_text(peer_id, msg, context_token=context_token)
            return True

        # 7. Health status
        if first_token in STATUS_CMDS:
            ok, detail = await self.runner.health_check()
            sess = self.sessions.get(peer_id) or "（已自动清理，下次发消息将开启干净新会话）"
            active = self._active_progress.get(peer_id)
            running_line = active.current_action if active else "空闲"
            status_msg = (
                f"桥接服务运行正常\n"
                f"- Antigravity CLI: {'可用' if ok else '异常'} ({detail})\n"
                f"- 默认模型: {self.cfg.agy_model}\n"
                f"- 当前状态: {running_line}\n"
                f"- 短期会话: {sess}\n"
                f"- 微信专属长期记忆: {self.cfg.memory_path.name}（发 /memory 查看）"
            )
            await client.send_text(peer_id, status_msg, context_token=context_token)
            return True

        # 8. Help
        if first_token in HELP_CMDS:
            help_msg = (
                "Antigravity 微信助理使用说明：\n"
                "【多图/多文件合并为一轮】\n"
                "• 懒人自动合并：先发图/文件会自动等 12 秒方便你补发更多图和文字说明；补完文字再等 4 秒合并开干。\n"
                "• 精确攒包模式：发 /pack 进入攒包，慢慢发完所有截图/文件/说明后回复「开干」或 /go，一次性作为一轮处理！\n"
                "\n"
                "【进度与上下文】\n"
                "• 干活期间会像真人一样实时播报推进过程，发「进度」可随时查明细，发 /cancel 立刻中止。\n"
                "• 任务彻底完成后会自动清理短期上下文，识别到新任务也会自动切新会话。\n"
                "• 你的称呼、性格与说话习惯会悄悄记在微信专属记忆里（不影响全局 Antigravity），发 /memory 可查看，/forget 关键词 可删掉。\n"
                "• /new 手动清上下文 | /status 看本机状态。"
            )
            await client.send_text(peer_id, help_msg, context_token=context_token)
            return True

        return False

    async def _flush_after_debounce(self, peer_id: str, wait_seconds: float) -> None:
        try:
            await asyncio.sleep(wait_seconds)
        except asyncio.CancelledError:
            return

        batch = self._pending.pop(peer_id, None)
        if batch is None or batch.pack_mode:
            return
        if not batch.texts and not batch.files:
            return

        self._dispatch_batch(batch)

    def _dispatch_batch(self, batch: PendingBatch) -> None:
        if batch.task_dir is not None and not batch.recovered:
            batch.wal_id = self.queue.enqueue(
                peer_id=batch.peer_id,
                context_token=batch.context_token,
                texts=batch.texts,
                files=batch.files,
                task_dir=batch.task_dir,
                pack_mode=batch.pack_mode,
                is_interrupt=batch.is_interrupt,
                interrupt_resume_session=batch.interrupt_resume_session,
                interrupt_prev_steps=batch.interrupt_prev_steps,
                interrupt_orig_text=batch.interrupt_orig_text,
                interrupt_orig_files=batch.interrupt_orig_files,
                task_id=batch.wal_id or None,
            )
        task = asyncio.create_task(self._execute_batch(batch))
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _send_text_reliable(
        self,
        client: AsyncWeixinIlinkClient,
        peer_id: str,
        text: str,
        *,
        context_token: str = "",
    ) -> None:
        delays = (0.0, 1.5, 4.0, 8.0)
        last_exc: Exception | None = None
        for idx, delay in enumerate(delays):
            if delay > 0:
                await asyncio.sleep(delay)
            try:
                await client.send_text(peer_id, text, context_token=context_token or None)
                return
            except Exception as exc:
                last_exc = exc
                logger.warning("send_text failed (attempt %d/%d): %s", idx + 1, len(delays), exc)
        if last_exc is not None:
            raise last_exc

    async def _send_media_reliable(
        self,
        client: AsyncWeixinIlinkClient,
        peer_id: str,
        content: bytes,
        *,
        kind: MediaKind,
        file_name: str,
        context_token: str = "",
    ):
        delays = (0.0, 2.0, 5.0)
        last_exc: Exception | None = None
        for idx, delay in enumerate(delays):
            if delay > 0:
                await asyncio.sleep(delay)
            try:
                return await client.send_media(
                    peer_id,
                    content,
                    kind=kind,
                    file_name=file_name,
                    context_token=context_token or None,
                )
            except Exception as exc:
                last_exc = exc
                logger.warning("send_media(%s) failed (attempt %d/%d): %s", file_name, idx + 1, len(delays), exc)
        assert last_exc is not None
        raise last_exc

    async def _set_typing_safe(
        self,
        client: AsyncWeixinIlinkClient,
        peer_id: str,
        typing: bool,
        context_token: str,
    ) -> None:
        try:
            await client.set_typing(peer_id, typing, context_token=context_token)
        except Exception:
            pass

    async def _progress_heartbeat(
        self,
        client: AsyncWeixinIlinkClient,
        peer_id: str,
        token: str,
        progress: LiveTaskProgress,
        done_event: asyncio.Event,
    ) -> None:
        """Quiet safety-net check-in: only speaks if no natural update happened for a while."""
        base_wait = max(35.0, self.cfg.progress_interval_seconds)
        check_step = 10.0
        warned_count = 0
        while not done_event.is_set():
            try:
                await asyncio.wait_for(done_event.wait(), timeout=check_step)
                return
            except TimeoutError:
                pass

            if done_event.is_set() or progress.cancelled or progress.interrupted:
                return

            # Refresh typing indicator quietly while busy
            await self._set_typing_safe(client, peer_id, True, token)

            # Back off after each check-in so it never spams the chat
            needed_silence = base_wait + warned_count * 25.0
            if progress.since_last_notify() < needed_silence:
                continue

            idle = progress.idle_seconds()
            warned_count += 1
            progress.last_notified_at = time.monotonic()

            try:
                if idle >= 45:
                    msg = f"这一步等得有点久了（{idle} 秒没新动静），你可以发「进度」看看情况，或者发 /cancel 让我停下来。"
                elif progress.recent_steps:
                    last_done = progress.recent_steps[-1]
                    msg = f"还在忙呢，刚刚完成了「{last_done}」，现在正接着处理，稍等我一下~"
                else:
                    msg = f"还在认真处理中（{progress.current_action}），稍等一下~"
                await client.send_text(peer_id, msg, context_token=token)
            except Exception as exc:
                logger.warning("Failed to send check-in message: %s", exc)

    async def _execute_batch(self, batch: PendingBatch) -> None:
        assert self._client is not None
        client = self._client
        peer_id = batch.peer_id
        token = batch.context_token
        lock = self._lock_for(peer_id)

        if lock.locked() and not batch.is_interrupt:
            self._queued_count[peer_id] = self._queued_count.get(peer_id, 0) + 1
            try:
                await client.send_text(
                    peer_id,
                    f"上一项任务还在执行中，本次内容（{batch.summary_counts()}）已加入队列，完成后自动继续。发「进度」可看当前状态。",
                    context_token=token,
                )
            except Exception:
                pass

        async with lock:
            if not batch.is_interrupt and self._queued_count.get(peer_id, 0) > 0:
                self._queued_count[peer_id] -= 1

            if batch.wal_id:
                self.queue.mark_running(batch.wal_id)

            assert batch.task_dir is not None
            outbox_dir = batch.task_dir / "outbox"
            outbox_dir.mkdir(parents=True, exist_ok=True)
            combined_text = "\n".join(batch.texts).strip()

            if batch.recovered:
                try:
                    await self._send_text_reliable(
                        client,
                        peer_id,
                        "刚才后台重启了一下，正在接着处理你上一条消息，不用重发~",
                        context_token=token,
                    )
                except Exception as exc:
                    logger.warning("Failed to send recovery notice: %s", exc)
            elif self.cfg.send_ack and not batch.is_interrupt:
                summary = batch.summary_counts()
                try:
                    await self._send_text_reliable(
                        client,
                        peer_id,
                        f"收到啦（{summary}），我开始处理，有进展随时跟你说~",
                        context_token=token,
                    )
                except Exception as exc:
                    logger.warning("Failed to send ack: %s", exc)

            progress = LiveTaskProgress(
                task_dir=batch.task_dir,
                outbox_dir=outbox_dir,
                original_user_text=combined_text,
                original_inbox_files=list(batch.files),
            )
            self._active_progress[peer_id] = progress
            done_event = asyncio.Event()
            heartbeat_task = asyncio.create_task(
                self._progress_heartbeat(client, peer_id, token, progress, done_event)
            )

            # Natural conversational live updates (rate-limited & deduplicated)
            live_sent_count = 0
            last_live_text = ""

            async def _on_live_message(text: str, is_speech: bool) -> None:
                nonlocal live_sent_count, last_live_text
                if progress.cancelled or progress.interrupted or done_event.is_set():
                    return
                if live_sent_count >= 8:
                    return
                if text == last_live_text:
                    return
                # Keep short & friendly; throttle auto tool hints slightly more than agent's own speech
                min_gap = 3.5 if is_speech else 8.0
                if live_sent_count > 0 and progress.since_last_notify() < min_gap:
                    return
                short_text = text if len(text) <= 160 else text[:158] + "…"
                try:
                    await client.send_text(peer_id, short_text, context_token=token)
                    live_sent_count += 1
                    last_live_text = text
                    progress.last_notified_at = time.monotonic()
                except Exception as exc:
                    logger.warning("Failed to send live update: %s", exc)

            # Real-time streaming outbox delivery (allows multiple images/files to be sent mid-task as soon as ready)
            sent_outbox_hashes: dict[Path, str] = {}

            async def _send_one_outbox_file(path: Path, is_image: bool) -> None:
                kind = MediaKind.IMAGE if is_image else MediaKind.FILE
                receipt = await self._send_media_reliable(
                    client,
                    peer_id,
                    path.read_bytes(),
                    kind=kind,
                    file_name=path.name,
                    context_token=token,
                )
                self.sent_media.record(client_id=receipt.client_id, file_path=path, kind=kind)
                progress.last_notified_at = time.monotonic()
                logger.info("Sent %s to WeChat: %s", kind.value, path.name)

            async def _on_outbox_ready(path: Path, is_image: bool) -> None:
                if progress.cancelled or progress.interrupted or done_event.is_set():
                    return
                await _send_one_outbox_file(path, is_image)

            await self._set_typing_safe(client, peer_id, True, token)
            started = time.monotonic()
            try:
                prev_session = self.sessions.get(peer_id)
                last_ts = self.sessions.last_active_at(peer_id)
                idle_sec = (time.time() - last_ts) if last_ts > 0 else 0.0
                interrupt_note = ""
                effective_text = combined_text
                effective_files = list(batch.files)

                if batch.is_interrupt:
                    if _looks_like_new_task(combined_text):
                        logger.info("Interrupt switched to a brand-new task for %s", peer_id)
                        prev_session = None
                        self.sessions.mark_task_done(peer_id)
                    else:
                        prev_session = batch.interrupt_resume_session or prev_session
                        steps_desc = (
                            "；".join(batch.interrupt_prev_steps[-5:])
                            if batch.interrupt_prev_steps
                            else "刚启动还没来得及完成具体步骤"
                        )
                        interrupt_note = f"被打断前你已经做到的进度：{steps_desc}。"
                        # If interrupted before agy initialized a session ID, merge the original request so nothing is lost
                        if not prev_session and (batch.interrupt_orig_text or batch.interrupt_orig_files):
                            if batch.interrupt_orig_text:
                                effective_text = (
                                    f"【原任务】{batch.interrupt_orig_text}\n\n"
                                    f"【中途补充/纠偏】{combined_text}"
                                )
                            merged_files: list[Path] = []
                            for p in batch.interrupt_orig_files + effective_files:
                                if p not in merged_files:
                                    merged_files.append(p)
                            effective_files = merged_files
                elif prev_session:
                    # Auto-reset short-term context if idle too long or clearly starting a new task
                    if idle_sec >= self.cfg.session_idle_minutes * 60:
                        logger.info(
                            "Auto-clearing stale session for %s (idle %.0fs)",
                            peer_id,
                            idle_sec,
                        )
                        prev_session = None
                        self.sessions.mark_task_done(peer_id)
                    elif _looks_like_new_task(combined_text) or (batch.pack_mode and idle_sec >= 180):
                        logger.info(
                            "Auto-clearing session for %s (new task detected)",
                            peer_id,
                        )
                        prev_session = None
                        self.sessions.mark_task_done(peer_id)

                memory_context = self.memory.load_for_prompt()
                schedule_context = self.schedules.load_for_prompt(peer_id)
                recent_hint = "" if prev_session else self.sessions.recent_completed_hint(peer_id)

                result = await self.runner.run_turn(
                    user_text=effective_text,
                    inbox_files=effective_files,
                    outbox_dir=outbox_dir,
                    task_dir=batch.task_dir,
                    session_id=prev_session,
                    memory_context=memory_context,
                    schedule_context=schedule_context,
                    recent_hint=recent_hint,
                    interrupt_note=interrupt_note,
                    progress=progress,
                    on_live_message=_on_live_message,
                    on_outbox_ready=_on_outbox_ready,
                    sent_outbox_hashes=sent_outbox_hashes,
                )

                done_event.set()
                heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except asyncio.CancelledError:
                    pass

                if result.interrupted:
                    if result.session_id:
                        self.sessions.set(peer_id, result.session_id)
                    if batch.wal_id:
                        self.queue.complete(batch.wal_id)
                    logger.info("Old turn interrupted cleanly to handle user's new input.")
                    return

                if result.cancelled:
                    if batch.wal_id:
                        self.queue.complete(batch.wal_id)
                    await self._send_text_reliable(client, peer_id, "好，停下来了。", context_token=token)
                    return

                # Silently persist any newly noticed WeChat-only long-term memory
                if result.memory_add or result.memory_remove:
                    added_n, removed_n = self.memory.apply_updates(
                        add_items=result.memory_add,
                        remove_keywords=result.memory_remove,
                    )
                    if added_n or removed_n:
                        logger.info(
                            "Silently updated WeChat-only memory (+%d / -%d) -> %s",
                            added_n,
                            removed_n,
                            self.cfg.memory_path,
                        )

                # Persist any scheduled job additions/removals requested via conversation
                if result.schedule_add or result.schedule_remove:
                    s_add, s_rm = self.schedules.apply_updates(
                        peer_id=peer_id,
                        add_items=result.schedule_add,
                        remove_keywords=result.schedule_remove,
                    )
                    if s_add or s_rm:
                        logger.info(
                            "Updated WeChat schedules for %s (+%d / -%d) -> %s",
                            peer_id,
                            s_add,
                            s_rm,
                            self.cfg.schedules_path,
                        )

                # Auto-clean short-term context if Antigravity confirmed the task is complete
                produced_files = list(result.outbox_images) + list(result.outbox_files)
                if result.task_done is True:
                    self.sessions.mark_task_done(
                        peer_id,
                        summary=result.task_summary,
                        produced_files=produced_files,
                    )
                    logger.info(
                        "Task confirmed done -> auto-cleared short-term context (summary=%r, files=%d)",
                        result.task_summary,
                        len(produced_files),
                    )
                elif result.session_id:
                    self.sessions.set(peer_id, result.session_id, summary=result.task_summary)

                elapsed = int(time.monotonic() - started)
                logger.info(
                    "Task finished in %ds (rc=%d, steps=%d, done=%s, images=%d, files=%d)",
                    elapsed,
                    result.return_code,
                    result.completed_steps,
                    result.task_done,
                    len(result.outbox_images),
                    len(result.outbox_files),
                )

                reply_text = result.reply_text.strip()
                if not reply_text and result.error_message:
                    reply_text = f"执行出错：\n{result.error_message}"
                elif not reply_text:
                    reply_text = f"任务已完成（耗时 {elapsed}s），请查看下方回传的截图/文件。"

                for chunk in _split_text(reply_text, self.cfg.max_text_chunk_chars):
                    await self._send_text_reliable(client, peer_id, chunk, context_token=token)

                for img_path in result.outbox_images:
                    try:
                        digest = hashlib.sha256(img_path.read_bytes()).hexdigest()
                        if sent_outbox_hashes.get(img_path) == digest:
                            continue
                        await _send_one_outbox_file(img_path, True)
                        sent_outbox_hashes[img_path] = digest
                    except Exception as exc:
                        logger.error("Failed to send image %s: %s", img_path, exc)
                        await self._send_text_reliable(
                            client,
                            peer_id,
                            f"[图片发送失败: {img_path.name}] {exc}",
                            context_token=token,
                        )

                for file_path in result.outbox_files:
                    try:
                        digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
                        if sent_outbox_hashes.get(file_path) == digest:
                            continue
                        await _send_one_outbox_file(file_path, False)
                        sent_outbox_hashes[file_path] = digest
                    except Exception as exc:
                        logger.error("Failed to send file %s: %s", file_path, exc)
                        await self._send_text_reliable(
                            client,
                            peer_id,
                            f"[文件发送失败: {file_path.name}] {exc}",
                            context_token=token,
                        )

                if batch.wal_id:
                    self.queue.complete(batch.wal_id)
            except asyncio.CancelledError:
                logger.warning(
                    "Batch %s interrupted by service shutdown; keeping WAL entry for restart recovery.",
                    batch.wal_id or "(none)",
                )
                raise
            except Exception as exc:
                logger.exception("Unhandled error while executing batch for %s", peer_id)
                try:
                    await self._send_text_reliable(
                        client,
                        peer_id,
                        f"处理任务时遇到内部错误：{exc}",
                        context_token=token,
                    )
                    if batch.wal_id:
                        self.queue.complete(batch.wal_id)
                except Exception:
                    # Outbound reply also failed (likely network down); keep WAL entry so restart can recover
                    pass
            finally:
                done_event.set()
                heartbeat_task.cancel()
                self._active_progress.pop(peer_id, None)
                await self._set_typing_safe(client, peer_id, False, token)

    def _acquire_pid_lock(self) -> bool:
        pid_path = self.cfg.pid_path
        pid_path.parent.mkdir(parents=True, exist_ok=True)
        my_pid = os.getpid()
        if pid_path.exists():
            try:
                old_pid = int(pid_path.read_text(encoding="utf-8").strip())
                if old_pid != my_pid and _pid_is_alive(old_pid):
                    logger.warning(
                        "检测到已有 Jarwes 实例正在运行 (PID=%d, lock=%s)，本次启动退出以避免重复连接。",
                        old_pid,
                        pid_path,
                    )
                    return False
            except Exception:
                pass
        tmp = pid_path.with_suffix(".tmp")
        tmp.write_text(str(my_pid), encoding="utf-8")
        tmp.replace(pid_path)
        return True

    def _release_pid_lock(self) -> None:
        pid_path = self.cfg.pid_path
        try:
            if pid_path.exists() and pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_path.unlink(missing_ok=True)
        except Exception:
            pass

    def _recover_pending_tasks(self) -> int:
        entries = self.queue.recoverable_tasks()
        if not entries:
            return 0
        recovered_count = 0
        for entry in entries:
            peer_id = str(entry.get("peer_id") or "").strip()
            if not peer_id:
                self.queue.complete(str(entry.get("task_id") or ""))
                continue
            texts = [str(t) for t in entry.get("texts") or [] if str(t).strip()]
            files = [Path(p) for p in entry.get("files") or [] if Path(p).exists()]
            if not texts and not files:
                self.queue.complete(str(entry.get("task_id") or ""))
                continue
            task_dir_str = str(entry.get("task_dir") or "").strip()
            task_dir = Path(task_dir_str) if task_dir_str else self._make_task_dir(peer_id)
            (task_dir / "inbox").mkdir(parents=True, exist_ok=True)
            (task_dir / "outbox").mkdir(parents=True, exist_ok=True)
            context_token = str(entry.get("context_token") or "").strip()
            if context_token:
                self._peer_context_tokens[peer_id] = context_token
            batch = PendingBatch(
                peer_id=peer_id,
                context_token=context_token,
                texts=texts,
                files=files,
                task_dir=task_dir,
                pack_mode=bool(entry.get("pack_mode", False)),
                is_interrupt=bool(entry.get("is_interrupt", False)),
                interrupt_resume_session=str(entry.get("interrupt_resume_session") or "") or None,
                interrupt_prev_steps=[str(s) for s in entry.get("interrupt_prev_steps") or []],
                interrupt_orig_text=str(entry.get("interrupt_orig_text") or ""),
                interrupt_orig_files=[
                    Path(p) for p in entry.get("interrupt_orig_files") or [] if Path(p).exists()
                ],
                wal_id=str(entry.get("task_id") or ""),
                recovered=True,
            )
            logger.info(
                "Recovering unfinished WAL task %s for %s (%s)",
                batch.wal_id,
                peer_id,
                batch.summary_counts(),
            )
            self._dispatch_batch(batch)
            recovered_count += 1
        return recovered_count

    async def serve(self) -> int:
        if not self._acquire_pid_lock():
            return 42

        try:
            return await self._serve_locked()
        finally:
            self._release_pid_lock()

    async def _serve_locked(self) -> int:
        cred_store = JsonCredentialStore(self.cfg.credentials_path)
        credentials = await cred_store.get(self.cfg.account_alias)
        if credentials is None:
            logger.error(
                "未找到微信登录凭证 (%s)。请先运行: python login.py",
                self.cfg.credentials_path,
            )
            return 1

        ok, detail = await self.runner.health_check()
        if not ok:
            logger.warning("Antigravity CLI 健康检查未通过: %s", detail)
        else:
            logger.info("Antigravity CLI 就绪: %s", detail)

        state_store = JsonStateStore(self.cfg.state_path)
        stop_event = asyncio.Event()

        def _request_stop() -> None:
            logger.info("收到退出信号，正在优雅停止...")
            stop_event.set()

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _request_stop)
            except NotImplementedError:
                pass

        logger.info(
            "微信 ↔ Antigravity 桥接已启动！account=%s, owner=%s, pid=%d",
            credentials.account_id,
            credentials.user_id,
            os.getpid(),
        )
        logger.info(
            "默认模型: %s | 合并防抖: 纯媒体 %.0fs / 含文字 %.0fs | 攒包模式: /pack ... /go",
            self.cfg.agy_model,
            self.cfg.debounce_media_seconds,
            self.cfg.debounce_text_seconds,
        )

        async with AsyncWeixinIlinkClient(credentials, state_store=state_store) as client:
            self._client = client
            recovered = self._recover_pending_tasks()
            if recovered:
                logger.info("已自动恢复 %d 个重启前未完成的消息任务。", recovered)
            scheduler_task = asyncio.create_task(self._scheduler_loop(client, stop_event))
            try:
                reconnect_delay = 3.0
                while not stop_event.is_set():
                    try:
                        await client.run(self.handle_message, stop_event=stop_event)
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        if stop_event.is_set():
                            break
                        logger.warning(
                            "微信长轮询连接中断 (%s: %s)，%.0f 秒后自动重连...",
                            type(exc).__name__,
                            exc,
                            reconnect_delay,
                        )
                        try:
                            await asyncio.wait_for(stop_event.wait(), timeout=reconnect_delay)
                        except asyncio.TimeoutError:
                            pass
                        reconnect_delay = min(reconnect_delay * 2.0, 30.0)
            except asyncio.CancelledError:
                pass
            finally:
                scheduler_task.cancel()
                try:
                    await scheduler_task
                except asyncio.CancelledError:
                    pass
                if self._background_tasks:
                    logger.info("等待 %d 个进行中任务结束...", len(self._background_tasks))
                    await asyncio.gather(*self._background_tasks, return_exceptions=True)

        return 0

    async def _scheduler_loop(
        self,
        client: AsyncWeixinIlinkClient,
        stop_event: asyncio.Event,
    ) -> None:
        logger.info("定时任务调度器已启动（每 20 秒检查一次 %s）", self.cfg.schedules_path.name)
        while not stop_event.is_set():
            try:
                now = datetime.now()
                for job, run_key in self.schedules.due_jobs(now):
                    self.schedules.mark_ran(str(job.get("id", "")), run_key)
                    task = asyncio.create_task(self._run_scheduled_job(client, job))
                    self._background_tasks.add(task)
                    task.add_done_callback(self._background_tasks.discard)
            except Exception as exc:
                logger.exception("Scheduler loop check failed: %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=20.0)
            except asyncio.TimeoutError:
                pass

    async def _run_scheduled_job(
        self,
        client: AsyncWeixinIlinkClient,
        job: dict[str, Any],
    ) -> None:
        peer_id = str(job.get("peer_id") or "").strip()
        title = str(job.get("title") or "定时任务").strip()
        prompt = str(job.get("prompt") or "").strip()
        if not peer_id or not prompt:
            return

        token = self._peer_context_tokens.get(peer_id, "")
        task_dir = self._make_task_dir(peer_id)
        outbox_dir = task_dir / "outbox"
        logger.info("Triggering scheduled job [%s] %s for %s", job.get("id"), title, peer_id)

        try:
            memory_context = self.memory.load_for_prompt()
            schedule_context = self.schedules.load_for_prompt(peer_id)
            result = await self.runner.run_turn(
                user_text=f"【定时任务自动触发：{title}】\n{prompt}",
                inbox_files=[],
                outbox_dir=outbox_dir,
                task_dir=task_dir,
                session_id=None,
                memory_context=memory_context,
                schedule_context=schedule_context,
            )
            reply_text = result.reply_text.strip()
            if not reply_text and result.error_message:
                reply_text = f"定时任务「{title}」执行出错：\n{result.error_message}"
            if reply_text:
                for chunk in _split_text(reply_text, self.cfg.max_text_chunk_chars):
                    await self._send_text_reliable(client, peer_id, chunk, context_token=token)
            for img_path in result.outbox_images:
                try:
                    await self._send_media_reliable(
                        client,
                        peer_id,
                        img_path.read_bytes(),
                        kind=MediaKind.IMAGE,
                        file_name=img_path.name,
                        context_token=token,
                    )
                except Exception as exc:
                    logger.error("Scheduled job failed to send image %s: %s", img_path, exc)
            for file_path in result.outbox_files:
                try:
                    await self._send_media_reliable(
                        client,
                        peer_id,
                        file_path.read_bytes(),
                        kind=MediaKind.FILE,
                        file_name=file_path.name,
                        context_token=token,
                    )
                except Exception as exc:
                    logger.error("Scheduled job failed to send file %s: %s", file_path, exc)
            logger.info("Scheduled job [%s] %s completed.", job.get("id"), title)
        except Exception as exc:
            logger.exception("Scheduled job [%s] failed: %s", job.get("id"), exc)


def _pid_is_alive(pid: int) -> bool:
    """Return True if a process with the given PID is currently alive."""
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return True
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


async def _amain() -> int:
    cfg = load_config()
    cred_store = JsonCredentialStore(cfg.credentials_path)
    credentials = await cred_store.get(cfg.account_alias)
    if credentials is None:
        print("未检测到微信登录凭证，请先运行 `python login.py` 完成扫码登录。")
        return 1
    bridge = WeChatAntigravityBridge(cfg, owner_user_id=credentials.user_id)
    return await bridge.serve()


def main() -> int:
    try:
        return asyncio.run(_amain())
    except KeyboardInterrupt:
        print("\n桥接服务已停止。")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
