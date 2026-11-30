"""Each convention rule on a small synthetic home: one arrangement a person would accept, one they would not."""
import copy
import unittest

import layout_conventions_audit as audit

WALL = 0.2


def plan():
    rooms = [dict(room_id='master', room_type='master_bedroom', bounds_m=[0, 0, 4, 4]),
             dict(room_id='kitchen', room_type='kitchen', bounds_m=[5, 0, 8, 3]),
             dict(room_id='bath', room_type='bathroom', bounds_m=[0, 5, 2.5, 7.5]),
             dict(room_id='living', room_type='living_room', bounds_m=[5, 4, 11, 8]),
             dict(room_id='dining', room_type='dining_room', bounds_m=[12, 0, 15, 3])]
    return dict(wall_thickness_m=WALL, rooms=rooms, doors=[])


def ent(eid, role, room, center, dims, yaw=0.0, front=(0.0, 1.0), **extra):
    row = dict(entity_id=eid, role=role, room_id=room, center_xy_m=list(center), dimensions_m=list(dims), yaw_deg=yaw,
               base_z_m=0.0, world_front_vector_xy=list(front))
    row.update(extra)
    return row


def scene(*entities):
    return dict(floor_plan=plan(), entities=list(entities))


def findings(manifest, rule=None, severity=None, shell=None, config=None):
    report = audit.audit(manifest, shell, config)
    return [f for f in report['findings'] if (rule is None or f['rule'] == rule) and (severity is None or f['severity'] == severity)]


# a bed whose headboard (west) touches the west wall; front points east (away from the headboard)
GOOD_BED = ent('bed', 'bed', 'master', (1.105, 2.0), (1.5, 2.0), yaw=90, front=(1.0, 0.0))


class Bedroom(unittest.TestCase):
    def test_headboard_on_wall_passes(self):
        self.assertEqual(findings(scene(GOOD_BED), 'bed_headboard_on_wall'), [])

    def test_headboard_in_the_middle_of_the_room_fails(self):
        bed = copy.deepcopy(GOOD_BED); bed['center_xy_m'] = [2.0, 2.0]
        f = findings(scene(bed), 'bed_headboard_on_wall')
        self.assertEqual([x['severity'] for x in f], ['fail'])
        self.assertGreater(f[0]['measured']['back_gap_m'], 0.5)

    def test_headboard_facing_the_wrong_way_fails(self):
        bed = copy.deepcopy(GOOD_BED); bed['world_front_vector_xy'] = [-1.0, 0.0]
        self.assertEqual(len(findings(scene(bed), 'bed_headboard_on_wall', 'fail')), 1)

    def test_missing_front_is_a_failure_not_a_pass(self):
        bed = copy.deepcopy(GOOD_BED); del bed['world_front_vector_xy']
        self.assertEqual(len(findings(scene(bed), 'bed_headboard_on_wall', 'fail')), 1)

    def test_bed_pushed_into_a_corner_has_one_open_side_and_passes(self):
        bed = copy.deepcopy(GOOD_BED); bed['center_xy_m'] = [1.105, 0.1 + 0.75 + 0.005]   # south side on the wall
        self.assertEqual(findings(scene(bed), 'bed_side_access', 'fail'), [])

    def test_bed_wedged_between_two_wardrobes_fails_side_access(self):
        w1 = ent('w1', 'wardrobe', 'master', (1.105, 2.0 + 0.75 + 0.3), (0.6, 1.0), yaw=90, front=(1.0, 0.0))
        w2 = ent('w2', 'wardrobe', 'master', (1.105, 2.0 - 0.75 - 0.3), (0.6, 1.0), yaw=90, front=(1.0, 0.0))
        f = findings(scene(GOOD_BED, w1, w2), 'bed_side_access', 'fail')
        self.assertEqual(len(f), 1)

    def test_nightstand_far_from_the_bed_fails(self):
        near = ent('n1', 'side_table', 'master', (0.5, 3.0), (0.4, 0.4))
        far = ent('n2', 'side_table', 'master', (3.4, 3.5), (0.4, 0.4))
        self.assertEqual(findings(scene(GOOD_BED, near), 'nightstand_beside_bed'), [])
        self.assertEqual(len(findings(scene(GOOD_BED, far), 'nightstand_beside_bed', 'fail')), 1)


