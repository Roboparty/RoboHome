"""Same-pose wall delta refresh requires current, scoped saved-mesh evidence."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from engine import feedback, geometry_validation as geometry
from engine.tests import test_feedback as fixtures
from engine.tests.test_geometry_validation import box


class MeasurementPreservationTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.NativePreservationTests()
        fixture.setUp()
        self.before, self.request = fixture.manifest, fixture.request
        self.assertEqual(fixture.feedback.__name__,
                         'engine.feedback')
        self.before['floor_plan'].update(wall_thickness_m=.2, topology_adjacencies=[])
        self.before['floor_plan']['rooms'][0]['bounds_m'] = [0., 0., 4.305, 8.]
        row = self.before['entities'][1]
        row.update(support_type='wall', wall_anchor='E', placement_side='E', base_z_m=1.,
            mounting_height_policy=dict(status='suggested', selected_height_m=1.),
            measured_wall_mount=dict(object_name='wall', side='E',
                bbox_m=[[4.205, 0., 0.], [4.405, 8., 3.]], face_coordinate_m=4.205,
                clearance_m=.005, layout_delta_m=.166,
                evidence='frozen_shell_mesh_readback'))
        row['real_dimension_layout']['wall_anchor'] = 'E'
        self.after = copy.deepcopy(self.before)
        self.after['entities'][1]['measured_wall_mount']['layout_delta_m'] = 0.
        self.plan = feedback.plan_repair(self.before, self.request, fixture.diagnostics)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def evidence(self, manifest=None):
        manifest = manifest or self.after
        meshes = [box('floor', [0., 0., -.2], [8., 8., 0.]),
                  box('wall', [4.205, 0., 0.], [4.405, 8., 3.]),
                  box('plant', [1.8, 1.8, 0.], [2.2, 2.2, .7], 'plant'),
                  box('fixed', [3.8, 1.8, 1.], [4.2, 2.2, 1.7], 'fixed')]
        payload = dict(world_vertices=True, meshes=meshes)
        result = geometry.audit_meshes(manifest, payload, {})
        scene = self.root / 'fixture.scene'
        scene.write_bytes(b'Synthetic saved-scene fixture; not a real Blender scene.')
        mesh_path = self.root / 'fixture.meshes.json'
        mesh_path.write_text(json.dumps(payload))
        pins = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (scene, mesh_path)}
        result.update(schema=geometry.SCHEMA, status='measured', inputs_unchanged=True,
            manifest_fingerprint=geometry.fingerprint(manifest), scene_sha256=pins[str(scene)],
            input_sha256=pins, physical_qualified=False, whole_task_acceptance=False)
        result['provenance'].update(scene_path=str(scene), scene_sha256=pins[str(scene)],
            mesh_path=str(mesh_path), mesh_sha256=pins[str(mesh_path)])
        self.assertTrue(feedback.geometry_scope_supported(manifest, result, ['fixed']))
        return result

    def verify(self, **kwargs):
        return feedback.verify_preservation(self.before, self.after, self.plan, **kwargs)

    def test_current_geometry_allows_only_same_pose_wall_delta_refresh(self):
        result = self.verify(geometry_evidence=self.evidence())
        self.assertTrue(result['passed'], result)
        self.assertTrue(result['preservation_verified'])
        self.assertTrue(result['source_assets_and_dimensions_preserved'])
        self.assertEqual(result['changed_entity_ids'], ['fixed'])
        self.assertEqual(result['refreshed_measurement_entity_ids'], ['fixed'])
        self.assertFalse(result['whole_task_acceptance'])

    def test_missing_stale_or_uncovered_provenance_never_authorizes_refresh(self):
        self.assertFalse(self.verify()['passed'])
        self.assertFalse(self.verify(defer_geometry=True)['passed'])
        evidence = self.evidence()
        (self.root / 'fixture.meshes.json').write_text('{}')
        self.assertFalse(self.verify(geometry_evidence=evidence)['passed'])
        evidence = self.evidence()
        evidence['entity_checks']['fixed']['contact_complete'] = False
        self.assertFalse(self.verify(geometry_evidence=evidence)['passed'])

    def test_policy_deletion_asset_pose_and_wall_identity_changes_stay_forbidden(self):
        baseline = copy.deepcopy(self.after)
        for field, value in (('mounting_height_policy', None), ('asset_sha256', 'f'*64),
                             ('dimensions_m', [.5, .4, .7]), ('base_z_m', 1.01)):
            with self.subTest(field=field):
                self.after = copy.deepcopy(baseline)
                evidence = self.evidence()
                if value is None:
                    del self.after['entities'][1][field]
                else:
                    self.after['entities'][1][field] = value
                evidence['manifest_fingerprint'] = geometry.fingerprint(self.after)
                self.assertFalse(self.verify(geometry_evidence=evidence)['passed'])
        for field, value in (('object_name', 'other-wall'), ('layout_delta_m', .1),
                             ('clearance_m', .006), ('evidence', 'unverified')):
            with self.subTest(wall_field=field):
                self.after = copy.deepcopy(baseline)
                self.after['entities'][1]['measured_wall_mount'][field] = value
                self.assertFalse(self.verify(geometry_evidence=self.evidence())['passed'])

    def test_partial_evidence_must_cover_refreshed_preserved_entity_too(self):
        evidence = self.evidence()
        evidence.update(status='pending', complete=False,
                        pending_fields=['unrelated_shell_surface'])
        result = self.verify(geometry_evidence=evidence)
        self.assertTrue(result['passed'], result)
        evidence['contact_checks'] = [c for c in evidence['contact_checks']
                                      if c['entity_id'] != 'fixed']
        self.assertFalse(self.verify(geometry_evidence=evidence)['passed'])

    def test_measured_missing_wall_does_not_authorize_delta_refresh_or_raise(self):
        evidence = self.evidence()
        contact = next(c for c in evidence['contact_checks'] if c['entity_id'] == 'fixed')
        contact.update(gaps_m=[None] * contact['sample_count'], passed=False,
                       nominal_gap_match=False)
        evidence['entity_checks']['fixed']['contact_passed'] = False
        self.assertTrue(feedback.geometry_scope_supported(self.after, evidence, ['fixed']))
        self.assertFalse(self.verify(geometry_evidence=evidence)['passed'])


if __name__ == '__main__':
    unittest.main()
