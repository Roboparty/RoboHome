"""Local support rays, preserving strict signed-gap acceptance and saved meshes."""
import copy
import gzip
import importlib.util
import json
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'engine'))
import triangle_contacts


def box(low, high):
    return dict(vertices=np.asarray([[x, y, z] for z in (low[2], high[2])
                for y in (low[1], high[1]) for x in (low[0], high[0])], dtype=float),
        triangles=np.asarray([[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6],
            [0, 1, 4], [1, 5, 4], [2, 6, 3], [3, 6, 7],
            [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]], dtype=int))


class InteriorSupportContactTests(unittest.TestCase):
    def setUp(self):
        self.shelf = box([0., 0., .39], [1., 1., .42])
        self.roof = box([0., 0., 1.99], [1., 1., 2.02])
        self.child = box([.2, .2, .42], [.8, .8, 1.08])

    def measure(self, child=None, targets=None):
        return triangle_contacts.ray_contact([self.child if child is None else child],
            [self.shelf, self.roof] if targets is None else targets,
            (0., 0., -1.), 1e-5, gap_range=(0., 1e-5), ray_origin='contact_plane')

    def test_interior_shelf_with_roof_passes_without_moving_geometry(self):
        before = copy.deepcopy((self.shelf, self.roof, self.child))
        self.assertFalse(triangle_contacts.ray_contact([self.child], [self.shelf, self.roof],
                         (0., 0., -1.), 1e-5, gap_range=(0., 1e-5))['passed'])
        result = self.measure()
        self.assertTrue(result['passed'], result)
        self.assertTrue(all(abs(g) < 1e-12 for g in result['gaps_m']))
        self.assertEqual(result['accepted_gap_range_m'], [0., 1e-5])
        self.assertEqual(result['ray_origin'], 'contact_plane')
        self.assertFalse(result['physical_qualified'])
        for a, b in zip((self.shelf, self.roof, self.child), before):
            for field in a:
                np.testing.assert_array_equal(a[field], b[field])

    def test_floating_and_penetrating_fail_without_negative_clamping(self):
        for gap in (-1e-7, -1e-6, -1e-5, -.01, .001, .01):
            child = copy.deepcopy(self.child)
            child['vertices'][:, 2] += gap
            with self.subTest(gap=gap):
                result = self.measure(child)
                self.assertFalse(result['passed'], result)
                if -2e-5 < gap < 0:
                    self.assertTrue(all(g is not None and g < 0 for g in result['gaps_m']), result)

    def test_missing_shelf_or_hole_is_not_filled_by_roof(self):
        self.assertFalse(self.measure(targets=[self.roof])['passed'])
        half = copy.deepcopy(self.shelf)
        half['triangles'] = np.delete(half['triangles'], [2], axis=0)
        result = self.measure(targets=[half, self.roof])
        self.assertFalse(result['passed'])
        self.assertIn(None, result['gaps_m'])

    def test_actual_export_case06_02_contact(self):
        file = ROOT / 'engine/runs/threebed_cup_06/execution_02/chain/round_01/attempt_01/geometry/geometry/physical_meshes.json.gz'
        if not file.is_file():
            self.skipTest('Requires actual server saved-mesh export')
        meshes = json.loads(gzip.decompress(file.read_bytes()))['meshes']
        child = [m for m in meshes if m.get('entity_id') == 'television']
        parent = [m for m in meshes if m.get('entity_id') == 'media_console']
        baseline = triangle_contacts.ray_contact(child, parent, (0., 0., -1.), 1e-5,
                                                gap_range=(0., 1e-5))
        self.assertFalse(baseline['passed'])
        self.assertTrue(all(-1.600001 < g < -1.599999 for g in baseline['gaps_m']))
        result = triangle_contacts.ray_contact(child, parent, (0., 0., -1.), 1e-5,
                                               gap_range=(0., 1e-5), ray_origin='contact_plane')
        self.assertTrue(result['passed'], result)
        self.assertTrue(all(0 <= g <= 1e-5 for g in result['gaps_m']))
        print('ACTUAL_TV_CONTACT', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
