"""Rule table of the envelope layout (real_assets/layout_rules.yaml): profile `current` is the former code, `proposed` the v1 changes."""
import os
import unittest
from unittest import mock

import envelope_layout as el
import layout_rules

# envelope_layout.SPECS and constants as they were written in the code before the rule table (master 675845a), frozen here.
LEGACY_SPECS = dict(
    bed=dict(mount='floor', sizes=[(1.9, 2.2, 1.1), (1.6, 2.1, 1.1), (1.5, 2.0, 1.1), (1.2, 2.0, 1.0)], wall='back', side_access=0.6, priority=0),
    wardrobe=dict(mount='floor', sizes=[(1.8, 0.65, 2.2), (1.5, 0.65, 2.2), (1.2, 0.65, 2.2)], wall='back', clearance=0.6, priority=1),
    nightstand=dict(mount='floor', sizes=[(0.55, 0.5, 0.7), (0.45, 0.4, 0.6)], wall='back', beside='bed', priority=5),
    desk=dict(mount='floor', sizes=[(1.8, 0.95, 0.85), (1.4, 0.75, 0.85), (1.0, 0.55, 0.8)], wall='back', clearance=0.6, priority=3),
    sofa=dict(mount='floor', sizes=[(2.3, 1.0, 1.0), (2.0, 0.95, 1.0), (1.7, 0.9, 1.0)], wall='optional', faces='tv_console', face_range=(1.8, 4.5), priority=1),
    tv_console=dict(mount='floor', sizes=[(2.2, 0.5, 0.7), (1.6, 0.45, 0.6), (1.2, 0.4, 0.55)], wall='back', priority=0),
    coffee_table=dict(mount='floor', sizes=[(1.8, 1.0, 0.55), (1.4, 0.8, 0.55), (1.0, 0.6, 0.5)], in_front_of='sofa', gap=(0.35, 0.5), priority=3),
    armchair=dict(mount='floor', sizes=[(1.0, 1.0, 1.0), (0.8, 0.8, 0.95)], wall='optional', priority=6),
    side_table=dict(mount='floor', sizes=[(0.55, 0.55, 0.65), (0.45, 0.45, 0.55)], beside='sofa', priority=7),
    bookcase=dict(mount='floor', sizes=[(1.2, 0.45, 2.0), (0.9, 0.35, 1.9)], wall='back', clearance=0.5, priority=4),
    plant=dict(mount='floor', sizes=[(0.5, 0.5, 1.5), (0.3, 0.3, 0.9)], min_fill=0.2, wall='corner', priority=9),
    dining_table=dict(mount='floor', sizes=[(2.0, 1.1, 0.8), (1.6, 0.9, 0.8), (1.2, 0.8, 0.8)], wall='none', centered=True, priority=0),
    dining_chair=dict(mount='floor', sizes=[(0.55, 0.55, 1.0)], around=('dining_table', 'desk'), priority=4),
    kitchen_counter=dict(mount='floor', sizes=[(1.8, 0.65, 0.95), (1.5, 0.65, 0.95), (1.2, 0.65, 0.95)], wall='back', clearance=0.75, priority=0),
    stove=dict(mount='floor', sizes=[(0.9, 0.7, 0.95), (0.6, 0.65, 0.95)], wall='back', beside='kitchen_counter', clearance=0.6, priority=2),
    refrigerator=dict(mount='floor', sizes=[(0.9, 0.8, 2.05), (0.75, 0.75, 1.95)], wall='back', clearance=0.75, priority=3),
    upper_cabinet=dict(mount='wall', sizes=[(1.2, 0.35, 0.7), (0.8, 0.35, 0.7)], z0=1.45, above='kitchen_counter', priority=6),
    range_hood=dict(mount='wall', sizes=[(0.7, 0.5, 0.5)], z0=1.55, above='stove', priority=6),
    toilet=dict(mount='floor', sizes=[(0.5, 0.8, 0.9)], wall='back', clearance=0.5, priority=0),
    bathroom_sink=dict(mount='floor', sizes=[(0.8, 0.55, 1.0), (0.6, 0.45, 1.0)], wall='back', clearance=0.55, priority=1),
    shower=dict(mount='floor', sizes=[(1.0, 1.0, 2.1), (0.9, 0.9, 2.1), (0.8, 0.8, 2.0)], wall='corner', clearance=0.45, priority=2),
    mirror=dict(mount='wall', sizes=[(0.6, 0.06, 0.8)], z0=1.1, above='bathroom_sink', priority=8),
    wall_tv=dict(mount='wall', sizes=[(1.2, 0.08, 0.7)], z0=1.0, above='tv_console', priority=8),
    ceiling_lamp=dict(mount='ceiling', sizes=[(0.5, 0.5, 0.3)], priority=9),
    television=dict(mount='surface', sizes=[(1.4, 0.3, 0.9), (1.0, 0.25, 0.7)], parent='tv_console', min_fill=0.1, priority=8),
    floor_lamp=dict(mount='floor', sizes=[(0.6, 0.6, 2.0), (0.4, 0.4, 1.7)], wall='corner', min_fill=0.12, priority=9),
    lamp=dict(mount='surface', sizes=[(0.45, 0.45, 0.9), (0.35, 0.35, 0.7)], parent='nightstand', min_fill=0.25, priority=8),
    rug=dict(mount='cover', sizes=[(2.4, 1.7, 0.02), (2.2, 1.4, 0.02), (2.0, 1.2, 0.02), (1.6, 1.2, 0.02)], under='coffee_table', priority=10),
)
LEGACY_CONSTANTS = dict(STEP=0.05, DOOR_KEEP_OUT_M=0.7, ROBOT_RADIUS_M=0.175, CARRY_RADIUS_M=0.275, WALK_TOP_M=1.8, DOOR_PROBE_M=0.45)

