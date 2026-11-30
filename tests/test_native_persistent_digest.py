"""Native activation uses the optional digest cache in fresh and copied workers."""
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import Mock, patch

from engine.source.scripts.internal.scene_generation.real_assets import persistent_digest as pd


ROOT = (Path(__file__).resolve().parents[1] / 'src')
REAL_ASSETS = ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'


def _activation_module(cache):
    spec = importlib.util.spec_from_file_location('native_digest_test_activation', ROOT / 'native_asset_activation.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'persistent_digest': cache}):
        spec.loader.exec_module(module)
    return module


class NativePersistentDigestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.asset = self.root / 'asset.bin'
        self.asset.write_bytes(b'native asset bytes' * 100)
        self.sha = hashlib.sha256(self.asset.read_bytes()).hexdigest()
        # A shared-hit test must not depend on child startup exceeding the
        # recent-ctime guard; use an explicit condition with a bounded wait.
        deadline = time.monotonic() + 1.0
        while time.time_ns() - self.asset.stat().st_ctime_ns <= pd.CTIME_CACHE_GUARD_NS:
            self.assertLess(time.monotonic(), deadline, 'ctime did not leave the cache guard within 1 s')
            time.sleep(0.001)
        self.env = dict(os.environ, RHG_DIGEST_CACHE=str(self.root / 'cache'),
                        PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=os.pathsep.join((str(ROOT), str(REAL_ASSETS))))

    def run_python(self, script, *, cwd=None, env=None):
        result = subprocess.run([sys.executable, '-B', '-c', script, str(self.asset)],
                                cwd=cwd or self.root, env=env or self.env,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def test_fresh_process_uses_native_digest_without_reading_asset(self):
        self.assertEqual(self.run_python(
            'import sys; import native_asset_activation as activation; '
            'print(activation._sha(sys.argv[1]))'), self.sha)
        self.assertEqual(self.run_python('''
import sys
from unittest.mock import patch
import native_asset_activation as activation
with patch('pathlib.Path.open', side_effect=AssertionError('asset was re-read')):
    print(activation._sha(sys.argv[1]))
'''), self.sha)

    def test_worker_copies_real_assets_cache_and_reuses_sibling_on_next_activation(self):
        activation = _activation_module(None)
        case = self.root / 'case'
        with patch.object(activation, '_run', side_effect=RuntimeError('worker sentinel')):
            activation.activate_candidates({'python': sys.executable}, [], case)
        copied = case / 'persistent_digest.py'
        self.assertTrue(copied.is_file(), 'worker must receive real_assets/persistent_digest.py')
        self.assertEqual(copied.read_bytes(), (REAL_ASSETS / 'persistent_digest.py').read_bytes())
        marker = '\n# copied case dependency marker\n'
        copied.write_text(copied.read_text() + marker)
        case_env = dict(self.env, PYTHONPATH='')
        self.assertEqual(self.run_python('''
from pathlib import Path
import sys
from unittest.mock import patch
import native_asset_activation as activation
import persistent_digest
assert Path(persistent_digest.__file__).resolve().parent == Path.cwd()
with patch.object(activation, '_run', side_effect=RuntimeError('worker sentinel')):
    activation.activate_candidates({'python': sys.executable}, [], Path.cwd() / 'next')
assert (Path.cwd() / 'next/persistent_digest.py').read_bytes() == Path(persistent_digest.__file__).read_bytes()
print(activation._sha(sys.argv[1]))
''', cwd=case, env=case_env), self.sha)
        self.assertEqual(self.run_python('''
import sys
from unittest.mock import patch
import native_asset_activation as activation
with patch('pathlib.Path.open', side_effect=AssertionError('asset was re-read')):
    print(activation._sha(sys.argv[1]))
''', cwd=case / 'next', env=case_env), self.sha)

    def test_broken_optional_import_falls_back_without_changing_sys_path(self):
        import builtins

        original_import = builtins.__import__

        def broken_import(name, *args, **kwargs):
            if name == 'persistent_digest':
                raise RuntimeError('broken optional module')
            return original_import(name, *args, **kwargs)

        before = list(sys.path)
        with patch('builtins.__import__', side_effect=broken_import):
            activation = _activation_module(None)
        self.assertEqual(sys.path, before)
        self.assertEqual(activation._sha(self.asset), self.sha)
        self.asset.write_bytes(b'changed bytes')
        self.assertEqual(activation._sha(self.asset), hashlib.sha256(b'changed bytes').hexdigest())

    def test_changed_during_hash_keeps_error_and_does_not_record(self):
        cache = types.SimpleNamespace(identity=Mock(return_value=('initial identity',)),
                                      lookup=Mock(return_value=None), record=Mock())
        activation = _activation_module(cache)
        before = self.asset.stat()
        original_sha256 = hashlib.sha256

        class MutatingHasher:
            def __init__(self):
                self.digest = original_sha256()

            def update(self, block):
                self.digest.update(block)
                self_asset.write_bytes(b'changed while hashing')

            def hexdigest(self):
                return self.digest.hexdigest()

        self_asset = self.asset
        with patch.object(activation.hashlib, 'sha256', MutatingHasher):
            with self.assertRaisesRegex(ValueError, '^input_changed_during_hash: '):
                activation._sha(self.asset)
        cache.identity.assert_called_once_with(self.asset, stat=before)
        cache.lookup.assert_called_once_with(('initial identity',))
        cache.record.assert_not_called()

    def test_successful_hash_records_initial_identity(self):
        ident = ('initial identity',)
        cache = types.SimpleNamespace(identity=Mock(return_value=ident),
                                      lookup=Mock(return_value=None), record=Mock())
        activation = _activation_module(cache)
        before = self.asset.stat()
        self.assertEqual(activation._sha(self.asset), self.sha)
        cache.identity.assert_called_once_with(self.asset, stat=before)
        cache.lookup.assert_called_once_with(ident)
        cache.record.assert_called_once_with(ident, self.sha)

    def test_changed_during_cache_lookup_keeps_error_without_reading(self):
        def lookup(ident):
            with open(self.asset, 'wb') as stream:
                stream.write(b'changed while looking up cached digest')
            return self.sha

        cache = types.SimpleNamespace(identity=Mock(return_value=('initial identity',)),
                                      lookup=lookup, record=Mock())
        activation = _activation_module(cache)
        with patch.object(Path, 'open', side_effect=AssertionError('asset was re-read')):
            with self.assertRaisesRegex(ValueError, '^input_changed_during_hash: '):
                activation._sha(self.asset)
        cache.record.assert_not_called()


if __name__ == '__main__':
    unittest.main()
