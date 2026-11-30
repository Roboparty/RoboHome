import unittest

import envelope_layout as el


def plan(doors=(), windows=()):
    return {'wall_thickness_m': 0.2, 'wall_height_m': 2.8, 'doors': list(doors), 'windows': list(windows)}


def room(w=4.0, d=4.0):
    return {'room_id': 'r', 'bounds_m': [0.0, 0.0, w + 0.2, d + 0.2]}


def ent(eid, category, role=None, **extra):
    return dict(entity_id=eid, room_id='r', category=category, role=role or category, **extra)


def asset(category, dims, axis='+Y', **extra):
    return dict(normalized_category=category, dimensions_m=dims, canonical_front_axis=axis, asset_id='a:' + category, **extra)


def solve(entities, p=None, w=4.0, d=4.0, candidates=None):
    p = p or plan()
    report = el.layout_room(room(w, d), p, entities)
    result = {'rooms': {'r': report}, 'assignments': {}, 'missing': []}
    if candidates is not None:
        chosen, missing = el.assign_assets(report['envelopes'], candidates)
        result['assignments'], result['missing'] = chosen, missing
    return report, result


class GridTest(unittest.TestCase):
    def test_occupy_free_release(self):
        g = el.RoomGrid((0, 0, 2, 2), 2.5)
        box = (0.5, 0.5, 0, 1.0, 1.0, 1.0)
        self.assertTrue(g.free(box))
        g.occupy(box, 'a')
        self.assertFalse(g.free(box))
        self.assertFalse(g.free((0.9, 0.9, 0.5, 1.2, 1.2, 0.9)))
        self.assertTrue(g.free((0.9, 0.9, 1.0, 1.2, 1.2, 1.4)), 'above the piece is free: height is part of the test')
        g.release('a')
        self.assertTrue(g.free(box))

    def test_outside_room_is_not_free(self):
        g = el.RoomGrid((0, 0, 2, 2), 2.5)
        self.assertFalse(g.free((1.5, 0, 0, 2.5, 1, 1)))
        self.assertFalse(g.free((0, 0, 2.0, 1, 1, 3.0)))

    def test_reservation_blocks_others_not_owner(self):
        g = el.RoomGrid((0, 0, 2, 2), 2.5)
        g.reserve((0, 0, 0, 1, 1, 1), 'owner')
        self.assertFalse(g.free((0.2, 0.2, 0, 0.5, 0.5, 0.5)))
        self.assertTrue(g.free((0.2, 0.2, 0, 0.5, 0.5, 0.5), owner='owner'))


