"""Closed-mesh admission is disabled, without certifying physics or relaxing pins."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import trimesh

ROOT = (Path(__file__).resolve().parents[1] / 'src')
ENGINE = ROOT / 'engine'
CODE = ENGINE / 'source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(CODE), str(ENGINE), str(ENGINE / 'tests')]

from test_dynamic_selection import fixture, discovery
from dynamic_selection import prepare_dynamic_domains
from test_candidate_admission_v25 import CandidateAdmissionTests, Reader
from test_locked_collision_admission_v25 import LockedCollisionAdmissionTests
import asset_collision_qualification as collision
import joint_layout


class DisabledSolidAdmissionTests(unittest.TestCase):
    def native_fixture(self, cls):
        case = cls()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def test_public_request_disables_closed_solid_gate(self):
        from task_scene_setup import native_request
        request = dict(task_text='A home', entities=[], furniture=[])
        result = native_request(request)
        self.assertEqual(result['collision_admission_policy'], 'disabled')
        self.assertNotIn('collision_admission_policy', request)
        self.assertEqual(result['support_policy'], 'verify_during_assembly')

    def test_effective_contract_does_not_reenable_gate(self):
        from effective_contract import request_enrichments
        result = request_enrichments(dict(entities=[]),
                                    dict(candidate_selection_policy='eligible_role_pool'), {})
        self.assertEqual(result['collision_admission_policy'], 'disabled')

    def test_child_environment_defaults_to_disabled_and_request_can_override(self):
        from stable_pipeline import child_environment
        with tempfile.TemporaryDirectory() as td:
            runtime = dict(threads=1,gpu='',library_root=td,mdl_search_paths=[],cache_root=td,
                           rplan_seeds='fixture',seed=1)
            path = Path(td) / 'request.json'
            runtime['joint_request'] = str(path)
            with patch.dict(os.environ, {'RHG_COLLISION_ADMISSION_POLICY': 'source_solid_v1'}):
                environment = child_environment(runtime, Path(td))
            self.assertEqual(environment['RHG_COLLISION_ADMISSION_POLICY'], 'disabled')
            for policy in ('disabled', 'source_solid_v1'):
                request = dict(schema='rhg.scene_request.v1', mode='locked', task_text='Fixture',
                    furniture=[dict(entity_id='lamp', asset_id='source')], collision_admission_policy=policy)
                path.write_text(json.dumps(request))
                with patch.dict(os.environ, environment, clear=True):
                    self.assertEqual(joint_layout.load_request(path)['collision_admission_policy'], policy)

    def test_dynamic_selection_keeps_candidate_despite_closed_solid_rejection(self):
        request, spec, catalog = fixture()
        request['collision_admission_policy'] = 'disabled'
        def bind(runtime, original):
            result = copy.deepcopy(original)
            result['furniture'][0].update(candidate_asset_ids=['new'], candidate_record_ids=['new'])
            return result, dict(passed=True)
        with tempfile.TemporaryDirectory() as td, patch('native_collision_filter.filter_source_solids') as native:
            check = unittest.mock.Mock(return_value=dict(status='completed', records={
                'new':dict(eligible=False,status='unknown',geometry_reason='open_boundary_edges')}))
            _, result, report = prepare_dynamic_domains({'annotation_index':'fixture'}, request, spec, Path(td), seed=1,
                retrieve=lambda *a, **k: discovery(), bind=bind, load_catalog=lambda rt:catalog,
                qualify=lambda *a:None, collision_check=check)
            check.assert_not_called()
            native.assert_not_called()
        self.assertTrue(report['passed'])
        self.assertEqual(result['furniture'][0]['candidate_record_ids'], ['new'])
        self.assertFalse(report['saved_geometry_passed'])

    def test_cached_closed_solid_failure_does_not_prevent_preparation(self):
        request, spec, catalog = fixture()
        # Requests without a policy use the new default too.
        request.pop('collision_admission_policy')
        catalog.pop('new')
        preparations = []
        def bind(runtime, original):
            result = copy.deepcopy(original)
            refs = ['new'] if 'new' in catalog else []
            result['furniture'][0].update(candidate_asset_ids=refs, candidate_record_ids=refs)
            return result, dict(passed=bool(refs),empty_entities=[] if refs else ['sofa'])
        def activate(runtime, rows, output):
            preparations.extend(rows)
            catalog['new'] = dict(asset_id='new', dimensions_m=[2.7,.9,.9])
            return dict(status='ok',assets=[dict(asset_id='new',status='activated')])
        with tempfile.TemporaryDirectory() as td, patch('source_qualification_cache.precheck_candidates',
                return_value={0:dict(eligible=False,status='unknown',geometry_reason='open_boundary_edges')}) as negative:
            _, result, report = prepare_dynamic_domains(dict(artifact_cache_root=td,annotation_index='fixture'), request, spec,
                Path(td), seed=1, retrieve=lambda *a, **k:discovery(), bind=bind,
                load_catalog=lambda rt:catalog, qualify=lambda *a:None, activate=activate, max_rounds=3)
            negative.assert_not_called()
        self.assertEqual(len(preparations), 1)
        self.assertTrue(report['passed'])
        self.assertEqual(result['furniture'][0]['candidate_record_ids'], ['new'])

    def test_pool_compiler_admits_real_open_mesh_without_collision_certificate(self):
        from eligible_candidate_request import compile_request
        fixture = self.native_fixture(CandidateAdmissionTests)
        candidate = fixture.candidate('open-adult-bed', 'Adult Bed', open_mesh=True)
        self.assertFalse(trimesh.load(candidate['runtime_path'],force='mesh').is_watertight)
        root = fixture.root
        request = dict(schema='rhg.scene_request.v1',mode='pool',task_text='Furnish bedroom',
            entities=[fixture.entity], furniture=[dict(entity_id=fixture.entity['entity_id'],
                candidate_asset_ids=[candidate['asset_id']])], collision_admission_policy='disabled')
        path = root / 'request.json'; path.write_text(json.dumps(request))
        (root / 'composition_manifest.runtime.json').write_text(json.dumps(dict(entities=[fixture.entity])))
        config = dict(joint_request=str(path),cache_root=str(root),attribute_release='fixture-release')
        with patch.dict(os.environ, {}, clear=True), \
             patch('task_asset_selection.prepared_catalog',return_value=({candidate['pool_candidate_key']:candidate},[])), \
             patch('style_attribute_consumer.load_attribute_releases',return_value=Reader()), \
             patch('eligible_candidate_request.source_semantic_evidence',side_effect=lambda reader,c:c['source_semantic_evidence']), \
             patch.object(collision, 'CollisionQualifier', side_effect=AssertionError('closed-solid check must not run')):
            output = json.loads(compile_request(config,root,root/'compiled').read_text())
        self.assertEqual(output['collision_admission_policy'], 'disabled')
        self.assertEqual(output['furniture'][0]['candidate_asset_ids'], ['open-adult-bed'])
        receipt = json.loads((root/'compiled/candidate_eligibility_report.json').read_text())
        self.assertEqual(receipt['entities'][0]['collision_qualification'], [])

    def test_native_layout_places_real_open_mesh_and_preserves_source_pin(self):
        fixture = self.native_fixture(LockedCollisionAdmissionTests)
        candidate = fixture.candidate('open-lamp',open_mesh=True)
        raw = dict(schema='rhg.scene_request.v1', mode='locked',task_text='Open lamp fixture',
            furniture=[dict(entity_id='lamp',asset_id=candidate['asset_id'],
                record_id=candidate['pool_candidate_key'],source_sha256=candidate['asset_sha256'])],
            search=dict(grid_step_m=.4,max_nodes_per_room=10000,max_seconds_per_room=10),
            support_region_policy='legacy_vertex',floor_cover_policy='legacy',
            functional_layout_policy='legacy',collision_admission_policy='disabled')
        path=fixture.folder/'request.json';path.write_text(json.dumps(raw))
        environment={'RHG_COLLISION_ADMISSION_POLICY':'disabled'}
        with patch.dict(os.environ,environment,clear=True):
            request=joint_layout.load_request(path)
        with patch.dict(os.environ,environment,clear=True), \
             patch.object(collision, 'CollisionQualifier',side_effect=AssertionError('closed-solid check must not run')):
            chosen, report = joint_layout.solve(fixture.manifest,[candidate],request,fixture.folder,attribute_reader=None)
        self.assertTrue(report['passed'])
        self.assertEqual(chosen['lamp'][0]['asset_id'],candidate['asset_id'])
        self.assertNotIn('collision_qualification',chosen['lamp'][0])
        self.assertEqual(chosen['lamp'][0]['dimensions_m'],candidate['dimensions_m'])
        bad = copy.deepcopy(request)
        bad['furniture'][0]['source_sha256'] = '0' * 64
        with patch.dict(os.environ,environment,clear=True):
            with self.assertRaises(joint_layout.JointLayoutFailure):
                joint_layout.solve(fixture.manifest,[candidate],bad,fixture.folder/'bad-pin',attribute_reader=None)
        failure = json.loads((fixture.folder/'bad-pin/joint_search_report.json').read_text())
        self.assertEqual(failure['candidate_rejections']['lamp'][0]['reason'],'locked_source_hash_mismatch')


if __name__ == '__main__':
    unittest.main()
