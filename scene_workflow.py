#!/usr/bin/env python3
"""Launch the scene workflow from any working directory."""
from pathlib import Path
import runpy
import sys


if __name__ == '__main__':
    source = Path(__file__).resolve().parent / 'src'
    sys.path.insert(0, str(source))
    runpy.run_path(str(source / 'scene_workflow.py'), run_name='__main__')
