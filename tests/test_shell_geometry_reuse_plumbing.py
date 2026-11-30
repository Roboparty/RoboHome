"""Same-case shell probe integration, using temporary files and a fake Blender stage."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_shell_geometry_reuse import make_baseline, probe_output
import shell_geometry_reuse as reuse
import stable_pipeline as pipeline
from stage_checkpoint import HashMemo, atomic_json

ROOT = (Path(__file__).resolve().parents[1] / 'src')
spec = importlib.util.spec_from_file_location('shell_reuse_server', ROOT / 'engine/real_test/run_server_house.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class PlumbingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.case = self.root / 'case'
        self.baseline = make_baseline(self.case / 'baseline', entities=[])
        self.scene = self.case / 'attempt_01/generated/scene'
        self.config = dict(cache_root=str(self.case / 'attempt_01/cache'), blender='fake-blender', threads=1)
        self.memo = HashMemo()
        self.row = {'stages': []}
        self.env = {}
        def probe(name, command, scene, inputs, outputs, stages):
            self.assertEqual(command[0], 'fake-blender')
            atomic_json(outputs[0], probe_output(self.baseline, self.memo))
            return dict(name=name, passed=True, status='executed')
        self.run_stage = Mock(side_effect=probe)

    def run_probe(self):
        return pipeline.read_frozen_shell_geometry(self.config, '5.2.1', self.baseline,
            self.scene, {'original': 'baseline'}, self.memo, self.run_stage, object(), self.row, self.env)

    def test_miss_runs_probe_and_stores_then_hit_skips_blender(self):
        self.run_probe()
        self.run_stage.assert_called_once()
        out = self.scene / 'shell_geometry_input.json'
        expected = out.read_bytes()
        self.assertEqual(len(list((Path(self.config['cache_root']) / reuse.REUSE_DIR_NAME).glob('*.json'))), 1)
        self.run_stage.reset_mock()
        out.unlink()
        self.run_probe()
        self.run_stage.assert_not_called()
        self.assertEqual(out.read_bytes(), expected)
        self.assertEqual(self.row['stages'][-1]['status'], 'reused_same_case')
        self.assertGreaterEqual(self.row['stages'][-1]['elapsed_s'], 0)
        self.assertEqual(self.env['RHG_WINDOW_GEOMETRY'], str(out))

    def test_empty_cache_runs_original_probe(self):
        (Path(self.config['cache_root']) / reuse.REUSE_DIR_NAME).mkdir(parents=True)
        self.run_probe()
        self.run_stage.assert_called_once()
        self.assertEqual(self.row['stages'][-1]['status'], 'executed')

    def test_retry_uses_feedback_attempt_cache(self):
        import layout_recovery
        previous = self.case / 'previous'
        previous.mkdir()
        attempt = self.case / 'execution/chain/round_00/attempt_01'
        warm = attempt / 'cache' / reuse.REUSE_DIR_NAME
        warm.mkdir(parents=True)
        for name in ('source_request.json', 'desired_scene_spec.json', 'runtime-prep.json',
                     'robot_task_intent.json', 'deferred_requirements.json', 'input_provenance.json'):
            atomic_json(self.case / name, {})
        atomic_json(previous / 'runtime.json', dict(seed=1))
        atomic_json(previous / 'dynamic_selection.json', dict(case_id='case', request_fingerprint='request'))
        atomic_json(previous / 'furnishing_fulfillment.json', {})
        class StopAfterRuntimeCapture(Exception):
            pass
        def capture(runtime, *args, **kwargs):
            self.assertEqual(runtime['same_case_shell_geometry_cache'], str(warm))
            self.assertEqual(runtime['generation_case_root'], str(self.case))
            raise StopAfterRuntimeCapture()
        with patch('dynamic_selection.prepare_dynamic_domains', side_effect=capture) as prepare:
            with self.assertRaises(StopAfterRuntimeCapture):
                layout_recovery._prepare_retry(self.case, previous, self.case / 'retry',
                    dict(status='retry_same_style_function_pool'), dict(attempt=str(attempt)), ROOT / 'engine')
        prepare.assert_called_once()

    def test_store_conflict_fails(self):
        with patch.object(reuse, 'store', side_effect=ValueError('shell readback not reproducible')):
            with self.assertRaisesRegex(ValueError, 'not reproducible'):
                self.run_probe()
        self.assertNotIn('RHG_WINDOW_GEOMETRY', self.env)

    def test_no_cache_root_keeps_original_stage(self):
        del self.config['cache_root']
        with patch.object(reuse, 'reuse_key') as key, patch.object(reuse, 'store') as store:
            self.run_probe()
        key.assert_not_called()
        store.assert_not_called()
        self.run_stage.assert_called_once()
        inputs = self.run_stage.call_args.args[3]
        self.assertEqual(set(inputs), {'baseline', 'code', 'door_design_policy', 'door_leaf_fallback_policy'})

    def test_failed_probe_is_not_stored(self):
        self.run_stage.side_effect = None
        self.run_stage.return_value = dict(passed=False)
        with patch.object(reuse, 'store') as store:
            with self.assertRaisesRegex(RuntimeError, 'frozen_shell_geometry_readback_failed'):
                self.run_probe()
        store.assert_not_called()

    def test_seed_carries_entry_to_next_attempt_and_adapter_strips_key(self):
        self.run_probe()
        warm = Path(self.config['cache_root']) / reuse.REUSE_DIR_NAME
        runtime = dict(self.config, cache_root=str(self.case / 'attempt_02/cache'),
            generation_case_root=str(self.case), same_case_shell_geometry_cache=str(warm))
        server.seed_shell_geometry_reuse(runtime)
        entry = next(warm.glob('*.json'))
        self.assertEqual(entry.read_bytes(), (Path(runtime['cache_root']) / reuse.REUSE_DIR_NAME / entry.name).read_bytes())
        runtime_path = self.case / 'runtime.json'
        atomic_json(runtime_path, runtime)
        native, _ = server.prepare_native_runtime(runtime_path, runtime, self.case / 'attempt_02', server.digest(runtime_path))
        self.assertNotIn('same_case_shell_geometry_cache', json.loads(native.read_text()))
        self.config = runtime
        self.baseline = make_baseline(self.case / 'baseline2', entities=[{'asset_id': 'changed'}])
        self.scene = self.case / 'attempt_02/generated/scene'
        self.run_stage.reset_mock()
        self.run_probe()
        self.run_stage.assert_not_called()
        expected = self.root / 'fresh.json'
        atomic_json(expected, probe_output(self.baseline, self.memo))
        self.assertEqual(expected.read_bytes(), (self.scene / 'shell_geometry_input.json').read_bytes())

    def test_seed_rejects_outside_case_and_symlink_entries(self):
        warm = self.case / 'attempt_01/cache' / reuse.REUSE_DIR_NAME
        warm.mkdir(parents=True)
        outside = self.root / 'outside'
        outside.mkdir()
        runtime = dict(cache_root=str(self.case / 'attempt_02/cache'), generation_case_root=str(self.case),
                       same_case_shell_geometry_cache=str(warm))
        for changes in ({'same_case_shell_geometry_cache': str(outside)}, {'cache_root': str(outside)},
                        {'generation_case_root': None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                server.seed_shell_geometry_reuse(dict(runtime, **changes))
        (outside / 'entry.json').write_text('{}')
        (warm / 'entry.json').symlink_to(outside / 'entry.json')
        with self.assertRaises(ValueError):
            server.seed_shell_geometry_reuse(runtime)


if __name__ == '__main__':
    unittest.main()
