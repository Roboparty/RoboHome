import ast
import copy
import json
import math
import random
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from collections import defaultdict

try:
    import numpy as np
    from PIL import Image
except ImportError as exc:
    raise unittest.SkipTest('RPLAN door tests need NumPy and Pillow: ' + str(exc))

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
import rplan_doors as rd


def horizontal():
    """Living above a 3-pixel wall, bedroom below; door near its left end."""
    a = np.zeros((256, 256, 4), dtype=np.uint8)
    a[:, :, 1] = 13
    a[10:50, 10:90, 1:] = [0, 1, 255]
    a[53:90, 10:90, 1:] = [1, 2, 255]
    a[50:53, 10:90, 1:] = [16, 0, 255]
    a[50:53, 14:22, 1] = 17
    return a


def vertical():
    return horizontal().transpose(1, 0, 2).copy()


def front_door_image():
    """Living room above an exterior category-15 component."""
    a = np.zeros((256, 256, 4), dtype=np.uint8)
    a[:, :, 1] = 13
    a[10:50, 10:90, 1:] = [0, 1, 255]
    a[50:53, 10:90, 1:] = [16, 0, 255]
    a[50:53, 14:22, 1] = 15
    return a


def front_plan():
    p = plan()
    p['rooms'][0]['bounds_m'] = [0, 0, 8, 4]
    return p


def plan(orientation='H'):
    bounds = [[0, 0, 8, 4.1], [0, 4.1, 8, 8]]
    if orientation == 'V':
        bounds = [[b[1], b[0], b[3], b[2]] for b in bounds]
    return {
        'plan_id': 'synthetic', 'rplan_source_id': '42',
        'rplan_conversion': {'origin_px': [10, 10], 'scale_m_per_px': 0.1},
        # Deliberately differs from alphabetical order, just as native ids may.
        'rooms': [
            {'room_id': 'z_living', 'room_type': 'living_room', 'bounds_m': bounds[0]},
            {'room_id': 'a_bed', 'room_type': 'master_bedroom', 'bounds_m': bounds[1]},
        ],
    }


def native_topology(include_entry=False):
    """Run the actual native topology functions without its large module imports.

    Windows are stubbed; entry generation is optional. This provides an
    independent oracle for circulation and authored-door restore.
    """
    source = (Path(__file__).resolve().parents[2] / 'src/engine/source/scripts/internal/scene_generation'
              / 'rhg_task_contract_generate_v16_1p_procedural_pure.py')
    functions = {'other_room', 'door_score', 'choose_door_adjacencies', 'add_plan_topology',
                 'is_forbidden_door_rec', 'type_pair', 'interval_overlap',
                 'select_primary_balcony_openings_v16_21p', 'is_balcony_connection_rec_v16_21p',
                 'balcony_portal_interval_v16_21p', 'fixed_residential_portal_interval_v16_21p'}
    if include_entry:
        functions.add('add_exterior_entry_door')
    constants = {'PUBLIC_TYPES', 'PRIVATE_TYPES', 'SERVICE_TYPES', 'BALCONY_TYPES',
                 'OPEN_TYPE_PAIRS', 'FORBIDDEN_DOOR_TYPE_PAIRS'}
    body = [ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0)]
    for node in ast.parse(source.read_text()).body:
        if (isinstance(node, ast.FunctionDef) and node.name in functions or
                isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in constants for t in node.targets)):
            body.append(node)
    namespace = dict(defaultdict=defaultdict, ADJ_GAP_M=0.58, DOOR_WIDTH_M=1.0, DOOR_HEIGHT_M=2.4,
                     BALCONY_PORTAL_SIDE_CLEARANCE_M=0.45, b=lambda room: room['bounds_m'],
                     room_type=lambda p, rid: next(r['room_type'] for r in p['rooms'] if r['room_id'] == rid),
                     add_exterior_entry_door=lambda p: None, add_exterior_windows=lambda p: None)
    exec(compile(ast.fix_missing_locations(ast.Module(body=body, type_ignores=[])), str(source), 'exec'), namespace)
    return namespace['add_plan_topology']


def legacy_interior_doors(p, components, replace_existing=False, margin_m=.1):
    """Task-035 mapping, interval and selection oracle, before task-006 snapping.

    Frozen from the original attach_doors in the local task log. Shared room
    matching helpers are unchanged; interval arithmetic and ranking stay here
    so an altered snap limit or candidate winner cannot weaken the comparison.
    """
    existing = p.get('doors', [])
    replaceable = rd._replaceable_pairs(p) if replace_existing else set()
    if 'doors' in p and not replaceable:
        return [d for d in existing if d.get('source') == 'rplan_png_interior_door']
    rooms = p['rooms']
    order = {r['room_id']: i for i, r in enumerate(rooms)}
    open_pairs = rd.OPEN_TYPE_PAIRS | {frozenset(pair) for pair in p.get('open_room_type_pairs', [])}
    candidates = []
    for component in components:
        if component.get('door_category', 17) != 17:
            continue
        matched = [rd._match_room(side, rooms, rd._conversion(p),
                                 getattr(components, 'instance_pixels', {}))[0]
                   for side in component['sides']]
        if any(r is None for r in matched):
            continue
        a, b = sorted(matched, key=lambda r: order[r['room_id']])
        pair = frozenset((a['room_type'], b['room_type']))
        key = (a['room_id'], b['room_id'])
        if (a['room_id'] == b['room_id'] or 'balcony' in pair or
                pair in open_pairs or pair in rd.FORBIDDEN_TYPE_PAIRS or
                any(r['room_type'] == 'hallway' or r['room_id'].startswith('hallway') for r in (a, b)) or
                'doors' in p and frozenset(key) not in replaceable):
            continue
        wall = rd._wall(a, b)
        if wall is None:
            continue
        orientation, line, lo, hi, length, _ = wall
        if orientation != component['wall_orientation'] or length + 1e-6 < 1.0 + 2 * margin_m:
            continue
        first = math.ceil((lo + margin_m) * 100 - 1e-6)
        last = math.floor((hi - margin_m - 1.0) * 100 + 1e-6)
        if first > last or abs(line - round(line, 2)) > 1e-6:
            continue
        center = rd._point_m(component['center_px'], rd._conversion(p))
        tangent = center[0 if orientation == 'H' else 1]
        start = min(max(round((tangent - .5) * 100), first), last)
        door = dict(room_ids=list(key), wall_orientation=orientation,
                    wall_line_m=round(line, 2), door_interval_m=[start / 100, (start + 100) / 100],
                    source='rplan_png_interior_door')
        candidates.append((component['pixel_count'], key, door))
    chosen, occupied = {}, set()
    for _, key, door in sorted(candidates, key=lambda row: -row[0]):
        private = {rid for rid, rt in zip(key, (rooms[order[rid]]['room_type'] for rid in key))
                   if rd._private_or_service(rt)}
        if key in chosen or private & occupied:
            continue
        chosen[key] = door
        occupied.update(private)
    if 'doors' not in p:
        return list(chosen.values())
    by_pair = {frozenset(key): door for key, door in chosen.items()}
    result = [by_pair.get(frozenset(d.get('room_ids', [])), d)
              if d.get('source') == rd.GENERATED_DOOR_SOURCE else d for d in existing]
    return [d for d in result if d.get('source') == 'rplan_png_interior_door']