class PlacementTest(unittest.TestCase):
    def test_wardrobe_back_on_wall_with_front_clearance(self):
        report, _ = solve([ent('w', 'wardrobe')])
        env = report['envelopes']['w']
        x0, y0, x1, y1 = env.rect()
        ix0, iy0, ix1, iy1 = report['inner']
        back_on_wall = {(0, 1): abs(y0 - iy0), (0, -1): abs(y1 - iy1), (1, 0): abs(x0 - ix0), (-1, 0): abs(x1 - ix1)}[env.front]
        self.assertLess(back_on_wall, 1e-6)

    def test_door_zone_stays_free(self):
        door = dict(room_ids=['r'], wall_orientation='H', wall_line_m=0.0, door_interval_m=[1.0, 2.0], door_width_m=1.0)
        report, _ = solve([ent('w', 'wardrobe'), ent('b', 'bed')], plan(doors=[door]))
        zone = (1.0, 0.1, 0, 2.0, 0.1 + el.DOOR_KEEP_OUT_M, 2.1)
        for env in report['envelopes'].values():
            a, b = env.box(), zone
            self.assertFalse(all(min(a[i + 3], b[i + 3]) - max(a[i], b[i]) > 1e-6 for i in range(3)), env.entity_id)

    def test_window_blocks_tall_piece_not_low_piece(self):
        win = dict(room_id='r', wall_orientation='H', wall_line_m=0.0, window_interval_m=[0.0, 4.2], sill_height_m=0.9, head_height_m=2.4)
        report, _ = solve([ent('w', 'wardrobe')], plan(windows=[win]))
        env = report['envelopes']['w']
        self.assertNotEqual((env.front, round(env.rect()[1], 2)), ((0, 1), 0.1), 'wardrobe must not stand against the window wall')
        report, _ = solve([ent('c', 'cabinet', 'cabinet', binding_semantic_key='kitchen_counter')], plan(windows=[win]))
        self.assertIn('c', report['envelopes'])

    def test_wall_item_is_in_the_air_above_its_target(self):
        report, _ = solve([ent('c', 'kitchen_counter', 'cabinet'), ent('u', 'upper_cabinet')])
        counter, upper = report['envelopes']['c'], report['envelopes']['u']
        self.assertEqual(upper.mount, 'wall')
        self.assertGreaterEqual(upper.z0, counter.z0 + counter.h, 'hangs above the counter, not inside it')
        self.assertAlmostEqual(upper.center[0] if counter.front[1] else upper.center[1], counter.center[0] if counter.front[1] else counter.center[1])

    def test_ceiling_item_touches_ceiling(self):
        report, _ = solve([ent('l', 'ceiling_lamp')])
        env = report['envelopes']['l']
        self.assertAlmostEqual(env.z0 + env.h, 2.8)

    def test_floor_pieces_can_share_footprint_with_wall_pieces(self):
        report, result = solve([ent('c', 'kitchen_counter', 'cabinet'), ent('u', 'upper_cabinet')])
        self.assertEqual(el.validate(result), [])

    def test_surface_piece_stands_on_parent(self):
        report, _ = solve([ent('n', 'nightstand', 'side_table'), ent('b', 'bed'), ent('lamp', 'table_lamp', 'lamp', supported_by_entity_id='n')])
        lamp, stand = report['envelopes']['lamp'], report['envelopes']['n']
        self.assertAlmostEqual(lamp.z0, stand.z0 + stand.h)

    def test_bed_keeps_a_side_open(self):
        report, _ = solve([ent('b', 'bed')], w=3.0, d=3.0)
        self.assertTrue(report['passed'])
        self.assertIsNone(report['failure'])

    def test_impossible_room_reports_failure_not_overlap(self):
        report, result = solve([ent('b', 'bed'), ent('w', 'wardrobe'), ent('b2', 'bed', 'bed')], w=1.4, d=1.4)
        self.assertFalse(report['passed'])
        self.assertTrue(report['unplaced'])

    def test_dining_chairs_around_table(self):
        es = [ent('t', 'dining_table')] + [ent(f'c{i}', 'dining_chair') for i in range(4)]
        report, result = solve(es, w=4.5, d=3.5)
        self.assertTrue(report['passed'])
        self.assertEqual(el.validate(result), [])
        table = report['envelopes']['t']
        for i in range(4):
            self.assertEqual(report['envelopes'][f'c{i}'].attached_to, 't')


class ClearanceTest(unittest.TestCase):
    def strip_inside(self, report, eid, depth):
        env = report['envelopes'][eid]
        x0, y0, x1, y1 = env.rect()
        ix0, iy0, ix1, iy1 = report['inner']
        fx, fy = env.front
        edge = {(1, 0): ix1 - x1, (-1, 0): x0 - ix0, (0, 1): iy1 - y1, (0, -1): y0 - iy0}[env.front]
        return edge >= depth - 1e-6

    def test_corner_shower_faces_into_the_room(self):
        report, _ = solve([ent('s', 'shower')], w=1.8, d=1.3)
        self.assertTrue(self.strip_inside(report, 's', el.SPECS['shower']['clearance']))

    def test_wardrobe_does_not_face_a_wall_closer_than_clearance(self):
        report, _ = solve([ent('w', 'wardrobe')], w=3.0, d=1.5)
        self.assertTrue(self.strip_inside(report, 'w', el.SPECS['wardrobe']['clearance']))

    def test_door_zone_is_reserved_in_the_grid(self):
        door = dict(room_ids=['r'], wall_orientation='H', wall_line_m=0.0, door_interval_m=[1.0, 2.0], door_width_m=1.0)
        solver = el.Solver(room(), plan(doors=[door]), [])
        self.assertFalse(solver.grid.free((1.2, 0.1, 0.0, 1.8, 0.5, 1.0)))
        self.assertTrue(solver.grid.free((1.2, 1.2, 0.0, 1.8, 1.6, 1.0)))


