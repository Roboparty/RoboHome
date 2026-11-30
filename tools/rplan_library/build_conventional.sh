#!/usr/bin/env bash
set -euo pipefail

# Generate t100/t120/t150 converted, screened and conventional libraries.
if [[ $# -ne 2 ]]; then
  echo "Usage: RPLAN_MAT=data/data.mat $0 <out dir> <code tree>" >&2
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

for tier in 100 120 150; do
  python3 "$SCRIPT_DIR/convert_rplan.py" --mat "$MAT" --out "$OUT/t$tier.converted.json" \
    --min-retained 0 --workers 16 --profile balanced --target-area "$tier" \
    --extra-bedroom-area 0 --scale-range 0.076 0.092 > "$OUT/t$tier.converted.log" 2>&1
  python3 "$SCRIPT_DIR/screen_library.py" --src "$TREE" --library "$OUT/t$tier.converted.json" \
    --out "$OUT/t$tier.screened.json" --workers 16 > "$OUT/t$tier.screened.log" 2>&1
  python3 "$SCRIPT_DIR/filter_conventional.py" --library "$OUT/t$tier.screened.json" \
    --tier "$tier" --out "$OUT/t$tier.json" > "$OUT/t$tier.conventional.log" 2>&1
  echo "$(date +%T) tier $tier done" >> "$OUT/progress.log"
done