class Storage(unittest.TestCase):
    def wardrobe(self, **kw):
        base = ent('wardrobe', 'wardrobe', 'master', (3.8 - 0.3 - 0.0, 2.0), (1.8, 0.6), yaw=90, front=(-1.0, 0.0))
        base['center_xy_m'] = [3.9 - 0.3, 2.0]
        base.update(kw)
        return base

    def test_wardrobe_against_wall_with_open_front_passes(self):
        manifest = scene(self.wardrobe())
        self.assertEqual(findings(manifest, 'wardrobe_back_on_wall'), [])
        self.assertEqual(findings(manifest, 'wardrobe_front_clear'), [])

    def test_wardrobe_away_from_the_wall_fails(self):
        self.assertEqual(len(findings(scene(self.wardrobe(center_xy_m=[3.0, 2.0])), 'wardrobe_back_on_wall', 'fail')), 1)

    def test_wardrobe_with_its_front_to_a_wall_fails_front_clearance(self):
        manifest = scene(self.wardrobe(world_front_vector_xy=[1.0, 0.0], center_xy_m=[3.55, 2.0]))
        self.assertEqual(len(findings(manifest, 'wardrobe_front_clear', 'fail')), 1)

    def test_a_rug_in_front_does_not_block(self):
        rug = ent('rug', 'rug', 'master', (2.8, 2.0), (2.0, 2.5))
        self.assertEqual(findings(scene(self.wardrobe(), rug), 'wardrobe_front_clear'), [])

    def test_furniture_in_front_blocks(self):
        chair = ent('c', 'desk', 'master', (3.0, 2.0), (0.8, 1.2))
        self.assertEqual(len(findings(scene(self.wardrobe(), chair), 'wardrobe_front_clear', 'fail')), 1)


def kitchen(**over):
    """Counter along the north wall (y max). Inner north face is y = 3 - 0.1 = 2.9; counter depth 0.6."""
    counter = ent('kitchen_counter', 'cabinet', 'kitchen', (6.25, 2.9 - 0.3), (2.0, 0.6), yaw=0, front=(0.0, -1.0), layout_slot_id='kitchen_counter')
    stove = ent('stove', 'oven', 'kitchen', (6.25, 2.6), (0.5, 0.45), front=(0.0, -1.0), supported_by_entity_id='kitchen_counter', base_z_m=0.9)
    sink = ent('kitchen_sink', 'sink', 'kitchen', (5.7, 2.6), (0.5, 0.45), front=(0.0, -1.0), supported_by_entity_id='kitchen_counter', base_z_m=0.9)
    fridge = ent('refrigerator', 'refrigerator', 'kitchen', (7.55, 2.55), (0.6, 0.7), front=(0.0, -1.0))
    items = dict(counter=counter, stove=stove, sink=sink, fridge=fridge)
    items.update(over)
    return [v for v in items.values() if v is not None]


