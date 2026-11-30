import json
import tempfile
import unittest
from pathlib import Path

from scene_input import parse_text_requirements, plan_matches_requirements, select_rplan


class SceneInputTests(unittest.TestCase):
    def test_explicit_room_counts_and_requirements_are_extracted(self):
        requirements = parse_text_requirements('三室住宅，必须有厨房和阳台')
        self.assertEqual(requirements['bedroom_count'], 3)
        self.assertEqual(requirements['required_room_types'], ['balcony', 'kitchen'])

    def test_negated_room_is_not_a_requirement(self):
        requirements = parse_text_requirements('需要厨房，不要阳台')
        self.assertEqual(requirements['required_room_types'], ['kitchen'])

    def test_selection_is_uniform_and_reproducible_by_seed(self):
        plans = [
            {'plan_id': f'plan_{index}', 'rooms': [
                {'room_id': 'living', 'room_type': 'living_room'},
                {'room_id': 'bedroom', 'room_type': 'bedroom'},
                {'room_id': 'kitchen', 'room_type': 'kitchen'},
            ]}
            for index in range(5)
        ]
        with tempfile.TemporaryDirectory() as directory:
            corpus = Path(directory) / 'rplan.json'
            corpus.write_text(json.dumps({'plans': plans}), encoding='utf-8')
            first, first_report = select_rplan(corpus, '一室住宅，需要厨房', seed=41)
            second, second_report = select_rplan(corpus, '一室住宅，需要厨房', seed=41)
        self.assertEqual(first['plan_id'], second['plan_id'])
        self.assertEqual(first_report['candidate_count'], 5)
        self.assertEqual(first_report['selection_policy'], 'uniform_random_among_matching_plans')
        self.assertEqual(first_report, second_report)

    def test_three_bedroom_request_fails_for_current_two_bedroom_corpus(self):
        from scene_input import DEFAULT_FLOORPLAN_LIBRARY
        corpus = DEFAULT_FLOORPLAN_LIBRARY
        with self.assertRaisesRegex(ValueError, 'No floor plan in the library satisfies'):
            select_rplan(corpus, '三室住宅', seed=1)

    def test_plan_matching_requires_each_explicit_room(self):
        plan = {'rooms': [
            {'room_id': 'living', 'room_type': 'living_room'},
            {'room_id': 'bedroom', 'room_type': 'master_bedroom'},
            {'room_id': 'kitchen', 'room_type': 'kitchen'},
        ]}
        self.assertTrue(plan_matches_requirements(
            plan, parse_text_requirements('一室住宅，需要厨房')))
        self.assertFalse(plan_matches_requirements(
            plan, parse_text_requirements('一室住宅，需要阳台')))


if __name__ == '__main__':
    unittest.main()