CURRENT = layout_rules.load('current')
PROPOSED = layout_rules.load('proposed')


def ent(eid, category, role=None, room_id='k', **extra):
    return dict(entity_id=eid, room_id=room_id, category=category, role=role or category, **extra)


def plan(doors=(), windows=(), adjacencies=()):
    return {'wall_thickness_m': 0.2, 'wall_height_m': 3.0, 'doors': list(doors), 'windows': list(windows),
            'topology_adjacencies': list(adjacencies)}


# the pass_d kitchen: no door, one open connection (1.0 m) to the dining room on its north wall
KITCHEN = {'room_id': 'k', 'room_type': 'kitchen', 'bounds_m': [2.89, 0.0, 5.25, 3.33]}
OPEN = {'room_ids': ['k', 'dining'], 'wall_orientation': 'H', 'wall_line_m': 3.46, 'open_connection': True,
        'open_interval_m': [3.565, 4.565], 'clear_width_m': 1.0}
COUNTER_COOKTOP = [ent('kitchen_counter', 'kitchen_counter', 'cabinet'), ent('refrigerator', 'refrigerator'),
                   ent('stove', 'stove', 'oven', supported_by_entity_id='kitchen_counter', layout_relation='stir_fry_cooktop_on_counter'),
                   ent('range_hood', 'range_hood')]


class CurrentProfileIsTheFormerCode(unittest.TestCase):
    def test_specs_are_the_frozen_copy(self):
        self.assertEqual(CURRENT.specs, LEGACY_SPECS)
        self.assertEqual(el.SPECS, LEGACY_SPECS)

    def test_constants_are_unchanged(self):
        for name, value in LEGACY_CONSTANTS.items():
            self.assertEqual(getattr(el, name), value, name)
        self.assertEqual((CURRENT.c('DOOR_ZONE_TOP_M'), CURRENT.c('WINDOW_ZONE_DEPTH_M'), CURRENT.c('WINDOW_SILL_MARGIN_M'),
                          CURRENT.c('CLEARANCE_TOP_M'), CURRENT.c('BED_ACCESS_TOP_M'), CURRENT.c('BED_ACCESS_SPAN'),
                          CURRENT.c('INTERIOR_POSE_STEP_M')), (2.1, 0.15, 0.10, 1.0, 0.5, 0.65, 0.2))

    def test_no_feature_and_no_variant(self):
        self.assertFalse(any(CURRENT.features.values()))
        self.assertEqual(CURRENT.variants, {})
        self.assertNotIn('kitchen_sink', CURRENT.specs)

    def test_attempts_are_carry_then_body_without_access_check(self):
        self.assertEqual(el.attempts(KITCHEN, CURRENT), [(0.275, None), (0.175, None)])

    def test_same_layout_as_before_for_a_kitchen(self):
        report = el.layout_room(KITCHEN, plan(adjacencies=[OPEN]), COUNTER_COOKTOP)
        self.assertTrue(report['passed'])
        self.assertEqual(report['envelopes']['stove'].mount, 'floor', 'profile current keeps the floor module beside the counter')
        self.assertIsNone(report['access_width_m'])

    def test_unknown_profile_is_refused(self):
        with self.assertRaises(layout_rules.RulesError):
            layout_rules.load('nonsense')