class Kitchen(unittest.TestCase):
    def rules(self, entities, rule, severity=None):
        return findings(scene(*entities), rule, severity)

    def test_a_complete_kitchen_has_no_failures(self):
        report = audit.audit(scene(*kitchen()))
        self.assertEqual([f for f in report['findings'] if f['room_id'] == 'kitchen' and f['severity'] == 'fail'], [])

    def test_missing_pieces_are_named(self):
        for key, word in (('sink', 'kitchen_sink'), ('stove', 'stove'), ('fridge', 'refrigerator'), ('counter', 'kitchen_counter')):
            f = findings(scene(*kitchen(**{key: None})), 'kitchen_completeness', 'fail', config=dict(kitchen_sink_required=True))
            self.assertIn(word, [x['measured']['missing'] for x in f], key)

    def test_a_missing_sink_is_only_a_warning_until_sinks_are_required(self):
        manifest = scene(*kitchen(sink=None))
        self.assertEqual(findings(manifest, 'kitchen_completeness', 'fail'), [])
        warned = findings(manifest, 'kitchen_completeness', 'warn')
        self.assertEqual([x['measured']['missing'] for x in warned], ['kitchen_sink'])
        self.assertEqual(audit.audit(manifest, config=dict(kitchen_sink_required=True))['fail_count'],
                         audit.audit(manifest)['fail_count'] + 1)

    def test_the_other_kitchen_pieces_stay_required_without_the_switch(self):
        for key in ('stove', 'fridge', 'counter'):
            self.assertTrue(findings(scene(*kitchen(**{key: None})), 'kitchen_completeness', 'fail'), key)

    def test_counter_away_from_the_wall_fails(self):
        c = kitchen()[0]; c['center_xy_m'] = [6.25, 1.8]
        self.assertEqual(len(self.rules(kitchen(counter=c), 'counter_back_on_wall', 'fail')), 1)

    def test_narrow_aisle_in_front_of_the_counter_warns_then_fails(self):
        for depth_wall, severity in ((0.8, 'warn'), (0.5, 'fail')):
            c = kitchen()[0]
            island = ent('island', 'cabinet', 'kitchen', (6.25, 2.9 - 0.6 - depth_wall - 0.3), (2.0, 0.6))
            f = self.rules(kitchen(counter=c) + [island], 'counter_front_clear')
            self.assertEqual([x['severity'] for x in f], [severity], depth_wall)

    def test_stove_hanging_off_the_counter_fails(self):
        s = kitchen()[1]; s['center_xy_m'] = [7.6, 2.6]
        self.assertEqual(len(self.rules(kitchen(stove=s), 'stove_on_counter', 'fail')), 1)

    def test_stove_not_attached_to_the_counter_fails(self):
        s = kitchen()[1]; s['supported_by_entity_id'] = None
        self.assertEqual(len(self.rules(kitchen(stove=s), 'stove_on_counter', 'fail')), 1)

    def test_stove_at_the_end_of_the_counter_warns(self):
        s = kitchen()[1]; s['center_xy_m'] = [6.95, 2.6]
        self.assertEqual(len(self.rules(kitchen(stove=s), 'stove_not_at_counter_end', 'warn')), 1)

    def test_stove_next_to_the_refrigerator_fails(self):
        s = kitchen()[1]; f = kitchen()[3]; s['center_xy_m'] = [6.95, 2.6]; f['center_xy_m'] = [7.55, 2.55]; f['dimensions_m'] = [0.6, 0.7]
        self.assertEqual(len(self.rules(kitchen(stove=s, fridge=f), 'stove_fridge_separation', 'fail')), 1)

    def test_sink_off_the_counter_fails(self):
        s = kitchen()[2]; s['center_xy_m'] = [5.4, 1.0]
        self.assertEqual(len(self.rules(kitchen(sink=s), 'kitchen_sink_on_counter', 'fail')), 1)


def bathroom(**over):
    """Bathroom 0..2.5 x 5..7.5, inner 0.1..2.4 x 5.1..7.4. Toilet and sink on the south wall (y=5.1), shower in the NE corner."""
    toilet = ent('toilet', 'toilet', 'bath', (0.7, 5.1 + 0.35), (0.4, 0.7), front=(0.0, 1.0))
    sink = ent('bathroom_sink', 'sink', 'bath', (1.5, 5.1 + 0.25), (0.6, 0.5), front=(0.0, 1.0))
    shower = ent('shower', 'shower', 'bath', (2.4 - 0.45, 7.4 - 0.45), (0.9, 0.9), front=(-1.0, 0.0))
    items = dict(toilet=toilet, sink=sink, shower=shower)
    items.update(over)
    return [v for v in items.values() if v is not None]


class Bathroom(unittest.TestCase):
    def rules(self, entities, rule, severity=None):
        return findings(scene(*entities), rule, severity)

    def test_a_conventional_bathroom_has_no_failures(self):
        report = audit.audit(scene(*bathroom()))
        self.assertEqual([f for f in report['findings'] if f['room_id'] == 'bath' and f['severity'] == 'fail'], [])

    def test_missing_fixture_fails(self):
        for key, name in (('toilet', 'toilet'), ('sink', 'bathroom_sink'), ('shower', 'shower')):
            f = self.rules(bathroom(**{key: None}), 'bathroom_completeness', 'fail')
            self.assertIn(name, [x['measured']['missing'] for x in f])

    def test_toilet_facing_away_with_its_front_on_the_wall_fails(self):
        t = bathroom()[0]; t['world_front_vector_xy'] = [0.0, -1.0]
        self.assertEqual(len(self.rules(bathroom(toilet=t), 'toilet_front_clear', 'fail')), 1)
        self.assertEqual(len(self.rules(bathroom(toilet=t), 'toilet_back_on_wall', 'fail')), 1)

    def test_sink_floating_in_the_room_fails(self):
        s = bathroom()[1]; s['center_xy_m'] = [1.5, 6.2]
        self.assertEqual(len(self.rules(bathroom(sink=s), 'bathroom_sink_back_on_wall', 'fail')), 1)

    def test_shower_in_the_middle_fails_one_wall_warns_corner_passes(self):
        mid = bathroom()[2]; mid['center_xy_m'] = [1.25, 6.2]
        self.assertEqual(len(self.rules(bathroom(shower=mid), 'shower_on_wall', 'fail')), 1)
        edge = bathroom()[2]; edge['center_xy_m'] = [1.25, 7.4 - 0.45]
        self.assertEqual(len(self.rules(bathroom(shower=edge), 'shower_in_corner', 'warn')), 1)
        self.assertEqual(self.rules(bathroom(), 'shower_in_corner'), [])
        self.assertEqual(self.rules(bathroom(), 'shower_on_wall'), [])


