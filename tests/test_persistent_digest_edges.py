"""Identity and fallback guarantees for the optional shared digest cache."""
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

REAL_ASSETS = (Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(REAL_ASSETS))
import persistent_digest as pd
from stage_checkpoint import HashMemo


class PersistentDigestEdgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / 'input.bin'
        self.file.write_bytes(b'original')
        self.cache = self.root / 'cache'
        env = patch.dict(os.environ, {pd.ENV: str(self.cache)})
        env.start()
        self.addCleanup(env.stop)
        self.wait_for_cacheable_ctime()

    def wait_for_cacheable_ctime(self):
        # Ordinary cache-hit tests use mature files. Recent timestamps are
        # exercised separately with a controlled clock, without timing races.
        deadline = time.monotonic() + 1.0
        while time.time_ns() - self.file.stat().st_ctime_ns <= pd.CTIME_CACHE_GUARD_NS:
            self.assertLess(time.monotonic(), deadline, 'ctime did not leave the cache guard within 1 s')
            time.sleep(0.001)

    def test_identity_resolves_symlinks_and_uses_supplied_stat(self):
        link = self.root / 'link'
        link.symlink_to(self.file)
        stat = self.file.stat()
        expected = (str(self.file.resolve()), stat.st_dev, stat.st_ino,
                    stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        self.assertEqual(pd.identity(link), expected)
        # resolve() may itself stat on some Python versions; inspect the
        # metadata lookup independently of path resolution.
        with patch.object(Path, 'resolve', return_value=Path(expected[0])), \
                patch.object(Path, 'stat', side_effect=AssertionError('redundant stat')):
            self.assertEqual(pd.identity(link, stat=stat), expected)

    def test_disabled_cache_does_no_filesystem_work(self):
        os.environ.pop(pd.ENV, None)
        with patch.object(Path, 'resolve', side_effect=AssertionError('resolve')), \
                patch.object(Path, 'stat', side_effect=AssertionError('stat')), \
                patch.object(sqlite3, 'connect', side_effect=AssertionError('connect')):
            self.assertIsNone(pd.identity(self.file))
            self.assertIsNone(pd.lookup(('unused', 1, 2, 3, 4, 5)))
            self.assertIsNone(pd.record(('unused', 1, 2, 3, 4, 5), 'a' * 64))
        self.assertFalse(self.cache.exists())

    def test_missing_file_and_invalid_identity_are_ignored(self):
        self.assertIsNone(pd.identity(self.root / 'missing'))
        self.assertIsNone(pd.lookup(None))
        self.assertIsNone(pd.record(None, 'a' * 64))
        self.assertIsNone(pd.lookup(('malformed',)))
        self.assertIsNone(pd.record(('malformed',), 'a' * 64))

    def test_cache_directory_failure_falls_back_to_hashing(self):
        self.cache.write_bytes(b'not a directory')
        ident = pd.identity(self.file)
        self.assertIsNone(pd.lookup(ident))
        self.assertIsNone(pd.record(ident, 'a' * 64))
        self.assertEqual(HashMemo().digest(self.file), hashlib.sha256(b'original').hexdigest())

    def test_replace_existing_record_and_enable_wal(self):
        ident = pd.identity(self.file)
        pd.record(ident, 'a' * 64)
        pd.record(ident, 'b' * 64)
        self.assertEqual(pd.lookup(ident), 'b' * 64)
        with sqlite3.connect(str(self.cache / 'digests.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0], 'wal')

    def test_same_size_edit_with_restored_mtime_invalidates_cache(self):
        before = self.file.stat()
        ident = pd.identity(self.file, stat=before)
        self.assertIsNotNone(ident)
        pd.record(ident, hashlib.sha256(b'original').hexdigest())
        self.assertEqual(pd.lookup(ident), hashlib.sha256(b'original').hexdigest())
        # Keep both inodes alive until replacement, so identity changes even
        # when all timestamp updates fall in the same filesystem clock tick.
        replacement = self.root / 'replacement.bin'
        replacement.write_bytes(b'modified')
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        replacement.replace(self.file)
        after = self.file.stat()
        self.assertEqual(after.st_size, before.st_size)
        self.assertEqual(after.st_mtime_ns, before.st_mtime_ns)
        self.assertNotEqual(after.st_ino, before.st_ino)
        self.wait_for_cacheable_ctime()
        modified_ident = pd.identity(self.file)
        self.assertIsNotNone(modified_ident)
        self.assertNotEqual(modified_ident, ident)
        self.assertIsNone(pd.lookup(modified_ident))
        self.assertEqual(HashMemo().digest(self.file), hashlib.sha256(b'modified').hexdigest())

    def test_recent_and_future_ctime_bypass_shared_identity(self):
        before = self.file.stat()
        for age_ns in (-1, 0, 8_000_000, 20_000_000):
            with self.subTest(age_ns=age_ns), patch.object(
                    pd, 'time_ns', return_value=before.st_ctime_ns + age_ns):
                self.assertIsNone(pd.identity(self.file, stat=before))
        with patch.object(pd, 'time_ns', return_value=before.st_ctime_ns + 20_000_001):
            self.assertIsNotNone(pd.identity(self.file, stat=before))

    def test_same_tick_in_place_edit_does_not_reuse_or_later_publish_stale_digest(self):
        before = self.file.stat()
        identity = pd.identity
        # Pin the stat supplied to the real identity implementation to simulate
        # a coarse filesystem returning exactly the same metadata after a write.
        def same_tick_identity(path, stat=None):
            return identity(path, stat=before)

        with patch.object(pd, 'time_ns', return_value=before.st_ctime_ns) as now, \
                patch.object(pd, 'identity', side_effect=same_tick_identity):
            self.assertEqual(HashMemo().digest(self.file), hashlib.sha256(b'original').hexdigest())
            self.file.write_bytes(b'modified')
            os.utime(self.file, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertEqual(HashMemo().digest(self.file), hashlib.sha256(b'modified').hexdigest())
            # A hash that finishes after the unsafe window must still not
            # publish the identity captured while the timestamp was recent.
            pending = pd.identity(self.file)
            now.return_value = before.st_ctime_ns + 20_000_001
            pd.record(pending, hashlib.sha256(b'original').hexdigest())
            stable = pd.identity(self.file)
            self.assertIsNotNone(stable)
            self.assertIsNone(pd.lookup(stable))

    def test_shared_hit_populates_memo_and_counts_hits(self):
        first = HashMemo()
        expected = first.digest(self.file)
        self.assertEqual((first.hits, first.misses), (0, 1))
        fresh = HashMemo()
        with patch.object(Path, 'open', side_effect=AssertionError('file re-read')):
            self.assertEqual(fresh.digest(self.file), expected)
            # The second hit must come from memory even if SQLite is unavailable.
            with patch.object(pd, 'lookup', side_effect=AssertionError('cache re-read')):
                self.assertEqual(fresh.digest(self.file), expected)
        self.assertEqual((fresh.hits, fresh.misses), (2, 0))

    def test_stage_checkpoint_remains_importable_as_package(self):
        result = subprocess.run([sys.executable, '-I', '-B', '-c', '''
import sys
sys.path.insert(0, sys.argv[1])
from engine.source.scripts.internal.scene_generation.real_assets.stage_checkpoint import HashMemo
print(HashMemo().digest(sys.argv[2]))
''', str((Path(__file__).resolve().parents[1] / 'src')), str(self.file)],
            text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), hashlib.sha256(b'original').hexdigest())


if __name__ == '__main__':
    unittest.main()
