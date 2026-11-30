"""Further bedrooms (bedroom_3, bedroom_4 ...) get exterior windows like master and guest; flats with two bedrooms are not touched.
RPLAN_TEST_TREE=<code tree> runs the tests against another tree than the one this file sits in."""
import copy
from contextlib import ExitStack
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TREE = Path(os.environ.get('RPLAN_TEST_TREE') or Path(__file__).resolve().parents[2]).expanduser().resolve()
if (TREE / 'src/engine').is_dir():
    TREE = TREE / 'src'
HELPERS = TREE / 'engine/source/scripts/internal/scene_generation'
native = None


def plan_of(rows, **extra):
    return dict(plan_id='extra_bedroom_windows_fixture', rooms=[dict(room_id=i, room_type=t, bounds_m=b) for i, t, b in rows],
                open_room_type_pairs=[['kitchen', 'dining_room'], ['dining_room', 'living_room']], wall_thickness_m=0.2, wall_height_m=3.0, **extra)


# Hand-authored rectangular rooms; no dataset geometry is redistributed.
THREE_BEDROOMS = plan_of([
    ('kitchen', 'kitchen', [0, 0, 4, 4]), ('living', 'living_room', [4, 0, 8, 4]),
    ('guest', 'guest_bedroom', [8, 0, 12, 4]), ('bath', 'bathroom', [0, 4, 4, 8]),
    ('dining', 'dining_room', [4, 4, 8, 8]), ('master', 'master_bedroom', [8, 4, 12, 8]),
    ('bedroom_3', 'guest_bedroom', [0, 8, 4, 12]), ('balcony', 'balcony', [4, 8, 8, 12])])
TWO_BEDROOMS = plan_of([
    ('kitchen', 'kitchen', [0, 0, 4, 3]), ('dining', 'dining_room', [4, 0, 8, 3]),
    ('bath', 'bathroom', [8, 0, 11, 3]), ('guest', 'guest_bedroom', [0, 3, 4, 7]),
    ('living', 'living_room', [4, 3, 8, 7]), ('master', 'master_bedroom', [8, 3, 12, 7]),
    ('balcony', 'balcony', [4, 7, 8, 9])])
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
    @classmethod
    def setUpClass(cls):
        global native
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix='extra_bedroom_windows_'))
        stack.enter_context(patch.dict(os.environ, dict(
            RHG_BASE_SCRIPT=str(HELPERS / 'base/rhg_fullhome_test_generate_v2.py'),
            RHG_OUT_ROOT=tmp, RHG_CANDIDATE_CACHE_DIR=tmp, RHG_WALL_HEIGHT_M='3.0',
            RHG_DOOR_WIDTH_M='1.0', RHG_DOOR_HEIGHT_M='2.4', RHG_TEST_SCENE_COUNT='1')))
        stack.enter_context(patch.object(sys, 'path', [str(TREE), str(HELPERS),
            str(TREE / 'engine/source'), str(TREE / 'engine/supervisor_site'), *sys.path]))
        try:
            native = importlib.import_module('rhg_task_contract_generate_v16_1p_procedural_pure')
        except ModuleNotFoundError as exc:
            if exc.name == 'shapely' or exc.name.startswith('shapely.'):
                raise unittest.SkipTest('Shapely is required for native window tests') from exc
            raise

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

    def test_two_bedrooms_match_the_fixed_master_guest_selection(self):
        result, _ = windows_of(TWO_BEDROOMS)
        with patch.object(native, 'bedroom_window_ids_v1', return_value=['master', 'guest']):
            fixed, _ = windows_of(TWO_BEDROOMS)
        self.assertEqual(result['windows'], fixed['windows'])

if __name__ == '__main__':
    unittest.main()