class LivingAndDining(unittest.TestCase):
    def living(self, sofa_front=(0.0, 1.0)):
        sofa = ent('sofa', 'sofa', 'living', (8.0, 4.1 + 0.4), (2.0, 0.8), front=sofa_front)
        tv = ent('television', 'television', 'living', (8.0, 7.9 - 0.2), (1.0, 0.1), front=(0.0, -1.0))
        table = ent('coffee_table', 'coffee_table', 'living', (8.0, 5.9), (1.0, 0.5))
        return sofa, tv, table

    def test_sofa_facing_the_tv_with_a_table_between_passes(self):
        self.assertEqual([f for f in audit.audit(scene(*self.living()))['findings'] if f['room_id'] == 'living'], [])

    def test_sofa_turned_away_from_the_tv_fails(self):
        sofa, tv, table = self.living(sofa_front=(0.0, -1.0))
        self.assertEqual(len(findings(scene(sofa, tv, table), 'sofa_faces_tv', 'fail')), 1)

    def test_sofa_a_little_off_axis_warns(self):
        sofa, tv, table = self.living(sofa_front=(math_sin(30), math_cos(30)))
        self.assertEqual(len(findings(scene(sofa, tv, table), 'sofa_faces_tv', 'warn')), 1)

    def test_coffee_table_behind_the_sofa_fails(self):
        sofa, tv, table = self.living(); table['center_xy_m'] = [8.0, 4.0]
        self.assertEqual(len(findings(scene(sofa, tv, table), 'coffee_table_in_front_of_sofa', 'fail')), 1)

    def dining(self, chair_center=(13.5, 1.4), front=(0.0, 1.0)):
        table = ent('dining_table', 'dining_table', 'dining', (13.5, 1.5), (1.4, 0.9))
        chair = ent('dining_chair', 'dining_chair', 'dining', chair_center, (0.45, 0.45), front=front)
        return table, chair

    def test_chair_tucked_at_the_table_and_facing_it_passes(self):
        table, chair = self.dining(chair_center=(13.5, 0.77), front=(0.0, 1.0))
        self.assertEqual(findings(scene(table, chair), 'chair_at_table'), [])

    def test_chair_facing_away_fails(self):
        table, chair = self.dining(chair_center=(13.5, 0.77), front=(0.0, -1.0))
        self.assertEqual(len(findings(scene(table, chair), 'chair_at_table', 'fail')), 1)

    def test_chair_far_from_the_table_fails(self):
        table, chair = self.dining(chair_center=(14.6, 2.7), front=(0.0, 1.0))
        self.assertEqual(len(findings(scene(table, chair), 'chair_at_table', 'fail')), 1)


def math_sin(deg):
    import math
    return math.sin(math.radians(deg))


def math_cos(deg):
    import math
    return math.cos(math.radians(deg))