class PassageTest(unittest.TestCase):
    """The apartment where an accepted scene had its dining table across the only way from the entrance to the master bedroom."""
    ROOM = {'room_id': 'dining', 'bounds_m': [2.89, 3.591, 5.24, 8.32]}
    PLAN = {'wall_thickness_m': 0.2, 'wall_height_m': 3.0, 'windows': [], 'doors': [
        {'door_id': 'entry', 'room_ids': ['dining'], 'wall_orientation': 'V', 'wall_line_m': 2.89, 'door_interval_m': [4.415, 5.415], 'door_width_m': 1.0},
        {'door_id': 'master', 'room_ids': ['dining', 'master'], 'wall_orientation': 'H', 'wall_line_m': 8.451, 'door_interval_m': [3.003, 4.003], 'door_width_m': 1.0}]}

    def entities(self):
        return [ent('t', 'dining_table')] + [ent('c%d' % i, 'dining_chair') for i in range(4)]

    def solve(self, check):
        solver = el.Solver(self.ROOM, self.PLAN, self.entities())
        solver.check_passage = check
        solved = solver.solve(el.plan_order(self.entities()))
        solver.check_passage = True
        return solver, solved

    def test_the_arrangement_without_the_check_is_blocked_and_with_it_is_not(self):
        free, solved = self.solve(False)
        self.assertTrue(solved)
        self.assertFalse(free.passable(), 'the unchecked arrangement blocks the way between the two doors')
        checked, solved = self.solve(True)
        self.assertTrue(solved)
        self.assertTrue(checked.passable())

    def test_two_doors_are_found(self):
        self.assertEqual(len(self.solve(True)[0].portals), 2)

    def test_a_table_across_a_narrow_room_is_refused(self):
        solver = el.Solver(self.ROOM, self.PLAN, [])
        table = el.Envelope('t', 'dining_table', 'floor', (2.0, 1.0, 0.8), (4.06, 6.99), (0, 1), 0.0)
        solver.grid.occupy(table.box(), 't')
        self.assertFalse(solver.passable())
        solver.grid.release('t')
        self.assertTrue(solver.passable())

    def test_a_seven_centimetre_gap_is_not_a_passage_but_a_body_wide_one_is(self):
        solver = el.Solver(self.ROOM, self.PLAN, [])
        table = el.Envelope('t', 'dining_table', 'floor', (1.0, 2.0, 0.8), (3.58, 6.0), (1, 0), 0.0)     # 0.01 m from the west wall (inner x 2.99)
        solver.grid.occupy(table.box(), 't')
        self.assertTrue(solver.passable(), 'the room is open on its east side')
        wall_to_wall = el.Envelope('w', 'wardrobe', 'floor', (2.15, 1.0, 2.0), (4.065, 6.0), (0, 1), 0.0)    # fills the room from wall to wall
        solver.grid.occupy(wall_to_wall.box(), 'w')
        self.assertFalse(solver.passable())

    def test_one_door_rooms_are_not_constrained(self):
        plan = dict(self.PLAN, doors=self.PLAN['doors'][:1])
        solver = el.Solver(self.ROOM, plan, [])
        solver.grid.occupy(el.Envelope('w', 'wardrobe', 'floor', (2.15, 1.0, 2.0), (4.065, 6.0), (0, 1), 0.0).box(), 'w')
        self.assertTrue(solver.passable())

    def test_a_raised_barrier_below_head_height_blocks(self):
        solver = el.Solver(self.ROOM, self.PLAN, [])
        solver.grid.occupy((2.99, 5.5, 0.6, 5.14, 6.5, 1.0), 'shelf')      # a counter-high slab from wall to wall, off the floor
        self.assertFalse(solver.passable())

    def test_low_things_do_not_block_walking(self):
        solver = el.Solver(self.ROOM, self.PLAN, [])
        rug = el.Envelope('r', 'rug', 'cover', (2.15, 1.0, 0.02), (4.065, 6.0), (0, 1), 0.0)
        # a cover has no volume in the grid, and a piece wholly above the walking band is ignored too
        solver.grid.occupy((2.99, 5.5, 1.85, 5.14, 6.5, 2.5), 'hanging')
        self.assertTrue(solver.passable())