def interior_positions(doors):
    return {tuple(d['room_ids']): (d['wall_orientation'], d['wall_line_m'], tuple(d['door_interval_m']))
            for d in doors if d.get('source') == 'rplan_png_interior_door'}


class DoorExtraction(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(rd, 'rplan_doors.py is not implemented yet')

    def test_horizontal_and_vertical_channels_and_samples(self):
        for image, orientation, points in [
                (horizontal(), 'H', [[17, 49], [17, 53]]),
                (vertical(), 'V', [[49, 17], [53, 17]])]:
            with self.subTest(orientation=orientation):
                doors = rd.extract_doors(image)
                self.assertEqual(len(doors), 1)
                door = doors[0]
                self.assertEqual(door['wall_orientation'], orientation)
                self.assertEqual(door['interval_px'], [14, 21])
                self.assertEqual(door['wall_line_px'], 51)
                self.assertEqual(door['pixel_count'], 24)
                self.assertEqual([s['instance_id'] for s in door['sides']], [1, 2])
                self.assertEqual([s['category'] for s in door['sides']], [0, 1])
                self.assertEqual([s['point_px'] for s in door['sides']], points)

    def test_front_door_maps_to_public_room_exterior_wall(self):
        components = rd.extract_doors(front_door_image())
        self.assertEqual(len(components), 1)
        self.assertEqual(components[0]['door_category'], 15)
        out, report = rd.attach_doors(front_plan(), components)
        self.assertEqual(report['front_door_attached_count'], 1)
        self.assertEqual(report['attached_count'], 1)
        door = out['doors'][0]
        self.assertEqual(door['room_ids'], ['z_living'])
        self.assertEqual(door['room_types'], ['living_room', 'exterior'])
        self.assertTrue(door['exterior'])
        self.assertEqual(door['source'], 'rplan_png_front_door')
        self.assertEqual(door['door_width_m'], 1.0)
        self.assertGreaterEqual(door['door_interval_m'][0], 0.1)
        self.assertLessEqual(door['door_interval_m'][1], 8 - 0.1)

    def test_front_door_without_eligible_room_is_reported_and_not_added(self):
        p = front_plan()
        p['rooms'][0]['room_type'] = 'master_bedroom'
        p['rooms'][1]['room_type'] = 'guest_bedroom'
        out, report = rd.attach_doors(p, rd.extract_doors(front_door_image()))
        self.assertIs(out, p)
        self.assertEqual(report['front_door_attached_count'], 0)
        self.assertEqual(report['front_door_skipped_reasons'], {'front_room_not_found': 1})

    def test_front_door_without_exterior_wall_is_not_added(self):
        p = front_plan()
        p['rooms'] = [p['rooms'][0]] + [
            dict(room_id=str(i), room_type='guest_bedroom', bounds_m=bounds)
            for i, bounds in enumerate(([0, -4, 8, 0], [0, 4, 8, 8],
                                        [-4, 0, 0, 4], [8, 0, 12, 4]))]
        out, report = rd.attach_doors(p, rd.extract_doors(front_door_image()))
        self.assertIs(out, p)
        self.assertEqual(report['front_door_skipped_reasons'], {'front_no_exterior_wall': 1})

    def test_front_room_sample_takes_priority_over_larger_public_mask_overlap(self):
        image = front_door_image()
        p = front_plan()
        p['rooms'][0]['bounds_m'] = [0, 0, 2, 4]
        p['rooms'][1] = dict(room_id='dining', room_type='dining_room', bounds_m=[2, 0, 8, 4])
        out, _ = rd.attach_doors(p, rd.extract_doors(image))
        self.assertEqual(out['doors'][0]['room_ids'], ['z_living'])

    def test_front_door_falls_back_to_storage_when_no_public_room_exists(self):
        p = front_plan()
        p['rooms'][0]['room_type'] = 'storage'
        out, _ = rd.attach_doors(p, rd.extract_doors(front_door_image()))
        self.assertEqual(out['doors'][0]['room_types'], ['storage', 'exterior'])

    def test_nearest_front_fallback_reports_its_actual_match(self):
        p = front_plan()
        p['rooms'] = [dict(room_id='store', room_type='storage', bounds_m=[20, 0, 24, 4])]
        out, report = rd.attach_doors(p, rd.extract_doors(front_door_image()))
        self.assertEqual(out['doors'][0]['room_ids'], ['store'])
        self.assertEqual(report['matched_by_nearest_fallback'], 1)
        self.assertEqual(report['matched_by_instance_overlap'], 0)
        side = next(s for s in report['components'][0]['sides'] if s is not None)
        self.assertEqual(side['room_id'], 'store')
        self.assertEqual(side['match_method'], 'matched_by_nearest_fallback')

    def test_front_door_avoids_retained_window_with_required_gap(self):
        p = front_plan()
        p['rooms'] = p['rooms'][:1] + [
            dict(room_id=str(i), room_type='guest_bedroom', bounds_m=bounds)
            for i, bounds in enumerate(([0, -4, 8, 0], [-4, 0, 0, 4], [8, 0, 12, 4]))]
        p['windows'] = [dict(window_id='custom', room_id='z_living',
                             wall_orientation='H', wall_line_m=4.,
                             window_interval_m=[.2, 1.4], source='hand_authored')]
        out, _ = rd.attach_doors(p, rd.extract_doors(front_door_image()))
        front = out['doors'][0]
        self.assertEqual(front['wall_orientation'], 'H')
        self.assertEqual(front['wall_line_m'], 4.)
        self.assertEqual(front['door_interval_m'], [1.8, 2.8])
        from adaptive_shell import restore_authored_openings
        restored = restore_authored_openings(dict(p, doors=[], topology_adjacencies=[]), out)
        self.assertEqual(restored['doors'], out['doors'])

    def test_front_and_interior_categories_do_not_merge_when_touching(self):
        image = front_door_image()
        image[50:53, 22:30, 1] = 17
        components = rd.extract_doors(image)
        self.assertEqual(components.component_count, 2)
        self.assertEqual([c['door_category'] for c in components.components], [15, 17])

    def test_point_six_metre_clamp_is_already_supported_by_legacy(self):
        p = plan()
        p['rooms'][1]['bounds_m'][0] = 1.3
        components = rd.extract_doors(horizontal())
        components[0]['center_px'][0] = 23.0  # x=1.30m -> nearest legal centre x=1.90m
        out, report = rd.attach_doors(p, components)
        self.assertEqual(report['interior_snapped_attached_count'], 0)
        self.assertEqual(report['interior_direct_attached_count'], 1)
        self.assertEqual(report['interior_rescued_by_snap_count'], 0)
        self.assertEqual(report['interior_rescued_by_snap_reasons'], {})
        door = out['doors'][0]
        self.assertNotIn('snapped', door)
        self.assertNotIn('snap_distance_m', door)
        evidence = door['rplan_door_evidence']
        self.assertAlmostEqual(evidence['center_after_clamp_m'][0] -
                               evidence['center_projected_m'][0], .6, places=6)
        self.assertEqual(interior_positions(out['doors']), interior_positions(legacy_interior_doors(p, components)))
        self.assertGreaterEqual(door['door_interval_m'][0], 1.4)

    def test_legacy_clamp_is_preserved_even_beyond_new_snap_limit(self):
        p = plan()
        p['rooms'][1]['bounds_m'][0] = 3.3
        out, report = rd.attach_doors(p, rd.extract_doors(horizontal()))
        self.assertEqual(out['doors'][0]['door_interval_m'], [3.4, 4.4])
        self.assertNotIn('snapped', out['doors'][0])
        self.assertEqual(report['interior_direct_attached_count'], 1)
        self.assertEqual(report['interior_snapped_attached_count'], 0)
        self.assertEqual(report['interior_rescued_by_snap_count'], 0)
        self.assertEqual(report['skipped_reasons'], {})

    def test_only_centimetre_rounding_is_still_a_direct_attachment(self):
        components = rd.extract_doors(horizontal())
        components[0]['center_px'][0] = 43.45
        out, report = rd.attach_doors(plan(), components)
        self.assertNotIn('snapped', out['doors'][0])
        self.assertEqual(report['interior_direct_attached_count'], 1)

    def test_invalid_sides_are_skipped_and_reported(self):
        for reason in ('same_room_instance', 'missing_room_side'):
            a = horizontal()
            if reason == 'same_room_instance':
                a[53:90, 10:90, 2] = 1
            else:
                # First room is 13 pixels beyond the component edge.
                a[53:65, 10:90, 1:] = [16, 0, 255]
            with self.subTest(reason=reason):
                doors = rd.extract_doors(a)
                self.assertEqual(doors, [])
                _, report = rd.attach_doors(plan(), doors)
                self.assertEqual(report['component_count'], 1)
                self.assertEqual(report['skipped_reasons'], {reason: 1})
                detail = report['components'][0]
                self.assertEqual(detail['bounds_px'], [14, 50, 21, 52])
                self.assertEqual(detail['interval_px'], [14, 21])
                self.assertEqual(detail['result'], 'skipped')
                self.assertEqual(detail['skip_reason'], reason)
                self.assertEqual(detail['sides'][0]['category'], 0)

    def test_diagonal_components_are_not_merged_and_tie_is_vertical(self):
        a = np.zeros((256, 256, 4), dtype=np.uint8)
        a[:, :, 1] = 13
        a[20, 20, 1] = a[21, 21, 1] = 17
        doors = rd.extract_doors(a)
        _, report = rd.attach_doors(plan(), doors)
        self.assertEqual(report['component_count'], 2)
        self.assertEqual(report['skipped_reasons'], {'missing_room_side': 2})
        self.assertTrue(all(d['wall_orientation'] == 'V' for d in doors.skipped_components))


class DoorAttachment(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(rd, 'rplan_doors.py is not implemented yet')

    def test_legacy_door_with_large_normal_offset_keeps_position_and_no_snap_flag(self):
        p, components = plan(), rd.extract_doors(horizontal())
        components[0]['center_px'][1] = 251  # 20m off the wall, same tangent/sample rooms.
        expected = legacy_interior_doors(p, components)
        self.assertEqual(expected[0]['door_interval_m'], [.25, 1.25])
        out, report = rd.attach_doors(p, components, max_snap_m=0.)
        self.assertEqual(interior_positions(out['doors']), interior_positions(expected))
        self.assertNotIn('snapped', out['doors'][0])
        self.assertNotIn('snap_distance_m', out['doors'][0])
        self.assertEqual(report['interior_direct_attached_count'], 1)

    def test_projection_point_six_metres_outside_shared_segment_already_clamps(self):
        p, components = plan(), rd.extract_doors(horizontal())
        p['rooms'][1]['bounds_m'][0] = 1.3
        components[0]['center_px'][0] = 17.0  # x=.7, .6m outside shared segment [1.3,8].
        old = legacy_interior_doors(p, components)
        out, report = rd.attach_doors(p, components, max_snap_m=0.)
        self.assertEqual(interior_positions(out['doors']), interior_positions(old))
        self.assertEqual(out['doors'][0]['door_interval_m'], [1.4, 2.4])
        self.assertNotIn('snapped', out['doors'][0])
        self.assertEqual(report['interior_rescued_by_snap_count'], 0)

    def test_legacy_positions_are_preserved_across_both_axes_and_snap_limits(self):
        for orientation, image in [('H', horizontal()), ('V', vertical())]:
            p, components = plan(orientation), rd.extract_doors(image)
            tangent_axis = 0 if orientation == 'H' else 1
            for tangent in (-20., 0., .1, .5, .6, .75, .945, 7.4, 7.9, 30.):
                for normal in (-10., 4.1, 4.2, 10.):
                    center = [0., 0.]
                    center[tangent_axis], center[1 - tangent_axis] = tangent, normal
                    components[0]['center_px'] = [v / .1 + 10 for v in center]
                    old = legacy_interior_doors(p, components)
                    for limit in (0., .6, 1.5):
                        with self.subTest(orientation=orientation, tangent=tangent, normal=normal, limit=limit):
                            out, report = rd.attach_doors(p, components, max_snap_m=limit)
                            self.assertEqual(interior_positions(out.get('doors', [])), interior_positions(old))
                            self.assertTrue(old)
                            self.assertNotIn('snapped', out['doors'][0])
                            self.assertNotIn('snap_distance_m', out['doors'][0])

    def test_large_normal_offset_cannot_change_legacy_private_room_winner(self):
        p = plan()
        p['rooms'].append(dict(room_id='dining', room_type='dining_room', bounds_m=[8, 4.1, 12, 8]))
        small = copy.deepcopy(rd.extract_doors(horizontal())[0])
        large = copy.deepcopy(small)
        large.update(wall_orientation='V', pixel_count=50, center_px=[251, 65])
        large['sides'] = [dict(point_px=[89, 65], instance_id=2, category=1),
                          dict(point_px=[91, 65], instance_id=3, category=4)]
        old = legacy_interior_doors(p, [small, large])
        out, report = rd.attach_doors(p, [small, large])
        self.assertEqual(interior_positions(out['doors']), interior_positions(old))
        self.assertEqual(out['doors'][0]['room_ids'], ['a_bed', 'dining'])
        self.assertEqual(report['interior_rescued_by_snap_count'], 0)

    def test_near_end_is_preserved_and_native_record_is_complete(self):
        for orientation, a in [('H', horizontal()), ('V', vertical())]:
            with self.subTest(orientation=orientation):
                original = plan(orientation)
                before = copy.deepcopy(original)
                out, report = rd.attach_doors(original, rd.extract_doors(a))
                self.assertEqual(original, before)
                door = out['doors'][0]
                self.assertEqual(door['door_interval_m'], [0.25, 1.25])
                self.assertEqual(door['wall_line_m'], 4.1)
                self.assertEqual(door['wall_orientation'], orientation)
                self.assertEqual(door['door_id'], 'door__z_living__a_bed')
                self.assertEqual(door['room_ids'], ['z_living', 'a_bed'])
                self.assertEqual(door['room_types'], ['living_room', 'master_bedroom'])
                self.assertEqual(door['source'], 'rplan_png_interior_door')
                for key in ('door_height_m', 'opening_height_m', 'head_height_m'):
                    self.assertEqual(door[key], 2.4)
                self.assertEqual(door['sill_height_m'], 0.0)
                self.assertEqual(door['door_width_m'], 1.0)
                self.assertEqual(report['attached_count'], 1)
                self.assertEqual(report['component_count'], 1)
                self.assertEqual(report['skipped_reasons'], {})
                self.assertEqual(door['rplan_door_evidence']['pixel_count'], 24)

    def test_clamps_to_both_margins_and_keeps_exact_decimal_width(self):
        for x, expected in [(10, [0.1, 1.1]), (82, [6.9, 7.9])]:
            a = horizontal()
            a[50:53, 14:22, 1] = 16
            a[50:53, x:x + 8, 1] = 17
            out, _ = rd.attach_doors(plan(), rd.extract_doors(a))
            interval = out['doors'][0]['door_interval_m']
            self.assertEqual(interval, expected)
            self.assertEqual(Decimal(str(interval[1])) - Decimal(str(interval[0])), Decimal('1.00'))
            evidence = out['doors'][0]['rplan_door_evidence']
            self.assertNotEqual(evidence['center_projected_m'], evidence['center_after_clamp_m'])

    def test_skip_open_balcony_forbidden_and_missing_compatible_rooms(self):
        cases = [
            (0, 4, 'living_room', 'dining_room', 'open_room_pair'),
            (2, 4, 'kitchen', 'dining_room', 'open_room_pair'),
            (2, 0, 'kitchen', 'living_room', 'open_room_pair'),
            (0, 9, 'living_room', 'balcony', 'balcony_pair'),
            (2, 3, 'kitchen', 'bathroom', 'forbidden_room_pair'),
            (1, 3, 'master_bedroom', 'bathroom', 'forbidden_room_pair'),
            (1, 7, 'master_bedroom', 'guest_bedroom', 'forbidden_room_pair'),
            (0, 1, 'living_room', 'bathroom', 'room_not_found'),
        ]
        for ca, cb, ta, tb, reason in cases:
            a, p = horizontal(), plan()
            a[10:50, 10:90, 1], a[53:90, 10:90, 1] = ca, cb
            p['rooms'][0]['room_type'], p['rooms'][1]['room_type'] = ta, tb
            with self.subTest(types=(ta, tb)):
                out, report = rd.attach_doors(p, rd.extract_doors(a))
                self.assertEqual(out, p)
                self.assertEqual(report['attached_count'], 0)
                self.assertEqual(report['skipped_reasons'], {reason: 1})

    def test_geometry_rejections(self):
        for reason in ('no_shared_wall', 'shared_wall_too_short', 'orientation_mismatch', 'room_not_found'):
            p, doors = plan(), rd.extract_doors(horizontal())
            if reason == 'no_shared_wall':
                p['rooms'][1]['bounds_m'][1] = 4.3
            elif reason == 'shared_wall_too_short':
                for room in p['rooms']:
                    room['bounds_m'][2] = 1.19
            elif reason == 'orientation_mismatch':
                doors[0]['wall_orientation'] = 'V'
            else:
                doors[0]['sides'][0]['point_px'] = [200, 200]
                doors[0]['sides'][0]['instance_id'] = 99
            with self.subTest(reason=reason):
                out, report = rd.attach_doors(p, doors)
                self.assertEqual(out, p)
                self.assertEqual(report['skipped_reasons'], {reason: 1})
                self.assertEqual(report['interior_rescued_by_snap_count'], 0)
                self.assertEqual(report['interior_rescued_by_snap_reasons'], {})
                expected = {} if reason == 'room_not_found' else {reason: 1}
                self.assertEqual(report['interior_snap_unrescuable_reasons'], expected)

    def test_hallway_pairs_are_skipped_without_affecting_other_pairs(self):
        for room_index in (0, 1):
            for field, value in (('room_type', 'hallway'), ('room_id', 'hallway'),
                                 ('room_id', 'hallway_2')):
                for replace_existing in (False, True):
                    with self.subTest(room_index=room_index, field=field, value=value,
                                      replace_existing=replace_existing):
                        image, p = horizontal(), plan()
                        image[:, 110:190] = image[:, 10:90]
                        image[10:50, 110:190, 2] = 3
                        image[53:90, 110:190, 2] = 4
                        p['rooms'].extend([
                            dict(room_id='other_living', room_type='living_room',
                                 bounds_m=[10, 0, 18, 4.1]),
                            dict(room_id='other_bed', room_type='master_bedroom',
                                 bounds_m=[10, 4.1, 18, 8]),
                        ])
                        p['rooms'][room_index][field] = value
                        if field == 'room_type' and room_index == 1:
                            image[53:90, 10:90, 1] = 0
                        if replace_existing:
                            p['doors'] = [
                                dict(door_id='native_hallway', source=rd.GENERATED_DOOR_SOURCE,
                                     room_ids=[r['room_id'] for r in p['rooms'][:2]]),
                                dict(door_id='native_other', source=rd.GENERATED_DOOR_SOURCE,
                                     room_ids=['other_living', 'other_bed']),
                            ]
                        before = copy.deepcopy(p)
                        out, report = rd.attach_doors(
                            p, rd.extract_doors(image), replace_existing=replace_existing)
                        self.assertEqual(p, before)
                        self.assertEqual(report['component_count'], 2)
                        self.assertEqual(report['attached_count'], 1)
                        self.assertEqual(report['skipped_reasons'], {'hallway_pair': 1})
                        self.assertEqual(report['components'][0]['skip_reason'], 'hallway_pair')
                        self.assertEqual(report['components'][1]['result'], 'attached')
                        self.assertEqual(len(out['doors']), 1 + int(replace_existing))
                        self.assertEqual(out['doors'][-1]['room_ids'], ['other_living', 'other_bed'])
                        self.assertEqual(out['doors'][-1]['source'], 'rplan_png_interior_door')
                        if replace_existing:
                            self.assertEqual(out['doors'][0], before['doors'][0])

    def test_nearest_compatible_room_ignores_closer_incompatible_room(self):
        p = plan()
        p['rooms'][0]['bounds_m'][0] = p['rooms'][1]['bounds_m'][0] = 1.25
        p['rooms'].append(dict(room_id='closer_kitchen', room_type='kitchen',
                               bounds_m=[0, 0, 1.25, 8]))
        before = copy.deepcopy(p)
        out, report = rd.attach_doors(p, rd.extract_doors(horizontal()))
        self.assertEqual(p, before)
        self.assertEqual(report['attached_count'], 1)  # compatible rooms .55m away
        self.assertEqual(out['doors'][0]['door_interval_m'], [1.35, 2.35])
        detail = report['components'][0]
        self.assertEqual([s['category'] for s in detail['sides']], [0, 1])
        self.assertEqual([s['room_id'] for s in detail['sides']], ['z_living', 'a_bed'])
        for side in detail['sides']:
            self.assertAlmostEqual(side['distance_m'], .55)
        self.assertEqual(detail['result'], 'attached')
        self.assertEqual(detail['door_id'], out['doors'][0]['door_id'])

    def test_compatible_room_tolerance_is_point_six_metres(self):
        for left, count in [(1.3, 1), (1.3001, 0)]:
            p = plan()
            for room in p['rooms']:
                room['bounds_m'][0] = left
            with self.subTest(left=left):
                # Plain lists have no source instance masks: isolate sample tolerance.
                _, report = rd.attach_doors(p, list(rd.extract_doors(horizontal())))
                self.assertEqual(report['attached_count'], count)
                if not count:
                    self.assertEqual(report['skipped_reasons'], {'room_not_found': 1})
                    self.assertIsNone(report['components'][0]['sides'][0]['room_id'])
                    self.assertIsNone(report['components'][0]['sides'][0]['distance_m'])

    def test_largest_component_per_room_pair(self):
        a = horizontal()
        a[50:53, 60:70, 1] = 17
        out, report = rd.attach_doors(plan(), rd.extract_doors(a))
        self.assertEqual(len(out['doors']), 1)
        self.assertEqual(out['doors'][0]['door_interval_m'], [4.95, 5.95])
        self.assertEqual(report['component_count'], 2)
        self.assertEqual(report['skipped_reasons'], {'duplicate_room_pair': 1})
        self.assertEqual([c['result'] for c in report['components']], ['skipped', 'attached'])
        self.assertEqual(report['components'][0]['skip_reason'], 'duplicate_room_pair')

    def test_component_report_combines_extraction_and_attachment_in_scan_order(self):
        image = horizontal()
        image[20, 120:123, 1] = 17  # extraction rejection before the valid door
        image[50:53, 60:70, 1] = 17  # larger valid component wins
        _, report = rd.attach_doors(plan(), rd.extract_doors(image))
        self.assertEqual(report['component_count'], 3)
        self.assertEqual([c['component_index'] for c in report['components']], [0, 1, 2])
        self.assertEqual([c.get('skip_reason') for c in report['components']],
                         ['missing_room_side', 'duplicate_room_pair', None])
        self.assertEqual([c['interval_px'] for c in report['components']],
                         [[120, 122], [14, 21], [60, 69]])

    def test_component_report_cap_does_not_limit_selection_or_counts(self):
        component = rd.extract_doors(horizontal())[0]
        components = [dict(copy.deepcopy(component), pixel_count=i + 1) for i in range(55)]
        out, report = rd.attach_doors(plan(), components)
        self.assertEqual(report['component_count'], 55)
        self.assertEqual(report['attached_count'], 1)
        self.assertEqual(report['skipped_reasons'], {'duplicate_room_pair': 54})
        self.assertEqual(out['doors'][0]['rplan_door_evidence']['pixel_count'], 55)
        self.assertEqual(len(report['components']), 50)
        self.assertTrue(all(c['skip_reason'] == 'duplicate_room_pair' for c in report['components']))

    def test_repeated_component_reference_reports_each_occurrence(self):
        component = rd.extract_doors(horizontal())[0]
        _, report = rd.attach_doors(plan(), [component, component])
        self.assertEqual(report['attached_count'], 1)
        self.assertEqual(report['skipped_reasons'], {'duplicate_room_pair': 1})
        self.assertEqual([c['result'] for c in report['components']], ['attached', 'skipped'])
        self.assertEqual(report['components'][1]['skip_reason'], 'duplicate_room_pair')

    def test_replace_existing_only_replaces_generated_matching_pairs(self):
        p = plan()
        generated = dict(door_id='old', room_ids=['a_bed', 'z_living'],
                         source='circulation_graph_selected_v8', door_interval_m=[3.5, 4.5])
        entry = dict(door_id='entry', room_ids=['z_living'], source='v14_3_public_exterior_entry')
        unmatched = dict(generated, door_id='unmatched', room_ids=['z_living', 'other'])
        p['doors'] = [entry, generated, unmatched]
        before = copy.deepcopy(p)
        out, report = rd.attach_doors(p, rd.extract_doors(horizontal()))
        self.assertEqual(out, before)
        self.assertEqual(report['status'], 'existing_doors')
        out, report = rd.attach_doors(p, rd.extract_doors(horizontal()), replace_existing=True)
        self.assertEqual(p, before)
        self.assertEqual(report['attached_count'], 1)
        self.assertEqual(out['doors'][0], entry)
        self.assertEqual(out['doors'][2], unmatched)
        self.assertEqual(out['doors'][1]['source'], 'rplan_png_interior_door')
        self.assertEqual(out['doors'][1]['door_interval_m'], [.25, 1.25])
        self.assertEqual(out['doors'][1]['room_ids'], ['z_living', 'a_bed'])
        again, report = rd.attach_doors(out, rd.extract_doors(horizontal()), replace_existing=True)
        self.assertEqual(again, out)
        self.assertEqual(report['attached_count'], 0)

    def test_replace_existing_preserves_all_doors_when_no_component_attaches(self):
        p = plan()
        p['doors'] = [dict(room_ids=['z_living', 'a_bed'], source='circulation_graph_selected_v8')]
        components = rd.extract_doors(horizontal())
        components[0]['sides'][1]['point_px'] = [200, 200]
        components[0]['sides'][1]['instance_id'] = 99
        out, report = rd.attach_doors(p, components, replace_existing=True)
        self.assertEqual(out, p)
        self.assertEqual(report['attached_count'], 0)
        self.assertEqual(report['skipped_reasons'], {'room_not_found': 1})

    def test_replace_existing_never_adds_or_overrides_a_protected_pair(self):
        for protected in (False, True):
            p = plan()
            p['doors'] = [dict(room_ids=['z_living', 'other'], source='circulation_graph_selected_v8')]
            if protected:
                p['doors'].extend([
                    dict(room_ids=['z_living', 'a_bed'], source='circulation_graph_selected_v8'),
                    dict(room_ids=['a_bed', 'z_living'], source='hand_authored'),
                ])
            with self.subTest(protected=protected):
                out, report = rd.attach_doors(p, rd.extract_doors(horizontal()), replace_existing=True)
                self.assertEqual(out, p)
                self.assertEqual(report['attached_count'], 0)
                self.assertEqual(report['skipped_reasons'], {'not_replaceable_door_pair': 1})

    def test_non_native_pair_is_authored_and_reported(self):
        p = plan()
        # Bedroom touches living to its north and dining to its east. Native
        # circulation selects living; the PNG is authoritative about the pair.
        p['rooms'].append({'room_id': 'dining', 'room_type': 'dining_room', 'bounds_m': [8, 4.1, 11, 8]})
        doors = rd.extract_doors(horizontal())
        d = copy.deepcopy(doors[0])
        d.update(wall_orientation='V', center_px=[90, 65])
        d['sides'] = [dict(point_px=[89, 65], instance_id=2, category=1),
                      dict(point_px=[91, 65], instance_id=3, category=4)]
        out, report = rd.attach_doors(p, [d])
        self.assertEqual(out['doors'][0]['room_ids'], ['a_bed', 'dining'])
        self.assertEqual(report['differs_from_native'], 1)
        self.assertEqual(report['skipped_reasons'], {})

    def test_largest_valid_component_per_private_or_service_room(self):
        for room_type, category in [('master_bedroom', 1), ('guest_bedroom', 5),
                                    ('bedroom', 6), ('bedroom_3', 7),
                                    ('bathroom', 3), ('kitchen', 2)]:
            p = plan()
            p['rooms'][0]['room_type'] = 'storage'  # kitchen may have a door here
            p['rooms'][1]['room_type'] = room_type
            p['rooms'].append(dict(room_id='store', room_type='storage', bounds_m=[8, 4.1, 11, 8]))
            first = copy.deepcopy(rd.extract_doors(horizontal())[0])
            first['sides'][0]['category'] = 11
            first['sides'][1]['category'] = category
            second = copy.deepcopy(first)
            second.update(wall_orientation='V', center_px=[90, 65], pixel_count=50)
            second['sides'] = [dict(point_px=[89, 65], instance_id=2, category=category),
                               dict(point_px=[91, 65], instance_id=3, category=11)]
            for components in ([first, second], [second, first]):
                with self.subTest(room_type=room_type, pixels=[d['pixel_count'] for d in components]):
                    out, report = rd.attach_doors(p, components)
                    self.assertEqual([d['room_ids'] for d in out['doors']], [['a_bed', 'store']])
                    self.assertEqual(report['skipped_reasons'], {'duplicate_private_room': 1})

    def test_sample_miss_falls_back_to_actual_instance_pixels(self):
        for orientation, image in [('H', horizontal()), ('V', vertical())]:
            p = plan(orientation)
            axis = 0 if orientation == 'H' else 1
            for room in p['rooms']:
                room['bounds_m'][axis] = 1.31  # sample is .61m outside, mask overlaps
            # An incompatible rectangle covers even more mask pixels.
            p['rooms'].append(dict(room_id='wrong', room_type='storage', bounds_m=[0, 0, 8, 8]))
            out, report = rd.attach_doors(p, rd.extract_doors(image))
            self.assertEqual(out['doors'][0]['room_ids'], ['z_living', 'a_bed'])
            self.assertEqual(report['matched_by_sample'], 0)
            self.assertEqual(report['matched_by_instance_overlap'], 2)
            self.assertEqual([s['match_method'] for s in report['components'][0]['sides']],
                             ['matched_by_instance_overlap'] * 2)
            self.assertEqual(report['components'][0]['sides'][0]['room_id'], 'z_living')

    def test_instance_overlap_uses_mask_not_bounding_box_and_requires_ten_percent(self):
        image = horizontal()
        image[53:90, 30:90, 1:] = [13, 0, 255]
        image[53:90, 80:90, 1:] = [1, 2, 255]  # disconnected tail expands bbox only
        p = plan()
        p['rooms'][1]['bounds_m'] = [3, 4.1, 6, 8]
        _, report = rd.attach_doors(p, rd.extract_doors(image))
        self.assertEqual(report['skipped_reasons'], {'room_not_found': 1})
        image = horizontal()
        p = plan()
        p['rooms'][1]['bounds_m'] = [3, 4.1, 100, 8]
        _, report = rd.attach_doors(p, rd.extract_doors(image))
        self.assertEqual(report['skipped_reasons'], {'room_not_found': 1})

    def test_instance_overlap_chooses_largest_compatible_overlap_and_sample_wins(self):
        p = plan()
        p['rooms'][1]['bounds_m'] = [1.31, 4.1, 3, 8]
        p['rooms'].append(dict(room_id='larger_bed', room_type='guest_bedroom', bounds_m=[3, 4.1, 8, 8]))
        out, report = rd.attach_doors(p, rd.extract_doors(horizontal()))
        self.assertEqual(out['doors'][0]['room_ids'], ['z_living', 'larger_bed'])
        self.assertEqual(report['matched_by_sample'], 1)
        self.assertEqual(report['matched_by_instance_overlap'], 1)
        p['rooms'][1]['bounds_m'][0] = 0  # a valid sample takes priority over overlap
        out, report = rd.attach_doors(p, rd.extract_doors(horizontal()))
        self.assertEqual(out['doors'][0]['room_ids'], ['z_living', 'a_bed'])
        self.assertEqual(report['matched_by_sample'], 2)
        self.assertEqual(report['matched_by_instance_overlap'], 0)

    def test_instance_overlap_ten_percent_boundary_in_metres(self):
        image = horizontal()
        image[53:90, 10:90, 1:] = [13, 0, 255]
        image[53, 17, 1:] = [1, 2, 255]  # door-side sample, far from the retained rectangle
        image[60:70, 30:40, 1:] = [1, 2, 255]  # exactly 1m² at scale .1
        for width, count in [(10., 1), (10.01, 0)]:
            p = plan()
            p['rooms'][0]['bounds_m'] = [1.95, 0, 12, 4.95]
            p['rooms'][1]['bounds_m'] = [1.95, 4.95, 1.95 + width, 5.95]
            _, report = rd.attach_doors(p, rd.extract_doors(image))
            self.assertEqual(report['attached_count'], count)
            if not count:
                self.assertEqual(report['skipped_reasons'], {'room_not_found': 1})

    def test_all_compatible_room_families_and_custom_open_pairs(self):
        for category in (1, 5, 6, 7, 8):
            for room_type in ('master_bedroom', 'guest_bedroom', 'bedroom', 'bedroom_3'):
                a, p = horizontal(), plan()
                a[53:90, 10:90, 1] = category
                p['rooms'][1]['room_type'] = room_type
                _, report = rd.attach_doors(p, rd.extract_doors(a))
                self.assertEqual(report['attached_count'], 1)
        for category, room_type in [(0, 'hallway'), (4, 'living_room'), (10, 'dining_room'),
                                    (2, 'kitchen'), (3, 'bathroom')]:
            a, p = horizontal(), plan()
            a[53:90, 10:90, 1] = category
            p['rooms'][1]['room_type'] = room_type
            _, report = rd.attach_doors(p, rd.extract_doors(a))
            self.assertNotIn('incompatible_category', report['skipped_reasons'])
            self.assertEqual(report['attached_count'], int(room_type in ('bathroom', 'living_room')))
            if room_type == 'hallway':
                self.assertEqual(report['skipped_reasons'], {'hallway_pair': 1})
        p = plan()
        p['open_room_type_pairs'] = [['living_room', 'master_bedroom']]
        _, report = rd.attach_doors(p, rd.extract_doors(horizontal()))
        self.assertEqual(report['skipped_reasons'], {'open_room_pair': 1})

    def test_centimetre_grid_can_make_an_interval_or_wall_unusable(self):
        p = plan()
        for room in p['rooms']:
            room['bounds_m'][2] = 1.21
        _, report = rd.attach_doors(p, rd.extract_doors(horizontal()), margin_m=0.105)
        self.assertEqual(report['skipped_reasons'], {'no_centimetre_interval': 1})
        p = plan()
        p['rooms'][0]['bounds_m'][3] = p['rooms'][1]['bounds_m'][1] = 4.105
        _, report = rd.attach_doors(p, rd.extract_doors(horizontal()))
        self.assertEqual(report['skipped_reasons'], {'wall_line_not_centimetre': 1})

    def test_pair_selection_matches_actual_native_topology(self):
        native = native_topology()
        rng = random.Random(32)
        kinds = ['living_room', 'dining_room', 'kitchen', 'bathroom', 'master_bedroom',
                 'guest_bedroom', 'hallway', 'bedroom', 'balcony']
        for index in range(100):
            rooms = [dict(room_id=str(n), room_type=rng.choice(kinds),
                          bounds_m=[x * 4, y * 4, (x + 1) * 4, (y + 1) * 4])
                     for n, (x, y) in enumerate((x, y) for x in range(3) for y in range(3))]
            rng.shuffle(rooms)
            p = dict(rooms=rooms)
            expected = {frozenset(d['room_ids']) for d in native(copy.deepcopy(p))['doors']
                        if 'balcony' not in d['room_types']}
            with self.subTest(index=index):
                self.assertEqual(rd._native_door_pairs(p), expected)

    def test_real_openings_restore_on_actual_native_topology(self):
        import importlib.util
        source = Path(__file__).resolve().parents[2] / 'src/adaptive_shell.py'
        spec = importlib.util.spec_from_file_location('rplan_test_adaptive_shell', source)
        adaptive = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adaptive)
        native = native_topology()
        for orientation, image in [('H', horizontal()), ('V', vertical())]:
            authored, _ = rd.attach_doors(plan(orientation), rd.extract_doors(image))
            generated = native(plan(orientation))
            restored = adaptive.restore_authored_openings(generated, authored)
            self.assertEqual(restored['doors'], authored['doors'])

    def test_non_native_pair_replaces_actual_native_room_access(self):
        import importlib.util
        source = Path(__file__).resolve().parents[2] / 'src/adaptive_shell.py'
        spec = importlib.util.spec_from_file_location('rplan_test_adaptive_shell_035', source)
        adaptive = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adaptive)
        p = plan()
        p['rooms'].append(dict(room_id='dining', room_type='dining_room', bounds_m=[8, 4.1, 11, 8]))
        door = copy.deepcopy(rd.extract_doors(horizontal())[0])
        door.update(wall_orientation='V', center_px=[90, 65])
        door['sides'] = [dict(point_px=[89, 65], instance_id=2, category=1),
                         dict(point_px=[91, 65], instance_id=3, category=4)]
        authored, report = rd.attach_doors(p, [door])
        generated = native_topology()(copy.deepcopy(p))
        self.assertEqual([d['room_ids'] for d in generated['doors']], [['z_living', 'a_bed']])
        restored = adaptive.restore_authored_openings(generated, authored)
        self.assertEqual(restored['doors'], authored['doors'])
        old = next(a for a in restored['topology_adjacencies'] if 'z_living' in a['room_ids'])
        self.assertEqual(old['connection_kind'], 'solid_wall_replaced_by_authored_door')
        self.assertNotIn('door_interval_m', old)
        self.assertEqual(report['differs_from_native'], 1)


