"""Room evidence must prove each contact against the current saved inputs."""
import copy
import gzip
import hashlib
import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
room = importlib.import_module('engine.room_program')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RoomGeometryEvidenceTests(unittest.TestCase):
    def test_parentless_legacy_mounts_and_unimplemented_mechanisms_need_contact(self):
        for declaration in ({'support_relation': 'wall'},
                            {'layout_slot_id': 'master_television'},
                            {'layout_relation': 'wall_mounted'},
                            {'support_type': 'suspended'},
                            {'support_type': 'multi_support'}):
            manifest = copy.deepcopy(self.manifest)
            manifest['entities'][1].pop('supported_by_entity_id')
            manifest['entities'][1].update(declaration)
            report = {'issues': [], 'unknowns': []}
            with self.subTest(declaration=declaration):
                room._measured_geometry({r['entity_id']: r for r in manifest['entities']},
                    {r['room_id']: r for r in manifest['floor_plan']['rooms']}, self.program, report)
                self.assertIn('cup', self.unknown_ids(report))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest_path = self.root / 'manifest.json'
        self.scene_path = self.root / 'saved.blend'
        self.scene_path.write_bytes(b'current saved scene bytes')
        self.mesh_path = self.root / 'physical_meshes.json.gz'
        self.mesh_path.write_bytes(b'current exported physical meshes')
        self.manifest = dict(scene_id='saved', task_kind='scene_generation',
            floor_plan=dict(rooms=[dict(room_id='room', bounds_m=[0, 0, 6, 6])]),
            entities=[self.entity('table', [1, 1, 0], [4, 4, 1]),
                      self.entity('cup', [1.2, 1.2, 1], [1.4, 1.4, 1.3], 'table'),
                      self.entity('bowl', [2, 2, 1], [2.3, 2.3, 1.3], 'table')])
        self.program = room.compile_room_program(self.manifest,
            dict(task_kind='scene_generation', mode='locked', furniture=[
                dict(entity_id=e['entity_id'], asset_id=e['asset_id'])
                for e in self.manifest['entities']]))
        self.evidence = self.receipt()

    @staticmethod
    def entity(identifier, low, high, parent=None):
        x, y, z = low
        X, Y, Z = high
        row = dict(entity_id=identifier, asset_id='asset-' + identifier,
            room_id='room', role='prop', center_xy_m=[(x+X)/2, (y+Y)/2],
            yaw_deg=0, base_z_m=z, dimensions_m=[X-x, Y-y, Z-z],
            world_bbox_m=[low, high],
            footprint_polygon_xy_m=[[x, y], [X, y], [X, Y], [x, Y]])
        if parent:
            row['supported_by_entity_id'] = parent
        return row

    def receipt(self):
        self.manifest_path.write_text(json.dumps(self.manifest))
        return dict(schema='rhg.generation-geometry.v1', status='measured',
            complete=True, inputs_unchanged=True, geometry_passed=True,
            physical_qualified=False, whole_task_acceptance=False,
            manifest_fingerprint=room._fingerprint(self.manifest),
            manifest_sha256=sha(self.manifest_path), scene_sha256=sha(self.scene_path),
            input_sha256={str(p): sha(p) for p in
                          (self.manifest_path, self.scene_path, self.mesh_path)},
            provenance=dict(scene_path=str(self.scene_path), scene_sha256=sha(self.scene_path),
                            mesh_path=str(self.mesh_path), mesh_sha256=sha(self.mesh_path)),
            entity_readbacks={e['entity_id']: {key: copy.deepcopy(e[key]) for key in
                ('world_bbox_m', 'center_xy_m', 'yaw_deg', 'base_z_m', 'dimensions_m')}
                for e in self.manifest['entities']},
            contact_tolerance_m=1e-5, pending_fields=[], diagnostics=[],
            collision_method='manifold3d_solid_intersection', pair_checks=[],
            contact_checks=[dict(entity_id=e['entity_id'],
                support_entity_id=e.get('supported_by_entity_id'), passed=True,
                method='bottom_vertices_and_face_centroids', sample_count=4,
                gaps_m=[0., 0., 0., 0.], flat_contact_region_checked=True,
                unsupported_area_m2=0., support_coverage=1.)
                for e in self.manifest['entities']])

    def evaluate(self, evidence=None):
        return room.evaluate_room_program(self.manifest, self.program,
            geometry_evidence=self.evidence if evidence is None else evidence)

    @staticmethod
    def unknown_ids(report):
        return {eid for row in report['unknowns'] if row['code'] == 'support_contact_unknown'
                for eid in row['entity_ids']}

    def test_legacy_call_retains_contact_unknowns(self):
        report = room.evaluate_room_program(self.manifest, self.program)
        self.assertEqual(self.unknown_ids(report), {'cup', 'bowl'})

    def test_current_sampled_contacts_resolve_only_support_unknowns(self):
        before = copy.deepcopy((self.manifest, self.program, self.evidence))
        result = self.evaluate()
        self.assertTrue(result['passed'], result)
        self.assertFalse(result['physical_qualified'])
        self.assertFalse(result['whole_task_acceptance'])
        self.assertEqual((self.manifest, self.program, self.evidence), before)

    def test_file_hashes_are_checked_once_per_evaluation(self):
        geometry = importlib.import_module('engine.geometry_validation')
        with mock.patch.object(geometry, '_file_sha256', wraps=geometry._file_sha256) as hashed:
            self.assertTrue(self.evaluate()['passed'])
        self.assertCountEqual([call.args[0] for call in hashed.call_args_list],
                              list(self.evidence['input_sha256']))

    def test_missing_entity_contact_does_not_clear_other_unknowns(self):
        self.evidence['contact_checks'] = [r for r in self.evidence['contact_checks']
                                           if r['entity_id'] != 'bowl']
        self.assertEqual(self.unknown_ids(self.evaluate()), {'bowl'})

    def test_failed_or_unrelated_contact_cannot_certify_entity(self):
        for patch in (dict(passed=False), dict(support_entity_id='bowl'),
                      dict(entity_id='unrelated'), dict(method='visual_bbox'),
                      dict(passed=1)):
            with self.subTest(patch=patch):
                evidence = copy.deepcopy(self.evidence)
                evidence['contact_checks'][1].update(patch)
                self.assertIn('cup', self.unknown_ids(self.evaluate(evidence)))

    def test_summary_flags_without_actual_measurements_cannot_certify_contact(self):
        for patch in (dict(gaps_m=[]), dict(gaps_m=[None]*4), dict(sample_count=3),
                      dict(sample_count=True), dict(gaps_m=[0, 0, 0, 1e-3]),
                      dict(gaps_m=[0, 0, 0, float('nan')]),
                      dict(gaps_m=[0, 0, 0, True]), dict(support_coverage=.5),
                      dict(unsupported_area_m2=1.),
                      dict(unsupported_area_m2=-1), dict(method=None)):
            with self.subTest(patch=patch):
                evidence = copy.deepcopy(self.evidence)
                evidence['contact_checks'][1].update(patch)
                self.assertIn('cup', self.unknown_ids(self.evaluate(evidence)))
        for key in ('gaps_m', 'sample_count', 'support_coverage', 'unsupported_area_m2'):
            evidence = copy.deepcopy(self.evidence)
            evidence['contact_checks'][1].pop(key)
            self.assertIn('cup', self.unknown_ids(self.evaluate(evidence)), key)

    def test_duplicate_conflicting_contacts_cannot_select_a_passing_row(self):
        duplicate = copy.deepcopy(self.evidence['contact_checks'][1])
        duplicate['passed'] = False
        self.evidence['contact_checks'].append(duplicate)
        self.assertIn('cup', self.unknown_ids(self.evaluate()))

    def test_partial_entity_records_cannot_hide_behind_a_complete_summary(self):
        for patch in (dict(complete=False), dict(status='pending'),
                      dict(pending_fields=['support_geometry:cup']),
                      dict(support_type='suspended')):
            with self.subTest(patch=patch):
                evidence = copy.deepcopy(self.evidence)
                evidence['contact_checks'][1].update(patch)
                self.assertIn('cup', self.unknown_ids(self.evaluate(evidence)))

    def test_contact_method_must_match_the_declared_mechanism(self):
        self.manifest['entities'][1]['support_type'] = 'suspended'
        self.evidence = self.receipt()
        self.assertIn('cup', self.unknown_ids(self.evaluate()))

    def test_partial_failed_or_unbound_receipts_keep_unknowns(self):
        for patch in (dict(status='pending'), dict(status='failed'), dict(complete=False),
                      dict(inputs_unchanged=False), dict(manifest_fingerprint='0'*64),
                      dict(manifest_sha256='0'*64), dict(scene_sha256='0'*64),
                      dict(input_sha256={}), dict(entity_readbacks={}),
                      dict(contact_tolerance_m=.005), dict(physical_qualified=True),
                      dict(schema='other'), dict(pending_fields=['support_geometry:cup']),
                      dict(provenance={})):
            with self.subTest(patch=patch):
                evidence = copy.deepcopy(self.evidence)
                evidence.update(patch)
                self.assertEqual(self.unknown_ids(self.evaluate(evidence)), {'cup', 'bowl'})

    def test_changed_scene_or_manifest_bytes_reject_retained_receipt(self):
        for path in (self.manifest_path, self.scene_path, self.mesh_path):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(original + b'changed')
                self.assertEqual(self.unknown_ids(self.evaluate()), {'cup', 'bowl'})
                path.write_bytes(original)

    def test_scene_and_manifest_hashes_must_pin_corresponding_files(self):
        self.evidence['input_sha256'] = {str(self.manifest_path): sha(self.manifest_path)}
        self.assertEqual(self.unknown_ids(self.evaluate()), {'cup', 'bowl'})
        evidence = self.receipt()
        unrelated = self.root / 'other.json'
        unrelated.write_text('{}')
        evidence['manifest_sha256'] = sha(unrelated)
        evidence['input_sha256'] = {str(unrelated): sha(unrelated),
                                     str(self.scene_path): sha(self.scene_path)}
        self.assertEqual(self.unknown_ids(self.evaluate(evidence)), {'cup', 'bowl'})

    def test_changed_pose_or_readback_cannot_reuse_contact(self):
        self.manifest['entities'][1]['base_z_m'] += .1
        self.assertEqual(self.unknown_ids(self.evaluate()), {'cup', 'bowl'})
        self.evidence = self.receipt()
        self.evidence['entity_readbacks']['cup']['base_z_m'] -= .1
        self.assertIn('cup', self.unknown_ids(self.evaluate()))

    def test_valid_contact_does_not_clear_missing_footprint_or_height(self):
        self.manifest['entities'][1].pop('footprint_polygon_xy_m')
        self.manifest['entities'][1].pop('base_z_m')
        self.manifest_path.write_text(json.dumps(self.manifest))
        self.evidence.update(manifest_fingerprint=room._fingerprint(self.manifest),
                             manifest_sha256=sha(self.manifest_path))
        self.evidence['input_sha256'][str(self.manifest_path)] = sha(self.manifest_path)
        result = self.evaluate()
        self.assertFalse(result['passed'])
        self.assertTrue({'footprint_unknown', 'height_unknown'} <=
                        {row['code'] for row in result['unknowns']})

    def overlapping_scene(self):
        bowl = self.manifest['entities'][2]
        bowl['center_xy_m'] = [value - .7 for value in bowl['center_xy_m']]
        for point in bowl['footprint_polygon_xy_m'] + bowl['world_bbox_m']:
            point[0] -= .7
            point[1] -= .7
        self.evidence = self.receipt()

    def test_exact_pair_can_adjudicate_coarse_occupancy(self):
        self.overlapping_scene()
        legacy = room.evaluate_room_program(self.manifest, self.program)
        self.assertIn('occupancy_conflict', {r['code'] for r in legacy['issues']})
        self.evidence['pair_checks'] = [dict(left='cup', right='bowl',
                                             passed=True, overlap_volume_m3=0.)]
        self.assertTrue(self.evaluate()['passed'], self.evaluate())

    def test_missing_unrelated_failed_or_nonexact_pair_keeps_occupancy(self):
        self.overlapping_scene()
        for pair in (None, dict(left='table', right='cup', passed=True, overlap_volume_m3=0),
                     dict(left='cup', right='bowl', passed=False, overlap_volume_m3=.001),
                     dict(left='cup', right='bowl', passed=True, overlap_volume_m3=.001),
                     dict(left='cup', right='bowl', passed=True),
                     dict(left='cup', right='bowl', passed=True, overlap_volume_m3=float('nan'))):
            with self.subTest(pair=pair):
                evidence = copy.deepcopy(self.evidence)
                evidence['pair_checks'] = [] if pair is None else [pair]
                self.assertIn('occupancy_conflict',
                              {r['code'] for r in self.evaluate(evidence)['issues']})
        self.evidence.update(collision_method='aabb', pair_checks=[
            dict(left='cup', right='bowl', passed=True, overlap_volume_m3=0)])
        self.assertIn('occupancy_conflict', {r['code'] for r in self.evaluate()['issues']})

    def test_pair_record_must_be_complete_and_use_exact_intersection(self):
        self.overlapping_scene()
        for patch in (dict(method='saved_mesh_aabb_separation'), dict(complete=False),
                      dict(status='pending')):
            with self.subTest(patch=patch):
                evidence = copy.deepcopy(self.evidence)
                evidence['pair_checks'] = [dict(left='cup', right='bowl', passed=True,
                    overlap_volume_m3=0, **patch)]
                self.assertIn('occupancy_conflict',
                              {r['code'] for r in self.evaluate(evidence)['issues']})

    def test_pair_success_does_not_override_a_conflicting_duplicate(self):
        self.overlapping_scene()
        self.evidence['pair_checks'] = [
            dict(left='cup', right='bowl', passed=True, overlap_volume_m3=0),
            dict(left='bowl', right='cup', passed=False, overlap_volume_m3=.1)]
        self.assertIn('occupancy_conflict', {r['code'] for r in self.evaluate()['issues']})

    def test_unrelated_failure_does_not_blanket_discard_measured_contacts(self):
        self.evidence['geometry_passed'] = False
        self.evidence['contact_checks'][2]['passed'] = False
        self.evidence['diagnostics'] = [dict(code='support_contact_invalid',
            entity_ids=['bowl'], support_entity_id='table')]
        self.assertEqual(self.unknown_ids(self.evaluate()), {'bowl'})

    def test_pending_unrelated_contact_known_resolves_only_known_scope(self):
        self.evidence.update(status='pending', complete=False,
                             pending_fields=['non_solid_mesh:bowl'])
        self.evidence['contact_checks'][1].update(complete=True, status='measured', pending_fields=[])
        self.evidence['contact_checks'][2].update(complete=False, status='pending',
            passed=None, pending_fields=['support_target_geometry:bowl:open'])
        result = self.evaluate()
        self.assertEqual(self.unknown_ids(result), {'bowl'})
        self.assertFalse(result['passed'])
        self.evidence['contact_checks'][1].pop('complete')
        self.assertEqual(self.unknown_ids(self.evaluate()), {'cup', 'bowl'})

    def test_pending_receipt_requires_complete_exact_local_pair(self):
        self.overlapping_scene()
        self.evidence.update(status='pending', complete=False, pending_fields=['non_solid_mesh:unrelated'])
        for contact in self.evidence['contact_checks']:
            contact.update(complete=True, status='measured', pending_fields=[])
        self.evidence['pair_checks'] = [dict(left='cup', right='bowl', passed=True,
            overlap_volume_m3=0., complete=True, status='measured', method='manifold3d_solid_intersection')]
        self.assertTrue(self.evaluate()['passed'], self.evaluate())
        self.evidence['pair_checks'][0]['complete'] = False
        self.assertIn('occupancy_conflict', {r['code'] for r in self.evaluate()['issues']})

    def audit_current_scene(self):
        geometry = importlib.import_module('engine.geometry_validation')
        box = importlib.import_module('engine.tests.test_geometry_validation').box
        payload = dict(world_vertices=True, source_blend_sha256=sha(self.scene_path),
            meshes=[box('floor', [0, 0, -.2], [6, 6, 0])] + [
                box(e['entity_id'], *e['world_bbox_m'], entity_id=e['entity_id'])
                for e in self.manifest['entities']])
        self.mesh_path.write_bytes(gzip.compress(json.dumps(payload).encode()))
        self.evidence = self.receipt()
        measured = geometry.audit_meshes(self.manifest, payload, {})
        provenance = self.evidence['provenance']
        self.evidence.update(measured)
        self.evidence['provenance'].update(provenance)

    def test_real_closed_solid_audit_contacts_are_consumed(self):
        self.audit_current_scene()
        self.assertTrue(self.evidence['geometry_passed'], self.evidence)
        self.assertTrue(self.evaluate()['passed'], self.evaluate())

    def test_real_floating_child_does_not_discard_another_measured_contact(self):
        bowl = self.manifest['entities'][2]
        bowl['base_z_m'] += .01
        for point in bowl['world_bbox_m']:
            point[2] += .01
        self.audit_current_scene()
        self.assertFalse(self.evidence['geometry_passed'])
        self.assertEqual(self.unknown_ids(self.evaluate()), {'bowl'})

    def installation_scene(self):
        geometry = importlib.import_module('engine.geometry_validation')
        box = importlib.import_module('engine.tests.test_geometry_validation').box
        cup = self.manifest['entities'][1]
        cup.pop('supported_by_entity_id')
        self.manifest['floor_plan'].update(wall_thickness_m=.2, topology_adjacencies=[])
        cup.update(self.entity('cup', [5.695, 1.2, 1.2], [5.895, 1.4, 1.5]))
        cup.update(support_type='wall', wall_anchor='E', asset_sha256='a'*64,
            runtime_sha256='b'*64, canonical_transform=[1, 0, 0, 0, 0, 1, 0, 0,
                                                       0, 0, 1, 0, 0, 0, 0, 1])
        payload = dict(world_vertices=True, source_blend_sha256=sha(self.scene_path),
            meshes=[box('floor', [0, 0, -.2], [6, 6, 0]),
                    box('wall', [5.9, 1.1, 1.1], [6.1, 1.5, 1.6])] + [
                box(e['entity_id'], *e['world_bbox_m'], entity_id=e['entity_id'])
                for e in self.manifest['entities']])
        installation = dict(schema='rhg.source-installation-gap.v1', entity_id='cup',
            support_type='wall', wall_anchor='E', target_mesh_names=['wall'], gap_m=.005,
            source_identity={key: cup[key] for key in
                             ('asset_id', 'asset_sha256', 'runtime_sha256', 'canonical_transform')},
            scene_sha256=sha(self.scene_path), mesh_fingerprint=geometry.fingerprint(payload['meshes']))
        path = self.root / 'installation.json'
        path.write_text(json.dumps(installation))
        cup['installation_gap'] = dict(gap_m=.005, evidence_path=str(path), evidence_sha256=sha(path))
        self.program = room.compile_room_program(self.manifest,
            dict(mode='locked', furniture=[dict(entity_id=e['entity_id'], asset_id=e['asset_id'])
                                            for e in self.manifest['entities']]))
        self.mesh_path.write_bytes(gzip.compress(json.dumps(payload).encode()))
        self.evidence = self.receipt()
        provenance = self.evidence['provenance']
        measured = geometry.audit_meshes(self.manifest, payload, {})
        self.assertTrue(measured['geometry_passed'], measured)
        self.evidence.update(measured)
        self.evidence['provenance'].update(provenance)
        self.evidence['input_sha256'].update(measured['evidence_input_sha256'])
        return path

    def test_source_bound_nominal_wall_gap_is_consumed_without_mesh_payload(self):
        self.installation_scene()
        cup = self.manifest['entities'][1]
        self.assertTrue(self.evaluate()['passed'], self.evaluate())

    def test_forged_nominal_wall_measurements_remain_unknown(self):
        self.installation_scene()
        for patch in (dict(expected_gap_m=0), dict(expected_gap_m=.006),
                      dict(expected_gap_m=float('nan')), dict(installation_evidence={}),
                      dict(target_mesh_names=['unrelated']), dict(gaps_m=[.011]*6)):
            with self.subTest(patch=patch):
                evidence = copy.deepcopy(self.evidence)
                evidence['contact_checks'][1].update(patch)
                self.assertIn('cup', self.unknown_ids(self.evaluate(evidence)))
        for key in ('evidence_path', 'evidence_sha256', 'scene_sha256', 'mesh_fingerprint'):
            evidence = copy.deepcopy(self.evidence)
            evidence['contact_checks'][1]['installation_evidence'][key] = '0'*64
            self.assertIn('cup', self.unknown_ids(self.evaluate(evidence)), key)

    def test_stale_or_unpinned_installation_receipt_remains_unknown(self):
        path = self.installation_scene()
        evidence = copy.deepcopy(self.evidence)
        del evidence['input_sha256'][str(path.resolve())]
        self.assertIn('cup', self.unknown_ids(self.evaluate(evidence)))
        path.write_text('{}')
        self.assertIn('cup', self.unknown_ids(self.evaluate()))

    def test_source_identity_must_match_pinned_installation_receipt(self):
        self.installation_scene()
        self.manifest['entities'][1]['asset_sha256'] = 'e'*64
        self.manifest_path.write_text(json.dumps(self.manifest))
        self.evidence.update(manifest_fingerprint=room._fingerprint(self.manifest),
                             manifest_sha256=sha(self.manifest_path))
        self.evidence['input_sha256'][str(self.manifest_path)] = sha(self.manifest_path)
        self.assertIn('cup', self.unknown_ids(self.evaluate()))


