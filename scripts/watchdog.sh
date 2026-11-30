#!/usr/bin/env bash
# Jarwes POSIX watchdog for macOS / Linux.
# Keeps bridge.py alive with automatic restart and log rotation.

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DATA_DIR="$PROJECT_DIR/data"
LOG_FILE="$DATA_DIR/bridge.log"
PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
[ -x "$PYTHON_BIN" ] || PYTHON_BIN="python3"

mkdir -p "$DATA_DIR"

log() {
  printf '%s [WATCHDOG] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" >> "$LOG_FILE"
}

backoff=3
log "Jarwes watchdog started (PID=$$, dir=$PROJECT_DIR)."

while true; do
  if [ -f "$LOG_FILE" ] && [ "$(wc -c < "$LOG_FILE")" -ge 5242880 ]; then
    mv -f "$LOG_FILE" "${LOG_FILE}.1"
  fi

  start_ts=$(date +%s)
  log "Launching bridge.py..."
  (cd "$PROJECT_DIR" && PYTHONUTF8=1 "$PYTHON_BIN" -u bridge.py >> "$LOG_FILE" 2>&1)
  rc=$?
  uptime=$(( $(date +%s) - start_ts ))
  log "bridge.py exited with code $rc after ${uptime}s."

  if [ "$rc" -eq 42 ]; then
    log "Another Jarwes instance is already active; watchdog exiting cleanly."
    exit 0
  fi

  if [ "$uptime" -ge 60 ]; then
    backoff=3
  else
    backoff=$(( backoff * 2 ))
    [ "$backoff" -gt 30 ] && backoff=30
  fi

  log "Restarting bridge.py in ${backoff}s..."
  sleep "$backoff"
done
