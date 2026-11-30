#!/usr/bin/env python3
"""Run the separately versioned frontier review/generation chain."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from run_chain import main


if __name__ == '__main__':
    raise SystemExit(main())