class PoolSizeTest(unittest.TestCase):
    def solver(self, pools):
        return el.Solver(room(), plan(), [], pool_sizes=pools)

    def test_without_pool_priors_are_used(self):
        self.assertEqual(self.solver({}).size_options(el.SPECS['dining_table'], 'dining_table'), el.SPECS['dining_table']['sizes'])

    def test_sizes_nobody_fills_are_dropped(self):
        options = self.solver({'dining_table': [(0.9, 0.9, 0.8)]}).size_options(el.SPECS['dining_table'], 'dining_table')
        self.assertNotIn((2.0, 1.1, 0.8), options)
        self.assertIn((1.6, 0.9, 0.8), options)

    def test_oversize_asset_gets_its_own_envelope_last(self):
        options = self.solver({'dining_table': [(2.13, 1.17, 0.77)]}).size_options(el.SPECS['dining_table'], 'dining_table')
        self.assertEqual(len(options), 1)
        self.assertGreaterEqual(options[0][0], 2.13)
        self.assertGreaterEqual(options[0][1], 1.17)

    def test_absurd_asset_is_not_accommodated(self):
        options = self.solver({'dining_table': [(5.0, 2.0, 0.8)]}).size_options(el.SPECS['dining_table'], 'dining_table')
        self.assertEqual(options, el.SPECS['dining_table']['sizes'])


class CapTest(unittest.TestCase):
    def test_fits_envelope_uses_front_axis(self):
        self.assertTrue(el.fits_envelope(asset('sofa', [2.0, 0.9, 0.9]), (2.3, 1.0, 1.0)))
        self.assertFalse(el.fits_envelope(asset('sofa', [2.0, 0.9, 0.9], axis='+X'), (2.3, 1.0, 1.0)), 'turned asset: depth 2.0 > 1.0')
        self.assertFalse(el.fits_envelope(asset('rug', [2.5, 2.5, 0.01]), (2.4, 1.7, 0.02)))

    def test_bridge_records_envelope_size(self):
        es = [ent('w', 'wardrobe', center_xy_m=[1.0, 1.0], contract_yaw_deg=0.0)]
        p = plan()
        p['rooms'] = [room()]
        el.apply_to_entities(es, p)
        self.assertEqual(len(es[0]['_envelope_m']), 3)


class ShowerUnderWindowTest(unittest.TestCase):
    def windows(self):
        spans = dict(H=(0.0, 1.8), V=(0.0, 1.8))
        return [dict(room_id='r', wall_orientation=o, wall_line_m=line, window_interval_m=list(spans[o]), sill_height_m=1.5, head_height_m=2.4)
                for o, line in (('H', 0.0), ('H', 1.8), ('V', 0.0), ('V', 1.8))]

    def test_a_shower_may_stand_under_a_high_window(self):
        # windows on all four walls: every corner is under a window
        report, _ = solve([ent('s', 'shower')], plan(windows=self.windows()), w=1.6, d=1.6)
        self.assertIn('s', report['envelopes'])

    def test_a_wardrobe_may_not(self):
        report, _ = solve([ent('w', 'wardrobe')], plan(windows=self.windows()), w=1.6, d=1.6)
        self.assertNotIn('w', report['envelopes'])


