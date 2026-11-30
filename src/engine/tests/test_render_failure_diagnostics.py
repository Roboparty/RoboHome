"""Preserve execution and source-integrity failures in the real receipt path."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_visibility_plan import load_runner, manifest


class RenderFailureDiagnosticsTests(unittest.TestCase):
    def run_fixture(self, *, timeout=False, mutate=False, unreadable=False):
        runner = load_runner()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scene, output = root/'scene', root/'output'
            scene.mkdir()
            source = manifest()
            source.pop('source_sha256')
            (scene/'composition_manifest.runtime.json').write_text(json.dumps(source))
            (scene/'house.blend').write_bytes(b'unchanged source blend')
            log = scene/'pinned.log'
            log.write_bytes(b'')

            def open_scene(**kwargs):
                if mutate:
                    log.write_text('external progress log changed during rendering')
                if timeout:
                    raise TimeoutError('render budget exhausted')

            native = SimpleNamespace(
                ops=SimpleNamespace(wm=SimpleNamespace(open_mainfile=open_scene)),
                app=SimpleNamespace(version_string='fixture'))
            args = runner.parse_args(['--scene', str(scene), '--output', str(output)])
            with ExitStack() as stack:
                stack.enter_context(patch.dict(sys.modules, {'bpy': native}))
                # Rendering is a native boundary; real source snapshots, exception
                # handling, visibility audit and receipt serialization still run.
                stack.enter_context(patch.object(runner, 'configure', return_value={}))
                stack.enter_context(patch.object(runner, 'assign_indices', return_value=({}, {})))
                stack.enter_context(patch.object(runner, 'assign_room_indices', return_value=({}, {})))
                stack.enter_context(patch.object(runner, 'camera_schedule', return_value=[]))
                if unreadable:
                    before = runner.snapshot(scene)
                    stack.enter_context(patch.object(runner, 'snapshot', side_effect=[
                        before, PermissionError('source snapshot unreadable')]))
                result = runner.run(args)
            saved = json.loads((output/runner.EVIDENCE_NAME).read_text())
            self.assertEqual(saved, result)
            self.assertEqual(result['source_sha256'], result.get('source_sha256_after',
                                                                  result['source_sha256']))
            return result

    def test_timeout_and_source_mutation_preserve_both_causes(self):
        result = self.run_fixture(timeout=True, mutate=True)
        self.assertEqual(result.get('execution_error'),
                         {'type': 'TimeoutError', 'message': 'render budget exhausted'})
        self.assertEqual(result.get('source_integrity_error'),
                         {'type': 'SourceIntegrityError', 'message': 'Source scene files changed'})
        self.assertEqual(result['error_type'], 'SourceIntegrityError')
        self.assertFalse(result['source_unchanged'])
        self.assertFalse(result['passed'])

    def test_timeout_without_mutation_has_only_execution_error(self):
        result = self.run_fixture(timeout=True)
        self.assertEqual(result.get('execution_error'),
                         {'type': 'TimeoutError', 'message': 'render budget exhausted'})
        self.assertNotIn('source_integrity_error', result)
        self.assertEqual(result['error_type'], 'TimeoutError')
        self.assertTrue(result['source_unchanged'])
        self.assertFalse(result['passed'])

    def test_source_mutation_without_execution_error_still_fails_integrity(self):
        result = self.run_fixture(mutate=True)
        self.assertNotIn('execution_error', result)
        self.assertEqual(result.get('source_integrity_error'),
                         {'type': 'SourceIntegrityError', 'message': 'Source scene files changed'})
        self.assertEqual(result['error_type'], 'SourceIntegrityError')
        self.assertTrue(result['render_completed'])
        self.assertFalse(result['source_unchanged'])
        self.assertFalse(result['passed'])

    def test_normal_completion_has_no_error_fields(self):
        result = self.run_fixture()
        self.assertNotIn('execution_error', result)
        self.assertNotIn('source_integrity_error', result)
        self.assertNotIn('error_type', result)
        self.assertTrue(result['source_unchanged'])
        self.assertTrue(result['render_completed'])
        # No synthetic pixels are furnished by the native mock.
        self.assertFalse(result['passed'])

    def test_final_source_read_error_keeps_execution_error_and_old_precedence(self):
        result = self.run_fixture(timeout=True, unreadable=True)
        self.assertEqual(result.get('execution_error'),
                         {'type': 'TimeoutError', 'message': 'render budget exhausted'})
        self.assertEqual(result.get('source_integrity_error'),
                         {'type': 'PermissionError', 'message': 'source snapshot unreadable'})
        self.assertEqual(result['error_type'], 'PermissionError')
        self.assertFalse(result['source_unchanged'])
        self.assertFalse(result['passed'])


if __name__ == '__main__':
    unittest.main()
