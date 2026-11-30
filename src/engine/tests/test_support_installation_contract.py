"""Typed support and scene-bound installation evidence, using actual solids."""
import copy
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engine import geometry_validation as geometry
from engine import support_contract as contracts
from engine.tests.test_geometry_validation import box, entity


class SupportInstallationContractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.row = entity('cabinet', [0, 0, 1], [1, 1, 2])
        self.row.update(support_type='wall', wall_anchor='E', asset_id='native',
                        asset_sha256='a'*64, runtime_sha256='b'*64,
                        canonical_transform=[1, 0, 0, 0, 0, 1, 0, 0,
                                             0, 0, 1, 0, 0, 0, 0, 1])
        self.payload = dict(world_vertices=True, source_blend_sha256='c'*64,
            source_runtime_sha256='d'*64, meshes=[
                box('wall', [1.005, -2, 0], [1.2, 2, 3]),
                box('cabinet', [0, 0, 1], [1, 1, 2], 'cabinet')])
        self.plan = dict(wall_thickness_m=.2,
            rooms=[dict(room_id='room', bounds_m=[-2., -2., 1.105, 2.])])

    def receipt(self, row=None, payload=None, **changes):
        row, payload = row or self.row, payload or self.payload
        value = dict(schema='rhg.source-installation-gap.v1', entity_id=row['entity_id'],
            support_type='wall', wall_anchor='E', target_mesh_names=['wall'], gap_m=.005,
            source_identity={key: row[key] for key in
                ('asset_id', 'asset_sha256', 'runtime_sha256', 'canonical_transform')},
            scene_sha256=payload['source_blend_sha256'],
            mesh_fingerprint=geometry.fingerprint(payload['meshes']))
        value.update(changes)
        path = self.root / 'installation.json'
        path.write_text(json.dumps(value))
        row['installation_gap'] = dict(gap_m=.005, evidence_path=str(path),
            evidence_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        return path

    def audit(self, rows=None, payload=None):
        manifest = dict(entities=rows or [self.row])
        if rows is None and 'installation_gap' not in self.row:
            manifest['floor_plan'] = self.plan
        return geometry.audit_meshes(manifest, payload or self.payload, {})

    def test_wall_gap_uses_authorized_range_without_nominal_receipt(self):
        self.row['layout_slot_id'] = 'kitchen_upper_cabinet'
        result = self.audit()
        self.assertTrue(result['geometry_passed'], result)
        contact = result['contact_checks'][0]
        self.assertEqual(contact['expected_gap_m'], 0.)
        self.assertEqual(contact['accepted_gap_range_m'], [0., .01])
        self.assertFalse(contact['nominal_gap_match'])
        self.assertNotIn('installation_evidence', contact)
        self.assertEqual(result['contact_tolerance_m'], 1e-5)

    def test_native_on_top_rows_preserve_wall_inset_and_surface_semantics(self):
        # Semantic fields retained in the three real cases and case03's bound manifest.
        rows = [
            dict(entity_id='kitchen__cabinet__02__fixed_upper_wall_cabinet',
                 layout_slot_id='kitchen_upper_cabinet', wall_anchor='N',
                 layout_relation='wall_mounted_upper_cabinets_above_counter_run'),
            dict(entity_id='kitchen__range_hood__01__real_range_hood',
                 layout_slot_id='kitchen_range_hood', wall_anchor='N',
                 layout_relation='wall_mounted_extractor_above_wok_cooktop'),
            dict(entity_id='bath__mirror__01__real_mirror',
                 layout_slot_id='bath_mirror', wall_anchor='S'),
            dict(entity_id='master__television__01__real_bed_foot_wall_mounted_tv',
                 layout_slot_id='master_television', wall_anchor='W',
                 layout_relation='wall_mounted_tv_at_bed_foot'),
            dict(entity_id='kitchen__sink__01__real_integrated_sink',
                 layout_slot_id='kitchen_sink', wall_anchor='N',
                 layout_relation='wash_zone_on_counter'),
            dict(entity_id='dining__cup__02__cup_1'),
        ]
        for row, expected in zip(rows, ('wall', 'wall', 'wall', 'wall', 'inset', 'surface')):
            with self.subTest(entity_id=row['entity_id']):
                row.update(support_relation='on_top', supported_by_entity_id='parent')
                result = contracts.resolve_support_contract(
                    row, {row['entity_id']: row, 'parent': dict(entity_id='parent')})
                self.assertEqual(result['support_type'], expected)
                self.assertEqual(result['status'], 'ready')
                self.assertEqual(result['expected_gap_m'], 0.)

    def test_legacy_on_top_without_parent_never_falls_back_to_floor(self):
        row = dict(entity_id='cup', support_relation='on_top')
        result = contracts.resolve_support_contract(row, {'cup': row})
        self.assertEqual(result['support_type'], 'surface')
        self.assertEqual(result['pending_fields'], ['support_parent:cup'])

    def test_explicit_support_type_still_overrides_legacy_on_top(self):
        for kind in ('surface', 'suspended', 'multi_support', 'magnetic', 'on_top'):
            with self.subTest(support_type=kind):
                row = dict(entity_id='a', support_type=kind, support_relation='on_top',
                    layout_slot_id='kitchen_upper_cabinet', wall_anchor='N',
                    supported_by_entity_id='parent')
                result = contracts.resolve_support_contract(
                    row, {'a': row, 'parent': dict(entity_id='parent')})
                self.assertEqual(result['support_type'], kind)
                self.assertEqual(result['status'], 'ready' if kind == 'surface' else 'pending')

    def test_unknown_relation_stays_pending_despite_native_mount_metadata(self):
        row = dict(entity_id='a', support_relation='unverified_mount',
                   layout_slot_id='kitchen_upper_cabinet', wall_anchor='N',
                   supported_by_entity_id='parent')
        result = contracts.resolve_support_contract(
            row, {'a': row, 'parent': dict(entity_id='parent')})
        self.assertEqual(result['support_type'], 'unverified_mount')
        self.assertEqual(result['pending_fields'], ['unsupported_support_type:a'])

    def test_legacy_wall_on_top_uses_authorized_five_mm_gap(self):
        self.row.pop('support_type')
        self.row.update(support_relation='on_top', layout_slot_id='kitchen_upper_cabinet')
        result = self.audit()
        self.assertEqual(result['contact_checks'][0]['support_type'], 'wall')
        self.assertTrue(result['contact_checks'][0]['complete'])
        self.assertTrue(result['contact_checks'][0]['passed'])
        self.assertTrue(result['geometry_passed'], result)
        self.assertEqual(result['contact_checks'][0]['expected_gap_m'], 0.)
        self.assertEqual(result['contact_checks'][0]['accepted_gap_range_m'], [0., .01])
        self.assertNotIn('installation_evidence', result['contact_checks'][0])
        self.assertEqual(result['contact_tolerance_m'], 1e-5)

    def test_source_bound_nominal_gap_stays_separate_from_authorized_range(self):
        self.receipt()
        result = self.audit()
        self.assertTrue(result['geometry_passed'], result)
        contact = result['contact_checks'][0]
        self.assertEqual(contact['support_type'], 'wall')
        self.assertEqual(contact['expected_gap_m'], .005)
        self.assertTrue(contact['nominal_gap_match'])
        self.assertEqual(contact['accepted_gap_range_m'], [0., .01])
        self.assertEqual(contact['installation_evidence']['scene_sha256'], 'c'*64)
        self.assertEqual(contact['target_mesh_names'], ['wall'])

    def test_replayed_or_rebound_installation_receipts_remain_pending(self):
        mutations = [dict(scene_sha256='e'*64), dict(mesh_fingerprint='e'*64),
            dict(entity_id='other'), dict(wall_anchor='W'), dict(support_type='surface'),
            dict(source_identity={}), dict(gap_m=.006), dict(target_mesh_names=['missing'])]
        for change in mutations:
            with self.subTest(change=change):
                self.receipt(**change)
                result = self.audit()
                self.assertFalse(result['complete'], result)
                self.assertFalse(result['geometry_passed'], result)
                self.assertTrue(any('installation_evidence' in p for p in result['pending_fields']))

    def test_changed_receipt_bytes_cannot_authorize_gap(self):
        path = self.receipt()
        path.write_text('{}')
        result = self.audit()
        self.assertFalse(result['complete'], result)

    def test_authorized_range_still_rejects_negative_excess_and_missing_wall_gaps(self):
        for x, accepted in ((1.0051, True), (1.01, True),
                            (.999999, False), (1.010001, False), (1.02, False)):
            with self.subTest(x=x):
                payload = copy.deepcopy(self.payload)
                payload['meshes'][0] = box('wall', [x, -2, 0], [1.2, 2, 3])
                self.receipt(payload=payload)
                result = self.audit(payload=payload)
                self.assertTrue(result['complete'], result)
                self.assertIs(result['geometry_passed'], accepted, result)
                self.assertIs(result['contact_checks'][0]['passed'], accepted)
                self.assertFalse(result['contact_checks'][0]['nominal_gap_match'])
        payload = copy.deepcopy(self.payload)
        payload['meshes'][0] = box('wall', [1.005, 3, 0], [1.2, 4, 3])
        self.receipt(payload=payload)
        self.assertFalse(self.audit(payload=payload)['geometry_passed'])

    def test_installation_gap_cannot_waive_solid_penetration(self):
        payload = copy.deepcopy(self.payload)
        payload['meshes'].append(box('obstruction', [.9, .2, 1.2], [1.1, .8, 1.8]))
        self.receipt(payload=payload)
        result = self.audit(payload=payload)
        self.assertTrue(result['contact_checks'][0]['passed'], result)
        self.assertFalse(result['geometry_passed'])
        self.assertTrue(any(d['code'] == 'collision' for d in result['diagnostics']))

    def test_typed_unimplemented_support_never_falls_back_to_floor(self):
        for support_type in ('suspended', 'multi_support', 'magnetic', 'wall'):
            with self.subTest(support_type=support_type):
                row = entity('a', [0, 0, 0], [1, 1, 1])
                row['support_type'] = support_type
                payload = dict(world_vertices=True, meshes=[
                    box('floor', [-3, -3, -.2], [3, 3, 0]),
                    box('a', [0, 0, 0], [1, 1, 1], 'a')])
                result = self.audit([row], payload)
                self.assertFalse(result['complete'], result)
                self.assertFalse(result['geometry_passed'], result)
                self.assertEqual(result['contact_checks'][0]['status'], 'pending')

    def test_floor_surface_and_inset_types_are_distinct(self):
        rows = [entity('table', [0, 0, 0], [2, 2, 1]),
                entity('cup', [.2, .2, 1], [.8, .8, 1.4], 'table')]
        rows[1]['support_type'] = 'surface'
        payload = dict(world_vertices=True, meshes=[
            box('floor', [-3, -3, -.2], [3, 3, 0]),
            box('table', [0, 0, 0], [2, 2, 1], 'table'),
            box('cup', [.2, .2, 1], [.8, .8, 1.4], 'cup')])
        result = self.audit(rows, payload)
        self.assertTrue(result['geometry_passed'], result)
        self.assertEqual([c['support_type'] for c in result['contact_checks']], ['floor', 'surface'])
        rows[1]['support_type'] = 'inset'
        result = self.audit(rows, payload)
        self.assertEqual(result['contact_checks'][1]['method'], 'declared_installation_surface_distance')

    def test_local_contacts_and_pairs_survive_unrelated_open_geometry(self):
        rows = [entity('a', [0, 0, 0], [1, 1, 1]),
                entity('b', [2, 0, 0], [3, 1, 1])]
        open_mesh = box('open', [2, 0, 0], [3, 1, 1], 'b')
        open_mesh['triangles'].pop()
        payload = dict(world_vertices=True, source_blend_sha256='c'*64, meshes=[
            box('floor', [-3, -3, -.2], [4, 4, 0]),
            box('a', [0, 0, 0], [1, 1, 1], 'a'), open_mesh])
        # An open part with no collision proxy stays pending (unresolvable geometry).
        with patch.object(geometry, '_proxy_solid', return_value=(None, None)):
            result = self.audit(rows, payload)
        self.assertFalse(result['complete'])
        self.assertTrue(result['entity_checks']['a']['geometry_passed'], result)
        self.assertFalse(result['entity_checks']['b']['solid_complete'])
        pair = next(p for p in result['pair_checks'] if p['left'] == 'a' and p['right'] == 'b')
        self.assertTrue(pair['complete'])
        self.assertTrue(pair['passed'])
        self.assertEqual(pair['method'], 'saved_mesh_aabb_separation')
        self.assertEqual(result['provenance']['scene_sha256'], 'c'*64)
        self.assertEqual(result['provenance']['mesh_fingerprint'], geometry.fingerprint(payload['meshes']))

    def test_overlapping_open_mesh_keeps_only_affected_pairs_pending(self):
        row = entity('a', [0, 0, 0], [1, 1, 1])
        open_mesh = box('open', [.5, .5, .5], [2, 2, 2])
        open_mesh['triangles'].pop()
        payload = dict(world_vertices=True, meshes=[
            box('floor', [-3, -3, -.2], [3, 3, 0]),
            box('a', [0, 0, 0], [1, 1, 1], 'a'), open_mesh])
        result = self.audit([row], payload)
        self.assertTrue(result['entity_checks']['a']['contact_passed'], result)
        self.assertTrue(result['entity_checks']['a']['contact_complete'])
        self.assertEqual(result['contact_checks'][0]['gaps_m'], [0.] * 6)
        self.assertFalse(result['entity_checks']['a']['collision_complete'])
        self.assertIsNone(result['entity_checks']['a']['collision_passed'])
        self.assertFalse(result['complete'])
        self.assertFalse(result['geometry_passed'])
        pair = next(p for p in result['pair_checks'] if p['right'] == 'shell:open')
        self.assertFalse(pair['complete'])
        self.assertIsNone(pair['passed'])

    def test_open_floor_contact_is_measured_while_volume_stays_pending(self):
        self.assertEqual(Path(geometry.__file__).resolve(),
                         Path(__file__).resolve().parents[1] / 'geometry_validation.py')
        row = entity('a', [0, 0, 0], [1, 1, 1])
        open_floor = box('open_floor', [-1, -1, -.2], [2, 2, 0])
        open_floor['triangles'].pop()
        payload = dict(world_vertices=True, meshes=[open_floor,
            box('other_floor', [3, 3, -.2], [4, 4, 0]),
            box('a', [0, 0, 0], [1, 1, 1], 'a')])
        result = self.audit([row], payload)
        contact = result['contact_checks'][0]
        self.assertTrue(contact['complete'], result)
        self.assertTrue(contact['passed'], result)
        self.assertEqual(contact['gaps_m'], [0.] * 6)
        self.assertEqual(contact['evidence_scope'], 'sampled_surface_contact_only')
        self.assertFalse(contact['physical_qualified'])
        self.assertFalse(contact['whole_task_acceptance'])
        self.assertFalse(result['entity_checks']['a']['collision_complete'])
        self.assertIsNone(result['entity_checks']['a']['collision_passed'])
        pair = next(p for p in result['pair_checks'] if p['right'] == 'shell:open_floor')
        self.assertFalse(pair['complete'])
        self.assertIsNone(pair['passed'])
        self.assertFalse(result['complete'])
        self.assertFalse(result['geometry_passed'])
        self.assertFalse(any(d['code'] == 'support_contact_invalid' for d in result['diagnostics']))

    def test_installation_gap_cannot_relax_other_entities_floor_contact(self):
        self.receipt()
        rows = [self.row, entity('floating', [0, -1, .005], [.5, -.5, .505])]
        payload = copy.deepcopy(self.payload)
        payload['meshes'].extend([box('floor', [-2, -2, -.2], [2, 2, 0]),
            box('floating', [0, -1, .005], [.5, -.5, .505], 'floating')])
        self.receipt(payload=payload)
        result = self.audit(rows, payload)
        contacts = {c['entity_id']: c for c in result['contact_checks']}
        self.assertTrue(contacts['cabinet']['passed'])
        self.assertFalse(contacts['floating']['passed'])
        self.assertFalse(result['geometry_passed'])

    def test_non_wall_installation_gap_is_pending(self):
        row = entity('a', [0, 0, 0], [1, 1, 1])
        row.update(support_type='floor', installation_gap=dict(gap_m=.005,
            evidence_path=str(self.root / 'no_receipt'), evidence_sha256='a'*64))
        result = self.audit([row], dict(world_vertices=True, meshes=[
            box('floor', [-2, -2, -.2], [2, 2, 0]), box('a', [0, 0, 0], [1, 1, 1], 'a')]))
        self.assertFalse(result['complete'])
        self.assertIsNone(result['contact_checks'][0]['passed'])

    def test_saved_audit_worker_retains_partial_provenance_without_blender(self):
        manifest_path = self.root / 'manifest.json'
        scene_path = self.root / 'scene.blend'
        manifest = dict(scene_id='scene', entities=[self.row], floor_plan=self.plan)
        manifest_path.write_text(json.dumps(manifest))
        scene_path.write_bytes(b'saved scene fixture')
        payload = copy.deepcopy(self.payload)
        payload['source_blend_sha256'] = hashlib.sha256(scene_path.read_bytes()).hexdigest()
        payload['meshes'].append(box('open', [4, 4, 0], [5, 5, 1]))
        payload['meshes'][-1]['triangles'].pop()

        def exported(manifest_path, scene, output, **kwargs):
            mesh_path = output.parent / 'geometry/physical_meshes.json.gz'
            mesh_path.parent.mkdir()
            with gzip.open(mesh_path, 'wt') as stream:
                json.dump(payload, stream)
            return dict(input_sha256={})

        with patch('engine.real_test.measure_saved_scene.measure_saved_scene',
                   side_effect=exported):
            result = geometry.validate_generated_scene(dict(geometry_validation={}),
                manifest_path, self.root / 'audit', timeout_s=20)
        self.assertEqual(result['status'], 'pending', result)
        self.assertTrue(geometry.evidence_current(manifest, result), result)
        self.assertFalse(geometry.evidence_matches(manifest, result))
        self.assertTrue(result['contact_checks'][0]['complete'])
        self.assertEqual(result['provenance']['scene_path'], str(scene_path.resolve()))
        self.assertEqual(result['provenance']['mesh_sha256'], geometry._file_sha256(
            result['provenance']['mesh_path']))

    def test_relationships_are_validated_even_for_open_entities(self):
        row = entity('a', [0, 0, 0], [1, 1, 1], 'missing')
        mesh = box('a', [0, 0, 0], [1, 1, 1], 'a')
        mesh['triangles'].pop()
        with self.assertRaisesRegex(ValueError, 'support'):
            self.audit([row], dict(world_vertices=True, meshes=[mesh]))

    def test_classifier_keeps_explicit_type_and_legacy_mount_inference(self):
        for expected, update in [('floor', {}), ('surface', {'support_entity_id': 'table'}),
                ('wall', {'layout_slot_id': 'kitchen_range_hood', 'wall_anchor': 'N'}),
                ('inset', {'layout_slot_id': 'kitchen_sink', 'support_entity_id': 'table'}),
                ('suspended', {'support_type': 'suspended'}),
                ('multi_support', {'support_type': 'multi_support'})]:
            with self.subTest(expected=expected):
                row = dict(entity_id='a', **update)
                contract = contracts.resolve_support_contract(row, {'a': row, 'table': {'entity_id': 'table'}})
                self.assertEqual(contract['support_type'], expected)


class ScopedEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.manifest = dict(entities=[entity('a', [0, 0, 0], [1, 1, 1])])
        self.scene = root / 'scene.blend'
        self.export = root / 'meshes.gz'
        self.scene.write_bytes(b'saved scene fixture')
        self.export.write_bytes(b'saved export fixture')
        pins = {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in (self.scene, self.export)}
        self.evidence = dict(schema=geometry.SCHEMA, status='pending', complete=False,
            inputs_unchanged=True, physical_qualified=False, whole_task_acceptance=False,
            manifest_fingerprint=geometry.fingerprint(self.manifest), input_sha256=pins,
            scene_sha256=pins[str(self.scene)], provenance=dict(scene_path=str(self.scene),
                mesh_path=str(self.export), scene_sha256=pins[str(self.scene)],
                mesh_sha256=pins[str(self.export)]),
            entity_readbacks={'a': dict(world_bbox_m=[[0, 0, 0], [1, 1, 1]])},
            entity_checks={'a': dict(geometry_complete=True, geometry_passed=True)},
            contact_checks=[dict(entity_id='a', complete=True, passed=True)],
            pair_checks=[dict(left='a', right='shell:open', complete=True, passed=True)],
            diagnostics=[dict(code='collision', entity_ids=['a'])], pending_fields=['non_solid_mesh:open'])

    def test_pending_can_be_current_without_becoming_final_acceptance(self):
        self.assertTrue(geometry.evidence_current(self.manifest, self.evidence))
        self.assertFalse(geometry.evidence_matches(self.manifest, self.evidence))
        local = geometry.scoped_evidence(self.manifest, self.evidence, ['a'])
        self.assertTrue(local['entity_checks']['a']['geometry_passed'])
        self.assertEqual(local['diagnostics'][0]['code'], 'collision')
        self.assertEqual(local['pair_checks'][0]['right'], 'shell:open')

    def test_scopes_reject_stale_scene_export_or_manifest(self):
        for path in (self.scene, self.export):
            original = path.read_bytes()
            path.write_bytes(b'changed')
            self.assertFalse(geometry.evidence_current(self.manifest, self.evidence))
            self.assertIsNone(geometry.scoped_evidence(self.manifest, self.evidence, ['a']))
            path.write_bytes(original)
        stale = copy.deepcopy(self.manifest)
        stale['entities'][0]['yaw_deg'] = 90
        self.assertFalse(geometry.evidence_current(stale, self.evidence))

    def test_scopes_do_not_expose_unrequested_or_unverified_entities(self):
        self.assertIsNone(geometry.scoped_evidence(self.manifest, self.evidence, ['missing']))
        forged = copy.deepcopy(self.evidence)
        forged['input_sha256'] = {}
        self.assertFalse(geometry.evidence_current(self.manifest, forged))

    def test_scope_is_a_detached_subset_and_cannot_claim_final_acceptance(self):
        self.evidence['diagnostics'].append(dict(code='collision', entity_ids=['other']))
        local = geometry.scoped_evidence(self.manifest, self.evidence, 'a', include_pairs=False)
        self.assertEqual(local['pair_checks'], [])
        self.assertEqual(len(local['diagnostics']), 1)
        local['entity_readbacks']['a']['world_bbox_m'][0][0] = 99
        self.assertEqual(self.evidence['entity_readbacks']['a']['world_bbox_m'][0][0], 0)
        self.assertFalse(geometry.evidence_matches(self.manifest, local))
        forged = copy.deepcopy(self.evidence)
        forged['status'] = 'failed'
        self.assertFalse(geometry.evidence_current(self.manifest, forged))


if __name__ == '__main__':
    unittest.main()