class FloorLampTest(unittest.TestCase):
    def test_a_lamp_with_no_support_is_a_floor_lamp_and_gets_a_floor_envelope(self):
        report, _ = solve([ent('l', 'lamp', 'lamp'), ent('s', 'sofa')])
        self.assertEqual(report['envelopes']['l'].semantic, 'floor_lamp')
        self.assertEqual(report['envelopes']['l'].mount, 'floor')
        self.assertEqual(report['envelopes']['l'].z0, 0.0)

    def test_a_supported_lamp_stays_on_its_parent(self):
        report, _ = solve([ent('n', 'nightstand', 'side_table'), ent('b', 'bed'), ent('l', 'lamp', 'lamp', supported_by_entity_id='n')])
        self.assertEqual(report['envelopes']['l'].mount, 'surface')


class OrderTest(unittest.TestCase):
    def test_child_follows_its_parent(self):
        es = [ent('con', 'media_console', 'cabinet'), ent('s', 'sofa'), ent('ct', 'coffee_table'), ent('tv', 'television')]
        ids = [eid for eid, _ in el.plan_order(es)]
        self.assertEqual(ids.index('tv'), ids.index('con') + 1)

    def test_declared_parent_wins(self):
        es = [ent('n1', 'nightstand', 'side_table'), ent('n2', 'side_table', 'side_table'), ent('lamp', 'table_lamp', 'lamp', supported_by_entity_id='n2')]
        ids = [eid for eid, _ in el.plan_order(es)]
        self.assertEqual(ids.index('lamp'), ids.index('n2') + 1)

    def test_optional_rug_does_not_block_a_room(self):
        es = [ent('s', 'sofa'), ent('ct', 'coffee_table'), ent('con', 'media_console', 'cabinet'), ent('r', 'rug')]
        report = el.layout_room(room(2.6, 2.6), plan(), es)
        self.assertNotIn('r', report['unplaced'])


class RugTest(unittest.TestCase):
    def test_cover_never_half_covers_a_neighbour(self):
        solver = el.Solver(room(5.0, 5.0), plan(), [])
        anchor = el.Envelope('ct', 'coffee_table', 'floor', (1.0, 0.6, 0.5), (2.5, 2.5), (0, 1), 0.0)
        # a chair that straddles the edge of the biggest rug candidates
        chair = el.Envelope('x', 'armchair', 'floor', (0.8, 0.8, 1.0), (3.9, 2.5), (0, -1), 0.0)
        solver.placed = {'coffee_table': anchor, 'ct': anchor, 'x': chair}
        solver.order_list = [('r', 'rug')]
        solver._cover(0, 'r', 'rug', el.SPECS['rug'])
        rug = solver.placed.get('r')
        self.assertIsNotNone(rug)
        rx0, ry0, rx1, ry1 = rug.rect()
        x0, y0, x1, y1 = chair.rect()
        inter = not (x1 <= rx0 or x0 >= rx1 or y1 <= ry0 or y0 >= ry1)
        inside = x0 >= rx0 and y0 >= ry0 and x1 <= rx1 and y1 <= ry1
        self.assertTrue(not inter or inside)


class RugSceneTest(unittest.TestCase):
    def test_no_envelope_is_half_on_the_rug(self):
        es = [ent('con', 'media_console', 'cabinet'), ent('s', 'sofa'), ent('ct', 'coffee_table'), ent('r', 'rug')]
        report, _ = solve(es, w=5.0, d=5.0)
        self.assertTrue(report['passed'])
        rug = report['envelopes'].get('r')
        if rug is None:
            return
        rx0, ry0, rx1, ry1 = rug.rect()
        for k, env in report['envelopes'].items():
            if env.mount != 'floor':
                continue
            x0, y0, x1, y1 = env.rect()
            inter = not (x1 <= rx0 + 1e-6 or x0 >= rx1 - 1e-6 or y1 <= ry0 + 1e-6 or y0 >= ry1 - 1e-6)
            inside = x0 >= rx0 - 1e-6 and y0 >= ry0 - 1e-6 and x1 <= rx1 + 1e-6 and y1 <= ry1 + 1e-6
            self.assertTrue(not inter or inside, k)


