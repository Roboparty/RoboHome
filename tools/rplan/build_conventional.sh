#!/bin/bash
# Compatibility alias for the maintained conventional library builder.
set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
exec bash "$SCRIPT_DIR/../rplan_library/build_conventional.sh" "$@"
