"""Local closure memo integration fixtures; no Blender or server files."""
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
sys.path.insert(0, str(CODE))
import native_layout_cache_extension as target


class ClosureMemoIntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runtime = dict(native_source_root=str(ROOT / 'engine/source'),
                            artifact_cache_root=str(self.root / 'cache'))
        for name, value in [('prepared_asset_pool', {}),
                            ('prepared_support_surfaces', dict(schema='rhg.prepared_support_surfaces.v1', sources=[])),
                            ('prepared_floor_body_geometry', dict(schema='rhg.floor_body_mesh_index.v1', sources=[]))]:
            path = self.root / (name + '.json')
            path.write_text(json.dumps(value))
            self.runtime[name] = str(path)
        Path(self.runtime['prepared_asset_pool']).with_suffix('.receipt.json').write_text('{}')
        self.candidate = dict(asset_id='asset', pool_candidate_key='k', canonical_transform={})
        self.rows = [('k', 'asset', json.dumps(self.candidate), '{}', '{}')]
        self.request = dict(furniture=[dict(entity_id='e', asset_id='asset')], entities=[dict(entity_id='e')])
        self.records = {'k': dict(identity=target._identity(self.candidate), triangles_xyz_m=[[[0, 0, 0]] * 3])}
        self.native = SimpleNamespace(root=ROOT / 'engine/source', code=CODE, validate_row=Mock())
        for name, value in [('_native_context', self.native), ('_checked_pool', {}), ('_rows', self.rows)]:
            p = patch.object(target, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.number = 0

    def run_ensure(self):
        self.number += 1
        output = self.root / str(self.number)
        output.mkdir()
        with patch.object(target, '_consumer_records', return_value=({}, self.records)) as consumer:
            report = target._ensure(self.runtime, self.request, output)
        return report, consumer

    def test_first_miss_records_then_second_hit_preserves_result(self):
        first, consumer = self.run_ensure()
        self.assertEqual(first['closure_memo'], dict(hit=False, recorded=1))
        self.assertEqual(consumer.call_count, 1)
        second, consumer = self.run_ensure()
        consumer.assert_not_called()
        self.assertTrue(second['closure_memo']['hit'])
        for key in ('passed', 'status', 'runtime_updates', 'native_consumer_closure'):
            self.assertEqual(first[key], second[key])
        self.assertEqual(json.loads((self.root / '2/plan.json').read_text())['missing'], {})

    def test_changed_input_hash_misses(self):
        self.run_ensure()
        with Path(self.runtime['prepared_support_surfaces']).open('a') as stream:
            stream.write(' ')
        report, consumer = self.run_ensure()
        self.assertFalse(report['closure_memo']['hit'])
        self.assertEqual(consumer.call_count, 1)

    def test_unrecorded_candidate_misses(self):
        self.run_ensure()
        candidate = dict(self.candidate, pool_candidate_key='other')
        self.rows.append(('other', 'asset', json.dumps(candidate), '{}', '{}'))
        self.records['other'] = copy.deepcopy(self.records['k'])
        report, consumer = self.run_ensure()
        self.assertEqual(report['closure_memo'], dict(hit=False, recorded=2))
        self.assertEqual(consumer.call_count, 1)

    def test_memo_errors_fall_back(self):
        with patch.object(target, '_load_verdicts', side_effect=OSError('read')), \
             patch.object(target, '_record_verdicts', side_effect=OSError('write')):
            report, consumer = self.run_ensure()
        self.assertTrue(report['passed'])
        self.assertFalse(report['closure_memo']['hit'])
        self.assertEqual(consumer.call_count, 1)

    def test_failed_attach_does_not_record(self):
        import floor_body_geometry
        with patch.object(floor_body_geometry, 'attach', side_effect=ValueError('attach')), \
             patch.object(target, '_record_verdicts') as record:
            with self.assertRaisesRegex(ValueError, 'attach'):
                self.run_ensure()
        record.assert_not_called()

    def test_hit_still_checks_receipts(self):
        self.run_ensure()
        with patch.object(target, '_checked_pool', side_effect=ValueError('receipt')):
            with self.assertRaisesRegex(ValueError, 'receipt'):
                self.run_ensure()

    def test_hit_still_checks_final_input_snapshot(self):
        self.run_ensure()
        original = target._write
        def write(path, value):
            original(path, value)
            if path.name == 'plan.json':
                with Path(self.runtime['prepared_asset_pool']).open('a') as stream:
                    stream.write(' ')
        with patch.object(target, '_write', side_effect=write), \
             patch.object(target, '_record_verdicts') as record:
            with self.assertRaisesRegex(ValueError, 'input_changed_during_probe'):
                self.run_ensure()
        record.assert_not_called()

    def test_real_consumers_and_disabled_memo_agree(self):
        evidence = self.root / 'body.json'
        evidence.write_text(json.dumps(dict(schema='rhg.floor_body_meshes.v1',
            producer_sha256=target._sha(CODE / 'probe_floor_body_geometry.py'),
            records=self.records)))
        index = Path(self.runtime['prepared_floor_body_geometry'])
        index.write_text(json.dumps(dict(schema='rhg.floor_body_mesh_index.v1',
            sources=[dict(path=str(evidence), sha256=target._sha(evidence))])))
        def run(name):
            output = self.root / name
            output.mkdir()
            return target._ensure(self.runtime, self.request, output)
        first = run('real-first')
        with patch.object(target, '_consumer_records', side_effect=AssertionError('hit parsed')):
            second = run('real-second')
        self.runtime.pop('artifact_cache_root')
        plain = run('plain')
        for field in ('passed', 'status', 'runtime_updates', 'native_consumer_closure'):
            self.assertEqual(first[field], second[field])
            self.assertEqual(first[field], plain[field])
        with evidence.open('a') as stream:
            stream.write(' ')
        with self.assertRaisesRegex(ValueError, 'index_source_hash_changed'):
            run('corrupt')

    def test_producer_records_only_effective_runtime(self):
        asset = self.root / 'asset.glb'
        asset.write_bytes(b'fixture')
        self.candidate.update(canonical_path=str(asset), runtime_path=str(asset),
                              asset_sha256=target._sha(asset), runtime_sha256=target._sha(asset))
        self.rows[0] = ('k', 'asset', json.dumps(self.candidate), '{}', '{}')
        self.records['k']['identity'] = target._identity(self.candidate)
        self.runtime['python'] = sys.executable
        self.runtime['layout_surface_role_precheck'] = False
        new_index = self.root / 'new-floor.json'
        new_index.write_text(Path(self.runtime['prepared_floor_body_geometry']).read_text())
        updates = dict(prepared_floor_body_geometry=str(new_index))
        original_hashes = target._input_hashes(self.runtime, self.request)
        output = self.root / 'producer'
        output.mkdir()
        (output / 'evidence').mkdir()
        (output / 'evidence/receipt.json').write_text(json.dumps(dict(passed=True, configuration=updates)))
        with patch.dict('os.environ'), patch.object(target, '_run'), \
             patch.object(target, '_consumer_records', side_effect=[({}, {}), ({}, self.records)]):
            report = target._ensure(self.runtime, self.request, output)
        self.assertEqual(report['runtime_updates'], updates)
        memo_dir = target._closure_memo_dir(self.runtime)
        self.assertFalse(target._closure_memo_file(memo_dir, original_hashes).exists())
        self.runtime.update(updates)
        report, consumer = self.run_ensure()
        self.assertTrue(report['closure_memo']['hit'])
        consumer.assert_not_called()


if __name__ == '__main__':
    unittest.main()
