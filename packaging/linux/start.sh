#!/usr/bin/env bash
set -euo pipefail
base=$(dirname "$(readlink -f "$0")")
unset PYTHONHOME PYTHONPATH
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
export ENGINE_PYTHON="$base/.venv/bin/python"
exec "$ENGINE_PYTHON" "$base/app/main.py" "$@"
