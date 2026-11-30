"""Window rules in the layout audit: an acceptable opening and one a designer would reject, for each rule."""
import unittest

import layout_conventions_audit as audit
import test_room_audit_rules as T


def win(wid, room, orient, line, interval, sill=0.9, head=2.4, glazing=None):
    row = dict(window_id=wid, room_id=room, room_type=None, wall_orientation=orient, wall_line_m=line, window_interval_m=list(interval),
               window_width_m=interval[1] - interval[0], sill_height_m=sill, head_height_m=head, side='S', exterior=True)
    if glazing is not None:
        row['glazing'] = glazing
    return row


def with_windows(windows, *entities):
    m = T.scene(*entities)
    for w in windows:
        w['room_type'] = next(r['room_type'] for r in m['floor_plan']['rooms'] if r['room_id'] == w['room_id'])
    m['floor_plan']['windows'] = windows
    m['floor_plan']['wall_height_m'] = 3.0
    return m


def found(manifest, rule):
    return [f for f in audit.audit(manifest)['findings'] if f['rule'] == rule]


GOOD = win('w_bed', 'bed', 'H', 0.0, (1.2, 2.7))                       # 1.5 x 1.5 on the south wall of the 4 x 4 bedroom
LIV = win('w_liv', 'liv', 'H', 0.0, (5.5, 8.1))                        # 2.6 m wide


class Ratio(unittest.TestCase):
    def test_a_rule_sized_window_passes(self):
        m = with_windows([GOOD, LIV])
        for rule in ('window_floor_ratio_low', 'window_ventilation_low', 'window_pier_too_small'):
            self.assertEqual([f for f in found(m, rule) if f['room_id'] in ('bed', 'liv')], [], rule)

    def test_a_small_window_in_a_bedroom_is_flagged(self):
        f = found(with_windows([win('w', 'bed', 'H', 0.0, (1.5, 2.5))]), 'window_floor_ratio_low')
        self.assertEqual([x['room_id'] for x in f], ['bed'])
        self.assertLess(f[0]['measured']['ratio'], 1 / 7)

    def test_the_part_below_half_a_metre_does_not_count(self):
        # 1.5 m wide, sill 0.0, head 1.6: the counted height is 1.1, not 1.6
        low = win('w', 'bed', 'H', 0.0, (1.2, 2.7), sill=0.0, head=1.6)
        self.assertEqual(len(found(with_windows([low]), 'window_floor_ratio_low')), 1)

    def test_missing_window_warns_for_a_bedroom_but_not_for_a_dining_room(self):
        f = found(with_windows([GOOD]), 'window_missing')
        self.assertIn('liv', [x['room_id'] for x in f])
        self.assertNotIn('din', [x['room_id'] for x in f])
        self.assertNotIn('bath', [x['room_id'] for x in f])

    def test_a_bathroom_window_must_open_enough(self):
        tiny = win('w', 'bath', 'H', 6.3, (0.8, 1.2), sill=1.5, head=2.1)
        self.assertEqual(len(found(with_windows([GOOD, tiny]), 'window_ventilation_low')), 1)
        fine = win('w', 'bath', 'H', 6.3, (0.8, 1.7), sill=1.5, head=2.4)
        self.assertEqual([f for f in found(with_windows([GOOD, fine]), 'window_ventilation_low') if f['room_id'] == 'bath'], [])

    def test_nothing_is_reported_for_a_plan_without_windows(self):
        m = T.scene()
        self.assertEqual([f for f in audit.audit(m)['findings'] if f['rule'].startswith('window_')], [])


class Geometry(unittest.TestCase):
    def test_pier_to_the_corner(self):
        f = found(with_windows([win('w', 'bed', 'H', 0.0, (0.1, 1.6))]), 'window_pier_too_small')
        self.assertEqual(len(f), 1)

    def test_two_openings_closer_than_forty_centimetres(self):
        m = with_windows([win('a', 'bed', 'H', 0.0, (0.8, 1.8)), win('b', 'bed', 'H', 0.0, (2.0, 3.0))])
        self.assertTrue(found(m, 'openings_too_close'))
        m = with_windows([win('a', 'bed', 'H', 0.0, (0.5, 1.5)), win('b', 'bed', 'H', 0.0, (2.2, 3.2))])
        self.assertEqual(found(m, 'openings_too_close'), [])

    def test_head_must_stay_below_the_beam_allowance(self):
        self.assertEqual(len(found(with_windows([win('w', 'bed', 'H', 0.0, (1.2, 2.7), head=2.9)]), 'window_head_too_high')), 1)


