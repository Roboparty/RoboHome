#!/bin/sh
exec python3 "$(dirname "$0")/collect_one.py" "$@"
