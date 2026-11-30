"""Persistent WeChat scheduled jobs store for WeChat-Antigravity Bridge."""

from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("wechat-agy-bridge.schedule")

WEEKDAY_LABELS = {
    1: "周一",
    2: "周二",
    3: "周三",
    4: "周四",
    5: "周五",
    6: "周六",
    7: "周日",
}


def _normalize_hhmm(raw: str) -> str | None:
    text = str(raw or "").strip().replace("：", ":")
    parts = text.split(":")
    if len(parts) != 2:
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f"{hour:02d}:{minute:02d}"


def _normalize_weekdays(raw: Any) -> list[int]:
    if not isinstance(raw, list):
        return []
    result: list[int] = []
    for item in raw:
        try:
            day = int(item)
        except (TypeError, ValueError):
            continue
        if 1 <= day <= 7 and day not in result:
            result.append(day)
    return sorted(result)


class ScheduleStore:
    """Stores recurring and one-shot WeChat scheduled jobs in a JSON file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.jobs: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            self.jobs = []
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                self.jobs = [item for item in raw if isinstance(item, dict)]
            else:
                self.jobs = []
        except Exception as exc:
            logger.warning("Failed to load schedules from %s: %s", self.path, exc)
            self.jobs = []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.jobs, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list_for_peer(self, peer_id: str) -> list[dict[str, Any]]:
        self._load()
        return [j for j in self.jobs if j.get("peer_id") == peer_id and j.get("enabled", True)]

    def load_for_prompt(self, peer_id: str) -> str:
        active = self.list_for_peer(peer_id)
        if not active:
            return ""
        lines: list[str] = []
        for job in active:
            lines.append(f"- [{job.get('id')}] {self._describe_timing(job)} | {job.get('title')}")
        return "\n".join(lines)

    def format_for_wechat(self, peer_id: str) -> str:
        active = self.list_for_peer(peer_id)
        if not active:
            return "目前还没有设置任何定时任务。\n你可以直接发语音或文字告诉我，比如「每天早上7点给我发10条AI热点」。"
        lines = ["当前已开启的定时任务："]
        for idx, job in enumerate(active, start=1):
            lines.append(f"{idx}. {job.get('title')}（{self._describe_timing(job)}） [ID: {job.get('id')}]")
        lines.append("\n直接跟我说「取消某某定时任务」，或者发 /unschedule 关键词 就能关掉。")
        return "\n".join(lines)

    @staticmethod
    def _describe_timing(job: dict[str, Any]) -> str:
        kind = job.get("kind", "daily")
        hhmm = job.get("time", "07:00")
        if kind == "daily":
            return f"每天 {hhmm}"
        if kind == "weekly":
            days = [WEEKDAY_LABELS.get(d, str(d)) for d in job.get("weekdays", [])]
            return f"每{'、'.join(days) or '周'} {hhmm}"
        if kind == "once":
            return f"{job.get('run_date', '')} {hhmm}"
        return hhmm

    def apply_updates(
        self,
        peer_id: str,
        add_items: list[Any],
        remove_keywords: list[str],
    ) -> tuple[int, int]:
        self._load()
        added = 0
        removed = 0

        if remove_keywords:
            before = len(self.jobs)
            kept: list[dict[str, Any]] = []
            for job in self.jobs:
                if job.get("peer_id") != peer_id:
                    kept.append(job)
                    continue
                haystack = f"{job.get('id', '')} {job.get('title', '')} {job.get('prompt', '')}".lower()
                if any(str(kw).strip().lower() in haystack for kw in remove_keywords if str(kw).strip()):
                    continue
                kept.append(job)
            removed = before - len(kept)
            self.jobs = kept

        for raw in add_items:
            if not isinstance(raw, dict):
                continue
            kind = str(raw.get("kind") or "daily").strip().lower()
            if kind not in {"daily", "weekly", "once"}:
                kind = "daily"
            hhmm = _normalize_hhmm(str(raw.get("time") or ""))
            prompt = str(raw.get("prompt") or "").strip()
            title = str(raw.get("title") or "").strip() or prompt[:20]
            if not hhmm or not prompt:
                continue

            weekdays = _normalize_weekdays(raw.get("weekdays")) if kind == "weekly" else []
            run_date = str(raw.get("run_date") or "").strip() if kind == "once" else ""
            if kind == "weekly" and not weekdays:
                weekdays = [1]
            if kind == "once" and not run_date:
                run_date = datetime.now().strftime("%Y-%m-%d")

            # Deduplicate by peer_id + title (update in place)
            existing = next(
                (
                    j
                    for j in self.jobs
                    if j.get("peer_id") == peer_id and j.get("title") == title
                ),
                None,
            )
            if existing is not None:
                existing["kind"] = kind
                existing["time"] = hhmm
                existing["weekdays"] = weekdays
                existing["run_date"] = run_date
                existing["prompt"] = prompt
                existing["enabled"] = True
                added += 1
            else:
                self.jobs.append(
                    {
                        "id": f"sch_{uuid.uuid4().hex[:6]}",
                        "peer_id": peer_id,
                        "title": title,
                        "kind": kind,
                        "time": hhmm,
                        "weekdays": weekdays,
                        "run_date": run_date,
                        "prompt": prompt,
                        "enabled": True,
                        "last_run_key": "",
                        "created_at": time.time(),
                    }
                )
                added += 1

        if added or removed:
            self._save()
        return added, removed

    def due_jobs(self, now: datetime, grace_minutes: int = 10) -> list[tuple[dict[str, Any], str]]:
        """Return [(job, run_key)] for jobs due at `now` within `grace_minutes`."""
        self._load()
        due: list[tuple[dict[str, Any], str]] = []
        today_str = now.strftime("%Y-%m-%d")
        weekday = now.isoweekday()  # 1=Mon .. 7=Sun

        for job in self.jobs:
            if not job.get("enabled", True):
                continue
            hhmm = _normalize_hhmm(str(job.get("time") or ""))
            if not hhmm:
                continue
            kind = job.get("kind", "daily")
            if kind == "weekly" and weekday not in (job.get("weekdays") or []):
                continue
            if kind == "once" and job.get("run_date") != today_str:
                continue

            hour, minute = map(int, hhmm.split(":"))
            scheduled_dt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            delta_sec = (now - scheduled_dt).total_seconds()
            if 0 <= delta_sec <= grace_minutes * 60:
                run_key = f"{today_str} {hhmm}"
                if job.get("last_run_key") != run_key:
                    due.append((dict(job), run_key))
        return due

    def mark_ran(self, job_id: str, run_key: str) -> None:
        self._load()
        changed = False
        for job in self.jobs:
            if job.get("id") == job_id:
                job["last_run_key"] = run_key
                if job.get("kind") == "once":
                    job["enabled"] = False
                changed = True
                break
        if changed:
            self._save()