class SillAndGlass(unittest.TestCase):
    def test_low_sill_without_safety_glass(self):
        low = win('w', 'bed', 'H', 0.0, (1.2, 2.7), sill=0.6, head=2.1)
        self.assertEqual(len(found(with_windows([low]), 'window_sill_unprotected')), 1)
        safe = win('w', 'bed', 'H', 0.0, (1.2, 2.7), sill=0.6, head=2.1, glazing=dict(safety_glass=True, glass_finish='clear'))
        self.assertEqual(found(with_windows([safe]), 'window_sill_unprotected'), [])

    def test_a_pane_over_one_and_a_half_square_metres_needs_safety_glass(self):
        wide = win('w', 'liv', 'H', 0.0, (5.0, 8.6), glazing=dict(safety_glass=False, glass_finish='clear'))   # 3.6 m: two 1.8 m leaves
        self.assertEqual(len(found(with_windows([wide]), 'window_glass_not_safety')), 1)

    def test_bathroom_glass_is_frosted(self):
        clear = win('w', 'bath', 'H', 6.3, (0.8, 1.7), sill=1.5, glazing=dict(safety_glass=False, glass_finish='clear'))
        frosted = win('w', 'bath', 'H', 6.3, (0.8, 1.7), sill=1.5, glazing=dict(safety_glass=False, glass_finish='frosted'))
        self.assertEqual(len(found(with_windows([clear]), 'bathroom_window_not_frosted')), 1)
        self.assertEqual(found(with_windows([frosted]), 'bathroom_window_not_frosted'), [])


class Furniture(unittest.TestCase):
    def test_a_wardrobe_in_front_of_a_window_is_flagged_and_a_low_cabinet_is_not(self):
        wardrobe = T.ent('wd', 'wardrobe', 'bed', (1.95, 0.35), (1.4, 0.5), front=(0.0, 1.0), dimensions_m=None)
        wardrobe['dimensions_m'] = [1.4, 0.5, 2.2]
        low = T.ent('desk', 'desk', 'bed', (1.95, 0.35), (1.4, 0.5), front=(0.0, 1.0))
        low['dimensions_m'] = [1.4, 0.5, 0.75]
        self.assertEqual(len(found(with_windows([GOOD], wardrobe), 'window_blocked_by_furniture')), 1)
        self.assertEqual(found(with_windows([GOOD], low), 'window_blocked_by_furniture'), [])

    def test_a_shower_cabin_under_a_high_bathroom_window_is_fine(self):
        high = win('wb', 'bath', 'H', 6.3, (0.8, 1.7), sill=1.5, head=2.4)
        shower = T.ent('shower', 'shower', 'bath', (1.2, 5.55), (0.9, 0.9))
        shower['dimensions_m'] = [0.9, 0.9, 2.0]
        self.assertEqual(found(with_windows([GOOD, high], shower), 'window_blocked_by_furniture'), [])

    def test_a_cooktop_against_the_kitchen_window(self):
        rooms = T.plan()['rooms']
        m = with_windows([GOOD])
        m['floor_plan']['rooms'].append(dict(room_id='kit', room_type='kitchen', bounds_m=[10.3, 3.3, 14, 7]))
        m['floor_plan']['windows'].append(win('wk', 'kit', 'H', 3.3, (11.5, 12.7), sill=1.05, head=2.4, ))
        m['floor_plan']['windows'][-1]['room_type'] = 'kitchen'
        stove = T.ent('stove', 'oven', 'kit', (12.1, 3.7), (0.6, 0.6), front=(0.0, 1.0))
        stove['dimensions_m'] = [0.6, 0.6, 0.9]
        m['entities'].append(stove)
        self.assertEqual(len(found(m, 'window_faces_cooktop')), 1)


if __name__ == '__main__':
    unittest.main()
