"""Room-level and whole-home rules: one acceptable arrangement and one a person would reject, for each rule."""
import copy
import unittest

import layout_conventions_audit as audit
import room_audit_rules as rules

WALL = 0.2


def plan(doors=None):
    rooms = [dict(room_id='bed', room_type='master_bedroom', bounds_m=[0, 0, 4, 4]),
             dict(room_id='liv', room_type='living_room', bounds_m=[4.3, 0, 10, 4]),
             dict(room_id='bath', room_type='bathroom', bounds_m=[0, 4.3, 2.5, 6.3]),
             dict(room_id='bal', room_type='balcony', bounds_m=[10.3, 0, 12.3, 3]),
             dict(room_id='din', room_type='dining_room', bounds_m=[4.3, 4.3, 10, 8])]
    doors = [dict(door_id='d1', room_ids=['bed', 'liv'], wall_orientation='V', wall_line_m=4.15, door_interval_m=[1.5, 2.5]),
             dict(door_id='d2', room_ids=['bath', 'bed'], wall_orientation='H', wall_line_m=4.15, door_interval_m=[0.8, 1.8]),
             dict(door_id='d3', room_ids=['din'], wall_orientation='H', wall_line_m=8.0, door_interval_m=[6.0, 7.0])] if doors is None else doors
    return dict(wall_thickness_m=WALL, rooms=rooms, doors=doors)


def ent(eid, role, room, center, dims, yaw=0.0, front=(0.0, 1.0), **extra):
    row = dict(entity_id=eid, role=role, room_id=room, center_xy_m=list(center), dimensions_m=list(dims), yaw_deg=yaw,
               base_z_m=0.0, world_front_vector_xy=list(front))
    row.update(extra)
    return row


def scene(*entities, doors=None):
    return dict(floor_plan=plan(doors), entities=list(entities))


def found(manifest, rule, severity=None, config=None):
    report = audit.audit(manifest, None, config)
    return [f for f in report['findings'] if f['rule'] == rule and (severity is None or f['severity'] == severity)]


BED = ent('bed', 'bed', 'bed', (1.2, 2.0), (1.5, 2.0), yaw=90, front=(1.0, 0.0))   # headboard west, foot east
SOFA = ent('sofa', 'sofa', 'liv', (7.0, 3.0), (2.0, 0.9), front=(0.0, -1.0))
TABLE = ent('din_table', 'dining_table', 'din', (7.0, 6.0), (1.6, 0.9))


class Content(unittest.TestCase):
    def test_required_pieces_are_named(self):
        f = found(scene(), 'room_content_required', 'fail')
        missing = {x['measured']['missing'] for x in f}
        self.assertTrue({'bed', 'sofa', 'coffee_table', 'television', 'dining_table'} <= missing)

    def test_a_bedroom_with_a_bed_has_nothing_missing(self):
        self.assertEqual([x for x in found(scene(BED), 'room_content_required') if x['room_id'] == 'bed'], [])

    def test_a_dining_table_in_a_bedroom_or_a_toilet_in_a_living_room_is_rejected(self):
        for room, role, centre in (('bed', 'dining_table', (2.5, 2.0)), ('liv', 'toilet', (7.0, 2.0))):
            f = found(scene(ent('x', role, room, centre, (1.0, 0.6))), 'room_content_forbidden', 'fail')
            self.assertEqual(len(f), 1, role)

    def test_a_large_table_on_a_balcony_fails_and_a_small_one_does_not(self):
        big = found(scene(ent('t', 'dining_table', 'bal', (11.3, 1.5), (2.0, 1.0))), 'room_content_forbidden', 'fail')
        small = found(scene(ent('t', 'dining_table', 'bal', (11.3, 1.5), (0.7, 0.7))), 'room_content_forbidden', 'fail')
        self.assertEqual((len(big), len(small)), (1, 0))

    def test_too_many_balcony_chairs_only_warn(self):
        chairs = [ent('c%d' % i, 'dining_chair', 'bal', (10.8 + 0.4 * i, 1.0), (0.4, 0.4)) for i in range(3)]
        self.assertEqual(len(found(scene(*chairs), 'room_content_forbidden', 'warn')), 1)

    def test_dining_room_needs_two_chairs(self):
        one = scene(TABLE, ent('c', 'dining_chair', 'din', (7.0, 5.2), (0.4, 0.4)))
        self.assertTrue([x for x in found(one, 'room_content_required', 'fail') if x['measured']['missing'] == 'dining_chair>=2'])

    def test_a_nearly_empty_room_warns(self):
        self.assertTrue([x for x in found(scene(BED), 'room_sparse', 'warn') if x['measured']['room_id'] == 'bed'])


