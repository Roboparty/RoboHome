"""Pair precheck: a child that can never sit level on a (slightly domed) measured surface is incompatible.

Real case: the living lamp on a round side table (dome of ~55 um under the footprint vs a 10 um tolerance).
"""
import copy
import math
import unittest
from unittest import mock

from furnishing_support_precheck import _native, check_supported_pair, precheck_supported_pairs

RADIUS = .25
PLANE = .5


def parent_candidate(dome_m, asset_id='table'):
    """Round table top; height falls from PLANE (apex) to PLANE - dome_m at the rim."""
    base = dict(asset_id=asset_id, asset_sha256=asset_id, runtime_sha256=asset_id, canonical_transform=[1] * 16,
                canonical_front_axis='+Y', dimensions_m=[2 * RADIUS, 2 * RADIUS, PLANE],
                source_support_plane_offset_m=PLANE)
    rings, segments = 12, 36

    def z(r):
        return PLANE - dome_m * (r / RADIUS) ** 2

    def point(ring, k):
        r = RADIUS * ring / rings
        a = 2 * math.pi * k / segments
        return [r * math.cos(a), r * math.sin(a), z(r)]

    triangles = []
    for k in range(segments):
        triangles.append([[0, 0, z(0)], point(1, k), point(1, k + 1)])
        for ring in range(1, rings):
            a, b, c, d = point(ring, k), point(ring + 1, k), point(ring + 1, k + 1), point(ring, k + 1)
            triangles.extend([[a, b, c], [a, c, d]])
    with _native(None) as (_, surfaces, _regions):
        identity = surfaces.identity(base)
    base['_surface_feedback'] = dict(identity=identity, evidence_sha256=f'{asset_id}-{dome_m}', evidence_path='fixture',
                                     triangles_xyz_m=triangles, upward_planes=[dict(height_m=PLANE, area_m2=.19)])
    return base


def child_candidate(size=.136, asset_id='lamp'):
    h = size / 2
    return dict(asset_id=asset_id, canonical_front_axis='+Y', dimensions_m=[size, size, .34],
                _layout_contact_hull=[[-h, -h], [h, -h], [h, h], [-h, h]], _layout_support_ready=True)


def entities():
    return [dict(entity_id='table', room_id='room', role='side_table', yaw_deg=0),
            dict(entity_id='lamp', room_id='room', role='lamp', yaw_deg=0, support_relation='on_top',
                 supported_by_entity_id='table', requirements={'native_asset_required': True})]


def check(dome_m, size=.136):
    return check_supported_pair(entities()[0], parent_candidate(dome_m), entities()[1], child_candidate(size))


class LevelProbeTests(unittest.TestCase):
    def test_flat_top_is_feasible(self):
        self.assertEqual(check(0.)['status'], 'feasible')

    def test_dome_within_contact_tolerance_is_feasible(self):
        # about 7 um under the footprint corners, below the 10 um tolerance
        self.assertEqual(check(5e-5)['status'], 'feasible')

    def test_clearly_domed_top_is_incompatible_with_level_evidence(self):
        result = check(3.3e-3)
        self.assertEqual(result['status'], 'incompatible')
        self.assertEqual(result['reason'], 'empty_native_support_pose_domain')
        self.assertEqual(result['proof'], 'contact_exceeds_native_region_or_has_no_level_contact_witness_at_every_native_yaw')
        probes = result['level_probe']
        self.assertTrue(probes)
        for probe in probes:
            self.assertTrue(probe['blocked'])
            self.assertEqual(probe['accepted'], 0)
            self.assertEqual(probe['other_failures'], 0)
            self.assertGreaterEqual(probe['level_failures'], 10)
            self.assertGreaterEqual(probe['best_range_m'], 2 * probe['tolerance_m'])

    def test_borderline_dome_stays_unknown_instead_of_blocking(self):
        # about 15 um at the best centre: above the 10 um tolerance but inside the 2x safety margin
        result = check(1.0e-4)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['reason'], 'no_sampled_witness_without_geometric_impossibility_proof')
        self.assertTrue(all(not probe['blocked'] for probe in result['level_probe']))
        best = min(probe['best_range_m'] for probe in result['level_probe'])
        self.assertGreater(best, 1e-5)
        self.assertLess(best, 2e-5)

    def test_footprint_larger_than_region_is_still_decided_by_the_area_proof(self):
        result = check(0., size=.6)
        self.assertEqual(result['status'], 'incompatible')
        self.assertEqual(result['proof'], 'contact_exceeds_native_region_area_or_extent_at_every_native_yaw')
        self.assertNotIn('level_probe', result)

    def test_domed_alternative_is_dropped_and_the_flat_one_retained(self):
        es = entities()
        pool = {'table': [parent_candidate(3.3e-3, 'domed'), parent_candidate(0., 'flat')], 'lamp': [child_candidate()]}
        before = copy.deepcopy((es, pool))
        result = precheck_supported_pairs(es, pool)
        self.assertEqual([p['status'] for p in result['pairs']], ['incompatible', 'feasible'])
        self.assertEqual(result['allowed_candidate_indices_by_entity']['table'], [1])
        self.assertEqual(result['allowed_candidate_indices_by_entity']['lamp'], [0])
        self.assertEqual((es, pool), before)

    def test_only_a_domed_parent_requests_alternatives_and_keeps_requirements(self):
        es = entities()
        result = precheck_supported_pairs(es, {'table': [parent_candidate(3.3e-3)], 'lamp': [child_candidate()]})
        self.assertEqual(result['relations'][0]['status'], 'needs_alternatives')
        self.assertEqual(result['allowed_candidate_indices_by_entity'], {'table': [0], 'lamp': [0]})
        self.assertTrue(es[1]['requirements']['native_asset_required'])

    def test_yaws_with_the_same_rotated_footprint_share_one_probe(self):
        import furnishing_support_precheck as module
        # a square contact gives the same footprint at every quarter turn: one probe, reported for each yaw
        with mock.patch.object(module, '_level_probe', wraps=module._level_probe) as probe:
            result = check(3.3e-3)
        self.assertEqual(probe.call_count, 1)
        self.assertEqual(len(result['level_probe']), len(result['tested_relative_yaws_deg']))
        # a rectangle repeats every half turn: two distinct footprints
        with mock.patch.object(module, '_level_probe', wraps=module._level_probe) as probe:
            rectangle = child_candidate()
            rectangle['_layout_contact_hull'] = [[-.05, -.1], [.05, -.1], [.05, .1], [-.05, .1]]
            check_supported_pair(entities()[0], parent_candidate(3.3e-3), entities()[1], rectangle)
        self.assertEqual(probe.call_count, 2)

    def test_probe_work_is_bounded_regardless_of_host_speed(self):
        import furnishing_support_precheck as module
        calls = []
        real = module._level_probe

        def counting(regions, parent, child, patches):
            original = regions.contact_pose

            def counted(*args, **kwargs):
                calls.append(1)
                return original(*args, **kwargs)
            regions.contact_pose = counted
            try:
                return real(regions, parent, child, patches)
            finally:
                regions.contact_pose = original
        with mock.patch.object(module, '_level_probe', side_effect=counting) as probe:
            result = check(3.3e-3)
        self.assertEqual(result['status'], 'incompatible')
        # one probe for the single distinct footprint, never more than the per-probe centre budget
        self.assertEqual(probe.call_count, 1)
        self.assertLessEqual(len(calls), module.LEVEL_PROBE_MAX_CENTRES)
        self.assertGreater(len(calls), 0)


if __name__ == '__main__':
    unittest.main()