class FitTest(unittest.TestCase):
    def env(self, semantic='sofa', front=(1, 0)):
        spec = el.SPECS[semantic]
        w, d, h = spec['sizes'][0]
        return el.Envelope('e', semantic, spec['mount'], (w, d, h), (5.0, 5.0), front, 0.0)

    def test_smaller_asset_fits_and_back_stays_put(self):
        env = self.env('sofa', front=(1, 0))
        got = el.fit(env, asset('sofa', [2.0, 0.9, 0.9]))
        self.assertIsNotNone(got)
        back = env.center[0] - env.d / 2
        self.assertAlmostEqual(got['bbox_m'][0][0], back, places=4)
        self.assertEqual(got['yaw_deg'], 270.0, 'canonical +Y turned to world +X')

    def test_larger_asset_rejected_in_each_axis(self):
        env = self.env()
        w, d, h = env.w, env.d, env.h
        for dims in ([w + .1, d, h], [w, d + .1, h], [w, d, h + .1]):
            self.assertIsNone(el.fit(env, asset('sofa', dims)), dims)

    def test_wrong_semantic_rejected(self):
        self.assertIsNone(el.fit(self.env(), asset('bed', [1.0, 1.0, 0.5])))

    def test_nearly_empty_envelope_rejected(self):
        self.assertIsNone(el.fit(self.env(), asset('sofa', [0.5, 0.4, 0.5])))

    def test_canonical_x_front_swaps_axes(self):
        env = self.env('sofa', front=(0, 1))
        got = el.fit(env, asset('sofa', [0.9, 2.0, 0.9], axis='+X'))
        self.assertIsNotNone(got)
        self.assertEqual(got['size_m'][:2], [2.0, 0.9])

    def test_wall_piece_centred_in_height_and_ceiling_piece_hangs(self):
        spec = el.SPECS['mirror']
        env = el.Envelope('m', 'mirror', 'wall', spec['sizes'][0], (1, 1), (0, 1), spec['z0'])
        got = el.fit(env, asset('mirror', [0.5, 0.04, 0.6]))
        self.assertAlmostEqual(got['base_z_m'], spec['z0'] + (0.8 - 0.6) / 2)
        lamp = el.Envelope('l', 'ceiling_lamp', 'ceiling', (0.5, 0.5, 0.3), (1, 1), (0, 1), 2.5)
        got = el.fit(lamp, asset('ceiling_lamp', [0.4, 0.4, 0.2]))
        self.assertAlmostEqual(got['base_z_m'] + 0.2, 2.8)

    def test_nightstand_accepts_side_table_asset(self):
        report, _ = solve([ent('n', 'nightstand', 'side_table'), ent('b', 'bed')])
        got = el.fit(report['envelopes']['n'], asset('side_table', [0.45, 0.4, 0.5]))
        self.assertIsNotNone(got)


class ReplacementKeepsLayoutTest(unittest.TestCase):
    def test_replacing_envelopes_cannot_create_overlap(self):
        es = [ent('con', 'media_console', 'cabinet'), ent('s', 'sofa'), ent('ct', 'coffee_table'), ent('b', 'bookcase', 'cabinet'),
              ent('tv', 'television')]
        pool = {'con': [asset('tv_console', [1.9, 0.45, 0.6])], 's': [asset('sofa', [2.0, 0.9, 0.9])], 'ct': [asset('coffee_table', [1.5, 0.8, 0.4])],
                'b': [asset('bookcase', [0.9, 0.3, 1.7])], 'tv': [asset('television', [1.0, 0.07, 0.6])]}
        es[3]['category'] = 'bookcase'
        report, result = solve(es, w=5.0, d=5.0, candidates=pool)
        self.assertEqual(el.validate(result), [])
        self.assertEqual(len(result['assignments']), 5)

    def test_validate_catches_overlap(self):
        es = [ent('s', 'sofa'), ent('ct', 'coffee_table')]
        pool = {'s': [asset('sofa', [2.0, 0.9, 0.9])], 'ct': [asset('coffee_table', [1.5, 0.8, 0.4])]}
        report, result = solve(es, w=5.0, d=5.0, candidates=pool)
        self.assertEqual(el.validate(result), [])
        moved = result['assignments']['ct'][1]
        sofa = result['assignments']['s'][1]
        moved['bbox_m'] = [list(sofa['bbox_m'][0]), list(sofa['bbox_m'][1])]       # mutation: put the table into the sofa
        self.assertTrue([p for p in el.validate(result) if p[2] == 'volume_overlap'])

    def test_validate_catches_outside_room(self):
        report, result = solve([ent('s', 'sofa')], w=5.0, d=5.0, candidates={'s': [asset('sofa', [2.0, 0.9, 0.9])]})
        result['assignments']['s'][1]['bbox_m'][1][0] += 9
        self.assertTrue([p for p in el.validate(result) if p[2] == 'outside_room'])


