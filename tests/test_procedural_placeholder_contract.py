import sys
import unittest
from pathlib import Path

sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src') /
    'engine/source/scripts/internal/scene_generation/real_assets'))
from procedural_placeholder_contract import (
    PLACEHOLDER_DIMENSION_TOLERANCE_M,
    build_placeholder_plan,
    dimension_match,
    dimension_mismatch_reason,
    placeholder_dimensions,
)


class ProceduralPlaceholderContractTests(unittest.TestCase):
    def test_seeded_role_preset_is_asset_independent(self):
        entity = dict(entity_id='living_sofa', category='sofa', role='sofa')
        first = placeholder_dimensions(entity, 20261030)
        second = placeholder_dimensions(entity, 20261030)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 3)

    def test_each_axis_accepts_ten_percent_including_boundaries(self):
        self.assertTrue(dimension_match([2.2, .09, .55], [2., .1, .5]))
        self.assertTrue(dimension_match([1.8, .11, .45], [2., .1, .5]))
        self.assertFalse(dimension_match([2.2001, .1, .5], [2., .1, .5]))
        self.assertFalse(dimension_match([2., .111, .5], [2., .1, .5]))
        self.assertFalse(dimension_match([2., float('nan'), .5], [2., .1, .5]))

    def test_ratio_contract_is_used_for_candidate_gate(self):
        entity = dict(procedural_placeholder=dict(dimensions_m=[2., .1, .5], tolerance_ratio=.10))
        self.assertIsNone(dimension_mismatch_reason(entity, dict(dimensions_m=[2.2, .11, .45])))
        self.assertEqual(dimension_mismatch_reason(entity, dict(dimensions_m=[2., .111, .5])),
                         'candidate_dimensions_outside_procedural_placeholder_tolerance')

    def test_candidate_matching_requires_known_dimensions_and_uses_per_axis_tolerance(self):
        entity = dict(procedural_placeholder=dict(dimensions_m=[1.0, 0.5, 0.8], tolerance_m=0.05))
        self.assertIsNone(dimension_mismatch_reason(entity, dict(dimensions_m=[1.05, 0.46, 0.8])))
        self.assertEqual(
            dimension_mismatch_reason(entity, dict(dimensions_m=[1.051, 0.5, 0.8])),
            'candidate_dimensions_outside_procedural_placeholder_tolerance')
        self.assertEqual(
            dimension_mismatch_reason(entity, dict(dimensions_m=None)),
            'candidate_dimensions_unavailable_for_placeholder_match')

    def test_preview_plan_is_reproducible_and_does_not_claim_layout_acceptance(self):
        plan = dict(rooms=[dict(room_id='living', bounds_m=[0.0, 0.0, 8.6, 5.5])])
        entities = [
            dict(entity_id='sofa', room_id='living', category='sofa',
                 preferred_center_xy_m=[2.0, 2.0]),
            dict(entity_id='plant', room_id='living', category='plant'),
        ]
        first = build_placeholder_plan(plan, entities, 7)
        second = build_placeholder_plan(plan, entities, 7)
        self.assertEqual(first, second)
        self.assertEqual(first['schema'], 'rhg.procedural-placeholder-plan.v1')
        self.assertFalse(first['layout_qualified'])
        self.assertEqual(first['rows'][0]['placement_source'], 'task_anchor')
        self.assertEqual(first['rows'][1]['placement_source'], 'deterministic_room_grid_preview_only')
        self.assertTrue(all('asset_id' not in row for row in first['rows']))


if __name__ == '__main__':
    unittest.main()
