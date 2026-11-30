import hashlib
import tempfile
import unittest
from pathlib import Path
from freeze_revision import freeze


class RevisionTests(unittest.TestCase):
    def setup_roots(self, folder):
        parent, root = Path(folder) / 'parent', Path(folder) / 'new'
        for path in (parent, root):
            (path / 'source').mkdir(parents=True)
            (path / 'source/module.py').write_text('old\n')
        raw = hashlib.sha256(b'old\n').hexdigest() + '  source/module.py\n'
        (parent / 'BASE_SHA256SUMS').write_text(raw)
        (root / 'BASE_SHA256SUMS').write_text(raw)
        return parent, root

    def test_unreviewed_change_cannot_refresh_inventory(self):
        with tempfile.TemporaryDirectory() as folder:
            parent, root = self.setup_roots(folder)
            (root / 'source/module.py').write_text('new\n')
            before = (root / 'BASE_SHA256SUMS').read_bytes()
            with self.assertRaises(ValueError):
                freeze(root, parent, [])
            self.assertEqual(before, (root / 'BASE_SHA256SUMS').read_bytes())

    def test_reviewed_change_preserves_parent_and_refuses_reuse(self):
        with tempfile.TemporaryDirectory() as folder:
            parent, root = self.setup_roots(folder)
            before = (parent / 'BASE_SHA256SUMS').read_bytes()
            (root / 'source/module.py').write_text('new\n')
            receipt = freeze(root, parent, ['source/module.py'])
            self.assertEqual(before, (root / 'REPAIR_V2_PARENT_SHA256SUMS').read_bytes())
            self.assertEqual(before, (parent / 'BASE_SHA256SUMS').read_bytes())
            self.assertEqual(list(receipt['source_changes']), ['source/module.py'])
            with self.assertRaises(FileExistsError):
                freeze(root, parent, ['source/module.py'])


if __name__ == '__main__':
    unittest.main()
