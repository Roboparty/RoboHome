#!/bin/bash
# Run build-shell, prepare and execute for one local floorplan library per kind.
# usage: run_trials.sh <trial library directory> <name prefix> <kind> [<kind> ...]
set -euo pipefail
TREE=$(cd "$(dirname "$0")/../.." && pwd)
if [[ $# -lt 2 ]]; then
  echo "usage: $0 <trial library directory> <name prefix> <kind> [<kind> ...]" >&2
  exit 2
fi
TRIALS=$(cd "$1" && pwd)
PREFIX=$2
shift 2
TRIAL_HOME=${RHG_TRIAL_HOME:-${RHG_WORKSPACE_ROOT:-}}
if [[ -z "$TRIAL_HOME" ]]; then
  echo 'Set RHG_TRIAL_HOME to an output directory, or set RHG_WORKSPACE_ROOT to a working directory.' >&2
  exit 2
fi
SNAP=${RHG_TRIAL_SNAPSHOT:-$TREE}
PYTHON=${RHG_PYTHON:-python3}
for kind in "$@"; do
  exp="$TRIAL_HOME/validation/${PREFIX}_$kind"
  mkdir -p "$(dirname "$exp")"
  seed=$("$PYTHON" -B -c 'import random,sys; print(random.Random(sys.argv[1]).randrange(2**31))' "$kind")
  export RHG_RPLAN_SEEDS="$TRIALS/$kind.json"
  if [[ -n "${RHG_TRIAL_DRIVER:-}" ]]; then
    "$PYTHON" -B "$RHG_TRIAL_DRIVER" setup --root "$SNAP" --exp "$exp" --seeds "$seed" \
      --seed-origin "Deterministic seed from the floorplan kind name"
    "$PYTHON" -B "$RHG_TRIAL_DRIVER" run --exp "$exp" > "$exp.driver.log" 2>&1
  else
    mkdir -p "$exp"
    case="$SNAP/src/engine/runs/trial_${PREFIX}_$kind"
    for stage in build-shell prepare; do
      "$PYTHON" -B "$SNAP/scene_workflow.py" "$stage" --case "$case" --seed "$seed" > "$exp/$stage.log" 2>&1
    done
    "$PYTHON" -B "$SNAP/scene_workflow.py" execute --case "$case" > "$exp/execute.log" 2>&1
  fi
  echo "$kind finished: $exp"
done