class AuditAgreement(unittest.TestCase):
    def test_access_thresholds_are_the_room_audit_ones(self):
        import room_audit_rules as rar
        acc = PROPOSED.access
        for key in ('path_min_m', 'path_main_m', 'path_min_by_class', 'path_main_by_class', 'entry_probe_m', 'target_probe_m',
                    'target_slack_m', 'door_reach_m'):
            self.assertEqual(acc[key], rar.ROOM_DEFAULTS[key], key)
        self.assertEqual(set(acc['reachable']), rar.REACHABLE | {'bed'})
        self.assertEqual([tuple(x) for x in acc['room_classes']], list(rar.ROOM_CLASSES))
        self.assertTrue(set(acc['not_blocking']) <= rar.CHAIRS)


class ProposedProfile(unittest.TestCase):
    def test_open_connection_is_a_portal_without_a_keep_out_strip(self):
        old = el.Solver(KITCHEN, plan(adjacencies=[OPEN]), [], rules=CURRENT)
        new = el.Solver(KITCHEN, plan(adjacencies=[OPEN]), [], rules=PROPOSED)
        self.assertEqual(len(old.portals), 0)
        self.assertEqual(len(new.portals), 0, 'door-to-door passage keeps using doors only (open_connections_in_passage is off)')
        self.assertEqual(len(new.access_points), 0, 'access points exist only when the solver checks access')
        checked = el.Solver(KITCHEN, plan(adjacencies=[OPEN]), [], rules=PROPOSED, access_width=0.6)
        self.assertEqual(len(checked.access_points), 1, 'the opening is the entrance of the access check')
        strip = (3.7, 3.23 - 0.5, 0.0, 4.4, 3.23 - 0.1, 1.0)    # in front of the opening, inside the kitchen (inner y1 = 3.23)
        self.assertTrue(new.grid.free(strip), 'an opening has no swing: the strip is protected by the access check instead')

    def test_a_wardrobe_across_the_opening_breaks_access(self):
        solver = el.Solver(KITCHEN, plan(adjacencies=[OPEN]), [], rules=PROPOSED, access_width=0.6)
        fridge = el.Envelope('f', 'refrigerator', 'floor', (0.75, 0.75, 1.95), (3.4, 0.475), (0, 1), 0.0)
        block = el.Envelope('w', 'wardrobe', 'floor', (2.16, 0.65, 2.2), (4.07, 2.905), (0, -1), 0.0)
        solver.grid.occupy(fridge.box(), 'f')
        self.assertTrue(solver.access_ok(new=fridge))
        solver.grid.occupy(block.box(), 'w')
        self.assertFalse(solver.access_ok(new=fridge))

    def test_counter_cooktop_is_an_inset_and_the_hood_hangs_over_it(self):
        report = el.layout_room(KITCHEN, plan(adjacencies=[OPEN]), COUNTER_COOKTOP, rules=PROPOSED)
        self.assertTrue(report['passed'], report['failure'])
        counter, stove, hood = (report['envelopes'][k] for k in ('kitchen_counter', 'stove', 'range_hood'))
        self.assertEqual(stove.mount, 'inset')
        self.assertAlmostEqual(stove.z0, counter.z0 + counter.h)
        cx0, cy0, cx1, cy1 = counter.rect()
        sx0, sy0, sx1, sy1 = stove.rect()
        self.assertTrue(cx0 - 1e-6 <= sx0 and cy0 - 1e-6 <= sy0 and sx1 <= cx1 + 1e-6 and sy1 <= cy1 + 1e-6, 'cooktop lies in the counter')
        lx, ly = counter.lateral
        self.assertAlmostEqual(hood.center[0] * lx + hood.center[1] * ly, stove.center[0] * lx + stove.center[1] * ly)
        self.assertGreaterEqual(hood.z0, stove.z0 + stove.h)

    def test_sink_and_cooktop_share_the_counter_without_overlap(self):
        es = COUNTER_COOKTOP + [ent('kitchen_sink', 'kitchen_sink', 'sink', room_id='k', supported_by_entity_id='kitchen_counter')]
        room = dict(KITCHEN, room_id='kitchen')
        es = [dict(e, room_id='kitchen') for e in es]
        p = plan(adjacencies=[dict(OPEN, room_ids=['kitchen', 'dining'])])
        report = el.layout_room(room, p, es, rules=PROPOSED)
        self.assertTrue(report['passed'], report['failure'])
        sink, stove = report['envelopes']['kitchen_sink'], report['envelopes']['stove']
        self.assertEqual((sink.mount, stove.mount), ('inset', 'inset'))
        a, b = sink.box(), stove.box()
        self.assertFalse(all(min(a[i + 3], b[i + 3]) - max(a[i], b[i]) > 1e-6 for i in range(3)))

    def test_attempts_follow_the_audit_widths(self):
        self.assertEqual(el.attempts({'room_id': 'b', 'room_type': 'master_bedroom'}, PROPOSED), [(0.275, 0.8), (0.175, 0.6)])
        self.assertEqual(el.attempts({'room_id': 'x', 'room_type': 'bathroom'}, PROPOSED), [(0.275, 0.6), (0.175, 0.45)])
        self.assertEqual(el.attempts({'room_id': 'y', 'room_type': 'balcony'}, PROPOSED), [(0.275, None), (0.175, None)])
        self.assertEqual(el.attempts({'room_id': 'z'}, PROPOSED), [(0.275, None), (0.175, None)])

    def test_use_area_behind_a_narrow_gap_is_unreachable_with_the_audit_width(self):
        room = {'room_id': 'b', 'room_type': 'guest_bedroom', 'bounds_m': [0.0, 0.0, 4.2, 3.2]}     # inner x 0.1-4.1, y 0.1-3.1
        door = dict(room_ids=['b'], wall_orientation='H', wall_line_m=0.0, door_interval_m=[0.3, 1.3], door_width_m=1.0)
        wardrobe = el.Envelope('w', 'wardrobe', 'floor', (1.2, 0.65, 2.2), (3.4, 3.1 - 0.325), (0, -1), 0.0)
        for width, expected in ((0.6, False), (0.4, True)):
            solver = el.Solver(room, plan(doors=[door]), [], rules=PROPOSED, access_width=width)
            solver.grid.occupy((0.1, 1.5, 0.0, 3.55, 1.9, 1.0), 'partition')     # leaves a 0.55 m gap at the east wall
            solver.grid.occupy(wardrobe.box(), 'w')
            self.assertEqual(solver.access_ok(new=wardrobe), expected, width)

    def test_one_door_rooms_get_the_access_check(self):
        room = {'room_id': 'b', 'room_type': 'guest_bedroom', 'bounds_m': [0.0, 0.0, 4.2, 3.2]}
        door = dict(room_ids=['b'], wall_orientation='H', wall_line_m=0.0, door_interval_m=[0.3, 1.3], door_width_m=1.0)
        wall_to_wall = (0.1, 1.5, 0.0, 4.1, 1.9, 1.0)
        bed = el.Envelope('bed', 'bed', 'floor', (1.5, 1.2, 1.1), (2.0, 2.5), (0, -1), 0.0)
        old = el.Solver(room, plan(doors=[door]), [])
        new = el.Solver(room, plan(doors=[door]), [], rules=PROPOSED, access_width=0.6)
        for solver in (old, new):
            solver.grid.occupy(wall_to_wall, 'wall')
        self.assertTrue(old.passable() and old.access_ok(new=bed), 'profile current has no check in a one-door room')
        self.assertFalse(new.access_ok(new=bed))

    def test_bridge_gives_the_inset_a_centre_but_no_size_contract(self):
        es = [dict(e) for e in COUNTER_COOKTOP]
        p = dict(plan(adjacencies=[OPEN]), rooms=[KITCHEN])
        report = el.apply_to_entities(es, p, profile='proposed')
        by = {e['entity_id']: e for e in es}
        self.assertIn('_envelope_m', by['kitchen_counter'])
        self.assertNotIn('_envelope_m', by['stove'])
        self.assertIn('center_xy_m', by['stove'])
        self.assertEqual(report['inset_preference_only'], ['stove'])
        self.assertEqual(report['layout_rules']['profile'], 'proposed')
        self.assertIn(report['rooms']['k']['access_width_m'], (0.8, 0.6))

    def test_bridge_with_profile_current_reports_as_before(self):
        es = [dict(e) for e in COUNTER_COOKTOP]
        report = el.apply_to_entities(es, dict(plan(adjacencies=[OPEN]), rooms=[KITCHEN]))
        self.assertNotIn('layout_rules', report)
        self.assertEqual(set(report['rooms']['k']), {'status', 'nodes', 'elapsed_s', 'failure', 'unplaced'})


