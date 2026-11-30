"""Saved replay uses original blend bindings; no native processes are launched."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from engine.real_test import review_saved_house as reviewer
from engine.effective_contract import fingerprint


class SavedHouseReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.run = self.root / 'saved-run'
        self.scene = self.run / 'chain/attempt_01/generated/house'
        self.scene.mkdir(parents=True)
        self.blend = self.scene / 'house.blend'
        self.blend.write_bytes(b'synthetic saved blend fixture')
        self.blend_sha = reviewer.digest(self.blend)
        source = self.run / 'asset.fixture'
        source.write_bytes(b'synthetic native asset fixture')
        record = dict(asset_id='fixture', pool_candidate_key='record',
                      dimensions_m=[1, 1, 1], canonical_path=str(source),
                      runtime_path=str(source), asset_sha256=reviewer.digest(source),
                      runtime_sha256=reviewer.digest(source))
        manifest = dict(scene_id='house', floor_plan=dict(rooms=[dict(room_id='living')]),
                        entities=[dict(record, entity_id='table', room_id='living',
                                       role='side_table', source_dimensions_m=[1, 1, 1])])
        request = dict(schema='rhg.scene_request.v1', mode='pool',
                       task_kind='scene_generation', task_text='Saved fixture only.',
                       entities=copy.deepcopy(manifest['entities']),
                       furniture=[dict(entity_id='table', candidate_asset_ids=['fixture'])])
        original = self.write(self.run / 'manifest.json', manifest)
        frozen = self.write(self.run / 'chain/attempt_01/request.json', request)
        runtime = self.write(frozen.with_name('runtime.json'), dict(blender='never-launch'))
        generated = self.write(self.scene / 'composition_manifest.runtime.json', manifest)
        pool = self.run / 'pool.sqlite3'
        with sqlite3.connect(pool) as db:
            db.execute('CREATE TABLE candidates (candidate_json TEXT)')
            db.execute('INSERT INTO candidates VALUES (?)', (json.dumps(record),))
        receipt = self.write(pool.with_suffix('.receipt.json'), dict(
            schema='rhg.prepared_asset_pool.v2', sha256=reviewer.digest(pool)))
        effective = copy.deepcopy(request)
        effective['furniture'][0]['candidate_record_ids'] = ['record']
        self.write(self.scene / 'eligible_scene_request.json', effective)
        self.write(self.scene / 'candidate_eligibility_report.json', dict(
            schema='rhg.eligible_candidate_request.v1', passed=True,
            input_request=str(frozen), input_request_sha256=reviewer.digest(frozen),
            effective_request_sha256=fingerprint(effective),
            prepared_pools=[dict(path=str(pool), sha256=reviewer.digest(pool))],
            entity_count=1, entity_ids_preserved=True, task_and_relations_preserved=True,
            entities=[dict(entity_id='table', original_asset_ids=['fixture'],
                           eligible_asset_ids=['fixture'], eligible_record_ids=['record'])]))
        self.write(self.scene.parent / 'run_report.json', dict(requested_scope_passed=True))
        self.write(self.scene / 'generation_task_plan.json', dict(
            passed=True, scope='no_robot_task_requested'))
        config = self.write(self.run / 'chain_config.json', dict(
            manifest='manifest.json', prepared_pools=['pool.sqlite3'],
            generation=dict(manifest_output='generated/house/composition_manifest.runtime.json')))
        self.prior = dict(implementation_sha256={},
            input_sha256={str(p): reviewer.digest(p)
                          for p in (original, frozen, runtime, pool, receipt, config)},
            output_manifest_sha256=reviewer.digest(generated),
            output_artifacts_sha256={str(generated): reviewer.digest(generated),
                                     str(self.blend): self.blend_sha})
        self.reviews = 0

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding='utf-8')
        return path

    def review(self, *, export_meshes=False, exporter=None):
        self.write(self.run / 'chain/result.json', self.prior)
        self.reviews += 1
        with patch.object(reviewer, 'VERSION', self.root), \
                patch.object(reviewer, 'SOURCE', self.root / 'source'), \
                patch.object(reviewer, 'execute_command', side_effect=exporter or
                             AssertionError('Native execution prohibited')) as command:
            result = reviewer.review_saved_house(self.run,
                self.root / ('review_%02d' % self.reviews), export_meshes=export_meshes)
        return result, command

    def test_unchanged_blend_with_original_output_binding_is_accepted(self):
        result, command = self.review()
        self.assertTrue(result['passed'], result)
        self.assertTrue(result['inputs_unchanged'])
        command.assert_not_called()

    def test_original_input_binding_is_sufficient(self):
        self.prior.pop('output_artifacts_sha256')
        self.prior['input_sha256'][str(self.blend)] = self.blend_sha
        result, _ = self.review()
        self.assertTrue(result['passed'], result)

    def test_mutated_saved_blend_is_rejected(self):
        self.blend.write_bytes(b'replaced scene')
        result, command = self.review()
        self.assertFalse(result['passed'], result)
        command.assert_not_called()

    def test_missing_original_hash_is_not_replaced_by_a_current_log(self):
        del self.prior['output_artifacts_sha256'][str(self.blend)]
        logs = self.scene / 'logs'
        logs.mkdir()
        (logs / 'verify_saved_scene.log').write_text(json.dumps(dict(
            passed=True, scene_id='house', blend_sha256=self.blend_sha)) + '\n')
        result, _ = self.review()
        self.assertFalse(result['passed'], result)

    def test_hash_for_another_path_cannot_bind_this_blend(self):
        hashes = self.prior['output_artifacts_sha256']
        hashes[str(self.run / 'another-house.blend')] = hashes.pop(str(self.blend))
        result, _ = self.review()
        self.assertFalse(result['passed'], result)

    def test_conflicting_original_maps_are_rejected(self):
        self.prior['input_sha256'][str(self.blend)] = self.blend_sha
        self.prior['output_artifacts_sha256'][str(self.blend)] = '0' * 64
        result, _ = self.review()
        self.assertFalse(result['passed'], result)

    def test_missing_blend_is_rejected(self):
        self.blend.unlink()
        result, _ = self.review()
        self.assertFalse(result['passed'], result)

    def test_stale_blend_blocks_export_before_launch(self):
        self.blend.write_bytes(b'replaced scene')
        result, command = self.review(export_meshes=True)
        self.assertFalse(result['passed'], result)
        command.assert_not_called()

    def export_fixture(self, command, cwd, log_path, timeout):
        meshes = Path(command[-1])
        meshes.parent.mkdir(parents=True)
        meshes.write_bytes(b'synthetic mesh export')
        return dict(exit_code=0, timed_out=False, cleanup_passed=True)

    def test_verified_blend_allows_mocked_export(self):
        result, command = self.review(export_meshes=True, exporter=self.export_fixture)
        self.assertTrue(result['passed'], result)
        self.assertTrue(result['mesh_export_passed'])
        command.assert_called_once()

    def test_blend_mutation_during_export_fails_final_integrity_check(self):
        def mutate(*args):
            self.blend.write_bytes(b'changed during export')
            return self.export_fixture(*args)
        result, _ = self.review(export_meshes=True, exporter=mutate)
        self.assertFalse(result['passed'], result)
        self.assertFalse(result['inputs_unchanged'])


if __name__ == '__main__':
    unittest.main()
