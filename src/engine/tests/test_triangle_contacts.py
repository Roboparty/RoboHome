"""Saved triangle contact measurements; no solid or physics qualification."""
import copy
import importlib
from pathlib import Path
import unittest

import numpy as np


def box(low, high):
    return dict(vertices=np.asarray([[x, y, z] for z in (low[2], high[2])
                for y in (low[1], high[1]) for x in (low[0], high[0])], dtype=float),
        triangles=np.asarray([[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6],
            [0, 1, 4], [1, 5, 4], [2, 6, 3], [3, 6, 7],
            [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]], dtype=int))


class TriangleContactTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.find_spec('engine.triangle_contacts')
        self.assertIsNotNone(spec, 'New triangle contact helper is not implemented')
        self.helper = importlib.import_module('engine.triangle_contacts')
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(Path(self.helper.__file__).resolve(), root / 'triangle_contacts.py')
        self.parent = box([0, 0, -1], [1, 1, 0])
        self.child = box([.2, .2, 0], [.8, .8, .2])

    def contact(self, child=None, parent=None, **kwargs):
        return self.helper.ray_contact([self.child if child is None else child],
            [self.parent if parent is None else parent], [0, 0, -1], 1e-5, **kwargs)

    def test_open_parent_missing_bottom_still_measures_contact(self):
        self.parent['triangles'] = self.parent['triangles'][2:]
        result = self.contact()
        self.assertTrue(result['passed'], result)
        self.assertTrue(result['complete'])
        self.assertEqual(result['status'], 'measured')
        self.assertGreater(result['sample_count'], 4)
        self.assertTrue(all(g == 0 for g in result['gaps_m']))

    def test_open_child_missing_top_still_measures_contact(self):
        self.child['triangles'] = np.delete(self.child['triangles'], [2, 3], axis=0)
        self.assertTrue(self.contact()['passed'])

    def test_missing_half_top_is_not_filled(self):
        self.parent['triangles'] = np.delete(self.parent['triangles'], [0, 1, 2], axis=0)
        result = self.contact()
        self.assertFalse(result['passed'])
        self.assertIn(None, result['gaps_m'])
        self.assertTrue(result['complete'])

    def test_negative_gaps_fail_even_inside_numerical_tolerance(self):
        for gap in (-1e-7, -1e-6, -.0002663731575012207, -.02):
            child = copy.deepcopy(self.child)
            child['vertices'][:, 2] += gap
            with self.subTest(gap=gap):
                result = self.contact(child=child)
                self.assertFalse(result['passed'], result)
                self.assertTrue(all(g is not None and g < 0 for g in result['gaps_m']), result)

    def test_nearest_contact_plane_ignores_upper_shell_without_volume_claim(self):
        upper = box([.5, .5, .5], [2, 2, 2])
        upper['triangles'] = upper['triangles'][:-1]
        ceiling = box([-2, -2, 3], [3, 3, 3.2])
        targets = [self.parent, upper, ceiling]
        self.assertFalse(self.helper.ray_contact(
            [self.child], targets, [0, 0, -1], 1e-5)['passed'])
        result = self.helper.ray_contact([self.child], targets, [0, 0, -1], 1e-5,
            target_selection='nearest_contact_plane')
        self.assertTrue(result['passed'], result)
        self.assertTrue(all(g == 0 for g in result['gaps_m']))
        self.assertEqual(result['target_selection'], 'nearest_contact_plane')
        self.assertFalse(result['physical_qualified'])
        self.assertFalse(result['whole_task_acceptance'])
        self.assertNotIn('collision_passed', result)

    def test_nearest_contact_plane_preserves_negative_gaps_and_holes(self):
        ceiling = box([-2, -2, 3], [3, 3, 3.2])
        for gap in (-1e-7, -1e-6, -.0002663731575012207, -.02):
            child = copy.deepcopy(self.child)
            child['vertices'][:, 2] += gap
            with self.subTest(gap=gap):
                result = self.helper.ray_contact([child], [self.parent, ceiling],
                    [0, 0, -1], 1e-5, target_selection='nearest_contact_plane')
                self.assertFalse(result['passed'], result)
                self.assertTrue(all(g is not None and g < 0 for g in result['gaps_m']))
        self.parent['triangles'] = np.delete(self.parent['triangles'], [0, 1, 2], axis=0)
        self.assertFalse(self.helper.ray_contact([self.child], [self.parent, ceiling],
            [0, 0, -1], 1e-5, target_selection='nearest_contact_plane')['passed'])

    def test_nearest_contact_plane_breaks_equal_distance_ties_toward_negative(self):
        lower = box([0, 0, -.5], [1, 1, -.125])
        upper = box([0, 0, -.5], [1, 1, .125])
        for targets in ([lower, upper], [upper, lower]):
            result = self.helper.ray_contact([self.child], targets, [0, 0, -1], 1e-5,
                target_selection='nearest_contact_plane')
            self.assertFalse(result['passed'], result)
            self.assertTrue(all(g < 0 for g in result['gaps_m']))

    def test_unknown_target_selection_is_rejected(self):
        with self.assertRaises(ValueError):
            self.contact(target_selection='anything')

    def test_positive_contact_tolerance_does_not_become_installation_allowance(self):
        for gap, passed in ((0., True), (5e-6, True), (.005, False)):
            child = copy.deepcopy(self.child)
            child['vertices'][:, 2] += gap
            self.assertIs(self.contact(child=child)['passed'], passed)

    def test_installation_range_is_inclusive_without_negative_expansion(self):
        for gap, passed in ((-.000001, False), (0., True), (.005, True),
                            (.010, True), (.0100001, False)):
            child = copy.deepcopy(self.child)
            child['vertices'][:, 2] += gap
            with self.subTest(gap=gap):
                self.assertIs(self.contact(child=child, gap_range=[0., .010])['passed'], passed)

    def test_wrong_or_empty_target_is_measured_miss(self):
        target = copy.deepcopy(self.parent)
        target['vertices'][:, 0] += 5
        for targets in ([target], []):
            result = self.helper.ray_contact([self.child], targets, [0, 0, -1], 1e-5)
            self.assertFalse(result['passed'])
            self.assertTrue(result['complete'])
            self.assertTrue(all(g is None for g in result['gaps_m']))

    def test_wrong_target_winding_is_not_support(self):
        self.parent['triangles'] = self.parent['triangles'][:, ::-1]
        self.assertFalse(self.contact()['passed'])

    def test_wall_back_rays_use_opposing_normals_and_signed_gap(self):
        child = box([-1, .2, .2], [0, .8, .8])
        wall = box([.005, 0, 0], [.2, 1, 1])
        result = self.helper.ray_contact([child], [wall], [1, 0, 0], 1e-5,
                                         expected_gap=.005, gap_range=[0., .01])
        self.assertTrue(result['passed'], result)
        self.assertTrue(all(abs(g-.005) < 1e-14 for g in result['gaps_m']))
        self.assertFalse(self.helper.ray_contact([child], [wall], [-1, 0, 0], 1e-5)['passed'])

    def test_mutated_target_does_not_reuse_stale_acceleration(self):
        self.assertTrue(self.contact()['passed'])
        self.assertTrue(self.contact()['passed'])
        self.parent['vertices'][:, 0] += 5
        self.assertFalse(self.contact()['passed'])

    def test_material_split_target_triangles_remain_open_and_join_queries(self):
        targets = [dict(vertices=self.parent['vertices'], triangles=self.parent['triangles'][i:i+1])
                   for i in (2, 3)]
        result = self.helper.ray_contact([self.child], targets, [0, 0, -1], 1e-5)
        self.assertTrue(result['passed'], result)
        self.assertEqual(sum(len(t['triangles']) for t in targets), 2)

    def test_many_contact_samples_are_traced_in_batches(self):
        n = 24
        points = [[x, y, 0.] for y in np.linspace(.1, .9, n)
                  for x in np.linspace(.1, .9, n)]
        faces = []
        for y in range(n-1):
            for x in range(n-1):
                i = y*n+x
                faces.extend([[i, i+n, i+1], [i+1, i+n, i+n+1]])
        result = self.contact(child=dict(vertices=points, triangles=faces))
        self.assertGreater(result['sample_count'], 256)
        self.assertTrue(result['passed'], result)

    def test_does_not_modify_input_meshes_or_grant_volume_or_physics(self):
        before = copy.deepcopy((self.child, self.parent))
        result = self.contact()
        for mesh, frozen in zip((self.child, self.parent), before):
            for key in mesh:
                np.testing.assert_array_equal(mesh[key], frozen[key])
        self.assertFalse(result['physical_qualified'])
        self.assertFalse(result['whole_task_acceptance'])
        self.assertNotIn('collision_passed', result)
        self.assertNotIn('geometry_passed', result)

    def test_invalid_geometry_parameters_fail_closed(self):
        for direction in ([0, 0, 0], [0, 0], [0, 0, float('nan')], [False, 0, -1]):
            with self.subTest(direction=direction), self.assertRaises(ValueError):
                self.helper.ray_contact([self.child], [self.parent], direction, 1e-5)
        for tolerance in (0, -1, True, float('nan')):
            with self.assertRaises(ValueError):
                self.helper.ray_contact([self.child], [self.parent], [0, 0, -1], tolerance)
        for interval in ([-.001, .01], [.01, 0], [0, float('inf')], [0]):
            with self.assertRaises(ValueError):
                self.contact(gap_range=interval)
        bad = copy.deepcopy(self.parent)
        bad['triangles'][0, 0] = 999
        with self.assertRaises(ValueError):
            self.contact(parent=bad)


if __name__ == '__main__':
    unittest.main()