class TightenTest(unittest.TestCase):
    def test_range_leans_to_counter_and_chair_closes_gap(self):
        es = [ent('c', 'kitchen_counter', 'cabinet'), ent('st', 'stove', 'oven')]
        pool = {'c': [asset('kitchen_counter', [1.5, 0.6, 0.9])], 'st': [asset('stove', [0.6, 0.6, 0.9])]}
        report, result = solve(es, w=4.0, d=3.0, candidates=pool)
        a, b = result['assignments']['c'][1]['bbox_m'], result['assignments']['st'][1]['bbox_m']
        horizontal = lambda p, q: max(q[0][0] - p[1][0], p[0][0] - q[1][0], q[0][1] - p[1][1], p[0][1] - q[1][1])
        self.assertLess(horizontal(a, b), 0.1 + 1e-6, 'envelopes were 0.04-0.08 apart; the run has no 0.15 m holes left')
        self.assertEqual(el.validate(result), [])

        es = [ent('t', 'desk'), ent('ch', 'dining_chair')]
        pool = {'t': [asset('desk', [1.5, 0.8, 0.75])], 'ch': [asset('dining_chair', [0.45, 0.45, 0.9])]}
        report, result = solve(es, w=4.0, d=4.0, candidates=pool)
        t, ch = result['assignments']['t'][1]['bbox_m'], result['assignments']['ch'][1]['bbox_m']
        gap = horizontal(t, ch)
        self.assertAlmostEqual(gap, 0.04, places=2)


class BridgeTest(unittest.TestCase):
    def home(self):
        p = plan()
        p['rooms'] = [room()]
        return p

    def test_contract_yaw_matches_the_chain_convention(self):
        # front (0,1) -> 0, (0,-1) -> -180, (1,0) -> -90, (-1,0) -> 90 (values seen in saved manifests)
        self.assertAlmostEqual(el.contract_yaw_deg((0, 1)), 0.0)
        self.assertAlmostEqual(el.contract_yaw_deg((0, -1)), -180.0)
        self.assertAlmostEqual(el.contract_yaw_deg((1, 0)), -90.0)
        self.assertAlmostEqual(el.contract_yaw_deg((-1, 0)), 90.0)

    def test_entities_get_envelope_poses(self):
        es = [ent('w', 'wardrobe'), ent('b', 'bed')]
        for e in es:
            e.update(center_xy_m=[1.0, 1.0], contract_yaw_deg=0.0)
        report = el.apply_to_entities(es, self.home())
        self.assertEqual(sorted(report['applied']), ['b', 'w'])
        self.assertNotEqual(es[0]['center_xy_m'], [1.0, 1.0])
        self.assertIn(es[1]['wall_anchor'], 'SNWE')

    def test_frozen_room_untouched(self):
        es = [ent('w', 'wardrobe', center_xy_m=[1.0, 1.0], contract_yaw_deg=0.0)]
        report = el.apply_to_entities(es, self.home(), frozen=['w'])
        self.assertEqual(es[0]['center_xy_m'], [1.0, 1.0])
        self.assertEqual(report['rooms']['r']['status'], 'skipped_frozen_entities')

    def test_incomplete_room_untouched(self):
        es = [ent('b1', 'bed', center_xy_m=[1.0, 1.0], contract_yaw_deg=0.0), ent('b2', 'bed', center_xy_m=[2.0, 1.0], contract_yaw_deg=0.0)]
        p = self.home()
        p['rooms'] = [room(1.5, 1.5)]
        report = el.apply_to_entities(es, p)
        self.assertEqual(report['rooms']['r']['status'], 'incomplete')
        self.assertEqual(es[0]['center_xy_m'], [1.0, 1.0])


