"""Configuration and directory layout for WeChat-Antigravity Bridge."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[2]


def _load_dotenv(env_path: Path) -> None:
    """Load simple KEY=VALUE lines from .env without overriding existing env vars."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(BASE_DIR / ".env")


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "y"}


def discover_agy_bin() -> str:
    """Find the Antigravity CLI (agy) executable."""
    configured = os.environ.get("AGY_BIN", "").strip()
    if configured:
        return configured

    found = shutil.which("agy")
    if found:
        return found

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        win_candidate = Path(local_app_data) / "agy" / "bin" / "agy.exe"
        if win_candidate.exists():
            return str(win_candidate)

    unix_candidate = Path.home() / ".local" / "bin" / "agy"
    if unix_candidate.exists():
        return str(unix_candidate)

    return "agy"


@dataclass(frozen=True)
class BridgeConfig:
    base_dir: Path
    data_dir: Path
    tasks_dir: Path
    credentials_path: Path
    state_path: Path
    sessions_path: Path
    memory_path: Path
    schedules_path: Path
    queue_path: Path
    pid_path: Path
    qr_image_path: Path
    account_alias: str
    agy_bin: str
    agy_model: str
    agy_workdir: Path
    agy_timeout_seconds: int
    agy_skip_permissions: bool
    debounce_text_seconds: float
    debounce_media_seconds: float
    progress_interval_seconds: float
    session_idle_minutes: float
    max_text_chunk_chars: int
    allowed_user_ids: tuple[str, ...]
    send_ack: bool


def load_config() -> BridgeConfig:
    data_dir = Path(os.environ.get("BRIDGE_DATA_DIR", BASE_DIR / "data")).resolve()
    tasks_dir = Path(os.environ.get("BRIDGE_TASKS_DIR", BASE_DIR / "tasks")).resolve()
    agy_workdir_raw = os.environ.get("AGY_WORKDIR", "").strip()
    agy_workdir = Path(agy_workdir_raw).resolve() if agy_workdir_raw else tasks_dir

    data_dir.mkdir(parents=True, exist_ok=True)
    tasks_dir.mkdir(parents=True, exist_ok=True)
    agy_workdir.mkdir(parents=True, exist_ok=True)

    raw_allowed = os.environ.get("ALLOWED_USER_IDS", "").strip()
    allowed_ids = tuple(
        item.strip() for item in raw_allowed.split(",") if item.strip()
    )

    legacy_debounce = os.environ.get("DEBOUNCE_SECONDS", "").strip()
    default_text_debounce = legacy_debounce or "4.0"

    return BridgeConfig(
        base_dir=BASE_DIR,
        data_dir=data_dir,
        tasks_dir=tasks_dir,
        credentials_path=data_dir / "credentials.json",
        state_path=data_dir / "ilink_state.json",
        sessions_path=data_dir / "sessions.json",
        memory_path=data_dir / "wechat_memory.md",
        schedules_path=data_dir / "schedules.json",
        queue_path=data_dir / "pending_tasks.json",
        pid_path=data_dir / "bridge.pid",
        qr_image_path=data_dir / "wechat_login_qr.png",
        account_alias=os.environ.get("WECHAT_ACCOUNT_ALIAS", "default").strip() or "default",
        agy_bin=discover_agy_bin(),
        agy_model=os.environ.get("AGY_MODEL", "gemini-4-neon-low").strip() or "gemini-4-neon-low",
        agy_workdir=agy_workdir,
        agy_timeout_seconds=max(30, int(os.environ.get("AGY_TIMEOUT_SECONDS", "600"))),
        agy_skip_permissions=_parse_bool(os.environ.get("AGY_SKIP_PERMISSIONS"), True),
        debounce_text_seconds=max(0.5, float(os.environ.get("DEBOUNCE_TEXT_SECONDS", default_text_debounce))),
        debounce_media_seconds=max(1.0, float(os.environ.get("DEBOUNCE_MEDIA_SECONDS", "12.0"))),
        progress_interval_seconds=max(0.0, float(os.environ.get("PROGRESS_INTERVAL_SECONDS", "25.0"))),
        session_idle_minutes=max(1.0, float(os.environ.get("SESSION_IDLE_MINUTES", "30.0"))),
        max_text_chunk_chars=max(500, int(os.environ.get("MAX_TEXT_CHUNK_CHARS", "1800"))),
        allowed_user_ids=allowed_ids,
        send_ack=_parse_bool(os.environ.get("SEND_ACK"), False),
    )