class FloorRangeKitchen(unittest.TestCase):
    """Counter along the north wall; a free-standing range beside it on the floor."""
    def entities(self, range_x=7.55, **range_extra):
        counter = ent('kitchen_counter', 'cabinet', 'kitchen', (6.25, 2.9 - .3), (2.0, .6), yaw=0, front=(0.0, -1.0), layout_slot_id='kitchen_counter')
        sink = ent('kitchen_sink', 'sink', 'kitchen', (5.7, 2.6), (.5, .45), front=(0.0, -1.0), supported_by_entity_id='kitchen_counter', base_z_m=.9)
        fridge = ent('refrigerator', 'refrigerator', 'kitchen', (5.45, 0.45), (.6, .7), front=(0.0, 1.0))
        stove = ent('stove', 'oven', 'kitchen', (range_x, 2.9 - .3), (.6, .6), front=(0.0, -1.0), base_z_m=0.0,
                    cooking_appliance_mode='floor_range')
        stove.update(range_extra)
        return [counter, sink, fridge, stove]

    def rules(self, entities, rule, severity=None):
        return findings(scene(*entities), rule, severity)

    def test_a_range_beside_the_counter_on_the_floor_passes_without_any_on_counter_demand(self):
        entities = self.entities()
        self.assertEqual(self.rules(entities, 'stove_on_counter'), [])
        self.assertEqual(self.rules(entities, 'range_in_counter_run'), [])
        self.assertEqual(self.rules(entities, 'range_back_on_wall'), [])

    def test_a_range_far_from_the_counter_fails(self):
        self.assertEqual(len(self.rules(self.entities(range_x=7.9 + .5), 'range_in_counter_run', 'fail')), 0 if False else 1)

    def test_a_range_facing_another_way_fails_the_run_rule(self):
        self.assertEqual(len(self.rules(self.entities(world_front_vector_xy=[0.0, 1.0]), 'range_in_counter_run', 'fail')), 1)

    def test_a_range_lifted_off_the_floor_fails(self):
        self.assertEqual(len(self.rules(self.entities(base_z_m=.9), 'range_in_counter_run', 'fail')), 1)

    def test_a_range_away_from_the_wall_fails_the_back_rule(self):
        entities = self.entities()
        entities[3]['center_xy_m'] = [7.55, 1.9]
        self.assertEqual(len(self.rules(entities, 'range_back_on_wall', 'fail')), 1)

    def test_a_range_with_no_room_in_front_warns_then_fails(self):
        entities = self.entities()
        island = ent('island', 'cabinet', 'kitchen', (7.55, 2.9 - .6 - .65 - .3), (1.0, .6))
        self.assertEqual([f['severity'] for f in self.rules(entities + [island], 'range_front_clear')], ['warn'])
        island['center_xy_m'] = [7.55, 2.9 - .6 - .45 - .3]
        self.assertEqual([f['severity'] for f in self.rules(entities + [island], 'range_front_clear')], ['fail'])

    def test_a_counter_top_cooktop_still_has_the_original_rule(self):
        entities = self.entities()
        entities[3].pop('cooking_appliance_mode')
        entities[3].update(supported_by_entity_id='kitchen_counter', base_z_m=.9, center_xy_m=[7.55, 2.6])
        self.assertEqual(len(self.rules(entities, 'stove_on_counter', 'fail')), 1)   # hangs off the counter end
        self.assertEqual(self.rules(entities, 'range_in_counter_run'), [])


class Doors(unittest.TestCase):
    def test_furniture_in_a_door_swing_fails(self):
        shell = dict(door_swing_keepouts=[dict(door_id='d1', bbox_m=[[1.0, 3.0, 0.0], [2.0, 4.0, 2.4]])])
        bad = ent('wardrobe', 'wardrobe', 'master', (1.5, 3.5), (0.6, 1.0))
        ok = ent('wardrobe', 'wardrobe', 'master', (3.4, 1.0), (0.6, 1.0))
        self.assertEqual(len(findings(scene(bad), 'door_swing_clear', 'fail', shell=shell)), 1)
        self.assertEqual(findings(scene(ok), 'door_swing_clear', shell=shell), [])

    def test_a_rug_in_a_door_swing_is_allowed(self):
        shell = dict(door_swing_keepouts=[dict(door_id='d1', bbox_m=[[1.0, 3.0, 0.0], [2.0, 4.0, 2.4]])])
        rug = ent('rug', 'rug', 'master', (1.5, 3.5), (1.0, 1.0))
        self.assertEqual(findings(scene(rug), 'door_swing_clear', shell=shell), [])


class Room(unittest.TestCase):
    def test_furniture_through_the_wall_fails(self):
        bad = ent('wardrobe', 'wardrobe', 'master', (-0.2, 2.0), (0.6, 1.0))
        self.assertEqual(len(findings(scene(bad), 'inside_room', 'fail')), 1)

    def test_report_shape(self):
        report = audit.audit(scene(GOOD_BED))
        self.assertTrue({'passed', 'fail_count', 'warn_count', 'findings', 'footprints', 'thresholds'} <= set(report))
        self.assertEqual(report['passed'], report['fail_count'] == 0)

    def test_thresholds_can_be_overridden(self):
        bed = copy.deepcopy(GOOD_BED); bed['center_xy_m'] = [1.18, 2.0]        # 0.08 m from the wall inner face
        self.assertEqual(len(findings(scene(bed), 'bed_headboard_on_wall', 'fail')), 0)
        self.assertEqual(len(findings(scene(bed), 'bed_headboard_on_wall', 'fail', config=dict(wall_gap_m=0.02))), 1)


