"""Exact support diagnostics with scene-local reuse of validated geometry work."""
import copy
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import furnishing_support_precheck as precheck
from support_selection_progress import measured_pair_blocks
from test_furnishing_support_precheck import child, entities, parent


# This substitute only exercises the cache boundary; the real-geometry tests below
# independently compare the complete native diagnostics, including level probes.
def geometry_result(parent, child, angles, regions, result):
    result.update(status='feasible', reason='native_measured_support_witness',
                  tested_relative_yaws_deg=[angles[0]],
                  witness=dict(relative_yaw_deg=angles[0], center_parent_xy_m=[0., 0.]))
    return result


class SupportPairMemoTests(unittest.TestCase):
    def setUp(self):
        memo_type = getattr(precheck, 'SupportPairMemo', None)
        self.assertIsNotNone(memo_type, 'support geometry needs a bounded invocation-local memo')
        self.memo = memo_type()
        self.es = entities()
        self.pool = {'table': [parent()], 'lamp': [child()]}

    def report(self, **kwargs):
        return precheck.precheck_supported_pairs(self.es, self.pool, pair_memo=self.memo, **kwargs)

    def test_repeated_geometry_keeps_every_output_value_with_controlled_clock(self):
        with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry, \
                mock.patch.object(precheck.time, 'monotonic', return_value=100.):
            expected = precheck.precheck_supported_pairs(self.es, self.pool)
            actual = self.report()
            repeated = self.report()
        self.assertEqual(expected, actual)
        self.assertEqual(expected, repeated)
        self.assertEqual(geometry.call_count, 2)

    def test_cached_reports_and_inputs_are_independent(self):
        before = copy.deepcopy((self.es, self.pool))
        with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry, \
                mock.patch.object(precheck.time, 'monotonic', return_value=100.):
            first = self.report()
            expected = copy.deepcopy(first)
            first['pairs'][0]['witness']['center_parent_xy_m'][0] = 900
            first['pairs'][0]['tested_relative_yaws_deg'].append(45)
            second = self.report()
        self.assertEqual(second, expected)
        self.assertEqual((self.es, self.pool), before)
        self.assertEqual(geometry.call_count, 1)

    def test_cache_hit_records_current_elapsed_time(self):
        with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry:
            with mock.patch.object(precheck.time, 'monotonic', side_effect=[10., 11., 12., 13.]):
                first = self.report()
            with mock.patch.object(precheck.time, 'monotonic', side_effect=[20., 21., 23., 24.]):
                second = self.report()
        self.assertEqual(first['pairs'][0]['elapsed_s'], 1.)
        self.assertEqual(second['pairs'][0]['elapsed_s'], 2.)
        self.assertEqual(first['elapsed_s'], 3.)
        self.assertEqual(second['elapsed_s'], 4.)
        self.assertEqual(geometry.call_count, 1)

    def test_changed_prepared_input_values_recompute(self):
        mutations = [
            lambda p, c: p.update(asset_sha256='new-source'),
            lambda p, c: p.update(canonical_transform=[2] * 16),
            lambda p, c: p['dimensions_m'].__setitem__(0, .51),
            lambda p, c: p['source_support_plane_evidence'].update(evidence_sha256='new-evidence'),
            lambda p, c: p['source_support_plane_evidence']['bbox_m'][1].__setitem__(0, .3),
            lambda p, c: c['_layout_contact_hull'][0].__setitem__(0, -.11),
            lambda p, c: c.update(source_visual_footprint_polygon_xy_m=[[-.2, -.2], [.2, -.2], [.2, .2]]),
            lambda p, c: c.update(canonical_front_axis='+X'),
            lambda p, c: c.update(dimensions_m=[.2, .2, .41]),
            lambda p, c: p.update(_support_obstacles={'evidence_sha256': 'obstacle', 'record_id': 'v2'}),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                self.memo = precheck.SupportPairMemo()
                self.pool = {'table': [parent()], 'lamp': [child()]}
                with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry:
                    self.report()
                    mutate(self.pool['table'][0], self.pool['lamp'][0])
                    self.report()
                self.assertEqual(geometry.call_count, 2)

    def test_full_surface_values_and_entity_semantics_invalidate(self):
        with precheck._native(None) as (_, surfaces, _):
            self.pool['table'][0] = surfaces.attach(self.pool['table'][0], {})
        with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry:
            self.report()
            # Keep the evidence hash: the key must include actual geometry too.
            self.pool['table'][0]['_surface_feedback']['triangles_xyz_m'][0][0][2] += .001
            self.report()
            self.es[1]['yaw_deg'] = 23.
            self.report()
            self.es[0]['layout_slot_id'] = 'kitchen_counter'
            self.report()
            self.es[1]['role'] = 'cooktop'
            self.es[1]['layout_slot_id'] = 'kitchen_cooktop'
            self.report()
        self.assertEqual(geometry.call_count, 5)

    def test_repeated_candidates_keep_distinct_indices_and_pin_policy(self):
        self.pool['lamp'].append(copy.deepcopy(self.pool['lamp'][0]))
        with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry, \
                mock.patch.object(precheck.time, 'monotonic', return_value=100.):
            expected = precheck.precheck_supported_pairs(self.es, self.pool, pinned_entity_ids={'lamp'})
            actual = self.report(pinned_entity_ids={'lamp'})
        self.assertEqual(expected, actual)
        self.assertEqual([p['child_candidate_index'] for p in actual['pairs']], [0, 1])
        self.assertEqual(geometry.call_count, 3)
        actual['pairs'][0]['witness']['center_parent_xy_m'][0] = 900
        self.assertEqual(actual['pairs'][1]['witness']['center_parent_xy_m'][0], 0.)

    def test_native_constants_and_functions_invalidate(self):
        with precheck._native(None) as (_, _, regions):
            with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry:
                self.report()
                with mock.patch.object(regions, 'CONTACT_TOLERANCE_M', 2e-5):
                    self.report()
                with mock.patch.object(regions, 'feasible_centers', return_value=[]):
                    self.report()
                with mock.patch.object(precheck, 'LEVEL_PROBE_STEP_M', .02):
                    self.report()
            self.assertEqual(geometry.call_count, 4)

    def test_validation_and_native_root_still_checked_on_cache_hits(self):
        with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry:
            self.report()
            self.es[1]['room_id'] = 'elsewhere'
            mismatch = self.report()
            self.es[1]['room_id'] = self.es[0]['room_id']
            unavailable = self.report(native_module_root='/nonexistent/support-root')
        self.assertEqual(mismatch['pairs'][0]['reason'], 'parent_room_mismatch')
        self.assertEqual(unavailable['pairs'][0]['reason'], 'native_support_precheck_unavailable')
        self.assertEqual(geometry.call_count, 1)

    def test_native_error_is_not_memoized(self):
        with mock.patch.object(precheck, '_check_geometry', side_effect=[ValueError('retry'), None]) as geometry:
            failed = self.report()
            self.report()
        self.assertEqual(failed['pairs'][0]['reason'], 'native_support_precheck_unavailable')
        self.assertEqual(geometry.call_count, 2)

    def test_bounded_memo_evicts_old_geometry(self):
        self.memo = precheck.SupportPairMemo(max_entries=2)
        with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry:
            for width in (.5, .6, .7, .5):
                self.pool['table'][0] = parent(width)
                self.report()
        self.assertEqual(geometry.call_count, 4)
        self.assertLessEqual(len(self.memo._entries), 2)

    def test_unsupported_values_bypass_memo(self):
        self.pool['table'][0]['unused_extension'] = object()
        with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry:
            self.report()
            self.report()
        self.assertEqual(geometry.call_count, 2)

    def test_measured_blocks_revalidate_evidence_file_on_repeated_call(self):
        import hashlib
        import json
        with precheck._native(None) as (_, surfaces, _), tempfile.TemporaryDirectory() as tmp:
            candidate = parent()
            feedback = surfaces.attach(candidate, {})['_surface_feedback']
            path = Path(tmp) / 'surface.json'
            path.write_text(json.dumps({'schema': 'rhg.layout_surface_feedback.v1', 'records': {'p': feedback}}))
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            request = {'entities': self.es, 'furniture': [
                {'entity_id': 'table', 'candidate_record_ids': ['p']},
                {'entity_id': 'lamp', 'candidate_record_ids': ['c']}],
                'support_surface_feedback': [{'path': str(path), 'sha256': sha}]}
            runtime = {'native_source_root': str((Path(__file__).resolve().parents[1] / 'src') / 'engine/source')}
            with mock.patch.object(precheck, '_check_geometry', side_effect=geometry_result) as geometry:
                first = measured_pair_blocks(runtime, request, {'p': candidate, 'c': child()}, pair_memo=self.memo)
                again = measured_pair_blocks(runtime, request, {'p': candidate, 'c': child()}, pair_memo=self.memo)
                path.write_text(path.read_text() + ' ')
                changed = measured_pair_blocks(runtime, request, {'p': candidate, 'c': child()}, pair_memo=self.memo)
        self.assertEqual(first[0], again[0])
        self.assertEqual(changed[1]['reason'], 'native_surface_evidence_unavailable')
        self.assertIn('hash changed', changed[1]['detail'])
        self.assertEqual(geometry.call_count, 1)


@unittest.skipUnless(importlib.util.find_spec('shapely'), 'native geometry requires existing shapely installation')
class RealSupportMemoTests(unittest.TestCase):
    def test_real_geometry_reports_are_exact_including_yaws_witnesses_and_probes(self):
        from test_support_precheck_level_probe import child_candidate, parent_candidate
        memo = precheck.SupportPairMemo()
        fixtures = [
            {'table': [parent(.3, .6)], 'lamp': [child(.5, .2)]},
            {'table': [parent(.3, .3)], 'lamp': [child(.6, .6), child(.2, .2)]},
            {'table': [parent_candidate(0.)], 'lamp': [child_candidate()]},
            {'table': [parent_candidate(3.3e-3)], 'lamp': [child_candidate()]},
            {'table': [parent_candidate(1.0e-4)], 'lamp': [child_candidate()]},
        ]
        with mock.patch.object(precheck.time, 'monotonic', return_value=100.):
            for pool in fixtures:
                with self.subTest(parent=pool['table'][0]['asset_id']):
                    expected = precheck.precheck_supported_pairs(entities(), pool)
                    actual = precheck.precheck_supported_pairs(entities(), pool, pair_memo=memo)
                    repeated = precheck.precheck_supported_pairs(entities(), pool, pair_memo=memo)
                    self.assertEqual(expected, actual)
                    self.assertEqual(expected, repeated)
                    self.assertNotEqual(expected['pairs'][0]['reason'], 'native_support_precheck_unavailable')


if __name__ == '__main__':
    unittest.main()