class RoomSeamEvidenceTests(unittest.TestCase):
    def setUp(self):
        fixtures = importlib.import_module(
            'engine.tests.test_seam_feedback')
        self.fixture = fixtures.SeamFeedbackTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def measured(self, **options):
        manifest, evidence = self.fixture.measured(**options)
        for entity in manifest['entities']:
            entity['asset_id'] = 'asset-' + entity['entity_id']
        path = self.fixture.root/'manifest.json'
        path.write_text(json.dumps(manifest))
        evidence.update(manifest_fingerprint=room._fingerprint(manifest), manifest_sha256=sha(path))
        evidence['input_sha256'][str(path)] = sha(path)
        return manifest, evidence

    def unknowns(self, manifest, evidence):
        program = room.compile_room_program(manifest, dict(task_kind='scene_generation',
            mode='locked', furniture=[dict(entity_id=e['entity_id'], asset_id=e['asset_id'])
                                     for e in manifest['entities']]))
        report = room.evaluate_room_program(manifest, program, geometry_evidence=evidence)
        return RoomGeometryEvidenceTests.unknown_ids(report)

    def test_bound_actual_seam_resolves_room_support_with_raw_misses_retained(self):
        for center_vertex in (False, True):
            manifest, evidence = self.measured(center_vertex=center_vertex)
            before = copy.deepcopy((manifest, evidence))
            with self.subTest(center_vertex=center_vertex):
                self.assertNotIn('cooktop', self.unknowns(manifest, evidence))
                self.assertEqual((manifest, evidence), before)

    def test_forged_negative_or_excess_supported_gap_stays_unknown(self):
        for gap in (-1e-15, 1.01e-5):
            manifest, evidence = self.measured()
            self.fixture.contact(evidence)['gaps_m'][0] = gap
            self.fixture.rebind(evidence)
            with self.subTest(gap=gap):
                self.assertIn('cooktop', self.unknowns(manifest, evidence))

    def test_partial_contact_or_unknown_summary_stays_unknown(self):
        for change in ('contact', 'summary', 'missing_summary', 'malformed_summary'):
            manifest, evidence = self.measured()
            if change == 'contact':
                self.fixture.contact(evidence).update(complete=False, status='pending',
                    pending_fields=['support_geometry:cooktop'])
                evidence.update(status='pending', complete=False,
                    pending_fields=['support_geometry:cooktop'])
            elif change == 'summary':
                evidence['entity_checks']['cooktop']['solid_complete'] = False
            elif change == 'missing_summary':
                evidence['entity_checks'].pop('cooktop')
            else:
                evidence['entity_checks'] = []
            self.fixture.rebind(evidence)
            with self.subTest(change=change):
                self.assertIn('cooktop', self.unknowns(manifest, evidence))

    def test_stale_export_or_missing_helper_pin_stays_unknown(self):
        for change in ('export', 'pin'):
            manifest, evidence = self.measured()
            if change == 'export':
                Path(evidence['provenance']['mesh_path']).write_bytes(b'changed saved export')
            else:
                evidence['input_sha256'].pop(str(Path(room.__file__).with_name('saved_mesh_seams.py')))
            with self.subTest(change=change):
                self.assertIn('cooktop', self.unknowns(manifest, evidence))


if __name__ == '__main__':
    unittest.main()
