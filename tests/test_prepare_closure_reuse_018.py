"""Task 018: closure consumer reuse preserves validation and runtime updates."""
import copy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
CODE = ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(ROOT), str(CODE)]
import native_layout_cache_extension as target
import floor_body_geometry
import layout_surface_feedback


class ClosureConsumerReuseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        environment = patch.dict('os.environ')
        environment.start()
        self.addCleanup(environment.stop)
        for name in ('RHG_LAYOUT_CLOSURE_MEMO', 'RHG_LAYOUT_CLOSURE_REUSE_CONSUMERS'):
            target.os.environ.pop(name, None)
        self.runtime = dict(native_source_root=str(ROOT / 'engine/source'),
                            layout_surface_role_precheck=False)
        for name, value in (
                ('prepared_asset_pool', {}),
                ('prepared_support_surfaces', dict(schema='rhg.prepared_support_surfaces.v1', sources=[])),
                ('prepared_floor_body_geometry', dict(schema='rhg.floor_body_mesh_index.v1', sources=[]))):
            path = self.root / (name + '.json')
            path.write_text(json.dumps(value))
            self.runtime[name] = str(path)
        Path(self.runtime['prepared_asset_pool']).with_suffix('.receipt.json').write_text('{}')
        self.candidate = dict(asset_id='asset', pool_candidate_key='k',
                              canonical_transform={}, dimensions_m=[1, 1, 1])
        self.rows = [('k', 'asset', json.dumps(self.candidate), '{}', '{}')]
        self.request = dict(furniture=[dict(entity_id='e', asset_id='asset')],
                            entities=[dict(entity_id='e')])
        self.floor = {'k': dict(identity=target._identity(self.candidate),
                                triangles_xyz_m=[[[0, 0, 0], [1, 0, 0], [0, 1, 0]]])}
        self.surfaces = {}
        native = SimpleNamespace(root=ROOT / 'engine/source', code=CODE, validate_row=Mock())
        for name, value in (('_native_context', native), ('_checked_pool', {}), ('_rows', self.rows)):
            mocked = patch.object(target, name, return_value=value)
            mocked.start()
            self.addCleanup(mocked.stop)
        self.number = 0

    def ensure(self, runtime=None, consumer_records=None):
        self.number += 1
        output = self.root / str(self.number)
        output.mkdir()
        records = (self.surfaces, self.floor) if consumer_records is None else consumer_records
        attached = []
        real_attach = floor_body_geometry.attach

        def attach(candidate, floor):
            result = real_attach(candidate, floor)
            attached.append(copy.deepcopy(result))
            return result

        with patch.object(target, '_consumer_records', return_value=records) as consumer, \
             patch.object(floor_body_geometry, 'attach', side_effect=attach):
            report = target._ensure(self.runtime if runtime is None else runtime, self.request, output)
        return report, consumer, attached

    def test_default_reuses_consumers_and_matches_disabled_result(self):
        original = copy.deepcopy((self.runtime, self.request, self.surfaces, self.floor))
        disabled, consumer, attached_disabled = self.ensure(
            dict(self.runtime, layout_closure_reuse_consumers=False))
        self.assertEqual(consumer.call_count, 2)
        self.assertIs(consumer.call_args_list[0].kwargs['parsed_cache'],
                      consumer.call_args_list[1].kwargs['parsed_cache'])
        enabled, consumer, attached_enabled = self.ensure()
        self.assertEqual(consumer.call_count, 1)
        self.assertEqual(enabled, disabled)
        self.assertEqual(attached_enabled, attached_disabled)
        self.assertEqual((self.runtime, self.request, self.surfaces, self.floor), original)

    def test_surface_and_obstacle_attachments_match_disabled_result(self):
        self.request['entities'].append(dict(entity_id='child', support_mode='surface',
                                             supported_by_entity_id='e'))
        self.surfaces['k'] = dict(identity=target._identity(self.candidate), upward_planes=[],
                                   triangles_xyz_m=self.floor['k']['triangles_xyz_m'])
        self.floor['k']['_support_obstacles'] = dict(identity=target._identity(self.candidate))
        path = Path(self.runtime['prepared_floor_body_geometry'])
        path.write_text(json.dumps(dict(schema='rhg.floor_body_mesh_index.v2', sources=[],
                                       support_obstacle_sources=[])))
        disabled, consumer, attached_disabled = self.ensure(
            dict(self.runtime, layout_closure_reuse_consumers=False))
        self.assertEqual(consumer.call_count, 2)
        enabled, consumer, attached_enabled = self.ensure()
        self.assertEqual(consumer.call_count, 1)
        self.assertEqual(enabled, disabled)
        self.assertEqual(attached_enabled, attached_disabled)
        self.assertIn('_surface_feedback', attached_enabled[0])
        self.assertIn('_support_obstacles', attached_enabled[0])
        self.assertEqual(enabled['native_consumer_closure']['support_obstacle_records'], 1)

    def test_updates_always_reload_effective_consumers(self):
        asset = self.root / 'asset.glb'
        asset.write_bytes(b'fixture')
        self.candidate.update(canonical_path=str(asset), runtime_path=str(asset),
                              asset_sha256=target._sha(asset), runtime_sha256=target._sha(asset))
        self.rows[0] = ('k', 'asset', json.dumps(self.candidate), '{}', '{}')
        self.floor['k']['identity'] = target._identity(self.candidate)
        new_index = self.root / 'new-floor.json'
        new_index.write_text(Path(self.runtime['prepared_floor_body_geometry']).read_text())
        updates = dict(prepared_floor_body_geometry=str(new_index))
        reports = []
        for enabled in (False, True):
            runtime = dict(self.runtime, layout_closure_reuse_consumers=enabled)
            self.number += 1
            output = self.root / str(self.number)
            output.mkdir()
            with patch.object(target, '_produce_evidence_with_retries', return_value=updates) as produce, \
                 patch.object(target, '_consumer_records', side_effect=[({}, {}), ({}, self.floor)]) as consumer:
                reports.append(target._ensure(runtime, self.request, output))
            produce.assert_called_once()
            self.assertEqual(consumer.call_count, 2)
            self.assertEqual(consumer.call_args_list[0].args[0], runtime)
            self.assertEqual(consumer.call_args_list[1].args[0], dict(runtime, **updates))
            self.assertIs(consumer.call_args_list[0].kwargs['parsed_cache'],
                          consumer.call_args_list[1].kwargs['parsed_cache'])
        self.assertEqual(reports[0], reports[1])
        self.assertEqual(reports[1]['runtime_updates'], updates)

    def test_reuse_still_rejects_identity_errors(self):
        self.floor['k']['identity'] = dict(asset_id='other')
        for enabled in (False, True):
            with self.subTest(enabled=enabled), self.assertRaisesRegex(ValueError, 'cache_identity_changed: k'):
                self.ensure(dict(self.runtime, layout_closure_reuse_consumers=enabled))

    def test_reuse_still_runs_attachment_validation(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled), \
                 patch.object(layout_surface_feedback, 'attach', side_effect=ValueError('attach-failed')), \
                 self.assertRaisesRegex(ValueError, 'attach-failed'):
                self.ensure(dict(self.runtime, layout_closure_reuse_consumers=enabled))

    def test_reuse_still_checks_input_snapshot(self):
        original_write = target._write
        for enabled in (False, True):
            def write(path, value):
                original_write(path, value)
                if path.name == 'plan.json':
                    with Path(self.runtime['prepared_asset_pool']).open('a') as stream:
                        stream.write(' ')

            with self.subTest(enabled=enabled), patch.object(target, '_write', side_effect=write), \
                 self.assertRaisesRegex(ValueError, 'input_changed_during_probe'):
                self.ensure(dict(self.runtime, layout_closure_reuse_consumers=enabled))

    def test_reuse_environment_can_disable_and_runtime_bool_has_priority(self):
        with patch.dict('os.environ', RHG_LAYOUT_CLOSURE_REUSE_CONSUMERS='0'):
            disabled, consumer, _ = self.ensure()
            self.assertEqual(consumer.call_count, 2)
            enabled, consumer, _ = self.ensure(dict(self.runtime, layout_closure_reuse_consumers=True))
            self.assertEqual(consumer.call_count, 1)
            self.assertEqual(enabled, disabled)
        with patch.dict('os.environ', RHG_LAYOUT_CLOSURE_REUSE_CONSUMERS='1'):
            _, consumer, _ = self.ensure(dict(self.runtime, layout_closure_reuse_consumers=False))
            self.assertEqual(consumer.call_count, 2)

    def test_memo_defaults_on_and_explicit_false_disables_reads_and_writes(self):
        runtime = dict(self.runtime, artifact_cache_root=str(self.root / 'cache'))
        self.assertEqual(target._closure_memo_dir(runtime), self.root / 'cache/layout_closure_memo/v1')
        disabled = dict(runtime, layout_closure_memo=False)
        self.assertIsNone(target._closure_memo_dir(disabled))
        first, consumer, _ = self.ensure(runtime)
        self.assertEqual(first['closure_memo'], dict(hit=False, recorded=1))
        self.assertEqual(consumer.call_count, 1)
        hit, consumer, attached = self.ensure(runtime)
        self.assertTrue(hit['closure_memo']['hit'])
        consumer.assert_not_called()
        self.assertEqual(attached, [])
        with patch.object(target, '_load_verdicts') as load, \
             patch.object(target, '_record_verdicts') as record:
            plain, consumer, _ = self.ensure(disabled)
        load.assert_not_called()
        record.assert_not_called()
        self.assertEqual(plain['closure_memo'], dict(hit=False, recorded=0))
        self.assertEqual(consumer.call_count, 1)
        for field in ('passed', 'status', 'runtime_updates', 'native_consumer_closure'):
            self.assertEqual(first[field], hit[field])
            self.assertEqual(first[field], plain[field])

    def test_memo_environment_can_disable_and_runtime_bool_has_priority(self):
        runtime = dict(self.runtime, artifact_cache_root=str(self.root / 'cache'))
        expected = self.root / 'cache/layout_closure_memo/v1'
        for value in ('0', 'false', 'OFF', 'no'):
            with self.subTest(value=value), patch.dict('os.environ', RHG_LAYOUT_CLOSURE_MEMO=value):
                self.assertIsNone(target._closure_memo_dir(runtime))
                self.assertEqual(target._closure_memo_dir(dict(runtime, layout_closure_memo=True)), expected)
        with patch.dict('os.environ', RHG_LAYOUT_CLOSURE_MEMO='1'):
            self.assertEqual(target._closure_memo_dir(runtime), expected)
            self.assertIsNone(target._closure_memo_dir(dict(runtime, layout_closure_memo=False)))


if __name__ == '__main__':
    unittest.main()