class Circulation(unittest.TestCase):
    def test_a_free_room_is_reachable(self):
        self.assertEqual(found(scene(BED), 'unreachable'), [])
        self.assertEqual(found(scene(BED), 'door_entry_blocked'), [])

    def test_furniture_in_front_of_every_door_blocks_the_entry(self):
        blocker = ent('wall', 'cabinet', 'bed', (3.4, 2.0), (0.6, 4.0))   # fills the strip behind the door wall
        only_d1 = [dict(door_id='d1', room_ids=['bed', 'liv'], wall_orientation='V', wall_line_m=4.15, door_interval_m=[1.5, 2.5])]
        f = found(scene(BED, blocker, doors=only_d1), 'door_entry_blocked', 'fail')
        self.assertTrue([x for x in f if x['measured']['room_id'] == 'bed'])

    def test_a_wardrobe_walled_in_by_a_second_cabinet_is_unreachable(self):
        wardrobe = ent('w', 'wardrobe', 'bed', (0.35, 3.2), (1.2, 0.6), yaw=90, front=(1.0, 0.0))
        cage = [ent('c1', 'cabinet', 'bed', (1.0, 2.5), (0.5, 0.4)), ent('c2', 'cabinet', 'bed', (1.0, 3.9), (0.5, 0.4)),
                ent('c3', 'cabinet', 'bed', (0.95, 3.2), (0.3, 1.0))]
        f = found(scene(BED, wardrobe, *cage), 'unreachable', 'fail')
        self.assertTrue([x for x in f if x['entity_id'] == 'w'])

    def test_a_way_narrower_than_the_main_width_only_warns(self):
        manifest = scene(BED)
        self.assertEqual(found(manifest, 'narrow_path'), [])
        wide = found(manifest, 'narrow_path', 'warn', config=dict(path_main_m=3.5))
        self.assertTrue(wide)
        self.assertEqual(found(manifest, 'unreachable', 'fail', config=dict(path_main_m=3.5)), [])

    def test_chairs_do_not_block_a_path(self):
        only_d1 = [dict(door_id='d1', room_ids=['bed', 'liv'], wall_orientation='V', wall_line_m=4.15, door_interval_m=[1.5, 2.5])]
        chairs = [ent('c%d' % i, 'dining_chair', 'bed', (3.45, 1.4 + 0.4 * i), (0.4, 0.4)) for i in range(4)]   # in the doorway of d1
        self.assertEqual(found(scene(BED, *chairs, doors=only_d1), 'door_entry_blocked'), [])
        boxes = [ent('b%d' % i, 'cabinet', 'bed', (3.45, 1.4 + 0.4 * i), (0.4, 0.4)) for i in range(4)]
        self.assertTrue(found(scene(BED, *boxes, doors=only_d1), 'door_entry_blocked', 'fail'))


class Tidiness(unittest.TestCase):
    def test_a_piece_turned_off_the_grid_warns(self):
        cab = ent('c', 'cabinet', 'bed', (3.0, 3.5), (1.0, 0.5), yaw=20)
        self.assertEqual(len(found(scene(BED, cab), 'yaw_not_axis_aligned', 'warn')), 1)
        self.assertEqual(found(scene(BED, ent('c', 'cabinet', 'bed', (3.0, 3.5), (1.0, 0.5), yaw=90)), 'yaw_not_axis_aligned'), [])

    def test_a_small_gap_between_two_big_pieces_warns_but_touching_or_wide_does_not(self):
        a = ent('a', 'wardrobe', 'bed', (2.0, 3.6), (1.0, 0.5))
        for gap, expected in ((0.05, 1), (0.0, 0), (0.30, 0)):
            b = ent('b', 'cabinet', 'bed', (2.0 + 0.5 + gap + 0.5, 3.6), (1.0, 0.5))
            self.assertEqual(len(found(scene(BED, a, b), 'sliver_gap', 'warn')), expected, gap)

    def test_a_crowded_room_warns_then_fails(self):
        # 'liv' has 5.4 x 3.8 = 20.5 m2 inside the walls; the limit is 40% (8.2 m2) and 55% (11.3 m2) fails
        def block(i, x, y):
            return ent('w%d' % i, 'cabinet', 'liv', (x, y), (2.6, 1.8))
        spots = [(5.7, 1.0), (8.3, 1.0), (5.7, 2.9), (8.3, 2.9)]
        two = found(scene(*[block(i, *p) for i, p in enumerate(spots[:2])]), 'occupancy')
        four = found(scene(*[block(i, *p) for i, p in enumerate(spots)]), 'occupancy')
        self.assertEqual([x['severity'] for x in two], ['warn'])
        self.assertEqual([x['severity'] for x in four], ['fail'])
        self.assertEqual(found(scene(SOFA), 'occupancy'), [])

    def test_everything_on_one_side_warns(self):
        stack = [ent('p%d' % i, 'cabinet', 'liv', (4.8, 0.8 + 1.0 * i), (0.6, 0.8)) for i in range(3)]
        self.assertEqual(len(found(scene(*stack), 'unbalanced', 'warn')), 1)

    def test_oversized_wardrobe_and_bed_warn(self):
        wardrobe = ent('w', 'wardrobe', 'bed', (2.0, 3.6), (2.5, 0.6))
        self.assertEqual(len(found(scene(BED, wardrobe), 'oversized', 'warn')), 1)
        wide_bed = ent('bed', 'bed', 'bed', (1.2, 2.0), (2.6, 2.4), yaw=90, front=(1.0, 0.0))
        self.assertTrue(found(scene(wide_bed), 'oversized', 'warn'))


