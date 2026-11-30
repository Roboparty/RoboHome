"""Further bedrooms (bedroom_3, bedroom_4 ...) get exterior windows like master and guest; flats with two bedrooms are not touched.
RPLAN_TEST_TREE=<code tree> runs the tests against another tree than the one this file sits in."""
import copy
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

TREE = Path(os.environ.get('RPLAN_TEST_TREE') or (Path(__file__).resolve().parents[1] / 'src'))
HELPERS = TREE / 'engine/source/scripts/internal/scene_generation'
_TMP = tempfile.mkdtemp(prefix='extra_bedroom_windows_')
os.environ.update(RHG_BASE_SCRIPT=str(HELPERS / 'base/rhg_fullhome_test_generate_v2.py'), RHG_OUT_ROOT=_TMP, RHG_CANDIDATE_CACHE_DIR=_TMP,
                  RHG_WALL_HEIGHT_M='3.0', RHG_DOOR_WIDTH_M='1.0', RHG_DOOR_HEIGHT_M='2.4', RHG_TEST_SCENE_COUNT='1')
sys.path[:0] = [str(TREE), str(HELPERS), str(TREE / 'engine/source'), str(TREE / 'engine/supervisor_site')]
native = importlib.import_module('rhg_task_contract_generate_v16_1p_procedural_pure')


def plan_of(rows, **extra):
    return dict(plan_id='extra_bedroom_windows_fixture', rooms=[dict(room_id=i, room_type=t, bounds_m=b) for i, t, b in rows],
                open_room_type_pairs=[['kitchen', 'dining_room'], ['dining_room', 'living_room']], wall_thickness_m=0.2, wall_height_m=3.0, **extra)


# converted RPLAN flat 39145: a third bedroom in the north-west corner (it came from a study)
THREE_BEDROOMS = plan_of([
    ('kitchen', 'kitchen', [2.709, 0.0, 6.179, 1.862]), ('dining', 'dining_room', [1.778, 6.01, 6.01, 11.766]),
    ('bath', 'bathroom', [6.01, 6.264, 10.581, 8.126]), ('master', 'master_bedroom', [6.01, 8.126, 10.581, 12.867]),
    ('living', 'living_room', [2.709, 1.862, 6.179, 6.01]), ('guest', 'guest_bedroom', [6.179, 0.0, 9.565, 4.148]),
    ('balcony', 'balcony', [1.778, 11.766, 6.01, 13.967]), ('bedroom_3', 'guest_bedroom', [0.0, 0.0, 2.709, 4.148])])
# converted RPLAN flat 49725: two bedrooms
TWO_BEDROOMS = plan_of([
    ('kitchen', 'kitchen', [5.511, 0.0, 8.109, 2.44]), ('dining', 'dining_room', [5.511, 2.44, 8.109, 7.794]),
    ('bath', 'bathroom', [5.117, 7.794, 8.109, 9.919]), ('master', 'master_bedroom', [1.417, 9.919, 5.117, 14.8]),
    ('living', 'living_room', [0.0, 5.511, 5.117, 9.919]), ('guest', 'guest_bedroom', [1.181, 1.26, 5.511, 5.511]),
    ('balcony', 'balcony', [0.0, 1.26, 1.181, 5.511])])
# nine 4 m squares; the middle one (bedroom_3) has no exterior wall
ENCLOSED = plan_of([
    ('kitchen', 'kitchen', [0, 0, 4, 4]), ('living', 'living_room', [4, 0, 8, 4]), ('dining', 'dining_room', [8, 0, 12, 4]),
    ('bath', 'bathroom', [0, 4, 4, 8]), ('bedroom_3', 'guest_bedroom', [4, 4, 8, 8]), ('guest', 'guest_bedroom', [8, 4, 12, 8]),
    ('master', 'master_bedroom', [0, 8, 4, 12]), ('bedroom_4', 'guest_bedroom', [4, 8, 8, 12]), ('balcony', 'balcony', [8, 8, 12, 12])])


def windows_of(plan):
    result = native.add_plan_topology(copy.deepcopy(plan), include_windows=True)
    by_room = {}
    for window in result['windows']:
        by_room.setdefault(window['room_id'], []).append(window)
    return result, by_room


class FurtherBedrooms(unittest.TestCase):
    def test_bedroom_ids_are_master_guest_and_the_further_bedrooms_in_id_order(self):
        self.assertEqual(native.bedroom_window_ids_v1(THREE_BEDROOMS), ['master', 'guest', 'bedroom_3'])
        self.assertEqual(native.bedroom_window_ids_v1(TWO_BEDROOMS), ['master', 'guest'])
        self.assertEqual(native.bedroom_window_ids_v1(ENCLOSED), ['master', 'guest', 'bedroom_3', 'bedroom_4'])

    def test_only_bedroom_types_with_a_bedroom_id_count(self):
        plan = plan_of([('master', 'master_bedroom', [0, 0, 4, 4]), ('guest', 'guest_bedroom', [4, 0, 8, 4]), ('bedroom_3', 'study', [8, 0, 12, 4]),
                        ('bedroom_5', 'guest_bedroom', [0, 4, 4, 8]), ('hallway', 'hallway', [4, 4, 8, 8])])
        self.assertEqual(native.bedroom_window_ids_v1(plan), ['master', 'guest', 'bedroom_5'])

    def test_a_third_bedroom_on_the_outside_gets_a_window_of_the_bedroom_kind(self):
        _, by_room = windows_of(THREE_BEDROOMS)
        self.assertIn('bedroom_3', sorted(by_room))
        for window in by_room['bedroom_3']:
            self.assertGreaterEqual(window['window_width_m'], 0.9)
            self.assertEqual(window['room_type'], 'guest_bedroom')
            self.assertTrue(window['exterior'])

    def test_every_bedroom_of_the_flat_has_a_window(self):
        _, by_room = windows_of(THREE_BEDROOMS)
        for rid in ('master', 'guest', 'bedroom_3'):
            self.assertIn(rid, sorted(by_room))

    def test_a_bedroom_without_an_exterior_wall_stays_without_a_window(self):
        _, by_room = windows_of(ENCLOSED)
        self.assertNotIn('bedroom_3', sorted(by_room))
        self.assertIn('bedroom_4', sorted(by_room))

    def test_two_bedrooms_keep_exactly_the_windows_they_had_before_the_change(self):
        # recorded from the generator before further bedrooms were taken into account
        before = [('window__balcony__w', [1.71, 5.061], 0.0), ('window__bath__n', [6.213, 7.013], 9.919), ('window__dining__e', [5.317, 6.917], 8.109),
                  ('window__guest__s', [2.446, 4.246], 1.26), ('window__kitchen__s', [6.21, 7.41], 0.0), ('window__living__w', [6.415, 9.015], 0.0),
                  ('window__master__n', [2.367, 4.167], 14.8)]
        result, _ = windows_of(TWO_BEDROOMS)
        self.assertEqual(sorted((w['window_id'], w['window_interval_m'], w['wall_line_m']) for w in result['windows']), before)

if __name__ == '__main__':
    unittest.main()
