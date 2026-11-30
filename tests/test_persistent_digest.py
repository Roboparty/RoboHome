"""Task 006: shared digest cache used by HashMemo.digest and native_asset_activation._sha."""
import hashlib
import multiprocessing
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
sys.path[:0] = [str(ROOT), str(ROOT / 'engine/source/scripts/internal/scene_generation/real_assets')]
import persistent_digest as pd
import stage_checkpoint
import native_asset_activation as naa


def _writer(cache, path, n):
    os.environ[pd.ENV] = cache
    for i in range(n):
        pd.record(pd.identity(path), 'x' * 64)


class PersistentDigestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.file = self.root / 'f.bin'
        self.file.write_bytes(b'hello' * 1000)
        self.sha = hashlib.sha256(self.file.read_bytes()).hexdigest()
        # Shared-hit and concurrent-writer checks require a mature identity.
        deadline = time.monotonic() + 1.0
        while time.time_ns() - self.file.stat().st_ctime_ns <= pd.CTIME_CACHE_GUARD_NS:
            self.assertLess(time.monotonic(), deadline, 'ctime did not leave the cache guard within 1 s')
            time.sleep(0.001)

    def test_noop_without_env(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(pd.ENV, None)
            pd.record(pd.identity(self.file), self.sha)
            self.assertIsNone(pd.lookup(pd.identity(self.file)))

    def test_roundtrip_and_identity_change(self):
        with patch.dict(os.environ, {pd.ENV: str(self.root / 'cache')}):
            ident = pd.identity(self.file)
            self.assertIsNone(pd.lookup(ident))
            pd.record(ident, self.sha)
            self.assertEqual(pd.lookup(pd.identity(self.file)), self.sha)
            time.sleep(0.01)
            self.file.write_bytes(b'changed')
            self.assertNotEqual(pd.identity(self.file), ident)
            self.assertIsNone(pd.lookup(pd.identity(self.file)))

    def test_hashmemo_and_sha_use_cache_and_stay_correct(self):
        with patch.dict(os.environ, {pd.ENV: str(self.root / 'cache')}):
            self.assertEqual(stage_checkpoint.HashMemo().digest(self.file), self.sha)
            self.assertEqual(naa._sha(self.file), self.sha)
            # A fresh process-level memo must hit the shared cache without reading the file.
            with patch('pathlib.Path.open', side_effect=AssertionError('file was re-read')):
                self.assertEqual(stage_checkpoint.HashMemo().digest(self.file), self.sha)
                self.assertEqual(naa._sha(self.file), self.sha)
            time.sleep(0.01)
            self.file.write_bytes(b'new content')
            new = hashlib.sha256(b'new content').hexdigest()
            self.assertEqual(stage_checkpoint.HashMemo().digest(self.file), new)
            self.assertEqual(naa._sha(self.file), new)

    def test_corrupt_cache_falls_back(self):
        cache = self.root / 'cache'
        cache.mkdir()
        (cache / 'digests.sqlite3').write_bytes(b'not a database')
        with patch.dict(os.environ, {pd.ENV: str(cache)}):
            self.assertIsNone(pd.lookup(pd.identity(self.file)))
            pd.record(pd.identity(self.file), self.sha)
            self.assertEqual(stage_checkpoint.HashMemo().digest(self.file), self.sha)
            self.assertEqual(naa._sha(self.file), self.sha)

    def test_concurrent_processes(self):
        cache = str(self.root / 'cache')
        procs = [multiprocessing.Process(target=_writer, args=(cache, str(self.file), 30)) for _ in range(6)]
        for p in procs: p.start()
        for p in procs: p.join()
        self.assertTrue(all(p.exitcode == 0 for p in procs))
        with patch.dict(os.environ, {pd.ENV: cache}):
            self.assertEqual(pd.lookup(pd.identity(self.file)), 'x' * 64)


if __name__ == '__main__':
    unittest.main()
