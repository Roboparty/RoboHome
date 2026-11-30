
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bind_fixed_layout as binding
import joint_layout
from eligible_candidate_request import select_domain


def rug(asset_id, height):
    return {'asset_id': asset_id, 'category': 'rug', 'canonical_path': _fixture_path('rug.glb'),
            'dimensions_m': [1., 2., height], 'canonical_front_axis': '+Y',
            'canonical_transform': [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1],
            'units': 'm', 'up_axis': 'Z', 'source_geometry_probe_key': 'geometry',
            'probe_implementation_sha256': 'current', 'source_dependency_sha256': {_fixture_path('rug.glb'): 'hash'},
            'prepared_source_frame_contract': {'canonical_front_axis': '+Y', 'units': 'm', 'up_axis': 'Z'},
            'provisional_geometry_dimensions': False}


def slot(height=.03):
    return {'entity_id': 'living_rug', 'role': 'rug', 'room_id': 'living',
            'dimensions_m': [1., 2., height], 'center_xy_m': [2., 2.], 'yaw_deg': 0., 'base_z_m': 0.}


class ResidentialRugTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'RHG_ASSET_SELECTION_POLICY': 'legacy_weighted',
                                          'RHG_ASSET_ACTIVATION_POLICY': 'legacy'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_fixed_selection_rejects_thick_rugs_without_mutating_candidates(self):
        candidates = [rug('thick', .03), rug('replica', .0176488636), rug('thin', .01)]
        before = copy.deepcopy(candidates)
        chosen, _, dims, rejected = binding.choose_candidate(slot(), candidates, require_prepared=True)
        self.assertEqual([r['asset_id'] for r in rejected], ['thick', 'replica'])
        self.assertEqual({r['reason'] for r in rejected}, {'residential_rug_thickness_outside_range'})
        self.assertEqual(chosen['asset_id'], 'thin')
        self.assertAlmostEqual(dims[2], .01)
        self.assertTrue(chosen['residential_rug_policy']['passed'])
        self.assertFalse(chosen['residential_rug_policy']['robot_traversability_verified'])
        self.assertEqual(candidates, before)

    def test_no_qualified_rug_does_not_fall_back_to_thick_candidate(self):
        report = {}
        with self.assertRaises(binding.CandidateSelectionError) as raised:
            binding.choose_candidate(slot(), [rug('thick', .03)], require_prepared=True, selection_report=report)
        self.assertEqual(raised.exception.rejections[0]['reason'], 'residential_rug_thickness_outside_range')
        self.assertEqual(report['eligible_candidate_count'], 0)

    def test_boundaries_and_final_uniform_scale(self):
        for height in (.005, .014):
            with self.subTest(height=height):
                chosen, _, _, _ = binding.choose_candidate(slot(), [rug('edge', height)], require_prepared=True)
                self.assertTrue(chosen['residential_rug_policy']['passed'])
        # A 10 mm source becomes 2.5 mm when the slot uniformly shrinks it.
        small = dict(slot(), dimensions_m=[.25, .5, .03])
        with self.assertRaises(binding.CandidateSelectionError) as raised:
            binding.choose_candidate(small, [rug('thin', .01)], require_prepared=True)
        self.assertEqual(raised.exception.rejections[0]['reason'], 'residential_rug_thickness_outside_range')
        self.assertAlmostEqual(raised.exception.rejections[0]['residential_rug_policy']['thickness_m'], .0025)

    def test_invalid_dimensions_have_explicit_rejection(self):
        for dims in (None, [], [1., 2.], [1., 2., True], [1., 2., float('nan')], [1., 2., -.01]):
            with self.subTest(dims=dims):
                candidate = dict(rug('invalid', .01), dimensions_m=dims)
                with self.assertRaises(binding.CandidateSelectionError) as raised:
                    binding.choose_candidate(slot(), [candidate], require_prepared=True)
                self.assertEqual(raised.exception.rejections[0]['reason'], 'residential_rug_dimensions_invalid')

    def test_unmeasured_proposal_is_pending_and_cannot_bind_finally(self):
        candidate = dict(rug('pending', .01), provisional_geometry_dimensions=True)
        chosen, _, _, _ = binding.choose_candidate(slot(), [candidate])
        self.assertIsNone(chosen['residential_rug_policy']['passed'])
        with self.assertRaises(binding.CandidateSelectionError):
            binding.choose_candidate(slot(), [candidate], require_prepared=True)

    def test_final_guard_rejects_unmeasured_or_bypassed_thick_candidate(self):
        for candidate in (rug('thick', .03), dict(rug('stale', .01), provisional_geometry_dimensions=True)):
            with self.subTest(candidate=candidate['asset_id']):
                with self.assertRaises(binding.CandidateSelectionError):
                    binding.enforce_residential_rug_policy(dict(slot(), dimensions_m=candidate['dimensions_m']),
                        candidate, require_measured=True)

    def test_non_rug_behavior_is_unchanged(self):
        candidate = dict(rug('table', .7), category='dining table')
        entity = dict(slot(), role='dining_table', dimensions_m=[1., 2., .7])
        chosen, _, _, _ = binding.choose_candidate(entity, [candidate], require_prepared=True)
        self.assertEqual(chosen['asset_id'], 'table')
        self.assertNotIn('residential_rug_policy', chosen)

    def test_carpet_slot_and_source_alias_use_the_same_policy(self):
        entity = dict(slot(), role='carpet')
        for category in ('carpet', 'rug'):
            with self.subTest(category=category):
                chosen, _, _, rejected = binding.choose_candidate(entity,
                    [dict(rug('thin', .01), category=category)], require_prepared=True)
                self.assertEqual(rejected, [])
                self.assertTrue(chosen['residential_rug_policy']['passed'])

    def test_joint_preselection_also_rejects_thick_candidates(self):
        candidates = {c['asset_id']: c for c in [rug('thin', .01), rug('thick', .03)]}
        admitted, rejected = select_domain(slot(), {'candidate_asset_ids': ['thick', 'thin']},
            {'support_region_policy': 'legacy_vertex'}, candidates, [slot()], {})
        self.assertEqual([c['asset_id'] for _,c in admitted], ['thin'])
        self.assertEqual(rejected[0]['reason'], 'residential_rug_thickness_outside_range')

    def test_tolerance_nonfinite_and_proposal_transition(self):
        from residential_rug_policy import check
        for height in (.005-1e-6, .014+1e-6):
            self.assertTrue(check('rug', [1,2,height], measured=True, require_measured=True)['passed'])
        for height in (.005-1.01e-6, .014+1.01e-6, float('inf'), float('-inf')):
            self.assertFalse(check('rug', [1,2,height], measured=True, require_measured=True)['passed'])
        pending = dict(rug('updated', .03), provisional_geometry_dimensions=True)
        chosen, _, _, _ = binding.choose_candidate(slot(), [pending])
        self.assertIsNone(chosen['residential_rug_policy']['passed'])
        current = dict(pending, provisional_geometry_dimensions=False, dimensions_m=[1,2,.01])
        chosen, _, _, _ = binding.choose_candidate(slot(), [current], require_prepared=True)
        self.assertTrue(chosen['residential_rug_policy']['passed'])

    def test_joint_domain_rejects_thick_rug_before_search(self):
        for mode in ('pool', 'locked'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                request = {'mode': mode, '_sha256': 'request', 'task_text': 'Keep the rug.',
                    'search': {}, 'support_region_policy': 'legacy_vertex', 'floor_cover_policy': 'legacy',
                    'furniture': [{'entity_id': 'living_rug', 'asset_id': 'thick', 'candidate_asset_ids': ['thick']}]}
                manifest = {'entities': [slot()], 'floor_plan': {'rooms': []}}
                with self.assertRaises(joint_layout.JointLayoutFailure):
                    joint_layout.solve(manifest, [rug('thick', .03)], request, temporary)
                report = json.loads((Path(temporary)/'joint_search_report.json').read_text())
                self.assertEqual(report['domain_sizes']['living_rug'], 0)
                self.assertEqual(report['candidate_rejections']['living_rug'][0]['reason'],
                                 'residential_rug_thickness_outside_range')


if __name__ == '__main__':
    unittest.main()
