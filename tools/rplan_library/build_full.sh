#!/usr/bin/env bash
set -euo pipefail

# Generate hall/nohall libraries at target area 100; forwards converter flags.
if [[ $# -lt 2 ]]; then
  echo "Usage: RPLAN_MAT=data/data.mat [PROFILE=balanced|wide] $0 <out dir> <code tree> [converter flags]" >&2
  exit 2
fi
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
: "${RPLAN_MAT:?Set RPLAN_MAT to the Graph2Plan RPLAN data.mat file you downloaded}"
if [[ ! -f "$RPLAN_MAT" ]]; then
  echo "RPLAN_MAT file not found: $RPLAN_MAT (expected Graph2Plan data.mat)" >&2
  exit 2
fi
MAT=$(cd -- "$(dirname -- "$RPLAN_MAT")" && pwd)/$(basename -- "$RPLAN_MAT")
TREE=$(cd -- "$2" && pwd)
mkdir -p -- "$1"
OUT=$(cd -- "$1" && pwd)
SOURCE=$TREE
if [[ -d "$TREE/src/engine" ]]; then SOURCE=$TREE/src; fi
export PYTHONPATH="$SOURCE/engine/supervisor_site${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
shift 2

for variant in hall nohall; do
  flags=(--profile "${PROFILE:-balanced}")
  if [[ "$variant" == nohall ]]; then flags+=(--no-hallways); fi
  python3 "$SCRIPT_DIR/convert_rplan.py" --mat "$MAT" --out "$OUT/$variant.converted.json" \
    --min-retained 0 --workers 16 --target-area 100 --extra-bedroom-area 10 \
    "${flags[@]}" "$@" > "$OUT/$variant.converted.log" 2>&1
  python3 "$SCRIPT_DIR/screen_library.py" --src "$TREE" --library "$OUT/$variant.converted.json" \
    --out "$OUT/$variant.screened.json" --workers 16 > "$OUT/$variant.screened.log" 2>&1
  echo "$(date +%T) $variant done" >> "$OUT/progress.log"
done
echo "$(date +%T) all done" >> "$OUT/progress.log"