class SearchChanges(unittest.TestCase):
    def test_upper_cabinet_and_hood_share_one_counter(self):
        es = COUNTER_COOKTOP + [ent('upper_cabinet', 'upper_cabinet')]
        report = el.layout_room(KITCHEN, plan(adjacencies=[OPEN]), es, rules=PROPOSED)
        self.assertTrue(report['passed'], report['failure'])
        hood, upper = report['envelopes']['range_hood'], report['envelopes']['upper_cabinet']
        a, b = hood.box(), upper.box()
        self.assertFalse(all(min(a[i + 3], b[i + 3]) - max(a[i], b[i]) > 1e-6 for i in range(3)))

    def test_upper_cabinet_stays_centred_in_profile_current(self):
        report = el.layout_room(KITCHEN, plan(), [ent('c', 'kitchen_counter', 'cabinet'), ent('u', 'upper_cabinet')])
        counter, upper = report['envelopes']['c'], report['envelopes']['u']
        lx, ly = counter.lateral
        self.assertAlmostEqual(upper.center[0] * lx + upper.center[1] * ly, counter.center[0] * lx + counter.center[1] * ly)

    def test_chair_symmetry_keeps_the_answer_and_cuts_the_search(self):
        room = {'room_id': 'd', 'room_type': 'dining_room', 'bounds_m': [0.0, 0.0, 4.7, 3.7]}
        es = [ent('t', 'dining_table', room_id='d')] + [ent('c%d' % i, 'dining_chair', room_id='d') for i in range(4)]
        data = __import__('yaml').safe_load(layout_rules.PATH.read_text())
        for name in data['features']:
            data['features'][name] = {'current': False, 'proposed': name == 'identical_chairs_symmetry'}
        sym = layout_rules.Rules(data, 'proposed', layout_rules.PATH)
        plain = el.layout_room(room, plan(), es)
        fast = el.layout_room(room, plan(), es, rules=sym)
        self.assertTrue(plain['passed'] and fast['passed'])
        self.assertLessEqual(fast['nodes'], plain['nodes'])

    def test_dining_table_may_stand_against_a_wall_in_profile_proposed(self):
        self.assertEqual(CURRENT.specs['dining_table']['wall'], 'none')
        self.assertEqual(PROPOSED.specs['dining_table']['wall'], 'optional')


