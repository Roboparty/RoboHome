"""Selection input stamps ignore mode-only changes and retain file identity."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import selection_session_cache as cache


class SelectionStampModeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'patch.json'
        self.path.write_text('{}')

    def test_mode_only_change_keeps_stamp(self):
        stat = self.path.stat()
        fields = {name: getattr(stat, name) for name in (
            'st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')}
        # Local chmod can change ctime. Model the NAS case where only mode changes.
        stamps = []
        for mode in (0o100000, 0o100777):
            with patch.object(cache.Path, 'stat',
                              return_value=SimpleNamespace(st_mode=mode, **fields)):
                stamps.append(cache._stamp(self.path))
        self.assertEqual(stamps[0], stamps[1])

    def test_existing_file_fields_keep_their_order(self):
        stat = self.path.stat()
        self.assertEqual(cache._stamp(self.path), (
            str(self.path.resolve()), stat.st_dev, stat.st_ino,
            stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))

    def test_content_size_change_changes_stamp(self):
        before = cache._stamp(self.path)
        stat = self.path.stat()
        self.path.write_text('{"changed": true}')
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertNotEqual(self.path.stat().st_size, stat.st_size)
        self.assertEqual(self.path.stat().st_mtime_ns, stat.st_mtime_ns)
        self.assertNotEqual(cache._stamp(self.path), before)

    def test_same_size_content_mtime_change_changes_stamp(self):
        before = cache._stamp(self.path)
        stat = self.path.stat()
        self.path.write_text('[]')
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1000000000))
        self.assertEqual(self.path.stat().st_size, stat.st_size)
        self.assertNotEqual(self.path.stat().st_mtime_ns, stat.st_mtime_ns)
        self.assertNotEqual(cache._stamp(self.path), before)

    def test_missing_file_stamp_is_unchanged(self):
        missing = self.root / 'missing.json'
        for path in (missing, Path(os.path.relpath(missing))):
            with self.subTest(path=path):
                self.assertEqual(cache._stamp(path), (str(path.absolute()), 'missing'))

    def test_small_manifest_discovers_dependencies(self):
        dependency = self.root / 'dependency.txt'
        dependency.write_text('input')
        self.path.write_text(json.dumps({'path': str(dependency)}))
        self.assertEqual(cache.SelectionSession()._document_paths(self.path),
                         {str(self.path), str(dependency)})

    def test_large_manifest_skips_dependency_discovery(self):
        dependency = self.root / 'dependency.txt'
        self.path.write_text(json.dumps({'path': str(dependency)}) + ' ' * (4 * 1024 * 1024))
        self.assertEqual(cache.SelectionSession()._document_paths(self.path),
                         {str(self.path)})


if __name__ == '__main__':
    unittest.main()
