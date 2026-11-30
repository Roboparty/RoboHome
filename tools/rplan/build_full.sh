#!/bin/bash
# Compatibility alias for the maintained RPLAN library builder.
set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
exec bash "$SCRIPT_DIR/../rplan_library/build_full.sh" "$@"
