#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${ROOT_DIR}/.venv/bin/python"
if [ ! -x "${PYTHON_BIN}" ]; then
  PYTHON_BIN="python3"
fi

echo "=== Starting WeChat <-> Antigravity Bridge ==="
exec "${PYTHON_BIN}" -u "${ROOT_DIR}/bridge.py" "$@"