class DoorCLI(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(rd, 'rplan_doors.py is not implemented yet')

    def test_collapsing_duplicate_native_entries_preserves_unrelated_bytes(self):
        native = dict(door_id='native', source=rd.GENERATED_ENTRY_SOURCE, room_ids=['dining'])
        custom_raw = '{ "door_id":"custom", "source":"hand_authored", "value":1.2000 }'
        custom = json.loads(custom_raw)
        old = [native, custom, dict(native, door_id='duplicate')]
        raw = '{"doors":[\r\n  ' + json.dumps(native) + ',\r\n    ' + custom_raw + ',\r\n  ' + json.dumps(old[-1]) + '\r\n]}  '
        front = dict(native, door_id='front', source=rd.FRONT_DOOR_SOURCE)
        new = [front, custom]
        result, cursor = [], 0
        for start, end, replacement in rd._door_edits(raw, 0, old, new):
            result.extend((raw[cursor:start], replacement))
            cursor = end
        result.append(raw[cursor:])
        rendered = ''.join(result)
        self.assertEqual(json.loads(rendered)['doors'], new)
        self.assertIn(custom_raw, rendered)
        self.assertEqual(rendered.count('\r\n'), raw.count('\r\n'))
        self.assertTrue(rendered.endswith(']}  '))

    def test_existing_authored_entry_does_not_delete_unmodified_native_slots(self):
        front = dict(door_id='front', source=rd.FRONT_DOOR_SOURCE)
        native = dict(door_id='native', source=rd.GENERATED_ENTRY_SOURCE)
        old = [front, native, dict(native, door_id='duplicate')]
        raw = json.dumps({'doors': old}, indent=2)
        self.assertEqual(rd._door_edits(raw, 0, old, old), [])

    def test_front_door_is_written_when_appending_to_existing_real_doors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Image.fromarray(front_door_image()).save(root / '42.png')
            existing_raw = '{ "door_id":"existing", "source":"rplan_png_interior_door", "room_ids":["other","bed"], "value":1.2000 }'
            p = front_plan()
            raw = '{"plans":[' + json.dumps(p)[:-1] + ',"doors":[' + existing_raw + ']}],"tail":1.2300}'
            library = root / 'input.json'
            library.write_text(raw)
            results = []
            for workers in (1, 2):
                output, report = root / f'out{workers}.json', root / f'report{workers}.json'
                subprocess.run([sys.executable, '-B', str(Path(rd.__file__)),
                                '--library', str(library), '--png-dir', str(root), '--out', str(output),
                                '--report', str(report), '--workers', str(workers), '--replace-existing'],
                               check=True, capture_output=True)
                results.append((output.read_bytes(), json.loads(report.read_text())))
                doors = json.loads(output.read_text())['plans'][0]['doors']
                self.assertEqual(len(doors), 2)
                self.assertEqual(doors[-1]['source'], 'rplan_png_front_door')
                self.assertIn(existing_raw, output.read_text())
                self.assertTrue(output.read_text().endswith('],"tail":1.2300}'))
                row = results[-1][1]['plans'][0]
                self.assertEqual(row['real_door_count'], 2)
                self.assertEqual(row['real_door_ratio'], 1.0)
            self.assertEqual(results[0], results[1])

    def test_real_fixtures_keep_existing_doors_and_attach_front_door(self):
        root = Path(__file__).resolve().parents[3] / 'fixtures_rplan'
        if not (root / 'rplan_fixture_plans.json').exists():
            self.skipTest('task 006 fixtures are not packaged with this tree')
        plans = json.loads((root / 'rplan_fixture_plans.json').read_text())['plans']
        for p in plans:
            source_id = p['rplan_source_id']
            if source_id not in ('54386', '35289'):
                continue
            before = len([d for d in p.get('doors', []) if d.get('source', '').startswith('rplan_png_')])
            out, report = rd.attach_doors(p, rd.extract_doors(root / (source_id + '.png')),
                                         replace_existing=True)
            self.assertGreaterEqual(report['real_door_count'], before)
            front = next(d for d in out['doors'] if d['source'] == 'rplan_png_front_door')
            if source_id == '54386':
                self.assertEqual(front['room_ids'], ['living'])
                self.assertEqual(front['room_types'], ['living_room', 'exterior'])
                self.assertEqual(front['side'], 'W')
            print(f'RPLAN {source_id}: real doors {before} -> {report["real_door_count"]}')

    def test_real_fixture_interior_counts_and_positions_match_legacy(self):
        root = Path(__file__).resolve().parents[3] / 'fixtures_rplan'
        if not (root / 'rplan_fixture_plans.json').exists():
            self.skipTest('task 006 fixtures are not packaged with this tree')
        native = native_topology(include_entry=True)
        for original in json.loads((root / 'rplan_fixture_plans.json').read_text())['plans']:
            source_id = original['rplan_source_id']
            components = rd.extract_doors(root / (source_id + '.png'))
            fresh = {k: v for k, v in original.items() if k != 'doors'}
            generated = native(copy.deepcopy(fresh))
            for mode, p in [('stored', original), ('fresh', fresh), ('native', generated)]:
                with self.subTest(source_id=source_id, mode=mode):
                    old = legacy_interior_doors(p, components, replace_existing=True)
                    out, report = rd.attach_doors(p, components, replace_existing=True)
                    new = interior_positions(out.get('doors', []))
                    self.assertGreaterEqual(len(new), len(old))
                    for pair, position in interior_positions(old).items():
                        self.assertEqual(new[pair], position)
                    self.assertEqual(report['interior_rescued_by_snap_count'], 0)
                    self.assertEqual(report['interior_rescued_by_snap_reasons'], {})
                    print(f'RPLAN {source_id} {mode}: interior doors {len(old)} -> {len(new)}; rescued 0')

    def test_cli_reports_instance_fallback_in_serial_and_parallel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Image.fromarray(horizontal()).save(root / '42.png')
            p = plan()
            for room in p['rooms']:
                room['bounds_m'][0] = 1.31
            library = root / 'library.json'
            library.write_text(json.dumps({'plans': [p]}))
            results, reports = [], []
            for workers in (1, 2):
                output, report_path = root / f'out{workers}.json', root / f'report{workers}.json'
                subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('rplan_doors.py')),
                                '--library', str(library), '--png-dir', str(root), '--out', str(output),
                                '--report', str(report_path), '--workers', str(workers)], check=True,
                               capture_output=True, text=True)
                results.append(output.read_bytes())
                reports.append(json.loads(report_path.read_text()))
                self.assertEqual(reports[-1]['summary']['attached_count'], 1)
                self.assertEqual(reports[-1]['summary']['matched_by_sample'], 0)
                self.assertEqual(reports[-1]['summary']['matched_by_instance_overlap'], 2)
                self.assertEqual(reports[-1]['summary']['interior_direct_attached_count'], 1)
                self.assertEqual(reports[-1]['summary']['interior_snapped_attached_count'], 0)
                self.assertEqual(reports[-1]['summary']['interior_rescued_by_snap_count'], 0)
                self.assertEqual(reports[-1]['summary']['interior_rescued_by_snap_reasons'], {})
                self.assertEqual(reports[-1]['summary']['interior_snap_unrescuable_reasons'], {})
            self.assertEqual(results[0], results[1])
            self.assertEqual(reports[0], reports[1])

    def test_byte_preservation_legacy_missing_images_and_parallel_workers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Image.fromarray(horizontal()).save(root / '42.png')
            p = plan()
            legacy = {'plan_id': 'rplan_constrained_45966_scene_010_old', 'untouched': '旧库'}
            missing = dict(p, rplan_source_id='missing')
            no_origin = copy.deepcopy(p)
            del no_origin['rplan_conversion']['origin_px']
            authored = dict(p, doors=[{'door_id': 'existing'}])
            items = [p, legacy, missing, no_origin, authored]
            raw_plans = [json.dumps(item, ensure_ascii=True, separators=(', ', ' : ')) for item in items]
            original = ('{\r\n "metadata" : {"plans": [], "float":1.2300,"unicode":"门"},\r\n'
                        ' "plans" : [\r\n' + ',\r\n'.join(raw_plans) + '\r\n], "tail" : "[{}]"\r\n}\r\n').encode()
            library = root / 'input.json'
            library.write_bytes(original)
            outputs = []
            for workers in (1, 2):
                output, report = root / f'out{workers}.json', root / f'report{workers}.json'
                subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('rplan_doors.py')),
                                '--library', str(library), '--png-dir', str(root), '--out', str(output),
                                '--report', str(report), '--workers', str(workers)], check=True,
                               capture_output=True, text=True)
                outputs.append(output.read_bytes())
                loaded = json.loads(outputs[-1])
                doors = loaded['plans'][0].pop('doors')
                self.assertEqual(loaded['plans'], items)
                # Removing exactly the added member recovers every original byte.
                addition = (',"doors":' + json.dumps(doors, ensure_ascii=False, separators=(',', ':'))).encode()
                self.assertEqual(outputs[-1].replace(addition, b'', 1), original)
                report_data = json.loads(report.read_text())
                rows = report_data['plans']
                self.assertEqual([r['status'] for r in rows],
                                 ['attached', 'missing_source_id', 'missing_png', 'missing_conversion', 'existing_doors'])
                self.assertEqual(report_data['summary']['matched_by_sample'], 2)
                self.assertEqual(report_data['summary']['matched_by_instance_overlap'], 0)
                self.assertEqual(report_data['summary']['differs_from_native'], 0)
            self.assertEqual(outputs[0], outputs[1])
            self.assertEqual(library.read_bytes(), original)

    def test_replace_existing_cli_preserves_other_door_bytes_and_parallel_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Image.fromarray(horizontal()).save(root / '42.png')
            no_door_image = horizontal()
            no_door_image[50:53, 14:22, 1] = 16
            Image.fromarray(no_door_image).save(root / '43.png')
            old_raw = ('{ "door_id":"midpoint", "room_ids" : ["a_bed", "z_living"], '
                       '"source":"circulation_graph_selected_v8", "door_interval_m":[3.5000,4.5000] }')
            entry_raw = ('{ "source" : "v14_3_public_exterior_entry", "room_ids":["z_living"], '
                         '"label":"\\u5165\\u6237", "width":1.0000 }')
            unmatched_raw = ('{ "room_ids":["z_living","other"], '
                             '"source":"circulation_graph_selected_v8", "unchanged":1.2000 }')
            p = plan()
            p['metadata'] = {'doors': [], 'braces': '}{[]'}
            p_raw = json.dumps(p, ensure_ascii=True, indent=2)[:-1]
            p_raw += ',"d\\u006fors" : [\r\n' + entry_raw + ',\r\n' + old_raw + ',\r\n' + unmatched_raw + '\r\n]}'
            no_match = dict(p, rplan_source_id='43', doors=[json.loads(old_raw)])
            protected = dict(p, doors=[json.loads(entry_raw)])
            empty = dict(p, doors=[])
            original = (b'\xef\xbb\xbf' + ('{\r\n"plans":[' + p_raw + ',\r\n' +
                        ',\r\n'.join(json.dumps(item) for item in [no_match, protected, empty]) +
                        '],"tail":1.2300}\r\n').encode())
            library = root / 'library.json'
            library.write_bytes(original)
            results, reports = [], []
            for workers in (1, 2):
                output, report_path = root / f'out{workers}.json', root / f'report{workers}.json'
                subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('rplan_doors.py')),
                                '--library', str(library), '--png-dir', str(root), '--out', str(output),
                                '--report', str(report_path), '--workers', str(workers), '--replace-existing'],
                               check=True, capture_output=True, text=True)
                results.append(output.read_bytes())
                reports.append(json.loads(report_path.read_text()))
                loaded = json.loads(results[-1])['plans']
                new_door = loaded[0]['doors'][1]
                self.assertEqual(new_door['source'], 'rplan_png_interior_door')
                self.assertEqual(new_door['door_interval_m'], [.25, 1.25])
                self.assertEqual(loaded[0]['doors'][0], json.loads(entry_raw))
                self.assertEqual(loaded[0]['doors'][2], json.loads(unmatched_raw))
                self.assertEqual(loaded[1:], [no_match, protected, empty])
                new_raw = json.dumps(new_door, ensure_ascii=False, separators=(',', ':')).encode()
                self.assertEqual(results[-1].replace(new_raw, old_raw.encode(), 1), original)
                self.assertEqual([row['status'] for row in reports[-1]['plans']],
                                 ['attached', 'no_doors_attached', 'existing_doors', 'existing_doors'])
                self.assertEqual(reports[-1]['plans'][0]['components'][0]['result'], 'attached')
            self.assertEqual(results[0], results[1])
            self.assertEqual(reports[0], reports[1])
            self.assertEqual(library.read_bytes(), original)

    def test_array_extraction_does_not_import_pillow(self):
        import builtins
        real_import = builtins.__import__

        def without_pillow(name, *args, **kwargs):
            if name == 'PIL' or name.startswith('PIL.'):
                raise AssertionError('Pillow imported for an array')
            return real_import(name, *args, **kwargs)

        with patch('builtins.__import__', side_effect=without_pillow):
            self.assertEqual(len(rd.extract_doors(horizontal())), 1)


if __name__ == '__main__':
    unittest.main()
