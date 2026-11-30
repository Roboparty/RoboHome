#!/usr/bin/env bash
# Install the pinned Python dependencies into the directories the pipeline puts on sys.path.
# usage: scripts/setup_env.sh [PYTHON3.10] [ROOTFS_PYTHON3.11]
#   PYTHON3.10         system interpreter for the supervisor/runtime sites (default: python3.10)
#   ROOTFS_PYTHON3.11  interpreter of the native runtime (default: $RHG_ROOTFS/usr/bin/python3.11)
# Blender (5.2.1 LTS) runs its own bundled Python and needs no extra packages.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${1:-python3.10}"
NPY="${2:-${RHG_ROOTFS:+$RHG_ROOTFS/usr/bin/python3.11}}"
"$PY" -m pip install --no-deps --upgrade --target "$ROOT/src/engine/supervisor_site" -r "$ROOT/requirements/supervisor.txt"
"$PY" -m pip install --no-deps --upgrade --target "$ROOT/src/engine/runtime_site" -r "$ROOT/requirements/runtime.txt"
if [ -n "$NPY" ] && [ -x "$NPY" ]; then
  "$NPY" -m pip install --no-deps --upgrade --target "$ROOT/src/engine/inputs/native_site" -r "$ROOT/requirements/native.txt"
else
  echo "warning: rootfs Python 3.11 not found; set RHG_ROOTFS or pass it as the 2nd argument" >&2
fi
echo "dependencies installed"
