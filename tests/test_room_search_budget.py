"""Per-room search caps (RHG_ROOM_SEARCH_BUDGETS -> search.room_budget_overrides -> joint_layout)."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
sys.path[:0] = [str(ROOT), str(ROOT / 'engine/source/scripts/internal/scene_generation/real_assets')]
import task_scene_setup as setup
from joint_layout import room_search_budget

BATH = {'room_id': 'bath', 'room_type': 'bathroom'}
LIVING = {'room_id': 'living', 'room_type': 'living_room'}
GUEST = {'room_id': 'guest', 'room_type': 'guest_bedroom'}


class RoomSearchBudgetTests(unittest.TestCase):
    def test_defaults_unchanged_without_overrides(self):
        self.assertEqual(room_search_budget({}, BATH), (30000, 120.0))
        search = {'max_nodes_per_room': 80000, 'max_seconds_per_room': 3600}
        self.assertEqual(room_search_budget(search, BATH), (80000, 3600.0))
        self.assertIsInstance(room_search_budget(search, BATH)[0], int)
        self.assertIsInstance(room_search_budget(search, BATH)[1], float)

    def test_override_by_room_id_then_type_and_only_lowers(self):
        search = {'max_nodes_per_room': 80000, 'max_seconds_per_room': 3600,
                  'room_budget_overrides': {'bath': {'max_nodes_per_room': 20000},
                                            'living_room': {'max_seconds_per_room': 90},
                                            'guest': {'max_nodes_per_room': 999999, 'max_seconds_per_room': 10}}}
        self.assertEqual(room_search_budget(search, BATH), (20000, 3600.0))
        self.assertEqual(room_search_budget(search, LIVING), (80000, 90.0))
        self.assertEqual(room_search_budget(search, GUEST), (80000, 10.0))
        self.assertEqual(room_search_budget(search, {'room_id': 'kitchen', 'room_type': 'kitchen'}), (80000, 3600.0))
        both = dict(search, room_budget_overrides={'bath': {'max_nodes_per_room': 5}, 'bathroom': {'max_nodes_per_room': 1}})
        self.assertEqual(room_search_budget(both, BATH), (5, 3600.0))

    def test_env_parsing(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('RHG_ROOM_SEARCH_BUDGETS', None)
            self.assertIsNone(setup.room_search_budgets())
        with patch.dict(os.environ, {'RHG_ROOM_SEARCH_BUDGETS': ''}):
            self.assertIsNone(setup.room_search_budgets())
        value = '{"bath": {"max_nodes_per_room": 20000}, "living": {"max_seconds_per_room": 90}}'
        with patch.dict(os.environ, {'RHG_ROOM_SEARCH_BUDGETS': value}):
            self.assertEqual(setup.room_search_budgets(),
                             {'bath': {'max_nodes_per_room': 20000}, 'living': {'max_seconds_per_room': 90}})
        for bad in ('not json', '[]', '{"bath": {}}', '{"bath": {"max_nodes": 1}}',
                    '{"bath": {"max_nodes_per_room": 0}}', '{"bath": {"max_nodes_per_room": 1.5}}',
                    '{"bath": {"max_nodes_per_room": true}}', '{"bath": {"max_seconds_per_room": -1}}',
                    '{"bath": {"max_seconds_per_room": "9"}}', '{"bath": 3}'):
            with self.subTest(bad=bad), patch.dict(os.environ, {'RHG_ROOM_SEARCH_BUDGETS': bad}):
                with self.assertRaises(ValueError):
                    setup.room_search_budgets()


if __name__ == '__main__':
    unittest.main()
