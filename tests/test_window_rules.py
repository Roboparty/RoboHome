"""Window rules (住宅窗户开洞规则与玻璃划分参数): numbers from the document, one acceptable and one rejected case per rule."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation'))
import window_rules as wr


def window(width=1.5, sill=0.9, head=2.4, room_id='master', room_type='master_bedroom', orient='H', lo=1.0):
    return dict(window_id='w', room_id=room_id, room_type=room_type, wall_orientation=orient, wall_line_m=0.0,
                window_interval_m=[lo, lo + width], sill_height_m=sill, head_height_m=head)


class Vertical(unittest.TestCase):
    def test_sill_and_head_per_room_kind(self):
        self.assertEqual(wr.vertical('bedroom', 3.0), (0.9, 2.4))
        self.assertEqual(wr.vertical('kitchen', 3.0), (1.05, 2.4))     # counter and cooktop height below the sill
        self.assertEqual(wr.vertical('bathroom', 3.0), (1.5, 2.4))
        self.assertIsNone(wr.vertical('hallway', 3.0))

    def test_head_stays_below_the_beam_allowance(self):
        self.assertEqual(wr.vertical('bedroom', 2.5), (0.9, 2.25))


class Ratio(unittest.TestCase):
    def test_worked_examples_from_the_document(self):
        self.assertAlmostEqual(wr.required_areas('bedroom', 12.0)['daylight_m2'], 12 / 7, places=3)       # 1.71 m2
        self.assertAlmostEqual(wr.effective_area(1.5, 0.9, 2.4), 2.25)
        self.assertAlmostEqual(wr.required_areas('kitchen', 6.0)['daylight_m2'], 6 / 7, places=3)          # 0.86 m2
        self.assertAlmostEqual(wr.effective_area(1.2, 0.9, 2.1), 1.44)

    def test_the_part_below_half_a_metre_is_not_counted(self):
        self.assertAlmostEqual(wr.effective_area(1.0, 0.0, 1.5), 1.0)     # 1.5 - 0.5
        self.assertAlmostEqual(wr.effective_area(1.0, 0.3, 1.5), 1.0)
        self.assertAlmostEqual(wr.effective_area(1.0, 0.6, 1.5), 0.9)

    def test_bathroom_needs_ventilation_not_daylight(self):
        need = wr.required_areas('bathroom', 4.0)
        self.assertEqual(need['daylight_m2'], 0.0)
        self.assertEqual(need['ventilation_m2'], 0.6)                      # floor of 0.6 m2 beats 1/10 of 4 m2
        self.assertAlmostEqual(wr.required_areas('bathroom', 9.0)['ventilation_m2'], 0.9)
        self.assertAlmostEqual(wr.required_areas('kitchen', 9.0)['ventilation_m2'], 0.9)

    def test_target_width_reaches_the_ratio_with_margin(self):
        for kind, area in (('bedroom', 17.5), ('living', 23.5), ('kitchen', 9.0)):
            width = wr.target_width(kind, area, depth=3.0)
            sill, head = wr.vertical(kind, 3.0)
            self.assertGreaterEqual(wr.effective_area(width, sill, head), wr.required_areas(kind, area)['daylight_m2'], kind)

    def test_target_width_is_clamped_to_the_kind_range(self):
        self.assertEqual(wr.target_width('bedroom', 5.0, depth=3.0), 1.5)
        self.assertEqual(wr.target_width('bedroom', 60.0, depth=3.0), 1.8)
        self.assertEqual(wr.target_width('living', 100.0, depth=3.0), 3.6)
        self.assertIsNone(wr.target_width('balcony', 6.0))

    def test_deep_rooms_and_light_through_a_balcony_ask_for_more(self):
        self.assertGreater(wr.target_width('living', 28.0, depth=4.5), wr.target_width('living', 28.0, depth=2.0))
        self.assertGreater(wr.target_width('living', 28.0, depth=2.0, through_balcony=True), wr.target_width('living', 28.0, depth=2.0))


class Sash(unittest.TestCase):
    def test_leaf_widths_stay_in_range(self):
        for width in (0.6, 0.9, 1.2, 1.5, 1.8, 2.4, 3.0, 3.6):
            s = wr.sash_layout(width, 1.5)
            low, high = wr.CASEMENT_LEAF_M if s['type'] == 'casement' else wr.SLIDING_LEAF_M
            self.assertTrue(low - 1e-6 <= s['leaf_width_m'] <= high + 1e-6, (width, s))

    def test_wide_windows_slide_in_two_or_three_leaves(self):
        self.assertEqual((wr.sash_layout(2.4, 1.5)['type'], wr.sash_layout(2.4, 1.5)['leaves']), ('sliding', 2))
        self.assertEqual(wr.sash_layout(3.6, 1.5)['leaves'], 3)

    def test_tall_windows_get_a_fixed_transom(self):
        self.assertEqual(wr.sash_layout(1.2, 2.1)['transom_height_m'], 0.5)
        self.assertEqual(wr.sash_layout(1.2, 1.5)['transom_height_m'], 0.0)
        self.assertLess(wr.sash_layout(1.2, 2.1)['openable_fraction'], wr.sash_layout(1.2, 1.7)['openable_fraction'])


class Glass(unittest.TestCase):
    def test_ordinary_window_gets_standard_insulating_glass(self):
        g = wr.glazing(window())
        self.assertEqual((g['glass_build'], g['safety_glass'], g['glass_finish']), ('5+12A+5', False, 'clear'))

    def test_safety_glass_conditions(self):
        self.assertTrue(wr.glazing(window(width=3.6, room_id='living', room_type='living_room'))['safety_glass'])     # 1.8 m leaf x 1.5 m
        floor_door = wr.glazing(window(width=1.0, sill=0.0, head=2.1, room_id='living', room_type='living_room'))
        self.assertIn('bottom_edge_below_0.5_m', floor_door['safety_reasons'])
        self.assertEqual(floor_door['glass_build'], '6+12A+6 tempered')
        self.assertIn('storey_7_or_above', wr.glazing(window(), storeys=7)['safety_reasons'])
        self.assertNotIn('storey_7_or_above', wr.glazing(window(), storeys=6)['safety_reasons'])
        self.assertIn('balcony_door', wr.glazing(window(), balcony_door=True)['safety_reasons'])

    def test_bathroom_glass_is_frosted_and_not_low_e(self):
        g = wr.glazing(window(width=0.9, sill=1.5, head=2.4, room_id='bath', room_type='bathroom'))
        self.assertEqual(g['glass_finish'], 'frosted')
        self.assertFalse(g['low_e'])


class Geometry(unittest.TestCase):
    ROOM = dict(bounds_m=[0.0, 0.0, 4.0, 4.0])

    def test_pier_and_spacing(self):
        self.assertEqual(wr.geometry_problems(window(lo=1.0), self.ROOM), [])
        self.assertEqual(wr.geometry_problems(window(lo=0.1), self.ROOM)[0]['rule'], 'window_pier_too_small')
        self.assertEqual(wr.geometry_problems(window(lo=2.4), self.ROOM)[0]['rule'], 'window_pier_too_small')     # 4.0 - 3.9
        near = wr.geometry_problems(window(lo=1.0), self.ROOM, other_openings=[(2.7, 3.5)])
        self.assertEqual(near[0]['rule'], 'openings_too_close')
        self.assertEqual(wr.geometry_problems(window(lo=1.0), self.ROOM, other_openings=[(3.0, 3.6)]), [])
        self.assertEqual(wr.geometry_problems(window(lo=1.0), self.ROOM, other_openings=[(2.0, 3.0)])[0]['rule'], 'openings_overlap')

    def test_head_limit(self):
        self.assertEqual(wr.geometry_problems(window(head=2.8), self.ROOM, wall_height=3.0)[0]['rule'], 'window_head_too_high')


class Plan(unittest.TestCase):
    def test_annotate_sets_glazing_and_the_room_summary(self):
        plan = dict(wall_height_m=3.0, wall_thickness_m=0.2, doors=[],
                    rooms=[dict(room_id='master', room_type='master_bedroom', bounds_m=[0, 0, 4.0, 4.0])], windows=[window()])
        summary = wr.annotate_plan(plan)
        self.assertIn('glazing', plan['windows'][0])
        self.assertTrue(summary['master']['daylight_ok'])
        plan['windows'][0]['window_interval_m'] = [1.0, 1.6]
        self.assertFalse(wr.annotate_plan(plan)['master']['daylight_ok'])


if __name__ == '__main__':
    unittest.main()
