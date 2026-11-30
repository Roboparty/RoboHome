"""Room-bound installation faces must precede real multi-hit wall rays."""
import copy
from pathlib import Path
import unittest

from engine import geometry_validation as geometry
from engine import triangle_contacts
from engine.tests.test_geometry_validation import box, entity


class WallTargetTests(unittest.TestCase):
    def fixture(self, anchor='E', gap=.005, *, closed_child=False, merged=False):
        axis = 0 if anchor in ('E', 'W') else 1
        positive = anchor in ('E', 'N')
        plane = 3.9 if positive else .1
        low, high = [1., 1., 1.], [2., 2., 2.]
        low[axis], high[axis] = ((plane-gap-.4, plane-gap) if positive
                                  else (plane+gap, plane+gap+.4))
        row = entity('mounted', low, high)
        row.update(room_id='room', support_type='wall', wall_anchor=anchor)
        child = box('mounted', low, high, 'mounted')
        if not closed_child:
            del child['triangles'][2:4]
        local_low, local_high = [0., 0., 0.], [4., 4., 3.]
        far_low, far_high = list(local_low), list(local_high)
        local_low[axis], local_high[axis] = ((3.9, 4.1) if positive else (-.1, .1))
        far_low[axis], far_high[axis] = ((-.1, .1) if positive else (3.9, 4.1))
        local = box('wall__local', local_low, local_high)
        far = box('wall__far', far_low, far_high)
        if merged:
            offset = len(local['vertices'])
            local['vertices'].extend(far['vertices'])
            local['triangles'].extend([[i+offset for i in tri] for tri in far['triangles']])
            walls = [local]
        else:
            walls = [local, far]
        manifest = dict(entities=[row], floor_plan=dict(wall_thickness_m=.2,
            rooms=[dict(room_id='room', bounds_m=[0., 0., 4., 4.])], topology_adjacencies=[]))
        return manifest, dict(world_vertices=True, meshes=walls+[child])

    def audit(self, manifest, payload):
        result = geometry.audit_meshes(manifest, payload, {})
        return result, result['contact_checks'][0]

    def test_new_root_is_loaded(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(Path(geometry.__file__).resolve(), root/'geometry_validation.py')
        self.assertEqual(Path(triangle_contacts.__file__).resolve(), root/'triangle_contacts.py')

    def test_real_multihit_rays_choose_authored_room_face_before_first_facing(self):
        for anchor in ('E', 'W', 'N', 'S'):
            for merged in (False, True):
                with self.subTest(anchor=anchor, merged=merged):
                    manifest, payload = self.fixture(anchor, merged=merged)
                    direction = {'E': [1, 0, 0], 'W': [-1, 0, 0],
                                 'N': [0, 1, 0], 'S': [0, -1, 0]}[anchor]
                    raw = triangle_contacts.ray_contact([payload['meshes'][-1]],
                        payload['meshes'][:-1], direction, 1e-5, gap_range=[0., .01])
                    self.assertFalse(raw['passed'], raw)
                    self.assertTrue(all(g < -3. for g in raw['gaps_m']), raw)
                    result, contact = self.audit(manifest, payload)
                    self.assertTrue(contact['passed'], contact)
                    self.assertTrue(all(abs(g-.005) < 1e-12 for g in contact['gaps_m']))
                    self.assertEqual(contact['target_selection'], 'first_facing')
                    self.assertEqual(contact['wall_target']['room_id'], 'room')
                    self.assertEqual(contact['wall_target']['wall_anchor'], anchor)
                    self.assertEqual(contact['wall_target']['policy'], 'authored_room_wall_faces_v1')
                    # The open child now gets a recorded collision proxy.
                    self.assertTrue(result['complete'], result)

    def test_local_negative_and_excess_gaps_never_choose_a_better_wall(self):
        for anchor in ('E', 'W', 'N', 'S'):
            for gap in (-1e-15, -1e-9, -.005, .010001):
                with self.subTest(anchor=anchor, gap=gap):
                    manifest, payload = self.fixture(anchor, gap)
                    _, contact = self.audit(manifest, payload)
                    self.assertFalse(contact['passed'], contact)
                    self.assertTrue(all(g is not None and abs(g-gap) < 1e-12
                                        for g in contact['gaps_m']), contact)

    def test_existing_wall_range_endpoints_remain_inclusive(self):
        for anchor in ('E', 'W', 'N', 'S'):
            for gap in (0., .005, .01):
                with self.subTest(anchor=anchor, gap=gap):
                    manifest, payload = self.fixture(anchor, gap)
                    _, contact = self.audit(manifest, payload)
                    self.assertTrue(contact['passed'], contact)
                    self.assertEqual(contact['accepted_gap_range_m'], [0., .01])

    def test_interior_wall_uses_authored_topology_line_not_room_edge(self):
        manifest, payload = self.fixture('N')
        plan = manifest['floor_plan']
        plan['rooms'].append(dict(room_id='next', bounds_m=[0., 4.5, 4., 8.]))
        plan['topology_adjacencies'] = [dict(room_ids=['room', 'next'],
            wall_orientation='H', wall_line_m=4.25, overlap_interval_m=[0., 4.])]
        for mesh in (payload['meshes'][0], payload['meshes'][-1]):
            for point in mesh['vertices']:
                point[1] += .25
        row = manifest['entities'][0]
        for point in row['world_bbox_m']:
            point[1] += .25
        _, contact = self.audit(manifest, payload)
        self.assertTrue(contact['passed'], contact)
        self.assertAlmostEqual(contact['wall_target']['regions'][0]['plane_m'], 4.15)

    def test_missing_face_or_wrong_winding_does_not_fall_back_to_far_wall(self):
        for mode in ('missing', 'winding'):
            manifest, payload = self.fixture()
            wall = payload['meshes'][0]
            if mode == 'missing':
                wall['triangles'] = wall['triangles'][:8] + wall['triangles'][10:]
            else:
                wall['triangles'] = [tri[::-1] for tri in wall['triangles']]
            _, contact = self.audit(manifest, payload)
            self.assertFalse(contact['passed'], contact)
            self.assertTrue(all(g is None for g in contact['gaps_m']), contact)

    def test_hole_in_actual_target_is_not_filled(self):
        manifest, payload = self.fixture()
        payload['meshes'][0]['triangles'].pop(8)
        _, contact = self.audit(manifest, payload)
        self.assertFalse(contact['passed'], contact)
        self.assertIn(None, contact['gaps_m'])

    def test_door_mesh_cannot_replace_missing_installation_wall(self):
        manifest, payload = self.fixture(gap=.02)
        # The authored wall stays fixed; move only the entity for a 20 mm gap.
        door = box('door_leaf__near', [3.885, 0., 0.], [3.89, 4., 3.])
        payload['meshes'].insert(1, door)
        _, contact = self.audit(manifest, payload)
        self.assertFalse(contact['passed'], contact)
        self.assertTrue(all(abs(g-.02) < 1e-12 for g in contact['gaps_m']), contact)

    def test_missing_wrong_or_duplicate_room_metadata_stays_pending(self):
        for mode in ('missing', 'wrong', 'duplicate'):
            manifest, payload = self.fixture()
            if mode == 'missing':
                del manifest['floor_plan']
            elif mode == 'wrong':
                manifest['entities'][0]['room_id'] = 'elsewhere'
            else:
                manifest['floor_plan']['rooms'] *= 2
            result, contact = self.audit(manifest, payload)
            self.assertIsNone(contact['passed'], contact)
            self.assertFalse(contact['complete'])
            self.assertIn('installation_wall_target:mounted', result['pending_fields'])

    def test_scoped_wall_contact_does_not_remove_solid_collision(self):
        manifest, payload = self.fixture(closed_child=True)
        payload['meshes'].append(box('obstruction', [3.7, 1.2, 1.2], [3.8, 1.8, 1.8]))
        result, contact = self.audit(manifest, payload)
        self.assertTrue(contact['passed'], contact)
        self.assertTrue(any(d['code'] == 'collision' for d in result['diagnostics']))
        self.assertFalse(result['geometry_passed'])

    def test_measurement_does_not_mutate_manifest_or_saved_meshes(self):
        manifest, payload = self.fixture()
        before = copy.deepcopy((manifest, payload))
        self.audit(manifest, payload)
        self.assertEqual((manifest, payload), before)


if __name__ == '__main__':
    unittest.main()