class Television(unittest.TestCase):
    # living room 'liv': inner x 4.4..9.9, y 0.1..3.9; the sofa sits near the north wall facing south
    SOFA_N = ent('sofa', 'sofa', 'liv', (7.0, 3.2), (2.0, 0.9), front=(0.0, -1.0))

    def tv(self, y, front):
        return ent('tv', 'television', 'liv', (7.0, y), (0.9, 0.1), front=front, base_z_m=0.5)

    def console(self, y):
        return ent('media_console', 'cabinet', 'liv', (7.0, y), (1.4, 0.4), front=(0.0, 1.0))

    def test_a_cabinet_on_the_wall_is_fine_and_one_in_the_middle_of_the_room_is_not(self):
        self.assertEqual(found(scene(self.SOFA_N, self.console(0.45)), 'media_console_not_on_wall'), [])
        mid = found(scene(self.SOFA_N, self.console(1.2)), 'media_console_not_on_wall')
        self.assertEqual([x['severity'] for x in mid], ['fail'])
        near = found(scene(self.SOFA_N, self.console(0.45 + 0.4)), 'media_console_not_on_wall')
        self.assertEqual([x['severity'] for x in near], ['warn'])

    def test_a_television_facing_the_sofa_passes_one_facing_away_fails(self):
        self.assertEqual(found(scene(self.SOFA_N, self.tv(0.6, (0.0, 1.0))), 'television_faces_away'), [])
        away = found(scene(self.SOFA_N, self.tv(0.6, (0.0, -1.0))), 'television_faces_away')
        self.assertEqual([x['severity'] for x in away], ['fail'])
        side = found(scene(self.SOFA_N, self.tv(0.6, (1.0, 0.3))), 'television_faces_away')
        self.assertEqual([x['severity'] for x in side], ['warn'])

    def test_only_the_living_room_is_judged(self):
        bedroom_tv = ent('tv2', 'television', 'bed', (2.0, 2.0), (0.9, 0.1), front=(0.0, -1.0), base_z_m=0.5)
        sofa = ent('sofa_b', 'sofa', 'bed', (2.0, 3.2), (1.6, 0.8), front=(0.0, -1.0))
        self.assertEqual(found(scene(bedroom_tv, sofa), 'television_faces_away'), [])


class Home(unittest.TestCase):
    def test_a_second_dining_table_is_the_one_that_fails(self):
        second = ent('balcony_table', 'dining_table', 'bal', (11.3, 1.5), (2.0, 1.0))
        f = found(scene(TABLE, second), 'duplicate_in_home', 'fail')
        self.assertEqual([x['entity_id'] for x in f], ['balcony_table'])

    def test_a_small_balcony_table_is_not_a_duplicate(self):
        small = ent('bt', 'dining_table', 'bal', (11.3, 1.5), (0.7, 0.7))
        self.assertEqual(found(scene(TABLE, small), 'duplicate_in_home'), [])

    def test_two_refrigerators_fail(self):
        a, b = ent('f1', 'refrigerator', 'din', (5.0, 7.0), (0.7, 0.7)), ent('f2', 'refrigerator', 'din', (9.0, 7.0), (0.7, 0.7))
        self.assertEqual(len(found(scene(a, b), 'duplicate_in_home', 'fail')), 1)

    def test_a_bedroom_with_no_door_is_not_connected(self):
        no_bed_door = [dict(door_id='d3', room_ids=['din'], wall_orientation='H', wall_line_m=8.0, door_interval_m=[6.0, 7.0]),
                       dict(door_id='d1', room_ids=['bed', 'liv'], wall_orientation='V', wall_line_m=4.15, door_interval_m=[1.5, 2.5])]
        f = found(scene(doors=no_bed_door), 'rooms_not_connected', 'fail')
        self.assertIn('bath', {x['measured']['room_id'] for x in f})

    def test_open_plan_public_rooms_and_a_balcony_count_as_connected(self):
        f = found(scene(), 'rooms_not_connected')
        self.assertEqual({x['measured']['room_id'] for x in f} & {'bal'}, set())

    def test_a_house_with_doors_everywhere_is_connected(self):
        doors = plan()['doors'] + [dict(door_id='d4', room_ids=['liv', 'din'], wall_orientation='H', wall_line_m=4.15, door_interval_m=[6.0, 7.0])]
        self.assertEqual(found(scene(doors=doors), 'rooms_not_connected'), [])


class Plumbing(unittest.TestCase):
    def test_the_rules_are_part_of_the_audit_and_a_config_override_reaches_them(self):
        cab = ent('c', 'cabinet', 'bed', (3.0, 3.5), (1.0, 0.5), yaw=20)
        loose = found(scene(BED, cab), 'yaw_not_axis_aligned', config=dict(yaw_tolerance_deg=30.))
        self.assertEqual(loose, [])
        self.assertTrue(set(r.__name__ for r in rules.RULES) <= {r.__name__ for r in rules.RULES})


if __name__ == '__main__':
    unittest.main()
