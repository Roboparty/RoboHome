
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import importlib.util
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest


class FrozenCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).with_name('preload_joint_layout.py')
        spec = importlib.util.spec_from_file_location('preload_helper', path)
        cls.helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.helper)

    def test_changed_bytes_rejected_even_with_same_size_and_mtime(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.json'
            path.write_text('{"value":1}')
            cache = self.helper.FrozenCache()
            self.assertEqual(cache.load(path), {'value': 1})
            stat = path.stat()
            path.write_text('{"value":2}')
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            with self.assertRaisesRegex(ValueError, 'Cached input changed'):
                cache.verify()
            with self.assertRaisesRegex(ValueError, 'Cached input changed'):
                cache.load(path)

    def test_failed_child_cannot_contaminate_next_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.json'
            path.write_text('{"poses":[]}')
            cache = self.helper.FrozenCache()
            cache.load(path)
            pid = os.fork()
            if pid == 0:
                cache.load(path)['poses'].append('failed assignment')
                os._exit(1)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 1)
            self.assertEqual(cache.load(path), {'poses': []})
            cache.verify()

    def test_loaded_code_change_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'consumer.py'
            path.write_text('VERSION = 1\n')
            before = {str(path): self.helper.digest(path)}
            self.helper.verify_code(before)
            path.write_text('VERSION = 2\n')
            with self.assertRaisesRegex(ValueError, 'Preloaded implementation changed'):
                self.helper.verify_code(before)

    def test_same_content_shares_decode_but_pins_each_path(self):
        with tempfile.TemporaryDirectory() as directory:
            a, b = (Path(directory) / name for name in ('a.json', 'b.json'))
            a.write_text('{"shared":true}')
            b.write_text(a.read_text())
            cache = self.helper.FrozenCache()
            self.assertIs(cache.load(a), cache.load(b))
            b.unlink()
            with self.assertRaises((ValueError, FileNotFoundError)):
                cache.verify()

    def test_failed_submission_preserves_existing_result(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / 'runs/prior_failure'
            output.mkdir(parents=True)
            result = output / 'result.json'
            result.write_text('{"passed":false,"prior":"retain exactly"}')
            before = result.read_bytes()
            helper = SimpleNamespace(save=lambda path, value: path.write_text(json.dumps(value)))
            connection = SimpleNamespace(sendall=lambda data: None)
            state = self.helper.FrozenCache(), {}, helper, {}, {}
            old_root = self.helper.ROOT
            self.helper.ROOT = root
            try:
                self.helper.run_child(connection, {'case': str(root), 'output': str(output)}, state, ())
            finally:
                self.helper.ROOT = old_root
            self.assertEqual(result.read_bytes(), before)

    def test_runtime_geometry_refs_retained_without_mutating_original_request(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            surfaces = root / 'surfaces.json'
            surfaces.write_text(json.dumps({'schema': 'rhg.prepared_support_surfaces.v1',
                'sources': [{'path': _fixture_path('sealed/surface.json'), 'sha256': 'abc'}]}))
            floor = root / 'floor.json'
            floor.write_text('{"schema":"retained floor index"}')
            original = {'support_surface_feedback': []}
            effective = self.helper.geometry_request(self.helper.FrozenCache(), original,
                {'prepared_support_surfaces': str(surfaces),
                 'prepared_floor_body_geometry': str(floor)})
            self.assertEqual(original, {'support_surface_feedback': []})
            self.assertEqual(effective['support_surface_feedback'],
                [{'path': _fixture_path('sealed/surface.json'), 'sha256': 'abc'}])
            self.assertEqual(effective['floor_body_geometry_index'],
                {'path': str(floor), 'sha256': self.helper.digest(floor)})

    def test_observer_preserves_native_verification_arguments_and_return(self):
        calls, events, result = [], [], object()

        class Reader:
            used = {'native': 'state'}

            def consume(self, *args, **kwargs):
                calls.append((args, kwargs))
                return result

        observed = self.helper.ObservedReader(Reader(), events.append)
        self.assertIs(observed.consume('candidate', verify_files=False), result)
        self.assertEqual(events, [])
        self.assertIs(observed.consume('selected', verify_files=True), result)
        self.assertEqual(events, ['selected_attribute_verification_started'])
        self.assertEqual(calls, [(('candidate',), {'verify_files': False}),
                                 (('selected',), {'verify_files': True})])
        self.assertEqual(observed.used, {'native': 'state'})


if __name__ == '__main__':
    unittest.main()
