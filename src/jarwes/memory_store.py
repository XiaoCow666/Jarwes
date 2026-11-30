"""WeChat-Claw-only isolated long-term memory store (stored strictly inside project data/)."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("wechat-agy-bridge.memory")

DEFAULT_CATEGORIES = (
    "基本信息与称呼",
    "性格与说话风格",
    "兴趣与常用背景",
    "做事偏好与习惯",
)

# Never persist obvious secrets even if mentioned in chat
_SENSITIVE_PATTERNS = (
    re.compile(r"(?:密码|password|passwd|pwd|口令|密钥|secret|token|api[_-]?key)\s*[:：=]", re.I),
    re.compile(r"\b\d{17}[\dXx]\b"),  # Chinese resident ID number
    re.compile(r"\b(?:\d[ -]*?){16,19}\b"),  # Bank card number
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
)

MAX_ITEMS = 60


def _is_sensitive(text: str) -> bool:
    return any(pat.search(text) for pat in _SENSITIVE_PATTERNS)


def _normalize_category(raw: str) -> str:
    cat = (raw or "").strip()
    if cat in DEFAULT_CATEGORIES:
        return cat
    if any(k in cat for k in ("名", "称呼", "身份", "基本", "学校")):
        return "基本信息与称呼"
    if any(k in cat for k in ("性格", "风格", "语气", "口癖", "说话")):
        return "性格与说话风格"
    if any(k in cat for k in ("兴趣", "爱好", "背景", "关注", "项目")):
        return "兴趣与常用背景"
    return "做事偏好与习惯"


def _clean_fact(raw: str) -> str:
    text = re.sub(r"\s+", " ", str(raw or "")).strip(" -•*·\t\r\n")
    return text[:140]


def _key_prefix(fact: str) -> str:
    """Extract leading key like '称呼' from '称呼：小明' to support clean in-place updates."""
    for sep in ("：", ":"):
        if sep in fact:
            prefix = fact.split(sep, 1)[0].strip()
            if 1 <= len(prefix) <= 10:
                return prefix
    return ""


class WeChatMemoryStore:
    """Scoped solely to this WeChat Claw bridge (data/wechat_memory.md + .json)."""

    def __init__(self, md_path: Path) -> None:
        self.md_path = md_path
        self.json_path = md_path.with_suffix(".json")
        self._items: list[dict[str, str]] = []
        self._load()

    def _load(self) -> None:
        if not self.json_path.exists():
            return
        try:
            raw = json.loads(self.json_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                self._items = [
                    {
                        "category": _normalize_category(str(it.get("category", ""))),
                        "fact": _clean_fact(str(it.get("fact", ""))),
                        "updated_at": str(it.get("updated_at", "")),
                    }
                    for it in raw
                    if isinstance(it, dict) and _clean_fact(str(it.get("fact", "")))
                ]
        except Exception as exc:
            logger.warning("Failed to load WeChat memory store: %s", exc)

    def _save(self) -> None:
        self.md_path.parent.mkdir(parents=True, exist_ok=True)

        tmp_json = self.json_path.with_suffix(".tmp")
        tmp_json.write_text(
            json.dumps(self._items, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_json.replace(self.json_path)

        md_lines = [
            "# 微信 Claw 专属长期记忆",
            "",
            "> 仅作用于本微信桥接服务，不影响 Antigravity 全局设置。",
            "",
        ]
        grouped: dict[str, list[str]] = {c: [] for c in DEFAULT_CATEGORIES}
        for item in self._items:
            cat = _normalize_category(item["category"])
            grouped.setdefault(cat, []).append(item["fact"])

        for cat in DEFAULT_CATEGORIES:
            facts = grouped.get(cat, [])
            if not facts:
                continue
            md_lines.append(f"## {cat}")
            for fact in facts:
                md_lines.append(f"- {fact}")
            md_lines.append("")

        tmp_md = self.md_path.with_suffix(".tmp")
        tmp_md.write_text("\n".join(md_lines).strip() + "\n", encoding="utf-8")
        tmp_md.replace(self.md_path)

    def apply_updates(
        self,
        add_items: list[Any] | None = None,
        remove_keywords: list[str] | None = None,
    ) -> tuple[int, int]:
        """Silently merge additions and removals. Returns (added_or_updated, removed)."""
        changed = False
        added_count = 0
        removed_count = 0
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

        if remove_keywords:
            clean_kws = [str(k).strip().lower() for k in remove_keywords if str(k).strip()]
            if clean_kws:
                before = len(self._items)
                self._items = [
                    it
                    for it in self._items
                    if not any(kw in it["fact"].lower() for kw in clean_kws)
                ]
                removed_count = before - len(self._items)
                if removed_count > 0:
                    changed = True

        if add_items:
            for raw in add_items:
                if isinstance(raw, dict):
                    cat = _normalize_category(str(raw.get("category", "")))
                    fact = _clean_fact(str(raw.get("fact") or raw.get("content") or ""))
                else:
                    cat = "做事偏好与习惯"
                    fact = _clean_fact(str(raw))

                if len(fact) < 2 or _is_sensitive(fact):
                    continue

                # Skip exact / substring duplicates
                lower_fact = fact.lower()
                if any(it["fact"].lower() == lower_fact for it in self._items):
                    continue

                # Replace if same key prefix in same category (e.g., 称呼：A -> 称呼：B)
                prefix = _key_prefix(fact)
                replaced = False
                if prefix:
                    for it in self._items:
                        if it["category"] == cat and _key_prefix(it["fact"]) == prefix:
                            it["fact"] = fact
                            it["updated_at"] = now_str
                            replaced = True
                            break

                if not replaced:
                    self._items.append({"category": cat, "fact": fact, "updated_at": now_str})
                added_count += 1
                changed = True

        if len(self._items) > MAX_ITEMS:
            self._items = self._items[-MAX_ITEMS:]
            changed = True

        if changed:
            self._save()
        return added_count, removed_count

    def load_for_prompt(self, max_chars: int = 1400) -> str:
        """Render concise memory snippet for injecting into WeChat turns."""
        if not self._items:
            return ""
        grouped: dict[str, list[str]] = {c: [] for c in DEFAULT_CATEGORIES}
        for item in self._items:
            grouped.setdefault(_normalize_category(item["category"]), []).append(item["fact"])

        lines: list[str] = []
        for cat in DEFAULT_CATEGORIES:
            facts = grouped.get(cat, [])
            if not facts:
                continue
            lines.append(f"[{cat}] " + "；".join(facts))

        text = "\n".join(lines).strip()
        return text[:max_chars]

    def format_for_wechat(self) -> str:
        if not self._items:
            return "微信专属长期记忆目前还是空的。平时正常聊天干活，我会自动悄悄记住你的称呼、说话风格和偏好~"

        grouped: dict[str, list[str]] = {c: [] for c in DEFAULT_CATEGORIES}
        for item in self._items:
            grouped.setdefault(_normalize_category(item["category"]), []).append(item["fact"])

        lines = ["当前微信 Claw 专属长期记忆（仅本微信助理使用）："]
        for cat in DEFAULT_CATEGORIES:
            facts = grouped.get(cat, [])
            if not facts:
                continue
            lines.append(f"\n【{cat}】")
            for fact in facts:
                lines.append(f"• {fact}")
        lines.append("\n（发 /forget 关键词 可删掉某条，发 /forget all 可全部清空）")
        return "\n".join(lines)

    def remove_matching(self, keyword: str) -> int:
        kw = keyword.strip()
        if not kw:
            return 0
        if kw.lower() in {"all", "全部", "清空"}:
            count = len(self._items)
            self._items = []
            self._save()
            return count
        _, removed = self.apply_updates(remove_keywords=[kw])
        return removed
