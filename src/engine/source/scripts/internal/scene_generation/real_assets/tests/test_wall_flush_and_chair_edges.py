"""Conventional layout in the room search: fixtures stand with their back on a wall; chairs line a table's whole edge."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import functional_layout as functional
import joint_layout as joint


def plan():
    return dict(rooms=[dict(room_id='bath', bounds_m=[0., 0., 3., 3.])], wall_height_m=3., wall_thickness_m=.2,
                doors=[], windows=[])


def request(**search):
    return dict(search=dict(grid_step_m=.4, **search), support_region_policy='legacy_vertex', floor_cover_policy='legacy',
                furniture=[])


def fixture(role='toilet', relation='wall_flush_back', dims=(.4, .7, .8), **extra):
    entity = dict(entity_id=role, asset_id=role + '-src', role=role, room_id='bath', center_xy_m=[1.5, 1.5],
                  dimensions_m=list(dims), yaw_deg=0., base_z_m=0.)
    if relation:
        entity['layout_relation'] = relation
    entity.update(extra)
    candidate = dict(asset_id=role + '-src', dimensions_m=list(dims), canonical_front_axis='+Y')
    return entity, candidate


def solve_poses(entity, candidate, assigned=None, req=None):
    p = plan()
    return joint.positions(entity, candidate, p['rooms'][0], p, assigned or {}, req or request())


def back_gap(pose):
    inner = [.105, .105, 2.895, 2.895]
    box = joint.bounds(pose)
    front = joint.front_vector(pose)
    side = ('W' if front[0] > 0 else 'E') if abs(front[0]) > abs(front[1]) else ('S' if front[1] > 0 else 'N')
    return {'W': box[0] - inner[0], 'S': box[1] - inner[1], 'E': inner[2] - box[2], 'N': inner[3] - box[3]}[side]


class WallFlush(unittest.TestCase):
    def test_the_token_is_recognised_only_without_a_support_parent(self):
        self.assertTrue(functional.requires_wall_flush(dict(layout_relation='wall_flush_back front_clearance_m=0.50')))
        self.assertFalse(functional.requires_wall_flush(dict(layout_relation='wall_flush_back', supported_by_entity_id='x')))
        self.assertFalse(functional.requires_wall_flush(dict(layout_relation='headboard_against_wall_not_access_side')))
        self.assertFalse(functional.requires_wall_flush(dict()))

    def test_flush_poses_come_first_and_only_near_wall_relaxed_poses_follow(self):
        entity, candidate = fixture()
        poses = solve_poses(entity, candidate)
        flags = [bool(p.get('_wall_flush_relaxed')) for p in poses]
        self.assertTrue(any(flags) and not all(flags))
        self.assertEqual(flags, sorted(flags))  # every flush pose precedes every relaxed one
        for pose, relaxed in zip(poses, flags):
            if relaxed:
                self.assertGreater(back_gap(pose), .035)
                self.assertLessEqual(back_gap(pose), joint.WALL_FLUSH_RELAX_MAX_GAP_M + 1e-9)
            else:
                self.assertLessEqual(back_gap(pose), .035)

    def test_relaxation_is_marked_even_without_loss_ordering_and_costs_more(self):
        entity, candidate = fixture()
        poses = solve_poses(entity, candidate)
        flush = [p['_cost'] for p in poses if not p.get('_wall_flush_relaxed')]
        relaxed = [p['_cost'] for p in poses if p.get('_wall_flush_relaxed')]
        self.assertGreater(min(relaxed), max(flush))

    def test_a_pose_too_far_from_the_wall_is_still_dropped(self):
        entity, candidate = fixture()
        self.assertLessEqual(max(back_gap(p) for p in solve_poses(entity, candidate)), joint.WALL_FLUSH_RELAX_MAX_GAP_M + 1e-9)

    def test_a_frozen_pose_is_kept_flagged_and_unpenalised_and_keeps_its_derived_support(self):
        entity, candidate = fixture()
        derived = dict(source='actual_floor_cover_mesh_and_furniture_bottom_contacts', added_support_parent_entity_id='rug')
        frozen = dict(entity_id='toilet', center_xy_m=[1.5, 1.5], yaw_deg=0., base_z_m=.02, derived_support_relation=derived,
                      floor_cover_contact_evidence=[dict(x=1)], floor_cover_ancestor_height_delta_m=.02)
        class Constraints:
            fixed = {'toilet': frozen}
        p = plan()
        poses = joint.positions(entity, candidate, p['rooms'][0], p, {}, request(), Constraints())
        self.assertEqual(len(poses), 1)
        pose = poses[0]
        self.assertTrue(pose['_wall_flush_relaxed'])
        self.assertLess(pose['_cost'], joint.WALL_FLUSH_RELAX_PENALTY)
        self.assertEqual(pose['derived_support_relation'], derived)
        self.assertEqual(pose['floor_cover_contact_evidence'], [dict(x=1)])
        self.assertEqual(pose['floor_cover_ancestor_height_delta_m'], .02)
        self.assertEqual(pose['base_z_m'], .02)
        pose['derived_support_relation']['x'] = 1
        self.assertNotIn('x', frozen['derived_support_relation'])  # a copy, not an alias

    def test_a_frozen_pose_without_derived_fields_gets_none(self):
        entity, candidate = fixture()
        frozen = dict(entity_id='toilet', center_xy_m=[1.5, 1.5], yaw_deg=0., base_z_m=0.)
        class Constraints:
            fixed = {'toilet': frozen}
        p = plan()
        pose = joint.positions(entity, candidate, p['rooms'][0], p, {}, request(), Constraints())[0]
        self.assertNotIn('derived_support_relation', pose)

    def test_without_the_token_poses_float_in_the_room(self):
        entity, candidate = fixture(relation=None)
        poses = solve_poses(entity, candidate)
        self.assertGreater(max(back_gap(p) for p in poses), .5)

    def test_all_four_walls_are_reachable(self):
        entity, candidate = fixture()
        sides = set()
        for pose in solve_poses(entity, candidate):
            box = joint.bounds(pose)
            sides.add('W' if box[0] < .13 else 'E' if box[2] > 2.87 else 'S' if box[1] < .13 else 'N' if box[3] > 2.87 else None)
        self.assertTrue({'W', 'E', 'S', 'N'} <= sides, sides)

    def test_front_clearance_in_the_token_becomes_the_access_box(self):
        entity, candidate = fixture(role='sink', relation='wall_flush_back front_clearance_m=0.50', dims=(.6, .5, .85))
        for pose in solve_poses(entity, candidate)[:12]:
            access, front = pose['_access'], joint.front_vector(pose)
            depth = (access[2] - access[0]) if abs(front[0]) > abs(front[1]) else (access[3] - access[1])
            self.assertAlmostEqual(depth, .50, places=6)

    def test_a_front_clearance_that_does_not_fit_the_room_leaves_no_pose(self):
        entity, candidate = fixture(role='sink', relation='wall_flush_back front_clearance_m=2.90', dims=(.6, .5, .85))
        poses = solve_poses(entity, candidate)
        self.assertTrue(poses)
        rejected = [any(e['reason'] == 'functional_access_outside_room' for e in joint.placement_errors(p, {}, plan(), []))
                    for p in poses]
        self.assertTrue(all(rejected))

    def test_a_blocker_in_front_of_the_clearance_removes_those_poses(self):
        entity, candidate = fixture(role='sink', relation='wall_flush_back front_clearance_m=0.50', dims=(.6, .5, .85))
        everything = solve_poses(entity, candidate)
        blocker = dict(entity_id='cab', asset_id='cab', role='cabinet', room_id='bath', center_xy_m=[1.5, 1.5],
                       dimensions_m=[3., 3., 1.], yaw_deg=0., base_z_m=0.)
        placed = joint.placement_errors(everything[0], {'cab': blocker}, plan(), [])
        self.assertTrue(placed)


class StoveFridgeGap(unittest.TestCase):
    def piece(self, role, x0, x1, y0=0.5, y1=1.0, room='k', eid=None, z=0.):
        return dict(entity_id=eid or role, role=role, room_id=room, center_xy_m=[(x0 + x1) / 2, (y0 + y1) / 2],
                    dimensions_m=[x1 - x0, y1 - y0, 1.0], yaw_deg=0., base_z_m=z)

    def errors(self, pose, *others):
        return functional.stove_fridge_errors(pose, {o['entity_id']: o for o in others}, joint.bounds)

    def test_a_stove_closer_than_the_minimum_to_the_fridge_is_rejected_either_way_round(self):
        stove, fridge = self.piece('oven', 0, 0.6), self.piece('refrigerator', 0.65, 1.2)
        self.assertEqual([e['reason'] for e in self.errors(stove, fridge)], ['stove_fridge_too_close'])
        self.assertEqual([e['reason'] for e in self.errors(fridge, stove)], ['stove_fridge_too_close'])

    def test_the_minimum_is_inclusive_and_a_cooktop_on_the_counter_counts(self):
        gap = functional.STOVE_FRIDGE_MIN_GAP_M
        self.assertEqual(self.errors(self.piece('oven', 0, 0.6), self.piece('refrigerator', 0.6 + gap, 1.2)), [])
        self.assertTrue(self.errors(self.piece('cooktop', 0, 0.6, z=.9), self.piece('refrigerator', 0.6 + gap - 0.01, 1.2)))

    def test_diagonal_distance_counts_and_other_rooms_and_other_roles_are_ignored(self):
        stove = self.piece('oven', 0, 0.6, 0.5, 1.0)
        self.assertEqual(self.errors(stove, self.piece('refrigerator', 0.68, 1.2, 1.08, 1.6)), [])      # 8 cm and 8 cm apart: 11.3 cm diagonal
        self.assertEqual(self.errors(stove, self.piece('refrigerator', 0.62, 1.2, 0.5, 1.0, room='other')), [])
        self.assertEqual(self.errors(stove, self.piece('cabinet', 0.62, 1.2)), [])
        self.assertEqual(self.errors(self.piece('cabinet', 0, 0.6), self.piece('refrigerator', 0.62, 1.2)), [])

    def test_placement_errors_reports_it(self):
        p = plan()
        p['rooms'] = [dict(room_id='k', bounds_m=[0., 0., 3., 3.])]
        stove = dict(self.piece('oven', 0.2, 0.8), _inner=[.105, .105, 2.895, 2.895], _access=None)
        fridge = self.piece('refrigerator', 0.85, 1.4)
        reasons = [e['reason'] for e in joint.placement_errors(stove, {'refrigerator': fridge}, p, [])]
        self.assertIn('stove_fridge_too_close', reasons)


class BedSideAccess(unittest.TestCase):
    INNER = [.105, .105, 2.895, 2.895]

    def bed(self):
        return dict(entity_id='bed', role='bed', room_id='k', center_xy_m=[1.5, 1.5], dimensions_m=[1.5, 2.0, .9], yaw_deg=0.,
                    base_z_m=0., canonical_front_axis='+Y', _inner=self.INNER)

    def item(self, role, x0, x1, eid):
        return dict(entity_id=eid, role=role, room_id='k', center_xy_m=[(x0 + x1) / 2, 1.5], dimensions_m=[x1 - x0, 1.8, 1.9], yaw_deg=0.,
                    base_z_m=0.)

    def errors(self, pose, *others):
        assigned = {'bed': self.bed()}
        assigned.update({o['entity_id']: o for o in others})
        return joint.bed_side_access_errors(pose, assigned)

    def test_one_open_side_is_enough(self):
        wardrobe = self.item('wardrobe', .11, .71, 'w1')   # 4 cm from the bed's -x side; +x side is open (0.645 m)
        self.assertEqual(self.errors(wardrobe), [])

    def test_blocking_both_sides_is_rejected(self):
        w1, w2 = self.item('wardrobe', .11, .71, 'w1'), self.item('wardrobe', 2.29, 2.89, 'w2')
        self.assertEqual([e['reason'] for e in self.errors(w2, w1)], ['bed_side_access'])

    def test_bedside_tables_lamps_and_rugs_do_not_block(self):
        w1 = self.item('wardrobe', .11, .71, 'w1')
        for role in ('side_table', 'lamp', 'rug', 'plant'):
            self.assertEqual(self.errors(self.item(role, 2.29, 2.89, 'x'), w1), [], role)

    def test_a_blocker_beyond_the_bed_length_does_not_count(self):
        w1 = self.item('wardrobe', .11, .71, 'w1')
        far = dict(self.item('wardrobe', 2.29, 2.89, 'w2'), center_xy_m=[2.59, 2.85], dimensions_m=[.6, .1, 1.9])
        self.assertEqual(self.errors(far, w1), [])

    def test_furniture_of_another_room_never_blocks(self):
        w1 = dict(self.item('wardrobe', .11, .71, 'w1'), room_id='elsewhere')
        w2 = self.item('wardrobe', 2.29, 2.89, 'w2')
        self.assertEqual(self.errors(w2, w1), [])

    def test_placement_errors_reports_it(self):
        p = plan()
        p['rooms'] = [dict(room_id='k', bounds_m=[0., 0., 3., 3.])]
        w1 = self.item('wardrobe', .11, .71, 'w1')
        w2 = dict(self.item('wardrobe', 2.29, 2.89, 'w2'), _inner=self.INNER, _access=None)
        reasons = [e['reason'] for e in joint.placement_errors(w2, {'bed': self.bed(), 'w1': w1}, p, [])]
        self.assertIn('bed_side_access', reasons)

    def test_the_wall_counts_and_a_pose_in_another_room_or_off_the_floor_is_ignored(self):
        bed = self.bed(); bed['center_xy_m'] = [1.0, 1.5]    # x .25..1.75; -x side has .145 m to the wall
        w1 = self.item('wardrobe', 1.79, 2.4, 'w1')          # +x side blocked at 4 cm
        self.assertEqual([e['reason'] for e in joint.bed_side_access_errors(w1, {'bed': bed})], ['bed_side_access'])
        other = dict(w1, room_id='elsewhere')
        self.assertEqual(joint.bed_side_access_errors(other, {'bed': bed}), [])
        self.assertEqual(joint.bed_side_access_errors(dict(w1, base_z_m=.9), {'bed': bed}), [])


class FloorRangeSupportContract(unittest.TestCase):
    """The saved row of a floor range must resolve to floor support with nothing pending (whole-house audit)."""
    def saved_row(self):
        selected = dict(entity_id='stove', role='oven', room_id='k', support_relation='on_top', layout_slot_id='oven',
                        supported_by_entity_id='counter', support_entity_id='counter', base_z_m=.95)
        pose = dict(floor_range_counter_id='counter', base_z_m=0., layout_relation='wall_flush_back floor_standing_range')
        self.assertTrue(functional.apply_floor_range_pose(selected, pose))
        return selected

    def resolve(self, row):
        import support_contract
        return support_contract.resolve_support_contract(row, {'stove': row, 'counter': dict(entity_id='counter')})

    def test_a_bound_floor_range_resolves_to_floor_support_without_pending_fields(self):
        result = self.resolve(self.saved_row())
        self.assertEqual((result['support_type'], result['support_entity_id'], result['pending_fields']), ('floor', None, []))

    def test_without_the_floor_marker_the_authored_relation_would_leave_a_support_parent_pending(self):
        row = self.saved_row(); row.pop('support_type')
        self.assertEqual(self.resolve(row)['pending_fields'], ['support_parent:stove'])

    def test_a_counter_cooktop_is_not_touched(self):
        selected = dict(entity_id='stove', support_relation='on_top', supported_by_entity_id='counter')
        self.assertFalse(functional.apply_floor_range_pose(selected, dict(base_z_m=.9)))
        self.assertNotIn('support_type', selected)


class ChairEdges(unittest.TestCase):
    def test_offsets_cover_the_whole_edge_and_keep_the_configured_ones(self):
        offsets = functional.chair_edge_offsets([4.0, 0.2, 5.0, 2.4], [-.2, -.2, .2, .2], 1, 1.3, .1, [0, -.1, .1])
        self.assertAlmostEqual(min(offsets), (0.2 + .2) - 1.3)
        self.assertAlmostEqual(max(offsets), (2.4 - .2) - 1.3)
        self.assertTrue({0.0, -.1, .1} <= {round(v, 6) for v in offsets})
        self.assertEqual(offsets, sorted(offsets, key=lambda v: (abs(v), v)))
        self.assertGreater(len(offsets), 15)

    def test_without_a_step_only_the_configured_offsets_are_used(self):
        self.assertEqual(sorted(functional.chair_edge_offsets([0, 0, 1, 1], [-.1, -.1, .1, .1], 0, .5, None, [0, .1, -.1])),
                         [-.1, 0.0, .1])

    def test_a_chair_wider_than_the_edge_gets_no_edge_offsets(self):
        offsets = functional.chair_edge_offsets([0, 0, .2, .2], [-.3, -.3, .3, .3], 0, .1, .1, [0])
        self.assertEqual(offsets, [0.0])

    def table_and_chair(self):
        table = dict(entity_id='table', asset_id='t', role='dining_table', room_id='bath', center_xy_m=[1.6, 1.5],
                     dimensions_m=[.9, 2.2, .76], yaw_deg=0., base_z_m=0.)
        chair = dict(entity_id='chair', asset_id='c', role='dining_chair', room_id='bath', center_xy_m=[1.0, 1.5],
                     dimensions_m=[.45, .45, .9], yaw_deg=0., base_z_m=0., front_target_entity_id='table')
        relations = []
        functional.augment([table, chair], relations)
        return table, chair, dict(asset_id='c', dimensions_m=[.45, .45, .9], canonical_front_axis='+Y')

    def chair_centres(self, step):
        table, chair, candidate = self.table_and_chair()
        placed = dict(table, center_xy_m=[1.6, 1.5])
        req = request(chair_tangent_offsets_m=[0, -.1, .1, -.2, .2, -.3, .3], **({'chair_edge_offset_step_m': step} if step else {}))
        poses = solve_poses(chair, candidate, {'table': placed}, req)
        return sorted({round(p['center_xy_m'][1], 3) for p in poses if p['yaw_deg'] in (90.0, 270.0)})

    def test_with_edge_coverage_a_chair_can_stand_at_the_far_end_of_the_edge(self):
        near = self.chair_centres(None)
        wide = self.chair_centres(.1)
        self.assertLess(max(near) - min(near), .65)           # the old +-0.3 m window
        self.assertGreater(max(wide) - min(wide), 1.6)         # the 2.2 m edge, chair inside its ends
        self.assertGreater(len(wide), len(near))

    def test_four_chairs_fit_along_the_long_edge_when_the_whole_edge_is_available(self):
        wide = self.chair_centres(.1)
        chosen = []
        for centre in wide:
            if all(abs(centre - other) >= .45 for other in chosen):
                chosen.append(centre)
        self.assertGreaterEqual(len(chosen), 4)


class WindowOverlap(unittest.TestCase):
    def counter_and_plan(self, relation):
        entity, candidate = fixture(role='cabinet', relation=relation, dims=(2.0, .8, .95), room_id='bath')
        p = plan()
        p['windows'] = [dict(window_id='w', room_id='bath', wall_orientation='H', window_interval_m=[.5, 2.5], wall_line_m=0.,
                             side='S', sill_height_m=.9, head_height_m=2.4)]
        pose = dict(entity, center_xy_m=[1.5, .5], yaw_deg=0., wall_anchor='S', _inner=[.105, .105, 2.895, 2.895])
        return pose, p

    def window_errors(self, relation):
        pose, p = self.counter_and_plan(relation)
        return [e for e in joint.placement_errors(pose, {}, p, []) if e['reason'] == 'retained_window']

    def test_allowance_is_read_from_the_token_only(self):
        self.assertAlmostEqual(functional.window_overlap_allowance(dict(layout_relation='wall_flush_back window_sill_overlap_m=0.10')), .10)
        self.assertEqual(functional.window_overlap_allowance(dict(layout_relation='wall_flush_back')), 0.)
        self.assertEqual(functional.window_overlap_allowance(dict()), 0.)

    def test_without_the_token_a_counter_in_front_of_the_window_is_still_rejected(self):
        self.assertEqual(len(self.window_errors('wall_flush_back')), 1)

    def test_with_the_token_the_counter_may_stand_under_a_window_with_a_slightly_lower_sill(self):
        self.assertEqual(self.window_errors('wall_flush_back window_sill_overlap_m=0.10'), [])

    def test_the_allowance_is_bounded(self):
        # a 1.4 m tall fixture still blocks the window, whatever the allowance
        entity, candidate = fixture(role='cabinet', relation='wall_flush_back window_sill_overlap_m=0.10', dims=(2.0, .8, 1.4))
        p = plan()
        p['windows'] = [dict(window_id='w', room_id='bath', wall_orientation='H', window_interval_m=[.5, 2.5], wall_line_m=0.,
                             side='S', sill_height_m=.9, head_height_m=2.4)]
        pose = dict(entity, center_xy_m=[1.5, .5], yaw_deg=0., wall_anchor='S', _inner=[.105, .105, 2.895, 2.895])
        self.assertTrue([e for e in joint.placement_errors(pose, {}, p, []) if e['reason'] == 'retained_window'])


class ChairSymmetry(unittest.TestCase):
    def chair(self, eid, x, y, yaw=90., **extra):
        row = dict(entity_id=eid, _layout_kind='chair', _layout_parent_id='table', asset_id='c', dimensions_m=[.4, .5, .9],
                   center_xy_m=[x, y], yaw_deg=yaw)
        row.update(extra)
        return row

    def test_only_one_labelling_of_interchangeable_chairs_is_accepted(self):
        a, b = self.chair('chair_a', 1., 1.), self.chair('chair_b', 1., 2.)
        self.assertEqual(functional.chair_symmetry_errors(b, {'chair_a': a}), [])
        swapped = self.chair('chair_a', 1., 3.)
        self.assertEqual([e['reason'] for e in functional.chair_symmetry_errors(swapped, {'chair_b': b})], ['chair_symmetry'])

    def test_it_is_symmetric_whichever_chair_is_placed_last(self):
        a, b = self.chair('chair_a', 1., 1.), self.chair('chair_b', 1., 2.)
        self.assertEqual(functional.chair_symmetry_errors(a, {'chair_b': b}), [])
        self.assertEqual(functional.chair_symmetry_errors(b, {'chair_a': a}), [])

    def test_different_assets_or_sizes_or_tables_are_never_ordered(self):
        b = self.chair('chair_b', 1., 1.)
        for other in (self.chair('chair_a', 1., 5., asset_id='other'), self.chair('chair_a', 1., 5., dimensions_m=[.5, .5, .9]),
                      self.chair('chair_a', 1., 5., _layout_parent_id='other_table')):
            self.assertEqual(functional.chair_symmetry_errors(other, {'chair_b': b}), [])

    def test_non_chairs_and_unparented_chairs_are_ignored(self):
        self.assertEqual(functional.chair_symmetry_errors(dict(entity_id='x', center_xy_m=[0, 0], yaw_deg=0.), {}), [])
        self.assertEqual(functional.chair_symmetry_errors(self.chair('c', 0, 0, _layout_parent_id=None), {}), [])

    def test_every_arrangement_keeps_exactly_one_accepted_labelling(self):
        import itertools
        slots = [(1., 1.), (1., 2.), (1., 3.)]
        accepted = 0
        for order in itertools.permutations(slots):
            placed = {}
            ok = True
            for index, (x, y) in enumerate(order):
                pose = self.chair('chair_%d' % index, x, y)
                if functional.chair_symmetry_errors(pose, placed):
                    ok = False
                    break
                placed[pose['entity_id']] = pose
            accepted += ok
        self.assertEqual(accepted, 1)


class ChairFacing(unittest.TestCase):
    def pair(self, chair_x, chair_y, yaw, table_center=(1.6, 1.5), table_dims=(.9, 2.2, .76)):
        table = dict(entity_id='table', role='dining_table', center_xy_m=list(table_center), dimensions_m=list(table_dims),
                     yaw_deg=0., base_z_m=0.)
        chair = dict(entity_id='chair', role='dining_chair', center_xy_m=[chair_x, chair_y], dimensions_m=[.45, .45, .9],
                     yaw_deg=yaw, base_z_m=0., canonical_front_axis='+Y')
        return chair, table

    def failure(self, chair, table, **relation):
        rel = dict(kind='faces', subject='chair', object='table', **relation)
        return functional.relation_failure(rel, chair, table, {'chair': chair, 'table': table}, joint.bounds, joint.front_vector)

    def test_ray_box_helper(self):
        box = [0., 0., 2., 1.]
        self.assertTrue(functional.ray_hits_box([1., 3.], [0., -1.], box))
        self.assertFalse(functional.ray_hits_box([1., 3.], [0., 1.], box))
        self.assertFalse(functional.ray_hits_box([3., 3.], [0., -1.], box))
        self.assertTrue(functional.ray_hits_box([3., .5], [-1., 0.], box))
        self.assertTrue(functional.ray_hits_box([1., .5], [1., 0.], box))
        self.assertFalse(functional.ray_hits_box([3., 3.], [1., 1.], box))

    def test_a_chair_in_the_middle_facing_the_table_is_fine(self):
        chair, table = self.pair(.95, 1.5, 0.)          # west of the table, front +Y rotated below
        chair['yaw_deg'] = 0.                           # canonical front +Y with yaw 0 looks +Y; turn to look +X
        chair['canonical_front_axis'] = '+X'
        self.assertFalse(self.failure(chair, table))

    def test_a_chair_at_the_far_end_of_the_long_edge_still_faces_the_table(self):
        chair, table = self.pair(.95, 2.45, 0.)         # 0.95 m off the centre line: ~50 degrees from the table centre
        chair['canonical_front_axis'] = '+X'
        delta = (table['center_xy_m'][0] - chair['center_xy_m'][0], table['center_xy_m'][1] - chair['center_xy_m'][1])
        import math
        self.assertGreater(math.degrees(math.atan2(abs(delta[1]), delta[0])), 30)
        self.assertFalse(self.failure(chair, table))

    def test_a_chair_looking_away_or_past_the_table_is_rejected(self):
        chair, table = self.pair(.95, 1.5, 180.)
        chair['canonical_front_axis'] = '+X'            # now looks -X, away from the table
        self.assertTrue(self.failure(chair, table))
        chair, table = self.pair(.95, 3.6, 0.)          # beyond the end of the table, looking +X: ray misses the footprint
        chair['canonical_front_axis'] = '+X'
        self.assertTrue(self.failure(chair, table))

    def test_other_faces_relations_keep_the_centre_cone(self):
        chair, table = self.pair(.95, 2.45, 0.)
        chair['canonical_front_axis'] = '+X'
        chair['role'] = 'armchair'
        self.assertIsNone(self.failure(chair, table))   # not special: relation_errors applies the cone
        chair['role'] = 'dining_chair'
        table['role'] = 'desk'
        self.assertIsNone(self.failure(chair, table))

    def test_search_and_post_binding_verification_agree_on_the_same_pose(self):
        # The verification rebuilds entities without search-time flags; it must reach the same verdict.
        chair, table = self.pair(.95, 2.45, 0.)
        chair['canonical_front_axis'] = '+X'
        relation = dict(kind='faces', subject='chair', object='table', source='original_front_target')
        searching = dict(chair, _layout_kind='chair', _layout_parent_id='table')
        verifying = {k: v for k, v in chair.items() if not k.startswith('_')}
        self.assertEqual(joint.relation_errors({'chair': searching, 'table': table}, [relation]),
                         joint.relation_errors({'chair': verifying, 'table': table}, [relation]))
        self.assertEqual(joint.relation_errors({'chair': verifying, 'table': table}, [relation]), [])
        verifying['yaw_deg'] = 180.
        self.assertTrue(joint.relation_errors({'chair': verifying, 'table': table}, [relation]))

    def test_the_seat_predicate_needs_both_roles(self):
        self.assertTrue(functional.is_seat_facing_table(dict(role='dining_chair'), dict(role='dining_table')))
        self.assertTrue(functional.is_seat_facing_table(dict(role='dining_chair', binding_semantic_key='dining_chair'), dict(role='dining_table')))
        self.assertFalse(functional.is_seat_facing_table(dict(role='armchair'), dict(role='dining_table')))
        self.assertFalse(functional.is_seat_facing_table(dict(role='dining_chair'), dict(role='desk')))
        self.assertFalse(functional.is_seat_facing_table(dict(role='dining_chair', binding_semantic_key='desk_chair'), dict(role='dining_table')))

    def test_the_tolerance_of_the_cone_is_still_honoured_when_the_ray_would_also_hit(self):
        chair, table = self.pair(.95, 1.5, 0.)
        chair['canonical_front_axis'] = '+X'
        self.assertFalse(self.failure(chair, table, tolerance_deg=5))


class FloorRange(unittest.TestCase):
    def kitchen_plan(self):
        return dict(rooms=[dict(room_id='kitchen', bounds_m=[0., 0., 3.5, 3.])], wall_height_m=3., wall_thickness_m=.2,
                    doors=[], windows=[])

    def stove(self, **extra):
        row = dict(entity_id='stove', asset_id='s', role='oven', room_id='kitchen', center_xy_m=[1.5, 1.5],
                   dimensions_m=[1., 1., 1.], yaw_deg=0., base_z_m=.95, support_entity_id='counter',
                   layout_relation='stir_fry_cooktop_on_counter', procedural_kind='cooktop')
        row.update(extra)
        return row

    def counter(self):
        return dict(entity_id='counter', asset_id='c', role='cabinet', room_id='kitchen', center_xy_m=[1.2, .5],
                    dimensions_m=[2., .6, .9], yaw_deg=0., base_z_m=0., wall_anchor='S', canonical_front_axis='+Y')

    def test_the_mode_follows_the_measured_size(self):
        mode = functional.cooking_appliance_mode
        self.assertEqual(mode([.55, .47, .06]), 'counter_cooktop')
        self.assertEqual(mode([.6, .64, .9]), 'floor_range')
        self.assertEqual(mode([1.1, .6, .9]), 'floor_range')
        for rejected in ([.6, .6, .6], [.6, .5, 1.2], [1.2, 1.2, .9], [.4, .7, .85], [.5, .5, 1.65], [1.5, 1.0, .9], [1.5, .6, .9], [1.31, .6, .9]):
            self.assertIsNone(mode(rejected), rejected)
        for bad in (None, [], [1, 2], [0, 1, 1], [1, 2, float('nan')], 'x', [1, 2, '3']):
            self.assertIsNone(mode(bad))

    def test_boundaries_are_inclusive(self):
        mode = functional.cooking_appliance_mode
        self.assertEqual(mode([.6, .6, .25]), 'counter_cooktop')
        self.assertIsNone(mode([.6, .6, .2501]))
        self.assertEqual(mode([.6, .6, .75]), 'floor_range')
        self.assertEqual(mode([.6, .6, 1.10]), 'floor_range')
        self.assertIsNone(mode([.6, .6, 1.1001]))
        self.assertEqual(mode([.9, .45, .9]), 'floor_range')
        self.assertEqual(mode([.9, 1.3, .9]), 'floor_range')

    def test_a_floor_range_loses_the_counter_parent_and_a_cooktop_keeps_it(self):
        effective = functional.floor_range_entity(self.stove(), dict(dimensions_m=[.6, .64, .9]))
        self.assertNotIn('support_entity_id', effective)
        self.assertEqual((effective['floor_range_counter_id'], effective['base_z_m']), ('counter', 0.))
        self.assertIn('wall_flush_back front_clearance_m=0.60', effective['layout_relation'])
        self.assertNotIn('stir_fry_cooktop_on_counter', effective['layout_relation'])
        same = functional.floor_range_entity(self.stove(), dict(dimensions_m=[.55, .47, .06]))
        self.assertEqual(same['support_entity_id'], 'counter')
        self.assertNotIn('floor_range_counter_id', same)

    def test_only_cooking_slots_with_a_parent_are_converted(self):
        tall = dict(dimensions_m=[.6, .64, .9])
        self.assertNotIn('floor_range_counter_id', functional.floor_range_entity(self.stove(role='cabinet'), tall))
        free = self.stove(); free.pop('support_entity_id')
        self.assertNotIn('floor_range_counter_id', functional.floor_range_entity(free, tall))

    def poses(self, dims, assigned=None):
        entity = functional.floor_range_entity(self.stove(), dict(dimensions_m=dims))
        candidate = dict(asset_id='s', dimensions_m=dims, canonical_front_axis='+Y')
        p = self.kitchen_plan()
        return joint.positions(entity, candidate, p['rooms'][0], p, assigned or {'counter': self.counter()}, request())

    def test_a_range_is_posed_on_the_floor_with_its_back_on_a_wall(self):
        poses = self.poses([.6, .64, .9])
        self.assertTrue(poses)
        for pose in poses[:20]:
            self.assertEqual(pose['base_z_m'], 0.)
            self.assertEqual(pose['floor_range_counter_id'], 'counter')
            self.assertNotIn('support_entity_id', pose)
            self.assertLessEqual(back_gap_in(pose, [0., 0., 3.5, 3.]), .035)

    def test_the_counter_run_rule(self):
        p = self.kitchen_plan()
        counter = self.counter()
        counter_box = joint.bounds(counter)
        base = self.poses([.6, .64, .9])[0]

        def at(x, wall='S'):
            half = (joint.bounds(base)[2] - joint.bounds(base)[0]) / 2
            return dict(base, center_xy_m=[x, base['center_xy_m'][1]], wall_anchor=wall)
        beside = at(counter_box[2] + .3 + .05)
        self.assertEqual(functional.floor_range_run_errors(beside, {'counter': counter}, joint.bounds), [])
        far = at(counter_box[2] + 1.5)
        self.assertEqual([e['reason'] for e in functional.floor_range_run_errors(far, {'counter': counter}, joint.bounds)],
                         ['floor_range_not_in_counter_run'])
        wrong_wall = at(counter_box[2] + .35, wall='N')
        self.assertEqual(functional.floor_range_run_errors(wrong_wall, {'counter': counter}, joint.bounds)[0]['detail'], 'different_wall')
        self.assertEqual(functional.floor_range_run_errors(dict(base, floor_range_counter_id=None), {'counter': counter}, joint.bounds), [])
        self.assertEqual(functional.floor_range_run_errors(base, {}, joint.bounds), [])

    def test_the_run_rule_is_part_of_placement(self):
        p = self.kitchen_plan()
        pose = dict(self.poses([.6, .64, .9])[0])
        counter = self.counter()
        far_x = joint.bounds(counter)[2] + 1.6
        pose.update(center_xy_m=[far_x, pose['center_xy_m'][1]], wall_anchor='S')
        reasons = [e['reason'] for e in joint.placement_errors(pose, {'counter': counter}, p, [])]
        self.assertIn('floor_range_not_in_counter_run', reasons)

    def test_rule_is_identical_to_the_selection_side_copy(self):
        import importlib.util
        top = Path(__file__).resolve().parents[7]
        self.assertTrue((top / 'task_candidate_policy.py').is_file(), top)
        spec = importlib.util.spec_from_file_location('tcp', top / 'task_candidate_policy.py')
        tcp = importlib.util.module_from_spec(spec); spec.loader.exec_module(tcp)
        for name in ('COUNTER_COOKTOP_MAX_HEIGHT_M', 'FLOOR_RANGE_HEIGHT_M', 'FLOOR_RANGE_MAX_DEPTH_M', 'FLOOR_RANGE_WIDTH_M',
                     'FLOOR_RANGE_COUNTER_GAP_M'):
            self.assertEqual(getattr(tcp, name), getattr(functional, name), name)
        for dims in ([.55, .47, .06], [.6, .64, .9], [.6, .6, .6], [1.2, 1.2, .9], [.5, .5, 1.65], [.9, .45, 1.1], None):
            self.assertEqual(tcp.cooking_appliance_mode(dims), functional.cooking_appliance_mode(dims), dims)


class LayoutLoss(unittest.TestCase):
    INNER = [.105, .105, 3.895, 3.895]

    def pose(self, role, center, dims, yaw=0., axis='+Y', **extra):
        row = dict(entity_id=role, role=role, room_id='r', center_xy_m=list(center), dimensions_m=list(dims), yaw_deg=yaw,
                   canonical_front_axis=axis, base_z_m=0.)
        row.update(extra)
        return row

    def loss(self, pose, entity=None, assigned=None):
        return functional.layout_loss(pose, entity or pose, assigned or {}, self.INNER, joint.bounds, joint.front_vector)

    def test_weights_are_the_generators_weights(self):
        text = (Path(__file__).resolve().parents[2] / 'rhg_task_contract_generate_v16_1p_procedural_pure.py').read_text()
        import re
        match = re.search(r'RESIDENTIAL_CONSTRAINT_FIRST_LOSS_WEIGHTS = (\{[^}]*\})', text)
        self.assertIsNotNone(match)
        self.assertEqual(eval(match.group(1)), functional.LAYOUT_LOSS_WEIGHTS)

    def test_a_flush_wall_backed_item_has_zero_global_loss_and_a_floating_one_has_more(self):
        # canonical +Y front with yaw 90 faces -X... use the back wall by construction: front +Y, yaw 0 -> back is S
        flush = self.pose('wardrobe', [2., .105 + .3], [1.8, .6])
        floating = self.pose('wardrobe', [2., 2.0], [1.8, .6])
        near = self.loss(flush)['terms']['L_glo']
        far = self.loss(floating)['terms']['L_glo']
        self.assertAlmostEqual(near, 0., places=6)
        self.assertGreater(far, .3)
        self.assertLess(near, far)

    def test_requested_side_same_adjacent_opposite(self):
        flush_south = self.pose('wardrobe', [2., .105 + .3], [1.8, .6])
        same = self.loss(flush_south, dict(flush_south, wall_anchor='S'))['terms']['L_pos']
        adjacent = self.loss(flush_south, dict(flush_south, wall_anchor='E'))['terms']['L_pos']
        opposite = self.loss(flush_south, dict(flush_south, wall_anchor='N'))['terms']['L_pos']
        self.assertEqual((same, adjacent, opposite), (0., .5, 1.))
        self.assertEqual(self.loss(flush_south)['terms']['L_pos'], 0.)

    def test_centre_roles_prefer_the_room_centre(self):
        centred = self.pose('dining_table', [2., 2.], [1.2, .9])
        cornered = self.pose('dining_table', [.8, .8], [1.2, .9])
        self.assertAlmostEqual(self.loss(centred)['terms']['L_glo'], 0., places=6)
        self.assertGreater(self.loss(cornered)['terms']['L_glo'], .5)

    def test_pair_distance(self):
        sofa = self.pose('sofa', [2., .6], [2., .9], entity_id='sofa')
        near = self.pose('coffee_table', [2., 1.9], [1., .5], entity_id='ct')       # gap ~ .45 .. inside
        far = self.pose('coffee_table', [2., 3.4], [1., .5], entity_id='ct')
        self.assertEqual(self.loss(near, assigned={'sofa': sofa})['terms']['L_dis'], 0.)
        self.assertGreater(self.loss(far, assigned={'sofa': sofa})['terms']['L_dis'], .3)
        self.assertEqual(self.loss(near)['terms']['L_dis'], 0.)                      # no partner placed yet -> nothing to judge

    def test_axis_alignment_with_the_sofa(self):
        sofa = self.pose('sofa', [2., .6], [2., .9], entity_id='sofa')
        centred = self.pose('coffee_table', [2., 1.9], [1., .5], entity_id='ct')
        shifted = self.pose('coffee_table', [3.3, 1.9], [1., .5], entity_id='ct')
        self.assertLess(self.loss(centred, assigned={'sofa': sofa})['terms']['L_ali'], .05)
        self.assertGreater(self.loss(shifted, assigned={'sofa': sofa})['terms']['L_ali'], .5)

    def test_rotation_term_uses_the_front_ray(self):
        table = self.pose('dining_table', [2., 2.], [1.2, .9], entity_id='table')
        facing = self.pose('dining_chair', [2., 1.2], [.45, .45], entity_id='chair')     # front +Y: toward the table
        away = self.pose('dining_chair', [2., 1.2], [.45, .45], yaw=180., entity_id='chair')
        entity = dict(facing, front_target_entity_id='table')
        self.assertEqual(self.loss(facing, entity, {'table': table})['terms']['L_rot'], 0.)
        self.assertGreater(self.loss(away, entity, {'table': table})['terms']['L_rot'], .9)
        self.assertEqual(self.loss(away, dict(away), {'table': table})['terms']['L_rot'], 0.)   # no front target declared

    def test_weighted_is_the_weighted_sum_of_the_terms(self):
        far = self.pose('wardrobe', [2., 2.0], [1.8, .6])
        result = self.loss(far, dict(far, wall_anchor='N'))
        expected = sum(functional.LAYOUT_LOSS_WEIGHTS[k] * v for k, v in result['terms'].items())
        self.assertAlmostEqual(result['weighted'], expected, places=4)
        self.assertTrue(all(0. <= v <= 1. for v in result['terms'].values()))

    def room_poses(self, ordering):
        plan_ = dict(rooms=[dict(room_id='r', bounds_m=[0., 0., 4., 4.])], wall_height_m=3., wall_thickness_m=.2, doors=[], windows=[])
        entity = dict(entity_id='sofa', asset_id='s', role='sofa', room_id='r', center_xy_m=[2., 2.], dimensions_m=[1., 1., 1.],
                      yaw_deg=0., base_z_m=0., wall_anchor='N')
        candidate = dict(asset_id='s', dimensions_m=[2., .9, .8], canonical_front_axis='+Y')
        req = request(**({'layout_loss_ordering': True} if ordering else {}))
        return joint.positions(entity, candidate, plan_['rooms'][0], plan_, {}, req)

    def key(self, pose):
        return (round(pose['center_xy_m'][0], 6), round(pose['center_xy_m'][1], 6), round(pose['yaw_deg'], 6))

    def test_the_loss_changes_the_order_but_never_the_set_of_poses(self):
        plain, ordered = self.room_poses(False), self.room_poses(True)
        self.assertTrue(plain)
        self.assertEqual(sorted(map(self.key, plain)), sorted(map(self.key, ordered)))
        self.assertTrue(all('_loss' in p for p in ordered))
        self.assertFalse(any('_loss' in p for p in plain))

    def test_with_the_loss_the_first_pose_has_its_back_on_the_requested_wall(self):
        ordered = self.room_poses(True)
        first = ordered[0]
        self.assertEqual(first['wall_anchor'], 'N')
        self.assertLessEqual(back_gap_in(first, [0., 0., 4., 4.]), .035)
        self.assertEqual(ordered, sorted(ordered, key=lambda p: (p['_cost'], p['yaw_deg'], p['center_xy_m'])))


class LayoutLossSwitches(unittest.TestCase):
    INNER_BIG = [.105, .105, 3.895, 3.895]
    INNER_THIN = [.105, .105, 3.895, 1.295]       # a 1.2 m deep balcony

    def table(self, y):
        return dict(entity_id='t', role='dining_table', room_id='r', center_xy_m=[2., y], dimensions_m=[1.2, .9, .76],
                    yaw_deg=0., canonical_front_axis='+Y', base_z_m=0.)

    def test_the_centre_pull_needs_a_room_big_enough_to_centre_anything(self):
        corner_big = functional.layout_loss(self.table(.8), self.table(.8), {}, self.INNER_BIG, joint.bounds, joint.front_vector)
        self.assertGreater(corner_big['terms']['L_glo'], .3)
        for y in (.6, .7):
            thin = functional.layout_loss(self.table(y), self.table(y), {}, self.INNER_THIN, joint.bounds, joint.front_vector)
            self.assertEqual(thin['terms']['L_glo'], 0.)

    def test_the_term_switch_keeps_only_the_listed_terms(self):
        sofa = dict(entity_id='s', role='sofa', room_id='r', center_xy_m=[2., 2.], dimensions_m=[2., .9, .8], yaw_deg=0.,
                    canonical_front_axis='+Y', base_z_m=0., wall_anchor='N')
        everything = functional.layout_loss(sofa, sofa, {}, self.INNER_BIG, joint.bounds, joint.front_vector)
        only_glo = functional.layout_loss(sofa, sofa, {}, self.INNER_BIG, joint.bounds, joint.front_vector, ['L_glo'])
        nothing = functional.layout_loss(sofa, sofa, {}, self.INNER_BIG, joint.bounds, joint.front_vector, [])
        self.assertGreater(everything['terms']['L_pos'], 0.)
        self.assertEqual(only_glo['terms']['L_pos'], 0.)
        self.assertEqual(only_glo['terms']['L_glo'], everything['terms']['L_glo'])
        self.assertEqual((nothing['weighted'], sum(nothing['terms'].values())), (0., 0.))
        self.assertLess(only_glo['weighted'], everything['weighted'])

    def test_the_switch_reaches_the_room_search(self):
        plan_ = dict(rooms=[dict(room_id='r', bounds_m=[0., 0., 4., 4.])], wall_height_m=3., wall_thickness_m=.2, doors=[], windows=[])
        entity = dict(entity_id='sofa', asset_id='s', role='sofa', room_id='r', center_xy_m=[2., 2.], dimensions_m=[1., 1., 1.],
                      yaw_deg=0., base_z_m=0., wall_anchor='N')
        candidate = dict(asset_id='s', dimensions_m=[2., .9, .8], canonical_front_axis='+Y')
        full = joint.positions(entity, candidate, plan_['rooms'][0], plan_, {}, request(layout_loss_ordering=True))
        glo = joint.positions(entity, candidate, plan_['rooms'][0], plan_, {}, request(layout_loss_ordering=True, layout_loss_terms=['L_glo']))
        self.assertTrue(all(p['_loss']['terms']['L_pos'] == 0. for p in glo))
        self.assertTrue(any(p['_loss']['terms']['L_pos'] > 0. for p in full))


class FloorRangeBinding(unittest.TestCase):
    def selected(self):
        return dict(entity_id='stove', role='oven', support_entity_id='counter', supported_by_entity_id='counter', base_z_m=.95,
                    layout_relation='stir_fry_cooktop_on_counter', center_xy_m=[1., 1.])

    def test_a_floor_range_pose_removes_the_counter_link_and_sets_the_floor(self):
        selected = self.selected()
        pose = dict(floor_range_counter_id='counter', base_z_m=0., layout_relation='wall_flush_back front_clearance_m=0.60 floor_standing_range')
        self.assertTrue(functional.apply_floor_range_pose(selected, pose))
        self.assertNotIn('support_entity_id', selected)
        self.assertNotIn('supported_by_entity_id', selected)
        self.assertEqual((selected['base_z_m'], selected['cooking_appliance_mode'], selected['floor_range_counter_id']), (0., 'floor_range', 'counter'))
        self.assertIn('floor_standing_range', selected['layout_relation'])
        self.assertNotIn('stir_fry_cooktop_on_counter', selected['layout_relation'])

    def test_an_ordinary_pose_leaves_the_entity_untouched(self):
        selected = self.selected()
        before = dict(selected)
        self.assertFalse(functional.apply_floor_range_pose(selected, dict(base_z_m=.95)))
        self.assertEqual(selected, before)

    def test_bind_calls_the_function(self):
        text = (Path(__file__).resolve().parents[1] / 'bind_fixed_layout.py').read_text()
        self.assertIn('from functional_layout import apply_floor_range_pose', text)
        self.assertIn('apply_floor_range_pose(selected,pose)', text)


def back_gap_in(pose, bounds):
    half = .105
    inner = [bounds[0] + half, bounds[1] + half, bounds[2] - half, bounds[3] - half]
    box = joint.bounds(pose)
    front = joint.front_vector(pose)
    side = ('W' if front[0] > 0 else 'E') if abs(front[0]) > abs(front[1]) else ('S' if front[1] > 0 else 'N')
    return {'W': box[0] - inner[0], 'S': box[1] - inner[1], 'E': inner[2] - box[2], 'N': inner[3] - box[3]}[side]


if __name__ == '__main__':
    unittest.main()
