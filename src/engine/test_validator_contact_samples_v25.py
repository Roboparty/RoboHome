"""Regression on the retained sixteen queries; never changes saved geometry."""
import copy
import decimal
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

import geometry_validation as geometry
from engine.tests.test_geometry_validation import box, entity

ROOT = Path(geometry.__file__).resolve().parent
EVIDENCE = ROOT.with_name('wholehouse_generation_20261024_repair_v2_4') / 'runs/root_geometry_final_01/case02/raw_gap_precision_01'


def audit_pair(shift=0.):
    data = json.loads((EVIDENCE / 'root_queries_triangles.json').read_text())
    parent = copy.deepcopy(data['target_meshes'][0])
    child = copy.deepcopy(data['child_meshes'][0])
    child['vertices'] = (np.asarray(child['vertices']) + [0., 0., shift]).tolist()
    rows = []
    for mesh in (parent, child):
        points = np.asarray(mesh['vertices'])
        rows.append(entity(mesh['entity_id'], points.min(axis=0).tolist(),
                           points.max(axis=0).tolist(),
                           parent['entity_id'] if mesh is child else None))
    result = geometry.audit_meshes({'entities': rows}, {'world_vertices': True,
        'meshes': [box('floor', [-20, -20, -.2], [20, 20, 0]), parent, child]}, {})
    return next(c for c in result['contact_checks'] if c['entity_id'] == child['entity_id'])


def stepped_seam_audit(negative_gap=False):
    low = 1. + 2e-8
    profile = [(.1, low), (.4, low), (.4, low+5e-8),
               (.9, low+5e-8), (.9, 1.1), (.1, 1.1)]
    vertices = [[x, y, z] for y in (.1, .9) for x, z in profile]
    cap = [[5, 0, 1], [5, 1, 2], [5, 2, 3], [3, 4, 5]]
    triangles = cap + [[i+6 for i in tri[::-1]] for tri in cap]
    for i in range(6):
        j = (i+1) % 6
        triangles.extend([[i, i+6, j+6], [i, j+6, j]])
    child = dict(name='stepped_cooktop', entity_id='cooktop', vertices=vertices, triangles=triangles)
    left_top = low+1e-9 if negative_gap else 1.
    parents = [box('counter_left', [0, 0, 0], [.4985, 1, left_top], 'counter'),
               box('counter_right', [.5015, 0, 0], [1, 1, 1], 'counter')]
    rows = [entity('counter', [0, 0, 0], [1, 1, max(left_top, 1.)]),
            entity('cooktop', [.1, .1, low], [.9, .9, 1.1], 'counter')]
    rows[0]['layout_slot_id'] = 'kitchen_counter'
    rows[1].update(role='cooktop', layout_slot_id='kitchen_cooktop', uniform_scale=1.)
    with patch.object(geometry, 'measure_seam', wraps=geometry.measure_seam) as seam:
        result = geometry.audit_meshes({'entities': rows}, {'world_vertices': True,
            'meshes': [box('floor', [-2, -2, -.2], [2, 2, 0]), *parents, child]}, {})
    call = next(c for c in seam.call_args_list if c.args[0]['entity_id'] == 'cooktop')
    return result, call


