"""The asset curation scripts must not carry machine-specific locations; they read them through curation_paths."""
import py_compile
import re
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / 'tools' / 'asset_curation'
MACHINE = re.compile(r'/(mnt|data|home|tmp)/')


class Scripts(unittest.TestCase):
    def test_no_script_names_a_machine_path(self):
        found = ['%s:%d' % (p.name, n) for p in sorted(TOOLS.glob('*.py')) for n, line in enumerate(p.read_text().split('\n'), 1) if MACHINE.search(line)]
        self.assertEqual(found, [])

    def test_every_script_that_uses_paths_imports_it(self):
        for p in sorted(TOOLS.glob('*.py')):
            text = p.read_text()
            if re.search(r'\bpaths\.', text) and p.name != 'curation_paths.py':
                self.assertIn('import curation_paths as paths', text, p.name)

    def test_every_script_still_compiles(self):
        with tempfile.TemporaryDirectory() as out:
            for p in sorted(TOOLS.glob('*.py')):
                py_compile.compile(str(p), cfile=str(Path(out) / (p.name + 'c')), doraise=True)


if __name__ == '__main__':
    unittest.main()