class BedsideTablesDoNotBlockTheBedSide(unittest.TestCase):
    # GOOD_BED covers x 0.105..2.105, y 1.25..2.75; its two long sides face -y and +y
    def table(self, eid, role, y, **kw):
        return ent(eid, role, 'master', (1.0, y), (0.4, 0.4), front=(0.0, 1.0), **kw)

    def test_a_bed_with_a_nightstand_hugging_each_side_still_has_both_sides_open(self):
        manifest = scene(copy.deepcopy(GOOD_BED), self.table('ns_l', 'side_table', 2.75 + 0.04 + 0.2),
                         self.table('ns_r', 'side_table', 1.25 - 0.04 - 0.2))
        self.assertEqual(findings(manifest, 'bed_side_access'), [])

    def test_the_same_pieces_as_wardrobes_block_both_sides(self):
        manifest = scene(copy.deepcopy(GOOD_BED), self.table('wa', 'wardrobe', 2.75 + 0.04 + 0.2),
                         self.table('wb', 'wardrobe', 1.25 - 0.04 - 0.2))
        self.assertEqual([x['severity'] for x in findings(manifest, 'bed_side_access')], ['fail'])


class RelaxedFlushAndMeasuredExtent(unittest.TestCase):
    def wardrobe(self, x):
        return ent('wardrobe', 'wardrobe', 'master', (x, 2.0), (1.8, 0.6), yaw=90, front=(-1.0, 0.0))

    def test_a_flush_fixture_pulled_off_the_wall_is_a_warning_up_to_the_relax_limit(self):
        f = findings(scene(self.wardrobe(3.6 - 0.2)), 'wardrobe_back_on_wall')
        self.assertEqual([x['severity'] for x in f], ['warn'])
        self.assertTrue(f[0]['measured']['wall_flush_relaxed'])

    def test_the_solvers_own_relax_limit_measured_to_the_wall_face_is_still_a_warning(self):
        # the solver may leave 0.40 m to its inset wall; the audit measures 5 mm further, so 0.405 m must not fail
        f = findings(scene(self.wardrobe(3.6 - 0.405)), 'wardrobe_back_on_wall')
        self.assertEqual([x['severity'] for x in f], ['warn'])

    def test_beyond_the_relax_limit_it_fails(self):
        f = findings(scene(self.wardrobe(3.6 - 0.5)), 'wardrobe_back_on_wall')
        self.assertEqual([x['severity'] for x in f], ['fail'])

    def test_the_relax_limit_is_configurable(self):
        f = findings(scene(self.wardrobe(3.6 - 0.2)), 'wardrobe_back_on_wall', config=dict(wall_relax_max_m=0.15))
        self.assertEqual([x['severity'] for x in f], ['fail'])

    def test_a_bed_headboard_is_never_relaxed(self):
        bed = copy.deepcopy(GOOD_BED); bed['center_xy_m'] = [1.305, 2.0]
        self.assertEqual([x['severity'] for x in findings(scene(bed), 'bed_headboard_on_wall')], ['fail'])

    def test_front_clearance_within_a_centimetre_of_the_limit_passes_but_not_beyond(self):
        for face, failures in ((3.3 - 0.495, 0), (3.3 - 0.48, 1)):
            blocker = ent('blocker', 'desk', 'master', (face - 0.2, 2.0), (0.4, 1.2))
            self.assertEqual(len(findings(scene(self.wardrobe(3.6), blocker), 'wardrobe_front_clear', 'fail')), failures, face)

    def toilet(self, origin_y, bbox_y0):
        e = ent('toilet', 'toilet', 'bath', (1.0, origin_y), (0.44, 0.78), front=(0.0, 1.0))
        if bbox_y0 is not None:
            e['world_bbox_m'] = [[0.78, bbox_y0, 0.0], [1.22, bbox_y0 + 0.78, 0.85]]
        return e

    def test_origin_inside_the_wall_but_measured_extent_flush_is_not_outside_the_room(self):
        # inner south face of 'bath' is y = 5.1; the asset origin sits 2.75 cm below the bbox centre
        self.assertEqual(len(findings(scene(self.toilet(5.1 + 0.39 - 0.0275, None)), 'inside_room', 'fail')), 1)
        self.assertEqual(findings(scene(self.toilet(5.1 + 0.39 - 0.0275, 5.105)), 'inside_room'), [])

    def test_measured_extent_sticking_into_the_wall_still_fails(self):
        self.assertEqual(len(findings(scene(self.toilet(5.4, 5.04)), 'inside_room', 'fail')), 1)

    def test_a_rotated_non_quarter_turn_pose_keeps_the_rectangle_estimate(self):
        e = self.toilet(5.5, 5.105); e['yaw_deg'] = 30.0
        self.assertNotEqual(audit.footprint(e).bounds, (0.78, 5.105, 1.22, 5.885))


