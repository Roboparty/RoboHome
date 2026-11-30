"""Optional digest caching must not touch network cache paths on Linux."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
sys.path.insert(0, str(ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'))
import persistent_digest as pd
from stage_checkpoint import HashMemo
import scene_workflow

IDENT = ('/input/asset.bin', 1, 2, 3, 4, 5)
DIGEST = 'a' * 64
ROOT_MOUNT = '1 0 8:1 / / rw,relatime - ext4 /dev/root rw\n'


def mount(path, fs='nfs4', root='/'):
    return f'2 1 0:9 {root} {path} rw shared:42 - {fs} server:/share rw\n'


@contextmanager
def simulated_cache(path, table=ROOT_MOUNT, *, lstat=None):
    def read_mounts(name, *args, **kwargs):
        if str(name) != '/proc/self/mountinfo':
            raise AssertionError('Unexpected file read: ' + str(name))
        if isinstance(table, Exception):
            raise table
        return io.StringIO(table)

    def local_directory(path):
        return SimpleNamespace(st_mode=stat.S_IFDIR | 0o700)

    with patch.dict(os.environ, {pd.ENV: path}), \
            patch.object(sys, 'platform', 'linux'), \
            patch('builtins.open', side_effect=read_mounts) as opened, \
            patch.object(os, 'lstat', side_effect=lstat or local_directory) as inspected, \
            patch.object(Path, 'resolve', side_effect=AssertionError('resolve forbidden')) as resolved, \
            patch.object(Path, 'stat', side_effect=AssertionError('stat forbidden')) as stated, \
            patch.object(Path, 'mkdir') as mkdir, \
            patch.object(pd.sqlite3, 'connect') as connect:
        connect.return_value.execute.return_value.fetchone.return_value = (DIGEST,)
        yield SimpleNamespace(opened=opened, inspected=inspected, resolved=resolved,
                              stated=stated, mkdir=mkdir, connect=connect)


class DigestCacheLocalityTests(unittest.TestCase):
    def assert_bypassed(self, calls):
        self.assertIsNone(pd.lookup(IDENT))
        self.assertIsNone(pd.record(IDENT, DIGEST))
        calls.mkdir.assert_not_called()
        calls.connect.assert_not_called()
        calls.resolved.assert_not_called()
        calls.stated.assert_not_called()

    def test_direct_network_filesystems_do_no_candidate_path_io(self):
        for fs in ('nfs', 'nfs4', 'cifs', 'smb3', '9p', 'ceph', 'afs',
                   'fuse.sshfs', 'fuse.rclone', 'glusterfs', 'autofs', 'overlay', 'unknownfs'):
            with self.subTest(fs=fs), simulated_cache('/mnt' + '/nas/cache', ROOT_MOUNT + mount('/mnt' + '/nas', fs)) as calls:
                self.assert_bypassed(calls)
                calls.inspected.assert_not_called()

    def test_unavailable_or_malformed_mountinfo_fails_without_candidate_io(self):
        for table in (OSError('no proc'), PermissionError('denied'), '',
                      'invalid mountinfo\n', ROOT_MOUNT + 'invalid line\n',
                      mount('/mnt' + '/nas'), '1 0 8:1 / / rw -\n'):
            with self.subTest(table=str(table)), simulated_cache('/local/cache', table) as calls:
                self.assert_bypassed(calls)
                calls.inspected.assert_not_called()

    def test_component_boundaries_do_not_confuse_neighboring_mounts(self):
        def absent(path):
            raise FileNotFoundError(str(path))
        with simulated_cache('/mnt' + '/nas-local/cache', ROOT_MOUNT + mount('/mnt' + '/nas'), lstat=absent) as calls:
            self.assertEqual(pd.lookup(IDENT), DIGEST)
            calls.connect.assert_called_once()

    def test_longest_mount_wins_even_with_later_local_root(self):
        with simulated_cache('/mnt' + '/nas/cache', mount('/mnt' + '/nas') + ROOT_MOUNT) as calls:
            self.assert_bypassed(calls)
            calls.inspected.assert_not_called()

    def test_network_ancestor_rejected_even_with_nested_local_mount(self):
        table = ROOT_MOUNT + mount('/mnt' + '/nas') + mount('/mnt' + '/nas/local', 'ext4')
        with simulated_cache('/mnt' + '/nas/local/cache', table) as calls:
            self.assert_bypassed(calls)
            self.assertNotIn('/mnt' + '/nas', [str(c.args[0]) for c in calls.inspected.call_args_list])

    def test_octal_mountpoint_escapes_and_optional_fields(self):
        for escaped, plain in ((r'/mnt' + r'/nas\040space', '/mnt' + '/nas space'),
                               (r'/mnt' + r'/nas\011tab', '/mnt' + '/nas\ttab'),
                               (r'/mnt' + r'/nas\012line', '/mnt' + '/nas\nline'),
                               (r'/mnt' + r'/nas\134slash', '/mnt' + '/nas\\slash')):
            with self.subTest(escaped=escaped), simulated_cache(plain + '/cache', ROOT_MOUNT + mount(escaped, root='/bind/root')) as calls:
                self.assert_bypassed(calls)
                calls.inspected.assert_not_called()

    def test_unicode_whitespace_is_literal_in_mountpoint(self):
        # mountinfo escapes ASCII whitespace, not these valid filename bytes.
        for separator in ('\u00a0', '\u0085', '\u2028', '\u2029', '\u2003'):
            path = '/mnt' + '/nas' + separator + 'data'
            with self.subTest(separator=repr(separator)), simulated_cache(path + '/cache', ROOT_MOUNT + mount(path)) as calls:
                self.assert_bypassed(calls)
                calls.inspected.assert_not_called()

    def test_mount_change_rechecked_for_existing_cache(self):
        def absent(path):
            raise FileNotFoundError(str(path))
        with simulated_cache('/local/cache', lstat=absent) as calls:
            self.assertEqual(pd.lookup(IDENT), DIGEST)
        with simulated_cache('/local/cache', ROOT_MOUNT + mount('/local')) as calls:
            self.assert_bypassed(calls)
            calls.inspected.assert_not_called()

    def test_relative_parent_traversal_and_ambiguous_root_are_rejected(self):
        for path in ('cache', '../cache', '/local/../mnt/shared/cache', '//mnt/shared/cache'):
            with self.subTest(path=path), simulated_cache(path) as calls:
                self.assert_bypassed(calls)
                calls.inspected.assert_not_called()

    def test_local_symlink_is_not_followed_or_resolved(self):
        def inspect(path):
            if str(path).startswith('/local/link/'):
                raise AssertionError('symlink descendant touched')
            mode = stat.S_IFLNK if str(path) == '/local/link' else stat.S_IFDIR
            return SimpleNamespace(st_mode=mode | 0o700)
        with simulated_cache('/local/link/cache', lstat=inspect) as calls:
            self.assert_bypassed(calls)
            self.assertIn('/local/link', [str(c.args[0]) for c in calls.inspected.call_args_list])
            self.assertNotIn('/local/link/cache', [str(c.args[0]) for c in calls.inspected.call_args_list])

    def test_permission_error_on_local_component_bypasses(self):
        with simulated_cache('/local/cache', lstat=lambda path: (_ for _ in ()).throw(PermissionError('denied'))) as calls:
            self.assert_bypassed(calls)

    def test_sqlite_leaf_symlinks_are_rejected(self):
        for suffix in ('', '-wal', '-shm', '-journal'):
            leaf = '/local/cache/digests.sqlite3' + suffix
            def inspect(path):
                value = str(path)
                mode = stat.S_IFLNK if value == leaf else stat.S_IFREG if 'digests.sqlite3' in value else stat.S_IFDIR
                return SimpleNamespace(st_mode=mode | 0o600)
            with self.subTest(suffix=suffix), simulated_cache('/local/cache', lstat=inspect) as calls:
                self.assert_bypassed(calls)

    def test_sqlite_leaf_network_mount_is_rejected_before_lstat(self):
        for suffix in ('', '-wal', '-shm', '-journal'):
            leaf = '/local/cache/digests.sqlite3' + suffix
            with self.subTest(suffix=suffix), simulated_cache('/local/cache', ROOT_MOUNT + mount(leaf)) as calls:
                self.assert_bypassed(calls)
                self.assertNotIn(leaf, [str(c.args[0]) for c in calls.inspected.call_args_list])

    def test_real_local_cache_is_lazily_created_and_reused(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {pd.ENV: str(Path(folder) / 'new/cache')}):
            pd.record(IDENT, DIGEST)
            self.assertEqual(pd.lookup(IDENT), DIGEST)
            self.assertTrue((Path(folder) / 'new/cache/digests.sqlite3').is_file())

    def test_network_cache_bypass_preserves_actual_file_hash_and_invalidation(self):
        with tempfile.TemporaryDirectory() as folder:
            asset = Path(folder) / 'asset.bin'
            asset.write_bytes(b'original input')
            # Source identity lookup is still required; only cache-path I/O is barred.
            real_resolve, real_stat = Path.resolve, Path.stat
            with simulated_cache('/mnt' + '/nas/cache', ROOT_MOUNT + mount('/mnt' + '/nas')) as calls, \
                    patch.object(Path, 'resolve', real_resolve), patch.object(Path, 'stat', real_stat), \
                    patch.object(pd, 'time_ns', return_value=2**63), \
                    patch.object(pd, 'lookup', wraps=pd.lookup) as lookup, \
                    patch.object(pd, '_linux_cache_is_local', wraps=pd._linux_cache_is_local) as guard:
                self.assertEqual(HashMemo().digest(asset), hashlib.sha256(b'original input').hexdigest())
                asset.write_bytes(b'changed input')
                self.assertEqual(HashMemo().digest(asset), hashlib.sha256(b'changed input').hexdigest())
                self.assertEqual(lookup.call_count, 2)
                identities = [call.args[0] for call in lookup.call_args_list]
                self.assertTrue(all(ident is not None for ident in identities))
                self.assertNotEqual(*identities)
                self.assertEqual(guard.call_count, 4)  # lookup + record for each hash
                calls.mkdir.assert_not_called()
                calls.connect.assert_not_called()

    def test_eight_threads_reuse_real_local_cache(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {pd.ENV: str(Path(folder) / 'cache')}):
            def roundtrip(index):
                ident = ('/asset-' + str(index), *IDENT[1:])
                expected = hashlib.sha256(str(index).encode()).hexdigest()
                pd.record(ident, expected)
                return pd.lookup(ident) == expected
            with ThreadPoolExecutor(max_workers=8) as pool:
                self.assertTrue(all(pool.map(roundtrip, range(32))))

    def test_non_linux_retains_existing_optional_cache_behavior(self):
        with simulated_cache('/local/cache', OSError('not Linux')) as calls, patch.object(sys, 'platform', 'darwin'):
            self.assertEqual(pd.lookup(IDENT), DIGEST)
            calls.opened.assert_not_called()
            calls.inspected.assert_not_called()
            calls.connect.assert_called_once()

    def test_cli_only_sets_environment_without_touching_network_cache(self):
        with patch.dict(os.environ, {'XDG_CACHE_HOME': '/mnt' + '/nas/cache'}, clear=True), \
                patch.object(Path, 'mkdir') as mkdir, \
                patch.object(Path, 'resolve') as resolve, \
                patch.object(os, 'lstat') as lstat:
            scene_workflow.configure_oss_defaults()
            self.assertEqual(os.environ[pd.ENV], '/mnt' + '/nas/cache/robohomegen/digest')
            mkdir.assert_not_called()
            resolve.assert_not_called()
            lstat.assert_not_called()


if __name__ == '__main__':
    unittest.main()