class SavedPointRegression(unittest.TestCase):
    def test_original_queries_retain_export_hash_binding_and_decimal_proof(self):
        path = EVIDENCE / 'root_queries_triangles.json'
        attribution = json.loads((EVIDENCE / 'sample_plane_export_attribution.json').read_text())
        self.assertEqual(attribution['input_sha256'][str(path)],
                         hashlib.sha256(path.read_bytes()).hexdigest())
        contact = audit_pair()
        self.assertEqual(len(attribution['query_rows']), 16)
        for row, gap in zip(attribution['query_rows'], contact['gaps_m']):
            exact = []
            for precision in (100, 200):
                with decimal.localcontext() as context:
                    context.prec = precision
                    hit = decimal.Decimal(row['root_exact_hit_z_decimal'])
                    exact.append(min(decimal.Decimal.from_float(
                        s['actual_exported_sample_point_m'][2]) - hit for s in row['actual_samples']))
            self.assertGreaterEqual(exact[0], 0)
            self.assertLess(abs(exact[0] - exact[1]), decimal.Decimal('1e-90'))
            self.assertAlmostEqual(gap, float(exact[1]), delta=1e-15)

    def test_duplicate_xy_distinct_z_stays_paired_across_actual_three_mm_seam(self):
        result, call = stepped_seam_audit()
        contact = next(c for c in result['contact_checks'] if c['entity_id'] == 'cooktop')
        self.assertTrue(result['entity_checks']['cooktop']['solid_complete'], result)
        self.assertEqual(len(call.args[5]), 14)
        self.assertEqual(len(set(call.args[5])), 12)
        self.assertEqual(len(call.args[5]), len(call.args[6]))
        self.assertEqual(list(call.args[6]), contact['gaps_m'])
        self.assertTrue(all(len(xy) == 2 for xy in call.args[5]))
        self.assertTrue(contact['passed'], contact)
        self.assertAlmostEqual(contact['seam_bridging']['actual_support_fraction'], .99625)
        self.assertAlmostEqual(contact['seam_bridging']['maximum_unsupported_width_m'], .003)

    def test_duplicate_xy_pairing_keeps_actual_negative_one_nm_gap(self):
        result, call = stepped_seam_audit(negative_gap=True)
        contact = next(c for c in result['contact_checks'] if c['entity_id'] == 'cooktop')
        self.assertEqual(len(call.args[5]), len(call.args[6]))
        self.assertEqual(len(call.args[5]), 14)
        self.assertAlmostEqual(min(g for g in contact['gaps_m'] if g is not None), -1e-9, delta=1e-15)
        self.assertFalse(contact['passed'], contact)
        self.assertNotIn('seam_bridging', contact)

    def test_original_sixteen_queries_keep_saved_z(self):
        contact = audit_pair()
        expected = json.loads((EVIDENCE / 'sample_plane_export_attribution.json').read_text())
        gaps = [min(s['actual_exported_sample_gap_same_root_xy_m']
                    for s in row['actual_samples']) for row in expected['query_rows']]
        self.assertEqual(contact['sample_count'], 16)
        self.assertTrue(all(g is not None and g >= 0 for g in contact['gaps_m']), contact)
        np.testing.assert_allclose(contact['gaps_m'], gaps, rtol=0., atol=1e-15)
        self.assertTrue(contact['passed'], contact)

    def test_real_negative_shift_is_rejected_even_below_tolerance(self):
        for shift in (-1e-8, -1e-6):
            with self.subTest(shift=shift):
                contact = audit_pair(shift)
                self.assertTrue(any(g is not None and g < 0 for g in contact['gaps_m']), contact)
                self.assertFalse(contact['passed'], contact)

    def test_flat_zero_gap_remains_accepted(self):
        parent = box('parent', [0, 0, 0], [2, 2, 1], 'parent')
        child = box('child', [.5, .5, 1], [1.5, 1.5, 2], 'child')
        rows = [entity('parent', [0, 0, 0], [2, 2, 1]),
                entity('child', [.5, .5, 1], [1.5, 1.5, 2], 'parent')]
        result = geometry.audit_meshes({'entities': rows}, {'world_vertices': True,
            'meshes': [box('floor', [-5, -5, -.2], [5, 5, 0]), parent, child]}, {})
        contact = next(c for c in result['contact_checks'] if c['entity_id'] == 'child')
        self.assertTrue(contact['passed'], contact)
        self.assertTrue(all(g == 0 for g in contact['gaps_m']), contact)

    def test_seam_keeps_existing_xy_sample_contract(self):
        parents = [box('left', [0, 0, 0], [.9, 2, 1], 'parent'),
                   box('right', [1.1, 0, 0], [2, 2, 1], 'parent')]
        child = box('child', [.5, .5, 1], [1.5, 1.5, 2], 'child')
        rows = [entity('parent', [0, 0, 0], [2, 2, 1]),
                entity('child', [.5, .5, 1], [1.5, 1.5, 2], 'parent')]
        with patch.object(geometry, 'measure_seam', wraps=geometry.measure_seam) as seam:
            result = geometry.audit_meshes({'entities': rows}, {'world_vertices': True,
                'meshes': [box('floor', [-5, -5, -.2], [5, 5, 0]), *parents, child]}, {})
        self.assertTrue(seam.called)
        for call in seam.call_args_list:
            samples = call.args[5]
            self.assertTrue(all(len(point) == 2 for point in samples), samples)
            self.assertEqual(samples, sorted(set(samples)))
        contact = next(c for c in result['contact_checks'] if c['entity_id'] == 'child')
        self.assertFalse(contact['passed'], contact)


if __name__ == '__main__':
    unittest.main(verbosity=2)
