"""Installed solver admission contracts; synthetic assets are not furniture proof."""
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import trimesh


ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / 'source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(CODE))
joint = importlib.import_module('joint_layout')
collision = importlib.import_module('asset_collision_qualification')


class LockedCollisionAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(Path(joint.__file__).resolve(), CODE / 'joint_layout.py')
        self.assertEqual(Path(collision.__file__).resolve(), CODE / 'asset_collision_qualification.py')
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.entity = dict(entity_id='lamp', room_id='room', role='lamp', asset_id='pinned',
                           center_xy_m=[2., 2.], yaw_deg=0., base_z_m=0.,
                           dimensions_m=[.4, .4, .7])
        self.manifest = dict(entities=[self.entity], floor_plan=dict(
            rooms=[dict(room_id='room', bounds_m=[0., 0., 6., 6.])],
            wall_height_m=3., wall_thickness_m=.2))

    def candidate(self, asset_id, *, open_mesh=False):
        mesh = trimesh.creation.box(extents=self.entity['dimensions_m'])
        if open_mesh:
            mesh.update_faces(np.arange(len(mesh.faces) - 1))
        path = self.folder / (asset_id + '.glb')
        mesh.export(path)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        frame = dict(canonical_front_axis='+Y', units='m', up_axis='Z')
        return dict(asset_id=asset_id, pool_candidate_key='record-' + asset_id,
                    category='lamp', dimensions_m=list(self.entity['dimensions_m']),
                    **frame, prepared_source_frame_contract=copy.deepcopy(frame),
                    canonical_transform=np.eye(4).reshape(-1).tolist(),
                    canonical_path=str(path), runtime_path=str(path),
                    asset_sha256=sha, runtime_sha256=sha,
                    source_dependency_sha256={str(path): sha},
                    source_geometry_probe_key='synthetic-installed-solver-fixture',
                    probe_implementation_sha256='0' * 64,
                    provisional_geometry_dimensions=False)

    def request_and_environment(self, pinned):
        from stable_pipeline import child_environment
        from real_test import run_three_houses as runner
        path = self.folder / 'request.json'
        request = dict(schema='rhg.scene_request.v1', mode='locked',
            task_text='Synthetic locked collision admission fixture',
            furniture=[dict(entity_id='lamp', asset_id=pinned['asset_id'],
                            record_id=pinned['pool_candidate_key'], source_sha256=pinned['asset_sha256'])],
            search=dict(grid_step_m=.4, max_nodes_per_room=10000, max_seconds_per_room=10),
            support_region_policy='legacy_vertex', floor_cover_policy='legacy',
            functional_layout_policy='legacy',collision_admission_policy='source_solid_v1')
        path.write_text(json.dumps(request))
        template = dict(threads=1,gpu='',library_root=str(self.folder),mdl_search_paths=[],
                        cache_root=str(self.folder),rplan_seeds='fixture',seed=1)
        runtime = runner.case_runtime(template, self.folder, runner.SEEDS[0])
        runtime['joint_request'] = str(path)
        # The synthetic lamp has no measured support/floor attachments. Keep the
        # default policy injection without loading the full frozen asset indices.
        runtime['prepared_support_surfaces'] = None
        runtime['prepared_floor_body_geometry'] = None
        # A legacy strict request must retain its explicit policy despite the new default.
        with patch.dict(os.environ, {}, clear=True):
            environment = child_environment(runtime, self.folder)
        self.assertEqual(environment.get('RHG_COLLISION_ADMISSION_POLICY'), 'disabled')
        with patch.dict(os.environ, environment, clear=True):
            loaded = joint.load_request(path)
        self.assertEqual(loaded['collision_admission_policy'], 'source_solid_v1')
        return loaded, environment

    def saved_report(self):
        return json.loads((self.folder / 'joint_search_report.json').read_text())

    def test_explicit_strict_locked_open_pin_is_rejected_before_pose_search_without_fallback(self):
        pinned = self.candidate('pinned', open_mesh=True)
        backup = self.candidate('closed-backup')
        request, environment = self.request_and_environment(pinned)
        before = copy.deepcopy((self.manifest, request))
        with patch.dict(os.environ, environment, clear=True), patch.object(joint, 'positions') as positions:
            with self.assertRaises(joint.JointLayoutFailure):
                joint.solve(self.manifest, [backup, pinned], request, self.folder, attribute_reader=None)
        positions.assert_not_called()
        report = self.saved_report()
        self.assertFalse(report['passed'])
        self.assertEqual(report['status'], 'no_evidence_qualified_candidate')
        self.assertEqual(report['failed_entity'], 'lamp')
        self.assertEqual(report['domain_sizes'], {'lamp': 0})
        self.assertEqual(report['requested_assets'], ['pinned'])
        self.assertEqual(report['candidate_rejections']['lamp'], [dict(
            asset_id='pinned', record_id='record-pinned',
            reason='collision_representation_unqualified:unqualified_collision_representation')])
        self.assertEqual((self.manifest, request), before)

    def test_explicit_locked_null_policy_cannot_admit_open_pin_or_fall_back(self):
        pinned = self.candidate('pinned', open_mesh=True)
        backup = self.candidate('closed-backup')
        _, environment = self.request_and_environment(pinned)
        path = self.folder / 'request.json'
        raw = json.loads(path.read_text())
        raw['collision_admission_policy'] = None
        path.write_text(json.dumps(raw))
        request_bytes = path.read_bytes()
        before = copy.deepcopy((self.manifest, pinned, backup))
        loaded = None
        with patch.dict(os.environ, environment, clear=True), patch.object(
                joint, 'positions', wraps=joint.positions) as positions:
            try:
                loaded = joint.load_request(path)
            except ValueError as error:
                self.assertIn('collision_admission_policy', str(error))
            else:
                with self.assertRaises(joint.JointLayoutFailure):
                    joint.solve(self.manifest, [backup, pinned], loaded, self.folder,
                                attribute_reader=None)
        positions.assert_not_called()
        self.assertEqual(path.read_bytes(), request_bytes)
        self.assertEqual((self.manifest, pinned, backup), before)
        self.assertFalse((self.folder / 'functional_layout_requirements.json').exists())
        if loaded is not None:
            report = self.saved_report()
            self.assertFalse(report['passed'])
            self.assertEqual(report['status'], 'no_evidence_qualified_candidate')
            self.assertEqual(report['domain_sizes'], {'lamp': 0})
            self.assertEqual(report['requested_assets'], ['pinned'])
            self.assertEqual(report['candidate_rejections']['lamp'], [dict(
                asset_id='pinned', record_id='record-pinned',
                reason='collision_representation_unqualified:unqualified_collision_representation')])

    def selected_verification(self, fresh_verdict):
        pinned = self.candidate('pinned')
        request, environment = self.request_and_environment(pinned)
        calls = []
        domain_verdict = dict(eligible=True, status='qualified', representation='source_meshes',
                              reason='synthetic_spy', qualification_key='domain-verdict')

        class QualifierSpy:
            def qualify(self, candidate, *, fresh_source_verification=False):
                calls.append((candidate['asset_id'], fresh_source_verification))
                return copy.deepcopy(fresh_verdict if fresh_source_verification else domain_verdict)

        with patch.dict(os.environ, environment, clear=True), patch.object(
                collision, 'CollisionQualifier', return_value=QualifierSpy()):
            try:
                result = joint.solve(self.manifest, [pinned], request, self.folder, attribute_reader=None)
            finally:
                self.assertEqual(calls, [('pinned', False), ('pinned', True)])
        return result

    def test_no_attribute_reader_still_verifies_selected_source_and_preserves_fresh_verdict(self):
        fresh = dict(eligible=True, status='qualified', representation='source_meshes',
                     reason='synthetic_spy', qualification_key='fresh-verdict')
        chosen, report = self.selected_verification(fresh)
        self.assertTrue(report['passed'])
        self.assertEqual(chosen['lamp'][0]['collision_qualification'], fresh)
        self.assertEqual(chosen['lamp'][0]['dimensions_m'], self.entity['dimensions_m'])
        self.assertEqual(chosen['lamp'][1]['dimensions_m'], self.entity['dimensions_m'])
        self.assertEqual(self.saved_report()['status'], 'feasible')

    def test_no_attribute_reader_still_blocks_changed_selected_source(self):
        fresh = dict(eligible=False, status='unknown', representation='source_meshes',
                     reason='source_hash_mismatch', qualification_key='fresh-verdict')
        with self.assertRaises(joint.JointLayoutFailure):
            self.selected_verification(fresh)
        report = self.saved_report()
        self.assertFalse(report['passed'])
        self.assertEqual(report['status'], 'selected_collision_evidence_invalid')
        self.assertEqual(report['failed_entity'], 'lamp')
        self.assertEqual(report['evidence_failure'], fresh)

    def test_no_attribute_reader_still_blocks_undelivered_native_collider_verdict(self):
        fresh = dict(eligible=True, status='qualified', representation='native_colliders',
                     reason='synthetic_certificate', qualification_key='fresh-verdict')
        with self.assertRaises(joint.JointLayoutFailure):
            self.selected_verification(fresh)
        report = self.saved_report()
        self.assertFalse(report['passed'])
        self.assertEqual(report['status'], 'selected_collision_evidence_invalid')
        self.assertEqual(report['evidence_failure'], fresh)


if __name__ == '__main__':
    unittest.main(verbosity=2)