class ChairTableFootprintFacing(unittest.TestCase):
    """A seat should face the table surface at its slot, not the table centre."""
    def rows(self, *entities):
        return [f for f in audit.rule_living_dining(audit.Scene(scene(*entities)))
                if f['rule']=='chair_at_table']

    def group(self):
        table=ent('table','dining_table','dining',(13.5,1.6),(1.9,.85))
        chairs=[ent('chair_'+str(i),'dining_chair','dining',(x,y),(.45,.45),front=front,
                    front_target_entity_id='table') for i,(x,y,front) in enumerate([
                        (13.05,.91,(0,1)),(13.95,.91,(0,1)),
                        (13.05,2.29,(0,-1)),(13.95,2.29,(0,-1))])]
        return [table]+chairs

    def test_long_edge_offset_pairs_face_table_surface_without_centre_warning(self):
        for rotated in (False,True):
            with self.subTest(rotated=rotated):
                entities=self.group()
                if rotated:
                    for e in entities:
                        x,y=e['center_xy_m'];e['center_xy_m']=[13.5-(y-1.6),1.6+(x-13.5)]
                        fx,fy=e['world_front_vector_xy'];e['world_front_vector_xy']=[-fy,fx]
                        e['yaw_deg']=90
                before=copy.deepcopy(entities)
                self.assertEqual(self.rows(*entities),[])
                self.assertEqual(entities,before)

    def test_backward_seat_still_fails_against_the_table_footprint(self):
        table,chair,*_=self.group();chair['world_front_vector_xy']=[0,-1]
        row=self.rows(table,chair)[0]
        self.assertEqual(row['severity'],'fail')
        self.assertFalse(row['measured']['front_ray_hits_table'])

    def test_front_ray_missing_table_still_warns_despite_small_angular_miss(self):
        table,chair,*_=self.group();chair['center_xy_m']=[13.5,.91]
        chair['world_front_vector_xy']=[1,.2]
        row=self.rows(table,chair)[0]
        self.assertFalse(row['measured']['front_ray_hits_table'])
        self.assertGreater(row['measured']['facing_dot'],audit.DEFAULTS['chair_facing_dot_warn'])
        self.assertEqual(row['severity'],'warn')

    def test_explicit_binding_wins_over_nearer_unrelated_table(self):
        target=ent('target','dining_table','dining',(13.5,1.3),(1.4,.8))
        decoy=ent('decoy','desk','dining',(13.5,.19),(.4,.4))
        chair=ent('chair','dining_chair','dining',(13.5,.6),(.4,.4),front=(0,1),front_target_entity_id='target')
        self.assertEqual(self.rows(target,decoy,chair),[])
        chair.pop('front_target_entity_id')
        row=self.rows(target,decoy,chair)[0]
        self.assertEqual(row['measured']['table'],'decoy')
        self.assertEqual(row['measured']['table_selection'],'nearest_fallback')
        self.assertEqual(row['severity'],'fail')

    def test_invalid_explicit_binding_is_not_silently_replaced_with_nearest(self):
        table,chair,*_=self.group();chair['front_target_entity_id']='missing_table'
        row=self.rows(table,chair)[0]
        self.assertEqual(row['severity'],'warn')
        self.assertEqual(row['measured']['status'],'not_verified')
        self.assertEqual(row['measured']['requested_table'],'missing_table')

    def test_unbound_chair_still_uses_nearest_appropriate_table(self):
        table,chair,*_=self.group();chair.pop('front_target_entity_id')
        self.assertEqual(self.rows(table,chair),[])


if __name__ == '__main__':
    unittest.main()