class DerivedProfile(unittest.TestCase):
    def test_proposed_passage_is_proposed_plus_passage_through_openings(self):
        derived = layout_rules.load('proposed_passage')
        self.assertTrue(derived.feature('open_connections_in_passage'))
        self.assertFalse(PROPOSED.feature('open_connections_in_passage'))
        self.assertEqual(derived.specs, PROPOSED.specs)
        self.assertEqual({k: v for k, v in derived.features.items() if k != 'open_connections_in_passage'},
                         {k: v for k, v in PROPOSED.features.items() if k != 'open_connections_in_passage'})
        self.assertEqual(len(el.Solver(KITCHEN, plan(adjacencies=[OPEN]), [], rules=derived).portals), 1)


class Switch(unittest.TestCase):
    def test_env_switch_reaches_the_request_only_when_set(self):
        import task_scene_setup
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('RHG_LAYOUT_RULES', None)
            self.assertIsNone(task_scene_setup.layout_rules_profile())
        with mock.patch.dict(os.environ, {'RHG_LAYOUT_RULES': 'proposed'}):
            self.assertEqual(task_scene_setup.layout_rules_profile(), 'proposed')
        with mock.patch.dict(os.environ, {'RHG_LAYOUT_RULES': 'v2'}):
            with self.assertRaises(ValueError):
                task_scene_setup.layout_rules_profile()

    def test_switch_profiles_are_the_table_profiles(self):
        import task_scene_setup
        import yaml
        self.assertEqual(list(task_scene_setup.LAYOUT_RULES_PROFILES), list(yaml.safe_load(layout_rules.PATH.read_text())['profiles']))


if __name__ == '__main__':
    unittest.main()
