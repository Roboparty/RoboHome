"""Static solid geometry, independent of dynamics and robot execution."""
import copy
import importlib
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np


def box(name, low, high, entity_id=None):
    vertices = [[x, y, z] for z in (low[2], high[2])
                for y in (low[1], high[1]) for x in (low[0], high[0])]
    triangles = [[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6],
                 [0, 1, 4], [1, 5, 4], [2, 6, 3], [3, 6, 7],
                 [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]]
    return dict(name=name, entity_id=entity_id, vertices=vertices, triangles=triangles)


def entity(identifier, low, high, parent=None):
    row = dict(entity_id=identifier, room_id='room', role='prop',
        center_xy_m=[(low[i]+high[i])/2 for i in (0, 1)], yaw_deg=0.,
        base_z_m=low[2], dimensions_m=[high[i]-low[i] for i in range(3)],
        world_bbox_m=[list(low), list(high)],
        visual_footprint_polygon_xy_m=[[low[0],low[1]], [high[0],low[1]],
                                     [high[0],high[1]], [low[0],high[1]]])
    if parent:
        row['supported_by_entity_id'] = parent
    return row


class GeometryValidationTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('engine.geometry_validation')

    def audit(self, meshes, rows=None, floor_plan=None):
        if rows is None:
            rows = [entity(mesh['entity_id'], np.min(mesh['vertices'], axis=0).tolist(),
                           np.max(mesh['vertices'], axis=0).tolist())
                    for mesh in meshes if mesh['entity_id'] is not None]
        manifest = dict(entities=rows)
        if floor_plan is not None:
            manifest['floor_plan'] = floor_plan
        return self.module.audit_meshes(manifest, dict(world_vertices=True, meshes=meshes), {})

    def floor(self):
        return box('floor', [-5,-5,-.2], [5,5,0])

    def test_separated_objects_with_floor_contact_pass(self):
        result = self.audit([self.floor(), box('a', [0,0,0], [1,1,1], 'a'),
                             box('b', [2,0,0], [3,1,1], 'b')])
        self.assertTrue(result['complete'], result)
        self.assertTrue(result['geometry_passed'], result)

    def test_touching_objects_are_not_interpenetrating(self):
        result = self.audit([self.floor(), box('a', [0,0,0], [1,1,1], 'a'),
                             box('b', [1,0,0], [2,1,1], 'b')])
        self.assertTrue(result['geometry_passed'], result)

    def test_sub_millimeter_penetration_is_not_blanket_contact(self):
        result = self.audit([self.floor(), box('a', [0,0,0], [1,1,1], 'a'),
                             box('b', [.9999,0,0], [2,1,1], 'b')])
        self.assertTrue(result['complete'], result)
        self.assertFalse(result['geometry_passed'])
        self.assertTrue(any(row['code'] == 'collision' for row in result['diagnostics']))

    def test_fully_contained_solid_is_collision_without_surface_crossing(self):
        result = self.audit([self.floor(), box('outer', [0,0,0], [3,3,3], 'outer'),
                             box('inner', [1,1,1], [2,2,2], 'inner')])
        collisions = [row for row in result['diagnostics'] if row['code'] == 'collision']
        self.assertTrue(collisions, result)
        self.assertGreater(collisions[0]['overlap_volume_m3'], .99)

    def test_cavity_is_not_solid_containment(self):
        m = self.module.solid_backend()
        cavity = m.Manifold.cube((3,3,3)) - m.Manifold.cube((2,2,3)).translate((.5,.5,.2))
        native = cavity.to_mesh64()
        cabinet = dict(name='cabinet', entity_id='cabinet',
            vertices=native.vert_properties[:,:3].tolist(), triangles=native.tri_verts.tolist())
        rows = [entity('cabinet', [0,0,0], [3,3,3]),
                entity('cup', [1,1,.2], [2,2,1.2], 'cabinet')]
        result = self.audit([self.floor(), cabinet, box('cup', [1,1,.2], [2,2,1.2], 'cup')], rows)
        self.assertTrue(result['geometry_passed'], result)

    def test_floating_child_has_actionable_support_diagnostic(self):
        rows = [entity('table', [0,0,0], [2,2,1]),
                entity('cup', [.5,.5,1.2], [1,1,1.7], 'table')]
        result = self.audit([self.floor(), box('table', [0,0,0], [2,2,1], 'table'),
                             box('cup', [.5,.5,1.2], [1,1,1.7], 'cup')], rows)
        self.assertTrue(any(row['code'] == 'support_contact_invalid' and
                            row['entity_ids'] == ['cup'] for row in result['diagnostics']), result)

    def test_support_hole_between_samples_is_not_filled_by_a_bbox(self):
        m = self.module.solid_backend()
        solid = m.Manifold.cube((2,2,1)) - m.Manifold.cube((.2,.2,1)).translate((1.1,.4,0))
        native = solid.to_mesh64()
        table = dict(name='table', entity_id='table',
            vertices=native.vert_properties[:,:3].tolist(), triangles=native.tri_verts.tolist())
        rows = [entity('table', [0,0,0], [2,2,1]),
                entity('cup', [.5,.5,1], [1.5,1.5,1.2], 'table')]
        result = self.audit([self.floor(), table, box('cup', [.5,.5,1], [1.5,1.5,1.2], 'cup')], rows)
        self.assertFalse(result['geometry_passed'], result)
        self.assertTrue(any(row['code'] == 'support_footprint_outside_region'
                            for row in result['diagnostics']), result)

    def test_open_mesh_gets_a_recorded_closed_proxy(self):
        mesh = box('a', [0,0,0], [1,1,1], 'a')
        mesh['triangles'].pop()
        result = self.audit([self.floor(), mesh])
        self.assertTrue(result['complete'], result)
        self.assertFalse(result['pending_fields'])
        self.assertEqual(result['entity_readbacks']['a']['collision_proxies'],
                         [dict(mesh='a', proxy='repaired_boundary_caps')])

    def test_open_mesh_cannot_hide_a_real_penetration(self):
        mesh = box('a', [0,0,0], [1,1,1], 'a')
        mesh['triangles'].pop()
        result = self.audit([self.floor(), mesh, box('b', [.5,0,0], [1.5,1,1], 'b')])
        self.assertTrue(result['complete'], result)
        self.assertFalse(result['geometry_passed'])
        self.assertTrue(any(d['code'] == 'collision' and set(d['entity_ids']) == {'a','b'}
                            for d in result['diagnostics']), result['diagnostics'])

    def split_box(self):
        mesh = box('part_a', [0,0,0], [1,1,1], 'a')
        other = copy.deepcopy(mesh)
        other['name'] = 'part_b'
        mesh['triangles'], other['triangles'] = mesh['triangles'][:6], mesh['triangles'][6:]
        return mesh, other

    def test_material_split_surfaces_can_form_one_closed_entity(self):
        parts = self.split_box()
        result = self.audit([self.floor(), *parts], [entity('a', [0,0,0], [1,1,1])])
        self.assertTrue(result['geometry_passed'], result)
        self.assertEqual(result['entity_readbacks']['a']['joined_surface_meshes'], ['part_a','part_b'])

    def test_complementary_surfaces_cannot_be_joined_across_entities(self):
        parts = self.split_box()
        parts[1]['entity_id'] = 'b'
        result = self.audit([self.floor(), *parts], [entity(e, [0,0,0], [1,1,1]) for e in ('a','b')])
        # No exact surface join across entities; each entity gets its own proxy.
        for eid, name in (('a', 'part_a'), ('b', 'part_b')):
            readback = result['entity_readbacks'][eid]
            self.assertEqual(readback['joined_surface_meshes'], [])
            self.assertEqual([p['mesh'] for p in readback['collision_proxies']], [name])

    def test_surface_join_does_not_bridge_a_real_gap(self):
        parts = self.split_box()
        for point in parts[1]['vertices']:
            point[0] += 1e-7
        result = self.audit([self.floor(), *parts], [entity('a', [0,0,0], [1.0000001,1,1])])
        # The exact join is not claimed across the gap; each half is proxied on its own.
        readback = result['entity_readbacks']['a']
        self.assertEqual(readback['joined_surface_meshes'], [])
        self.assertEqual(sorted(p['mesh'] for p in readback['collision_proxies']), ['part_a', 'part_b'])

    def test_wall_mount_cannot_use_floor_contact_as_wall_contact(self):
        row = entity('a', [0,0,0], [1,1,1])
        row.update(wall_anchor='E', layout_slot_id='bath_mirror')
        plan = dict(wall_thickness_m=.2, rooms=[dict(room_id='room', bounds_m=[-1,-5,1.1,5])])
        result = self.audit([self.floor(), box('a', [0,0,0], [1,1,1], 'a')], [row], plan)
        self.assertFalse(result['geometry_passed'], result)
        self.assertTrue(any(d['code']=='support_contact_invalid' for d in result['diagnostics']))

    def test_wall_mount_contacts_declared_back_direction(self):
        row = entity('a', [0,0,.5], [1,1,1.5])
        row.update(wall_anchor='E', layout_slot_id='bath_mirror')
        plan = dict(wall_thickness_m=.2, rooms=[dict(room_id='room', bounds_m=[-1,-5,1.1,5])])
        result = self.audit([self.floor(), box('wall', [1,-5,0], [1.2,5,3]),
            box('a', [0,0,.5], [1,1,1.5], 'a')], [row], plan)
        self.assertTrue(result['geometry_passed'], result)
        row['wall_anchor'] = 'W'
        result = self.audit([self.floor(), box('wall', [1,-5,0], [1.2,5,3]),
            box('a', [0,0,.5], [1,1,1.5], 'a')], [row], plan)
        self.assertFalse(result['geometry_passed'], result)

    def test_stale_manifest_bbox_is_rejected_against_actual_vertices(self):
        mesh = box('a', [0,0,0], [1,1,1], 'a')
        row = entity('a', [0,0,0], [1,1,1])
        row['world_bbox_m'][1][0] = 2.
        with self.assertRaisesRegex(ValueError, 'bbox'):
            self.audit([self.floor(), mesh], [row])

    def test_no_floor_evidence_cannot_certify_floor_contact(self):
        result = self.audit([box('a', [0,0,0], [1,1,1], 'a')])
        self.assertFalse(result['complete'], result)

    def test_invalid_tolerance_cannot_disable_validation(self):
        for value in (True, -1, 0, 0.005, float('nan')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.module.audit_meshes(dict(entities=[]), dict(meshes=[]),
                    dict(contact_tolerance_m=value))


class FreshPreservationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'saved.blend').write_bytes(b'saved scene fixture')
        (self.root / 'meshes.json.gz').write_bytes(b'exported mesh fixture')
        fixture_module = importlib.import_module('engine.tests.test_feedback')
        self.fixture = fixture_module.NativePreservationTests()
        self.fixture.setUp()
        self.feedback = self.fixture.feedback
        self.before = self.fixture.manifest
        self.before['entities'][0]['world_bbox_m'] = [[1.8,1.8,0.],[2.2,2.2,.7]]
        self.after = self.fixture.rotated()
        self.after['entities'][0]['world_bbox_m'] = [[2.2,1.8,0.],[2.6,2.2,.7]]
        self.plan = self.fixture.plan()
        module = importlib.import_module('engine.geometry_validation')
        self.evidence = dict(schema=module.SCHEMA, status='measured', complete=True,
            inputs_unchanged=True, manifest_fingerprint=module.fingerprint(self.after),
            physical_qualified=False, whole_task_acceptance=False,
            entity_readbacks={row['entity_id']: dict(world_bbox_m=row.get('world_bbox_m'))
                              for row in self.after['entities']})
        self.bind_evidence()

    def bind_evidence(self):
        module = importlib.import_module('engine.geometry_validation')
        manifest, scene, meshes = (self.root / name for name in
                                  ('after.json', 'saved.blend', 'meshes.json.gz'))
        manifest.write_text(json.dumps(self.after))
        hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (manifest, scene, meshes)}
        self.evidence.update(manifest_fingerprint=module.fingerprint(self.after),
            manifest_sha256=hashes[str(manifest)], scene_sha256=hashes[str(scene)],
            input_sha256=hashes, provenance=dict(scene_path=str(scene),
                scene_sha256=hashes[str(scene)], mesh_path=str(meshes), mesh_sha256=hashes[str(meshes)]),
            entity_readbacks={row['entity_id']: dict(world_bbox_m=row.get('world_bbox_m'))
                              for row in self.after['entities']})

    def test_rotation_can_reach_measurement_without_claiming_preservation_complete(self):
        result = self.feedback.verify_preservation(self.before, self.after, self.plan,
                                                   defer_geometry=True)
        self.assertTrue(result['passed'], result)
        self.assertFalse(result['preservation_verified'], result)

    def test_rotation_with_fresh_saved_evidence_can_pass_final_preservation(self):
        result = self.feedback.verify_preservation(self.before, self.after, self.plan,
                                                   geometry_evidence=self.evidence)
        self.assertTrue(result['preservation_verified'], result)

    def test_fresh_evidence_cannot_override_asset_or_fixed_pose_changes(self):
        for index, key, value in ((0, 'asset_sha256', 'f'*64), (1, 'yaw_deg', 45.)):
            with self.subTest(index=index):
                changed = copy.deepcopy(self.after)
                changed['entities'][index][key] = value
                result = self.feedback.verify_preservation(self.before, changed, self.plan,
                                                           defer_geometry=True)
                self.assertFalse(result['passed'], result)

    def test_stale_evidence_does_not_enable_rotation(self):
        self.evidence['manifest_fingerprint'] = '0'*64
        result = self.feedback.verify_preservation(self.before, self.after, self.plan,
                                                   geometry_evidence=self.evidence)
        self.assertFalse(result['passed'], result)

    def test_contact_metadata_requires_fresh_evidence(self):
        self.before['entities'][0]['selected_support_surface'] = {'height': .5}
        self.after['entities'][0]['selected_support_surface'] = {'height': .7}
        self.plan = self.fixture.plan()
        result = self.feedback.verify_preservation(self.before, self.after, self.plan,
                                                   defer_geometry=True)
        self.assertTrue(result['passed'], result)
        self.assertFalse(result['preservation_verified'])

    def test_recomputed_hull_ring_order_is_allowed_only_with_fresh_geometry(self):
        self.before['entities'][0]['visual_footprint_polygon_xy_m'] = [
            [1.8,1.8],[2.2,1.8],[2.2,2.2],[1.8,2.2]]
        self.after['entities'][0]['visual_footprint_polygon_xy_m'] = [
            [2.2,1.8],[2.6,1.8],[2.6,2.2],[2.2,2.2]]
        self.plan = self.fixture.plan()
        module = importlib.import_module('engine.geometry_validation')
        self.bind_evidence()
        self.assertTrue(self.feedback.verify_preservation(self.before, self.after, self.plan,
            geometry_evidence=self.evidence)['passed'])

    def test_unchanged_pose_can_refresh_contact_with_fresh_saved_evidence(self):
        self.before['entities'][0]['selected_support_surface'] = {'height': .5}
        self.after = copy.deepcopy(self.before)
        self.after['entities'][0]['selected_support_surface'] = {'height': .7}
        self.plan = self.fixture.plan()
        module = importlib.import_module('engine.geometry_validation')
        self.bind_evidence()
        self.assertFalse(self.feedback.verify_preservation(
            self.before, self.after, self.plan)['passed'])
        deferred = self.feedback.verify_preservation(self.before, self.after, self.plan,
            defer_geometry=True)
        self.assertTrue(deferred['passed'], deferred)
        self.assertFalse(deferred['preservation_verified'])
        measured = self.feedback.verify_preservation(self.before, self.after, self.plan,
            geometry_evidence=self.evidence)
        self.assertTrue(measured['preservation_verified'], measured)


if __name__ == '__main__':
    unittest.main()
