"""Material preparation requires explicit configuration before native imports."""
import os
from pathlib import Path
import subprocess
import sys


SCRIPT = Path(__file__).resolve().parents[1] / 'src/prepare_supplemental_materials.py'


def test_help_does_not_require_usd_sdk(tmp_path):
    result = subprocess.run([sys.executable, str(SCRIPT), '--help'], cwd=tmp_path,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert '--config' in result.stdout


def test_material_config_is_explicit(tmp_path):
    environment = {key: value for key, value in os.environ.items()
                   if key != 'RHG_MATERIAL_CONFIG'}
    result = subprocess.run([sys.executable, str(SCRIPT), '--output', str(tmp_path)],
                            env=environment, capture_output=True, text=True)
    assert result.returncode == 2
    assert 'RHG_MATERIAL_CONFIG' in result.stderr
    assert 'pxr' not in result.stderr
