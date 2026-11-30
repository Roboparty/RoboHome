"""Exercise the public launcher and copied workers independently of CWD."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]
SOURCE = REPOSITORY / 'src'


class SourceLayoutTests(unittest.TestCase):
    def test_launcher_forwards_help_and_errors_from_another_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            for args in (['--help'], ['build-shell', '--help'], ['prepare', '--help'],
                         ['execute', '--help'], ['audit', '--help'], ['render', '--help'],
                         ['decorate-scene', '--help'], ['revise-home', '--help'],
                         ['complete-kitchen', '--help'], ['revise-connections', '--help'],
                         ['place-dining', '--help']):
                result = subprocess.run(
                    [sys.executable, '-B', str(REPOSITORY / 'scene_workflow.py'), *args],
                    cwd=directory, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('usage:', result.stdout)
            result = subprocess.run(
                [sys.executable, '-B', str(REPOSITORY / 'scene_workflow.py'), 'unknown-stage'],
                cwd=directory, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)

    def test_activation_worker_imports_from_copied_siblings(self):
        with tempfile.TemporaryDirectory() as directory:
            for source in SOURCE.glob('*.py'):
                shutil.copy2(source, directory)
            for source in SOURCE.glob('*.json'):
                shutil.copy2(source, directory)
            env = dict(os.environ)
            env.pop('PYTHONPATH', None)
            result = subprocess.run(
                [sys.executable, '-B', '-c',
                 'import native_asset_activation, installation_contracts, early_installation_precheck'],
                cwd=directory, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
