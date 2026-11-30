"""Durable Write-Ahead Task Queue so WeChat tasks survive restarts, crashes, and network blips."""

from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger("wechat-agy-bridge.queue")


class DurableTaskQueue:
    """Atomic JSON WAL store for in-flight and queued WeChat tasks (data/pending_tasks.json)."""

    def __init__(self, path: Path, max_age_seconds: float = 86400.0) -> None:
        self.path = path
        self.max_age_seconds = max_age_seconds
        self._tasks: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            self._tasks = {}
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._tasks = {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
        except Exception as exc:
            logger.warning("Failed to load pending_tasks.json: %s", exc)
            self._tasks = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._tasks, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def enqueue(
        self,
        *,
        peer_id: str,
        context_token: str,
        texts: list[str],
        files: list[Path],
        task_dir: Path,
        pack_mode: bool = False,
        is_interrupt: bool = False,
        interrupt_resume_session: str | None = None,
        interrupt_prev_steps: list[str] | None = None,
        interrupt_orig_text: str = "",
        interrupt_orig_files: list[Path] | None = None,
        task_id: str | None = None,
    ) -> str:
        tid = task_id or f"tsk_{uuid.uuid4().hex[:10]}"
        now = time.time()
        existing = self._tasks.get(tid)
        self._tasks[tid] = {
            "task_id": tid,
            "peer_id": peer_id,
            "context_token": context_token,
            "texts": list(texts),
            "files": [str(p) for p in files],
            "task_dir": str(task_dir),
            "pack_mode": pack_mode,
            "is_interrupt": is_interrupt,
            "interrupt_resume_session": interrupt_resume_session or "",
            "interrupt_prev_steps": list(interrupt_prev_steps or []),
            "interrupt_orig_text": interrupt_orig_text,
            "interrupt_orig_files": [str(p) for p in (interrupt_orig_files or [])],
            "status": str(existing.get("status", "queued")) if existing else "queued",
            "attempts": int(existing.get("attempts", 0)) if existing else 0,
            "created_at": float(existing.get("created_at", now)) if existing else now,
            "updated_at": now,
        }
        self._save()
        return tid

    def mark_running(self, task_id: str) -> None:
        entry = self._tasks.get(task_id)
        if not entry:
            return
        entry["status"] = "running"
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
        entry["updated_at"] = time.time()
        self._save()

    def complete(self, task_id: str) -> None:
        if task_id in self._tasks:
            del self._tasks[task_id]
            self._save()

    def recoverable_tasks(self, max_attempts: int = 3) -> list[dict[str, Any]]:
        """Return unfinished tasks from prior crashes/restarts, pruning expired ones."""
        self._load()
        now = time.time()
        kept: dict[str, dict[str, Any]] = {}
        recoverable: list[dict[str, Any]] = []
        changed = False

        for tid, entry in sorted(self._tasks.items(), key=lambda kv: float(kv[1].get("created_at", 0.0))):
            age = now - float(entry.get("created_at", now))
            attempts = int(entry.get("attempts", 0))
            if age > self.max_age_seconds or attempts >= max_attempts:
                changed = True
                logger.info("Pruning expired/max-retry pending task %s (age=%.0fs, attempts=%d)", tid, age, attempts)
                continue
            kept[tid] = entry
            recoverable.append(dict(entry))

        if changed:
            self._tasks = kept
            self._save()
        return recoverable