class NativeEnvelopeBridgeTest(unittest.TestCase):
    def apply(self, dims, envelope=(2.4,1.,1.), mount='floor', axis='+Y', extra_candidates=()):
        import copy
        from unittest.mock import patch
        entity=ent('sofa','sofa',center_xy_m=[2.,2.],contract_yaw_deg=0.,base_z_m=0.)
        original=copy.deepcopy(entity)
        env=el.Envelope('sofa','sofa',mount,envelope,(1.4,.6),(0,1),0.)
        result=dict(unplaced=[],nodes=1,elapsed_s=0.,failure=None,envelopes={'sofa':env},inner=(.1,.1,5.9,5.9))
        candidate=asset('sofa',dims,axis)
        pools={'sofa':[candidate,*extra_candidates]}
        with patch.object(el,'layout_room',return_value=result):
            report=el.apply_to_entities([entity],dict(plan(),rooms=[room(5.8,5.8)]),candidates_by_entity=pools)
        return entity,original,candidate,report

    def test_oversized_selected_native_asset_does_not_receive_prior_cap(self):
        entity,original,candidate,report=self.apply([2.874,2.004,.9])
        self.assertEqual(entity,original)
        self.assertEqual(report['untouched'],['sofa'])
        self.assertEqual(report['envelope_size_skipped'][0]['incompatible_candidates'][0]['asset_id'],candidate['asset_id'])
        from joint_layout import positions
        p=dict(plan(),rooms=[room(5.8,5.8)])
        self.assertTrue(positions(entity,candidate,p['rooms'][0],p,{},dict(search=dict(grid_step_m=1.))))

    def test_fitting_candidate_keeps_envelope_guidance(self):
        entity,original,candidate,report=self.apply([2.,.9,.9])
        self.assertNotEqual(entity['center_xy_m'],original['center_xy_m'])
        self.assertTrue(el.fits_envelope(candidate,entity['_envelope_m']))
        self.assertNotIn('envelope_size_skipped',report)

    def test_oversized_candidate_triggers_native_size_retry(self):
        # 029: an oversized pooled candidate no longer drops the whole entity; the room is retried with the
        # native box, and when a fitting candidate exists the entity keeps envelope guidance.
        entity,original,candidate,report=self.apply([2.,.9,.9],extra_candidates=[asset('sofa',[3.,1.5,.9])])
        self.assertEqual(report['native_size_retries'][0]['entities'],['sofa'])
        self.assertNotIn('envelope_size_skipped',report)
        self.assertNotEqual(entity['center_xy_m'],original['center_xy_m'])
        self.assertTrue(el.fits_envelope(candidate,entity['_envelope_m']))

    def test_orientation_only_mismatch_is_not_a_hard_native_size_rejection(self):
        entity,original,_,report=self.apply([2.,1.35,.01],envelope=(1.4,2.1,.02),mount='cover')
        self.assertEqual(entity,original)
        self.assertEqual(report['untouched'],['sofa'])

    def test_wall_mounted_orientation_constraint_is_not_relaxed(self):
        entity,original,_,report=self.apply([2.,.9,.3],envelope=(2.3,1.,1.),mount='wall',axis='+X')
        self.assertEqual(entity,original)
        self.assertEqual(report['untouched'],['sofa'])


if __name__ == '__main__':
    unittest.main()
