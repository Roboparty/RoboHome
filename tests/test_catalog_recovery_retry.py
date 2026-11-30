"""Focused recovery checks: output-directory churn, bounded reload, integrity."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

ROOT = (Path(__file__).resolve().parents[1] / 'src')
sys.path[:0] = [str(ROOT), str(ROOT/'engine/source/scripts/internal/scene_generation/real_assets')]
import selection_session_cache as cache
from task_asset_selection import prepared_catalog


class CatalogRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.input = self.root/'input.txt'
        self.input.write_text('initial')
        self.runtime = {'input_file': str(self.input)}
        self.session = cache.SelectionSession()

    def test_output_directory_creation_is_not_an_input_change(self):
        for field in ('artifact_cache_root', 'generation_case_root'):
            with self.subTest(field=field):
                output = self.root/field
                calls = []
                def load(runtime):
                    calls.append(True)
                    output.mkdir()
                    (output/'new.json').write_text('{}')
                    return {'value': self.input.read_text()}
                runtime = dict(self.runtime, **{field: str(output)})
                self.assertEqual(self.session.prepared_catalog(runtime, load), {'value': 'initial'})
                self.assertEqual(self.session.prepared_catalog(runtime, load), {'value': 'initial'})
                self.assertEqual(len(calls), 1)

    def test_changed_file_under_output_root_still_invalidates(self):
        runtime = {'artifact_cache_root': str(self.root), 'prepared_manifest': str(self.input)}
        calls = []
        def load(rt):
            calls.append(True)
            return self.input.read_text()
        self.assertEqual(self.session.prepared_catalog(runtime, load), 'initial')
        self.input.write_text('replacement')
        self.assertEqual(self.session.prepared_catalog(runtime, load), 'replacement')
        self.assertEqual(len(calls), 2)

    def test_one_transient_input_change_reloads_and_records_path(self):
        calls = []
        def load(rt):
            value = self.input.read_text()
            calls.append(value)
            if len(calls) == 1:
                self.input.write_text('stable-new')
            return value
        self.assertEqual(self.session.prepared_catalog(self.runtime, load), 'stable-new')
        self.assertEqual(calls, ['initial', 'stable-new'])
        stat = self.session.stats['prepared_catalog']
        self.assertEqual(stat['input_change_retries'], 1)
        self.assertIn(str(self.input), [row['path'] for row in stat['last_input_changes']])

    def test_repeat_change_fails_after_two_calls_and_does_not_cache(self):
        calls = []
        def load(rt):
            calls.append(True)
            self.input.write_text('changing-' + 'x'*len(calls))
            return len(calls)
        with self.assertRaises(cache.SelectionInputChanged) as caught:
            self.session.prepared_catalog(self.runtime, load)
        self.assertEqual(len(calls), 2)
        self.assertEqual(caught.exception.changes[0]['path'], str(self.input))
        self.assertNotIn('prepared_catalog', self.session._entries)

    def test_bind_is_not_repeated(self):
        calls = []
        def load(rt, request):
            calls.append(True)
            self.input.write_text('changed-content-longer')
            return {}
        with self.assertRaises(cache.SelectionInputChanged):
            self.session.bind(self.runtime, {}, load)
        self.assertEqual(len(calls), 1)

    def test_unknown_directory_remains_tracked(self):
        directory = self.root/'unknown'
        directory.mkdir()
        def load(rt, request):
            (directory/'new').write_text('x')
            import os
            stamp = directory.stat()
            os.utime(directory, ns=(stamp.st_atime_ns, stamp.st_mtime_ns+1000000000))
            return {}
        with self.assertRaises(cache.SelectionInputChanged):
            self.session.bind({'unknown_input': str(directory)}, {}, load)

    def test_native_receipt_mismatch_after_transient_change_still_fails(self):
        import hashlib
        pool = self.root/'pool.sqlite3'
        with sqlite3.connect(pool) as db:
            db.execute('CREATE TABLE candidates(candidate_json TEXT, support_json TEXT)')
        receipt = pool.with_suffix('.receipt.json')
        receipt.write_text(json.dumps({'schema': 'rhg.prepared_asset_pool.v2',
                                      'sha256': hashlib.sha256(pool.read_bytes()).hexdigest()}))
        runtime = {'prepared_asset_pool': str(pool)}
        calls = []
        def load(rt):
            calls.append(True)
            value = prepared_catalog(rt)
            if len(calls) == 1:
                with sqlite3.connect(pool) as db:
                    db.execute('CREATE TABLE changed(x)')
            return value
        with self.assertRaisesRegex(ValueError, 'integrity mismatch'):
            self.session.prepared_catalog(runtime, load)
        self.assertEqual(len(calls), 2)
        self.assertNotIn('prepared_catalog', self.session._entries)


if __name__ == '__main__':
    unittest.main()
