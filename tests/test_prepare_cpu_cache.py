"""CPU optimizations retain session stamps, invalidation, and ownership."""
import copy
import errno
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import selection_session_cache as cache


def legacy_stamp(path):
    path = Path(path)
    try:
        stat = path.stat()
        return (str(path.resolve()), stat.st_dev, stat.st_ino,
                stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except FileNotFoundError:
        return (str(path.absolute()), 'missing')


def legacy_snapshot(paths):
    return tuple((path, legacy_stamp(path))
                 for path in sorted(set(map(str, paths))))


class PrepareCPUSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source.json'
        self.source.write_text('{}')

    def assertSnapshotEqual(self, paths):
        expected = legacy_snapshot(paths)
        # Exercise both supported interpreter branches even on Python 3.9.
        for version in ((3, 9), (3, 10)):
            with self.subTest(version=version), patch.object(cache.sys, 'version_info', version):
                self.assertEqual(cache._snapshot(iter(paths)), expected)

    def test_snapshot_matches_legacy_for_duplicates_order_and_missing(self):
        missing = self.root / 'missing.json'
        paths = [missing, self.source, str(self.source), self.root,
                 Path(os.path.relpath(self.source)),
                 Path(os.path.relpath(self.root / '..' / self.root.name / 'missing.json'))]
        self.assertSnapshotEqual(paths)
        self.assertSnapshotEqual([])

    def test_snapshot_matches_legacy_for_symlinks_and_dotdot(self):
        directory = self.root / 'directory'
        directory.mkdir()
        linked = self.root / 'linked'
        linked.symlink_to('directory', target_is_directory=True)
        leaf = self.root / 'leaf.json'
        leaf.symlink_to('source.json')
        dangling = self.root / 'dangling.json'
        dangling.symlink_to('absent.json')
        self.assertSnapshotEqual([leaf, dangling, linked, linked / '..' / 'source.json',
                                  linked / '..' / 'missing.json', str(self.source) + '/'])

    def test_each_snapshot_checks_current_file_state(self):
        before = cache._snapshot([self.source])
        self.source.write_text('[]')
        stat = self.source.stat()
        os.utime(self.source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
        changed = cache._snapshot([self.source])
        self.assertNotEqual(before, changed)
        self.assertSnapshotEqual([self.source])
        self.source.unlink()
        self.assertSnapshotEqual([self.source])
        self.assertNotEqual(changed, cache._snapshot([self.source]))
        self.source.write_text('[]')
        self.assertSnapshotEqual([self.source])

    def test_symlink_retarget_changes_canonical_path_even_for_same_inode(self):
        other = self.root / 'other.json'
        os.link(self.source, other)
        linked = self.root / 'linked.json'
        linked.symlink_to(self.source.name)
        for version in ((3, 9), (3, 10)):
            with self.subTest(version=version), patch.object(cache.sys, 'version_info', version):
                before = cache._snapshot([linked])
                linked.unlink()
                linked.symlink_to(other.name)
                after = cache._snapshot([linked])
                self.assertEqual(before[0][1][1:], after[0][1][1:])
                self.assertNotEqual(before, after)
                self.assertEqual(after, legacy_snapshot([linked]))
                linked.unlink()
                linked.symlink_to(self.source.name)

    def test_permission_errors_propagate(self):
        with patch.object(Path, 'stat', side_effect=PermissionError(errno.EACCES, 'denied')):
            with self.assertRaises(PermissionError):
                cache._snapshot([self.source])

    def test_symlink_loop_keeps_original_os_error(self):
        loop = self.root / 'loop'
        loop.symlink_to('loop')
        for snapshot in (legacy_snapshot, cache._snapshot):
            with self.subTest(snapshot=snapshot.__name__), self.assertRaises(OSError) as caught:
                snapshot([loop])
            self.assertEqual(caught.exception.errno, errno.ELOOP)

    def test_python310_snapshot_stats_each_unique_leaf_only_once(self):
        real_stat = Path.stat
        real_resolve = Path.resolve
        calls = []

        def counted_stat(path, *args, **kwargs):
            calls.append(str(path))
            return real_stat(path, *args, **kwargs)

        def python310_resolve(path, *args, **kwargs):
            # Python 3.10 resolve also stats its resolved result. Model that
            # extra syscall while this test itself can run under Python 3.9.
            result = real_resolve(path, *args, **kwargs)
            result.stat()
            return result

        expected = legacy_snapshot([self.source])
        with patch.object(cache.sys, 'version_info', (3, 10)), \
                patch.object(Path, 'resolve', python310_resolve), \
                patch.object(Path, 'stat', counted_stat):
            self.assertEqual(cache._snapshot([self.source, str(self.source)]), expected)
        self.assertEqual(len(calls), 1)


class PrepareCPUSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source.json'
        self.source.write_text('{}')
        self.runtime = {'source_path': str(self.source)}
        self.session = cache.SelectionSession()
        self.native = patch.object(cache, '_native_paths', return_value=())
        self.native.start()
        self.addCleanup(self.native.stop)

    def test_miss_reuses_failed_hit_snapshot_and_retains_final_check(self):
        loads = []

        def loader(runtime, request):
            loads.append(self.source.read_text())
            return {'data': loads[-1]}

        self.session.bind(self.runtime, {}, loader)
        self.source.write_text('{"changed":true}')
        with patch.object(cache, '_snapshot', wraps=cache._snapshot) as snapshots:
            result = self.session.bind(self.runtime, {}, loader)
        self.assertEqual(result, {'data': '{"changed":true}'})
        self.assertEqual(loads, ['{}', '{"changed":true}'])
        # A mismatch supplies the before snapshot; after-load and final
        # dependency snapshots still run independently.
        self.assertEqual(snapshots.call_count, 3)

    def test_change_during_native_load_still_rejects_result(self):
        def loader(runtime, request):
            self.source.write_text('{"changed":true}')
            return {'value': 1}

        with self.assertRaises(cache.SelectionInputChanged):
            self.session.bind(self.runtime, {}, loader)
        self.assertNotIn('bind', self.session._entries)

    def test_final_snapshot_includes_dependencies_discovered_from_catalog(self):
        discovered = self.root / 'late.json'
        discovered.write_text('{}')
        calls = []

        def loader(runtime):
            calls.append(1)
            return {'candidate': {'path': str(discovered), 'value': discovered.read_text()}}

        first = self.session.prepared_catalog(self.runtime, loader)
        self.assertIn(str(discovered), self.session._entries['prepared_catalog']['dependencies'])
        discovered.write_text('{"changed":true}')
        second = self.session.prepared_catalog(self.runtime, loader)
        self.assertNotEqual(first, second)
        self.assertEqual(len(calls), 2)

    def test_cache_loader_and_caller_keep_independent_mutable_values(self):
        shared = {'values': [1]}
        produced = {'left': shared, 'right': shared}
        produced['cycle'] = produced
        request = {'nested': [1]}
        original_request = copy.deepcopy(request)

        def loader(runtime, copied_request):
            copied_request['nested'].append(2)
            return produced

        first = self.session.bind(self.runtime, request, loader)
        first['left']['values'].append(2)
        produced['left']['values'].append(3)
        second = self.session.bind(self.runtime, request, loader)
        self.assertEqual(second['left']['values'], [1])
        self.assertEqual(first['left']['values'], [1, 2])
        self.assertEqual(produced['left']['values'], [1, 3])
        self.assertIs(first['left'], first['right'])
        self.assertIs(second['left'], second['right'])
        self.assertIs(first['cycle'], first)
        self.assertIs(second['cycle'], second)
        self.assertEqual(request, original_request)

    def test_loader_error_runs_native_once_and_stays_observable(self):
        calls = []

        def loader(runtime, request):
            calls.append(1)
            raise FileNotFoundError('native missing input')

        with self.assertRaisesRegex(FileNotFoundError, 'native missing input'):
            self.session.bind(self.runtime, {}, loader)
        self.assertEqual(calls, [1])


if __name__ == '__main__':
    unittest.main()
