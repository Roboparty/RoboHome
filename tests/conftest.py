"""Test path setup: the pipeline modules are flat scripts imported by name, as in production."""
import sys
from pathlib import Path

ROOT = (Path(__file__).resolve().parents[1] / 'src')
for path in (ROOT, ROOT / 'engine', ROOT / 'engine/source/scripts/internal/scene_generation',
             ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
