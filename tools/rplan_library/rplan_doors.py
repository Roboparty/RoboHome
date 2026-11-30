#!/usr/bin/env python3
"""Attach original RPLAN front and interior doors to a {"plans": [...]} library.

Only new ``doors`` members or opted-in generated door objects are changed;
all other JSON bytes are retained.
NumPy is required. Pillow is imported only when extract_doors reads a PNG.
"""
import argparse
import json
import math
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np


# Default DOOR_HEIGHT_M in
# src/engine/source/scripts/internal/scene_generation/
# rhg_task_contract_generate_v16_1p_procedural_pure.py (line 571).
# Deliberately do not import the generator or read environment overrides.
DOOR_HEIGHT_M = 2.4
DOOR_WIDTH_M = 1.0
ROOM_TOLERANCE_M = 0.6
GENERATED_DOOR_SOURCE = 'circulation_graph_selected_v8'
GENERATED_ENTRY_SOURCE = 'v14_3_public_exterior_entry'
FRONT_DOOR_SOURCE = 'rplan_png_front_door'
MAX_SNAP_M = 1.5
MIN_OPENING_GAP_M = 0.4  # Matches the native window_rules opening gap.
MAX_REPORT_COMPONENTS = 50
MAX_SAMPLE_PX = 12
EPS = 1e-6
SNAP_UNRESCUABLE_REASONS = frozenset((
    'no_shared_wall', 'orientation_mismatch', 'shared_wall_too_short',
    'no_centimetre_interval', 'wall_line_not_centimetre'))

# Mirrors the generator's default circulation policy, including its literal
# PRIVATE_TYPES (further bedrooms emitted by convert_rplan use guest_bedroom).
PUBLIC_TYPES = {'living_room', 'dining_room'}
PRIVATE_TYPES = {'master_bedroom', 'guest_bedroom'}
SERVICE_TYPES = {'kitchen', 'bathroom'}
OPEN_TYPE_PAIRS = {frozenset(p) for p in (
    ('living_room', 'dining_room'), ('kitchen', 'dining_room'),
    ('kitchen', 'living_room'), ('balcony', 'master_bedroom'),
    ('balcony', 'guest_bedroom'), ('balcony', 'living_room'))}
FORBIDDEN_TYPE_PAIRS = {frozenset(p) for p in (
    ('kitchen', 'bathroom'), ('master_bedroom', 'guest_bedroom'),
    ('bathroom', 'master_bedroom'), ('bathroom', 'guest_bedroom'))}


class DoorComponents(list):
    """Valid component dicts; extraction rejects remain available for reporting.

    This is a normal list (including for JSON serialization). Pass it directly
    to attach_doors to retain component_count and skipped_reasons metadata.
    Pixel intervals/bounds are inclusive pixel-centre coordinates, x=column,
    y=row; sides are ordered negative normal then positive normal.
    """

    def __init__(self):
        super().__init__()
        self.component_count = 0
        self.front_component_count = 0
        self.interior_component_count = 0
        self.skipped_reasons = Counter()
        self.skipped_components = []
        self.components = []  # All components, including rejects, in scan order.
        self.instance_pixels = {}  # Instance -> Nx2 source pixel centres; never serialized.


def _sample_side(image, orientation, tangent, edge, sign):
    # Start immediately outside the component's normal extent; traverse at most
    # 12 pixels of wall/door/background to the first labelled room pixel.
    for distance in range(1, MAX_SAMPLE_PX + 1):
        normal = edge + sign * distance
        x, y = (tangent, normal) if orientation == 'H' else (normal, tangent)
        if not (0 <= y < image.shape[0] and 0 <= x < image.shape[1]):
            break
        category, instance = int(image[y, x, 1]), int(image[y, x, 2])
        if 0 <= category <= 11 and instance > 0:
            return dict(point_px=[x, y], instance_id=instance, category=category)
    return None


def extract_doors(png_path) -> list[dict]:
    """Extract category-17 interior and category-15 front-door components.

    Rooms use channels 1/2, never RGB colours. Interior components without two
    distinct room instances are omitted; front-door components need one room
    side. Rejected components remain available on the returned DoorComponents.
    No flip or half-pixel offset is applied to source coordinates.
    """
    if isinstance(png_path, np.ndarray):
        image = np.asarray(png_path)
    else:
        from PIL import Image
        with Image.open(png_path) as png:
            image = np.array(png)
    if image.ndim != 3 or image.shape[2] != 4:
        raise ValueError('RPLAN input must be an H x W x 4 RGBA array')
    mask = np.isin(image[:, :, 1], (15, 17))
    visited = np.zeros(mask.shape, dtype=bool)
    result = DoorComponents()
    height, width = mask.shape
    for sy, sx in zip(*np.nonzero(mask)):
        if visited[sy, sx]:
            continue
        stack = [(int(sx), int(sy))]
        door_category = int(image[sy, sx, 1])
        visited[sy, sx] = True
        xs, ys = [], []
        while stack:
            x, y = stack.pop()
            xs.append(x)
            ys.append(y)
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if (0 <= nx < width and 0 <= ny < height and
                        image[ny, nx, 1] == door_category and not visited[ny, nx]):
                    visited[ny, nx] = True
                    stack.append((nx, ny))
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        orientation = 'H' if x1 - x0 > y1 - y0 else 'V'
        lo, hi, n0, n1 = (x0, x1, y0, y1) if orientation == 'H' else (y0, y1, x0, x1)
        tangent = (lo + hi) // 2
        sides = [_sample_side(image, orientation, tangent, n0, -1),
                 _sample_side(image, orientation, tangent, n1, 1)]
        component = dict(door_category=door_category,
                         wall_orientation=orientation, interval_px=[lo, hi],
                         wall_line_px=(n0 + n1) / 2, bounds_px=[x0, y0, x1, y1],
                         center_px=[(x0 + x1) / 2, (y0 + y1) / 2],
                         pixel_count=len(xs), sides=sides)
        result.component_count += 1
        if door_category == 15:
            result.front_component_count += 1
            room_sides = [s for s in sides if s is not None]
            reason = 'front_room_not_found' if not room_sides else None
        else:
            result.interior_component_count += 1
            reason = ('missing_room_side' if any(s is None for s in sides) else
                      'same_room_instance' if sides[0]['instance_id'] == sides[1]['instance_id'] else None)
        if reason:
            result.skipped_reasons[reason] += 1
            component['skip_reason'] = reason
            result.skipped_components.append(component)
        else:
            result.append(component)
        result.components.append(component)
    # Retain the actual masks only for instances bordering valid doors. Keeping
    # these off component dicts avoids bloating JSON evidence and reports.
    for instance in {s['instance_id'] for c in result for s in c['sides'] if s is not None}:
        ys, xs = np.nonzero((image[:, :, 2] == instance) & (image[:, :, 1] <= 11))
        result.instance_pixels[instance] = np.column_stack((xs, ys))
    return result


def _compatible(category, room_type):
    if category in {1, 5, 6, 7, 8}:
        return (room_type in PRIVATE_TYPES or room_type == 'bedroom' or
                room_type.startswith('bedroom_'))
    if category in {0, 4, 10}:
        return room_type in PUBLIC_TYPES or room_type == 'hallway'
    return room_type == {2: 'kitchen', 3: 'bathroom', 9: 'balcony', 11: 'storage'}.get(category)


def _conversion(plan):
    try:
        conversion = plan['rplan_conversion']
        origin = [float(v) for v in conversion['origin_px']]
        scale = float(conversion['scale_m_per_px'])
        if len(origin) == 2 and scale > 0 and all(math.isfinite(v) for v in origin + [scale]):
            return origin, scale
    except (KeyError, TypeError, ValueError):
        pass
    return None


def _point_m(point, conversion):
    origin, scale = conversion
    return [(float(v) - o) * scale for v, o in zip(point, origin)]


def _nearest_room(point, rooms, category):
    x, y = point

    def distance(room):
        x0, y0, x1, y1 = room['bounds_m']
        outside = math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1))
        # Prefer the closest centre only when rectangle distances tie.
        return outside, math.hypot(x - (x0 + x1) / 2, y - (y0 + y1) / 2)

    nearest = min((r for r in rooms if _compatible(category, r['room_type'])),
                  key=distance, default=None)
    if nearest is not None:
        outside = distance(nearest)[0]
        if outside <= ROOM_TOLERANCE_M + EPS:
            return nearest, outside
    return None, None


def _match_room(side, rooms, conversion, instance_pixels):
    room, distance = _nearest_room(_point_m(side['point_px'], conversion), rooms, side['category'])
    if room is not None:
        return room, distance, 'matched_by_sample'
    pixels = instance_pixels.get(side['instance_id'])
    if pixels is None or not len(pixels):
        return None, None, None
    origin, scale = conversion
    points = (pixels - np.asarray(origin)) * scale
    half = scale / 2
    best, best_area = None, 0.
    for candidate in rooms:
        if not _compatible(side['category'], candidate['room_type']):
            continue
        x0, y0, x1, y1 = candidate['bounds_m']
        # Intersect each pixel cell with the rectangle, including fractional
        # boundary cells. A mask bounding box would fill concavities/holes.
        widths = np.maximum(0, np.minimum(points[:, 0] + half, x1) - np.maximum(points[:, 0] - half, x0))
        heights = np.maximum(0, np.minimum(points[:, 1] + half, y1) - np.maximum(points[:, 1] - half, y0))
        area = float(np.sum(widths * heights))
        if area > best_area and area + EPS >= .1 * (x1 - x0) * (y1 - y0):
            best, best_area = candidate, area
    return best, None, 'matched_by_instance_overlap' if best is not None else None


def _private_or_service(room_type):
    return (room_type in PRIVATE_TYPES | SERVICE_TYPES or room_type == 'bedroom' or
            room_type.startswith('bedroom_'))


def _wall(a, b, gap_limit=EPS):
    """Same edge-pair order and overlap/gap ranking as add_plan_topology."""
    ax0, ay0, ax1, ay1 = a['bounds_m']
    bx0, by0, bx1, by1 = b['bounds_m']
    candidates = []
    for orientation, edges, lo, hi in (
            ('V', ((ax1, bx0), (bx1, ax0)), max(ay0, by0), min(ay1, by1)),
            ('H', ((ay1, by0), (by1, ay0)), max(ax0, bx0), min(ax1, bx1))):
        for edge_a, edge_b in edges:
            gap = abs(edge_a - edge_b)
            if gap <= gap_limit and hi > lo:
                candidates.append((orientation, (edge_a + edge_b) / 2, lo, hi, hi - lo, gap))
    return min(candidates, key=lambda c: (-c[4], c[5]), default=None)


def _subtract_interval(spans, cut):
    result = []
    for lo, hi in spans:
        a, b = max(lo, cut[0]), min(hi, cut[1])
        if a >= b:
            result.append((lo, hi))
            continue
        if lo < a:
            result.append((lo, a))
        if b < hi:
            result.append((b, hi))
    return result


def _exterior_edges(plan, room):
    """Return free rectangle edges, split where another room owns the wall."""
    x0, y0, x1, y1 = [float(v) for v in room['bounds_m']]
    edges = [
        ('H', y0, x0, x1, 'S'), ('H', y1, x0, x1, 'N'),
        ('V', x0, y0, y1, 'W'), ('V', x1, y0, y1, 'E'),
    ]
    result = []
    for orientation, line, lo, hi, side in edges:
        spans = [(lo, hi)]
        axis = 1 if orientation == 'H' else 0
        tangent = 1 - axis
        for other in plan.get('rooms', []):
            if other.get('room_id') == room.get('room_id'):
                continue
            bounds = other['bounds_m']
            touches = (bounds[axis] - .1 <= line < bounds[axis + 2] - EPS
                       if side in ('N', 'E') else
                       bounds[axis] + EPS < line <= bounds[axis + 2] + .1)
            if touches:
                spans = _subtract_interval(spans, (bounds[tangent], bounds[tangent + 2]))
            wall = _wall(room, other, gap_limit=0.58)
            if wall is not None and wall[0] == orientation and abs(wall[1] - line) <= 0.58 + EPS:
                spans = _subtract_interval(spans, (wall[2], wall[3]))
        for adj in plan.get('topology_adjacencies', []):
            if room.get('room_id') not in adj.get('room_ids', []):
                continue
            if (adj.get('wall_orientation') == orientation and
                    abs(float(adj.get('wall_line_m', 0.0)) - line) <= 0.29 + EPS):
                spans = _subtract_interval(spans, adj.get('overlap_interval_m', (0.0, 0.0)))
        for span_lo, span_hi in spans:
            if span_hi > span_lo + EPS:
                result.append((orientation, line, span_lo, span_hi, side))
    return result


def _is_bedroom(room_type):
    return room_type in PRIVATE_TYPES or room_type == 'bedroom' or room_type.startswith('bedroom_')


def _front_room_allowed(room):
    room_type = room.get('room_type', '')
    return not _is_bedroom(room_type) and room_type != 'bathroom'


def _front_room_priority(room):
    room_type = room.get('room_type', '')
    room_id = str(room.get('room_id', ''))
    return 0 if room_type in PUBLIC_TYPES or room_type == 'hallway' or room_id.startswith('hallway') else 1


def _instance_overlap(room, instance_pixels, conversion):
    pixels = instance_pixels
    if pixels is None or not len(pixels):
        return 0.0
    origin, scale = conversion
    points = (pixels - np.asarray(origin)) * scale
    half = scale / 2
    x0, y0, x1, y1 = room['bounds_m']
    widths = np.maximum(0, np.minimum(points[:, 0] + half, x1) - np.maximum(points[:, 0] - half, x0))
    heights = np.maximum(0, np.minimum(points[:, 1] + half, y1) - np.maximum(points[:, 1] - half, y0))
    return float(np.sum(widths * heights))


def _front_room(plan, component, conversion, instance_pixels, margin_m):
    room_side = next((side for side in component.get('sides', []) if side is not None), None)
    if room_side is None:
        return None, None, 'front_room_not_found'
    point = _point_m(room_side['point_px'], conversion)
    pixels = instance_pixels.get(room_side['instance_id'])
    candidates = []
    for index, room in enumerate(plan.get('rooms', [])):
        if not _front_room_allowed(room):
            continue
        x0, y0, x1, y1 = room['bounds_m']
        outside = math.hypot(max(x0 - point[0], 0, point[0] - x1),
                             max(y0 - point[1], 0, point[1] - y1))
        overlap = _instance_overlap(room, pixels, conversion)
        compatible = _compatible(room_side['category'], room['room_type'])
        sample_matches = compatible and outside <= ROOM_TOLERANCE_M + EPS
        overlap_matches = overlap + EPS >= .1 * (x1 - x0) * (y1 - y0)
        # A public rectangle must have evidence that it borders this source
        # room. Otherwise use the closest eligible non-public fallback.
        if _front_room_priority(room) == 0 and not (sample_matches or overlap_matches):
            continue
        candidates.append((
            _front_room_priority(room),
            0 if sample_matches else 1,
            outside if sample_matches or _front_room_priority(room) else -overlap,
            math.hypot(point[0] - (x0 + x1) / 2, point[1] - (y0 + y1) / 2),
            index, room,
        ))
    has_exterior = False
    for candidate in sorted(candidates, key=lambda item: item[:-1]):
        room = candidate[-1]
        has_exterior = has_exterior or bool(_exterior_edges(plan, room))
        if _front_placement(plan, room, _point_m(component['center_px'], conversion), margin_m):
            x0, y0, x1, y1 = room['bounds_m']
            method = ('matched_by_sample' if candidate[1] == 0 else
                      'matched_by_instance_overlap' if _instance_overlap(room, pixels, conversion) + EPS >=
                      .1 * (x1 - x0) * (y1 - y0) else 'matched_by_nearest_fallback')
            return room, method, None
    reason = ('front_room_not_found' if not candidates else
              'front_no_legal_exterior_wall' if has_exterior else 'front_no_exterior_wall')
    return None, None, reason


def _front_placement(plan, room, center, margin_m):
    candidates = []
    for orientation, line, lo, hi, side in _exterior_edges(plan, room):
        if abs(line - round(line, 2)) > EPS:
            continue
        spans = [(lo + margin_m, hi - margin_m)] if hi - lo >= 2 * margin_m else []
        for opening in plan.get('windows', []) + plan.get('doors', []):
            if opening.get('source') == GENERATED_ENTRY_SOURCE:
                continue
            if (opening.get('wall_orientation') != orientation or
                    abs(float(opening.get('wall_line_m', 0.0)) - line) > EPS):
                continue
            interval = opening.get('window_interval_m', opening.get('door_interval_m'))
            if interval:
                spans = _subtract_interval(spans, (interval[0] - MIN_OPENING_GAP_M,
                                                    interval[1] + MIN_OPENING_GAP_M))
        for lo, hi in spans:
            first = math.ceil(lo * 100 - EPS)
            last = math.floor((hi - DOOR_WIDTH_M) * 100 + EPS)
            if first > last:
                continue
            tangent_axis = 0 if orientation == 'H' else 1
            normal_axis = 1 - tangent_axis
            tangent = center[tangent_axis]
            normal_distance = abs(center[normal_axis] - line)
            start = min(max(round((tangent - DOOR_WIDTH_M / 2) * 100), first), last)
            final_tangent = start / 100 + DOOR_WIDTH_M / 2
            distance = math.hypot(final_tangent - tangent, normal_distance)
            candidates.append((distance, orientation, line, lo, hi, side, final_tangent))
    if not candidates:
        return None
    return min(candidates, key=lambda item: (item[0], item[1], item[2], item[3]))


def _native_door_pairs(plan):
    """Lightweight default-policy mirror of door_score/choose_door_adjacencies
    and add_plan_topology's forced-access pass (generator lines 4161–4353).

    No generator import, geometry mutation, or windows. Native adjacency allows
    a .58m gap; attachment separately requires coincident edges. Balcony choices
    must participate in selection (they can affect the forced-access pass),
    even though no balcony pair is returned for attachment.
    """
    rooms = plan.get('rooms', [])
    open_pairs = OPEN_TYPE_PAIRS | {frozenset(p) for p in plan.get('open_room_type_pairs', [])}
    adjs, by_room = [], defaultdict(list)
    for i, a in enumerate(rooms):
        for j in range(i + 1, len(rooms)):
            b = rooms[j]
            wall = _wall(a, b, gap_limit=0.58)
            if wall is None or wall[4] < 0.75:
                continue
            pair = frozenset((a['room_type'], b['room_type']))
            rec = dict(indices=(i, j), length=round(wall[4], 3),
                       interval=[round(wall[2], 3), round(wall[3], 3)],
                       opened=pair in open_pairs, suppressed=False)
            adjs.append(rec)

    def is_balcony(rec):
        return any(rooms[i]['room_type'] == 'balcony' or rooms[i]['room_id'] == 'balcony' for i in rec['indices'])

    # select_primary_balcony_openings_v16_21p: one compliant wide opening per
    # balcony, longest first, public access preferred on ties. Suppressed pairs
    # remain unavailable to all subsequent door selection.
    balcony_candidates = defaultdict(list)
    for rec in adjs:
        if not rec['opened'] or not is_balcony(rec):
            continue
        lo, hi = rec['interval']
        if hi - lo + EPS < 1.9:
            rec.update(opened=False, suppressed=True)
            continue
        balcony_id = next((rooms[i]['room_id'] for i in rec['indices']
                           if rooms[i]['room_type'] == 'balcony' or rooms[i]['room_id'] == 'balcony'), 'balcony')
        width = round(round(hi - 0.45, 3) - round(lo + 0.45, 3), 3)
        public = int(any(rooms[i]['room_type'] in PUBLIC_TYPES for i in rec['indices']))
        balcony_candidates[balcony_id].append((width, public, rec))
    primary = {id(max(candidates, key=lambda c: c[:2])[2]) for candidates in balcony_candidates.values()}
    for rec in adjs:
        if rec['opened'] and is_balcony(rec) and id(rec) not in primary:
            rec.update(opened=False, suppressed=True)
        pair = frozenset(rooms[i]['room_type'] for i in rec['indices'])
        if not rec['opened'] and not rec['suppressed'] and pair not in FORBIDDEN_TYPE_PAIRS:
            for i in rec['indices']:
                by_room[i].append(rec)

    def other_type(rec, index):
        i, j = rec['indices']
        return rooms[j if i == index else i]['room_type']

    def score(rec, index):
        rt, ot = rooms[index]['room_type'], other_type(rec, index)
        if rt in PRIVATE_TYPES:
            bonus = {'living_room': 100, 'dining_room': 65}.get(ot, -100)
        elif rt == 'bathroom':
            bonus = {'living_room': 95, 'dining_room': 55}.get(ot, -120)
        elif rt == 'kitchen':
            bonus = 80 if ot in PUBLIC_TYPES else -120
        elif rt == 'balcony':
            bonus = 70 if ot in PRIVATE_TYPES or ot == 'living_room' else 45 if ot == 'dining_room' else -60
        else:
            bonus = -10
        return rec['length'] + bonus - (35 if rec['length'] < 1.25 else 0)

    selected = set()
    for index, room in enumerate(rooms):
        rt = room['room_type']
        if rt in PUBLIC_TYPES or rt == 'balcony':
            continue
        if rt == 'kitchen' and any(rec['opened'] and index in rec['indices'] and other_type(rec, index) in PUBLIC_TYPES for rec in adjs):
            continue
        best = max(by_room[index], key=lambda rec: score(rec, index), default=None)
        if best is not None and score(best, index) > 0:
            selected.add(best['indices'])
    counts = Counter(i for pair in selected for i in pair)
    for index, room in enumerate(rooms):
        if room['room_type'] != 'balcony':
            continue
        for rec in sorted(by_room[index], key=lambda rec: score(rec, index), reverse=True):
            i, j = rec['indices']
            other = j if i == index else i
            if score(rec, index) > 0 and (other_type(rec, index) in PUBLIC_TYPES or counts[other] == 0):
                selected.add((i, j))
                counts.update((i, j))
                break
    for index, room in enumerate(rooms):
        if room['room_type'] in PUBLIC_TYPES or room['room_type'] == 'balcony' or any(index in p for p in selected):
            continue

        def forced_score(rec):
            ot = other_type(rec, index)
            return rec['length'] + (200 if ot in PUBLIC_TYPES else -60 if ot in SERVICE_TYPES else -90 if ot in PRIVATE_TYPES else 0)

        best = max(by_room[index], key=forced_score, default=None)
        if best is not None:
            selected.add(best['indices'])
    return {frozenset(rooms[i]['room_id'] for i in rec['indices']) for rec in adjs
            if rec['indices'] in selected and not is_balcony(rec)
            and rec['interval'][1] - rec['interval'][0] + EPS >= DOOR_WIDTH_M}


def _door_counts(report, plan):
    doors = plan.get('doors', [])
    report['door_count'] = len(doors)
    report['real_door_count'] = sum(
        d.get('source') in (FRONT_DOOR_SOURCE, 'rplan_png_interior_door') for d in doors)
    report['real_door_ratio'] = round(report['real_door_count'] / max(len(doors), 1), 6)


def _report(plan, doors_px=()):
    conversion = _conversion(plan)
    components = []
    for index, component in enumerate(getattr(doors_px, 'components', doors_px)):
        if index >= MAX_REPORT_COMPONENTS:
            break
        sides = []
        for side in component['sides']:
            if side is None:
                sides.append(None)
                continue
            room, distance, method = (_match_room(side, plan.get('rooms', []), conversion,
                                                  getattr(doors_px, 'instance_pixels', {}))
                                      if conversion else (None, None, None))
            sides.append(dict(side, room_id=room['room_id'] if room else None,
                              room_type=room['room_type'] if room else None, distance_m=distance,
                              match_method=method))
        components.append(dict(component, component_index=index, sides=sides,
                               result='skipped', skip_reason=component.get('skip_reason', 'not_processed')))
    report = dict(plan_id=plan.get('plan_id'), rplan_source_id=plan.get('rplan_source_id'),
                component_count=getattr(doors_px, 'component_count', len(doors_px)),
                front_component_count=sum(c.get('door_category') == 15
                                          for c in getattr(doors_px, 'components', doors_px)),
                interior_component_count=sum(c.get('door_category', 17) == 17
                                             for c in getattr(doors_px, 'components', doors_px)),
                attached_count=0, differs_from_native=0, matched_by_sample=0,
                matched_by_instance_overlap=0, matched_by_nearest_fallback=0,
                skipped_reasons=dict(getattr(doors_px, 'skipped_reasons', {})),
                front_door_attached_count=0, front_door_skipped_reasons={},
                interior_direct_attached_count=0, interior_snapped_attached_count=0,
                interior_rescued_by_snap_count=0, interior_rescued_by_snap_reasons={},
                interior_snap_unrescuable_reasons={},
                interior_skipped_reasons={}, real_door_count=0, real_door_ratio=0.0,
                components=components)
    _door_counts(report, plan)
    return report


def _replaceable_pairs(plan):
    generated, protected = set(), set()
    for door in plan.get('doors', []):
        pair = frozenset(door.get('room_ids', []))
        (generated if door.get('source') == GENERATED_DOOR_SOURCE else protected).add(pair)
    return {pair for pair in generated - protected if len(pair) == 2}


def attach_doors(plan, doors_px, *, margin_m=0.1, replace_existing=False,
                 max_snap_m=MAX_SNAP_M):
    """Attach original interior and front doors to a converted plan.

    Interior placement retains the legacy unbounded projection/clamp. Its
    geometric rejects cannot be repaired by along-wall translation: no shared
    wall, wrong orientation, or no legal fixed-width centimetre interval.
    max_snap_m is retained for API compatibility and never limits legacy doors.
    """
    if not math.isfinite(margin_m) or margin_m < 0:
        raise ValueError('margin_m must be finite and non-negative')
    if not math.isfinite(max_snap_m) or max_snap_m < 0:
        raise ValueError('max_snap_m must be finite and non-negative')
    report = _report(plan, doors_px)
    replaceable = _replaceable_pairs(plan) if replace_existing and 'doors' in plan else set()
    # Preserve the historical no-op semantics for plans with an existing door
    # list unless the caller explicitly opts into replacement/addition.
    if 'doors' in plan and not replace_existing:
        report['status'] = 'existing_doors'
    conversion = _conversion(plan)
    if 'status' not in report and conversion is None:
        report['status'] = 'missing_conversion'
    if 'status' in report:
        for detail in report['components']:
            if detail['skip_reason'] == 'not_processed':
                detail['skip_reason'] = report['status']
        return plan, report

    skipped = Counter(report['skipped_reasons'])
    front_skipped = Counter()
    interior_skipped = Counter()
    snap_unrescuable = Counter()
    all_components = getattr(doors_px, 'components', doors_px)
    for component in all_components:
        if component.get('skip_reason'):
            (front_skipped if component.get('door_category') == 15 else interior_skipped)[component['skip_reason']] += 1
    details = defaultdict(deque)
    for component, detail in zip(all_components, report['components']):
        details[id(component)].append(detail)

    def reject(reason, detail, is_front=False):
        skipped[reason] += 1
        (front_skipped if is_front else interior_skipped)[reason] += 1
        if not is_front and reason in SNAP_UNRESCUABLE_REASONS:
            snap_unrescuable[reason] += 1
        if detail is not None:
            detail.update(result='skipped', skip_reason=reason)
            detail.pop('door_id', None)

    rooms = plan.get('rooms', [])
    order = {r['room_id']: i for i, r in enumerate(rooms)}
    open_pairs = OPEN_TYPE_PAIRS | {frozenset(p) for p in plan.get('open_room_type_pairs', [])}
    selected_pairs = _native_door_pairs(plan)
    instance_pixels = getattr(doors_px, 'instance_pixels', {})
    interior_candidates, front_candidates = [], []
    for component in doors_px:
        occurrences = details.get(id(component))
        detail = occurrences.popleft() if occurrences else None
        is_front = component.get('door_category') == 15
        if is_front:
            if any(d.get('source') != GENERATED_ENTRY_SOURCE and
                   (d.get('exterior') or 'exterior' in d.get('room_types', []) or
                    d.get('source') == FRONT_DOOR_SOURCE)
                   for d in plan.get('doors', [])):
                reject('existing_authored_entry', detail, True)
                continue
            room, method, reason = _front_room(plan, component, conversion, instance_pixels,
                                                max(.1, margin_m))
            if room is None:
                reject(reason or 'front_room_not_found', detail, True)
                continue
            if method is not None:
                report[method] += 1
            if detail is not None:
                for sample in detail['sides']:
                    if sample is None:
                        continue
                    point = _point_m(sample['point_px'], conversion)
                    x0, y0, x1, y1 = room['bounds_m']
                    distance = math.hypot(max(x0 - point[0], 0, point[0] - x1),
                                          max(y0 - point[1], 0, point[1] - y1))
                    sample.update(room_id=room['room_id'], room_type=room['room_type'],
                                  distance_m=distance, match_method=method)
            center = _point_m(component['center_px'], conversion)
            placement = _front_placement(plan, room, center, max(.1, margin_m))
            if placement is None:
                reject('front_no_legal_exterior_wall', detail, True)
                continue
            distance, orientation, line, lo, hi, side, final_tangent = placement
            rounded_line = round(line, 2)
            if abs(line - rounded_line) > EPS:
                reject('front_wall_line_not_centimetre', detail, True)
                continue
            first = math.ceil(lo * 100 - EPS)
            last = math.floor((hi - DOOR_WIDTH_M) * 100 + EPS)
            if first > last:
                reject('front_no_centimetre_interval', detail, True)
                continue
            start_cm = min(max(round((final_tangent - DOOR_WIDTH_M / 2) * 100), first), last)
            interval = [start_cm / 100, (start_cm + int(round(DOOR_WIDTH_M * 100))) / 100]
            actual_tangent = (start_cm + DOOR_WIDTH_M * 50) / 100
            projected = [center[0], line] if orientation == 'H' else [line, center[1]]
            final = [actual_tangent, line] if orientation == 'H' else [line, actual_tangent]
            evidence = {k: component[k] for k in ('interval_px', 'wall_line_px', 'bounds_px', 'pixel_count', 'center_px', 'sides')}
            evidence.update(center_before_projection_m=center, center_projected_m=projected,
                            center_after_clamp_m=final)
            door = dict(door_id='door__entry__' + room['room_id'], room_ids=[room['room_id']],
                        room_types=[room['room_type'], 'exterior'], exterior=True, side=side,
                        wall_orientation=orientation, wall_line_m=rounded_line,
                        door_interval_m=interval, door_width_m=DOOR_WIDTH_M,
                        door_height_m=DOOR_HEIGHT_M, opening_height_m=DOOR_HEIGHT_M,
                        head_height_m=DOOR_HEIGHT_M, sill_height_m=0.0,
                        source=FRONT_DOOR_SOURCE,
                        source_center_offset_m=round(math.dist(center, final), 3),
                        rplan_door_evidence=evidence)
            front_candidates.append((room['room_id'], door, detail))
            continue

        matches = [_match_room(s, rooms, conversion, instance_pixels)
                   for s in component['sides']]
        for _, _, method in matches:
            if method is not None:
                report[method] += 1
        matched = [m[0] for m in matches]
        if any(r is None for r in matched):
            reject('room_not_found', detail)
            continue
        a, b = sorted(matched, key=lambda r: order[r['room_id']])
        pair = frozenset((a['room_type'], b['room_type']))
        key = (a['room_id'], b['room_id'])
        reason = ('hallway_pair' if any(r['room_type'] == 'hallway' or
                                        r['room_id'].startswith('hallway') for r in (a, b)) else
                  'same_plan_room' if a['room_id'] == b['room_id'] else
                  'balcony_pair' if 'balcony' in pair else
                  'open_room_pair' if pair in open_pairs else
                  'forbidden_room_pair' if pair in FORBIDDEN_TYPE_PAIRS else None)
        if reason:
            reject(reason, detail)
            continue
        if 'doors' in plan and frozenset(key) not in replaceable:
            reject('not_replaceable_door_pair', detail)
            continue
        wall = _wall(a, b)
        if wall is None:
            reject('no_shared_wall', detail)
            continue
        orientation, line, lo, hi, length, _ = wall
        if orientation != component['wall_orientation']:
            reject('orientation_mismatch', detail)
            continue
        if length + EPS < DOOR_WIDTH_M + 2 * margin_m:
            reject('shared_wall_too_short', detail)
            continue
        first = math.ceil((lo + margin_m) * 100 - EPS)
        last = math.floor((hi - margin_m - DOOR_WIDTH_M) * 100 + EPS)
        if first > last:
            reject('no_centimetre_interval', detail)
            continue
        center = _point_m(component['center_px'], conversion)
        tangent = center[0 if orientation == 'H' else 1]
        # Keep the legacy arithmetic and candidate set exactly. Clamping was
        # already supported at any offset; it is not a newly rescued snap.
        start_cm = min(max(round((tangent - 0.5) * 100), first), last)
        interval = [start_cm / 100, (start_cm + 100) / 100]
        final_tangent = (start_cm + 50) / 100
        projected = [tangent, line] if orientation == 'H' else [line, tangent]
        final = [final_tangent, line] if orientation == 'H' else [line, final_tangent]
        rounded_line = round(line, 2)
        if abs(line - rounded_line) > EPS:
            reject('wall_line_not_centimetre', detail)
            continue
        evidence = {k: component[k] for k in ('interval_px', 'wall_line_px', 'bounds_px', 'pixel_count', 'center_px', 'sides')}
        evidence.update(center_before_projection_m=center, center_projected_m=projected,
                        center_after_clamp_m=final)
        door = dict(door_id='door__%s__%s' % key, room_ids=list(key),
                    room_types=[a['room_type'], b['room_type']], wall_orientation=orientation,
                    wall_line_m=rounded_line, door_interval_m=interval, door_width_m=DOOR_WIDTH_M,
                    door_height_m=DOOR_HEIGHT_M, opening_height_m=DOOR_HEIGHT_M,
                    head_height_m=DOOR_HEIGHT_M, sill_height_m=0.0,
                    source='rplan_png_interior_door', rplan_door_evidence=evidence)
        interior_candidates.append((key, door, detail))

    chosen, occupied = {}, set()
    for room_id, door, detail in sorted(front_candidates, key=lambda c: -c[1]['rplan_door_evidence']['pixel_count']):
        key = ('__front__', room_id)
        if any(k[0] == '__front__' for k in chosen):
            reject('duplicate_front_door', detail, True)
            continue
        chosen[key] = door
        if detail is not None:
            detail.update(result='attached', door_id=door['door_id'])
            detail.pop('skip_reason', None)

    for key, door, detail in sorted(interior_candidates,
                                    key=lambda c: -c[1]['rplan_door_evidence']['pixel_count']):
        private_ids = {rid for rid, rt in zip(key, door['room_types']) if _private_or_service(rt)}
        if key in chosen:
            reject('duplicate_room_pair', detail)
            continue
        if private_ids & occupied:
            reject('duplicate_private_room', detail)
            continue
        chosen[key] = door
        occupied.update(private_ids)
        if detail is not None:
            detail.update(result='attached', door_id=door['door_id'])
            detail.pop('skip_reason', None)
        report['interior_direct_attached_count'] += 1

    report['front_door_attached_count'] = sum(1 for key in chosen if key[0] == '__front__')
    report['front_door_skipped_reasons'] = dict(sorted(front_skipped.items()))
    report['interior_skipped_reasons'] = dict(sorted(interior_skipped.items()))
    report['interior_snap_unrescuable_reasons'] = dict(sorted(snap_unrescuable.items()))
    report['attached_count'] = len(chosen)
    report['skipped_reasons'] = dict(sorted(skipped.items()))
    report['differs_from_native'] = sum(
        frozenset(key) not in selected_pairs for key in chosen if key[0] != '__front__')

    if chosen:
        if 'doors' not in plan:
            doors = [chosen[key] for key in sorted(
                chosen, key=lambda key: (0 if key[0] == '__front__' else 1,
                                         order.get(key[0], -1), order[key[-1]]))]
        else:
            by_pair = {frozenset(key): door for key, door in chosen.items() if key[0] != '__front__'}
            front = next((door for key, door in chosen.items() if key[0] == '__front__'), None)
            doors, replaced_entry = [], False
            for old in plan['doors']:
                if front is not None and old.get('source') == GENERATED_ENTRY_SOURCE:
                    if not replaced_entry:
                        doors.append(front)
                        replaced_entry = True
                    continue
                pair = frozenset(old.get('room_ids', []))
                doors.append(by_pair.get(pair, old) if old.get('source') == GENERATED_DOOR_SOURCE else old)
            if front is not None and not replaced_entry:
                doors.append(front)
        output = dict(plan, doors=doors)
    else:
        output = plan
    _door_counts(report, output)
    report['status'] = ('attached' if chosen else
                        'existing_doors' if 'doors' in plan and not replaceable else
                        'no_doors_attached')
    return output, report


def _process_plan(args):
    plan, png_dir, replace_existing, max_snap_m = args
    report = _report(plan)
    if 'doors' in plan and not replace_existing:
        report['status'] = 'existing_doors'
    elif plan.get('rplan_source_id') is None or str(plan['rplan_source_id']) == '':
        report['status'] = 'missing_source_id'
    else:
        source_id = str(plan['rplan_source_id'])
        # A source ID is a filename stem, never a relative/absolute path.
        if '/' in source_id or '\\' in source_id or source_id in {'.', '..'}:
            report['status'] = 'invalid_source_id'
        elif not (Path(png_dir) / (source_id + '.png')).is_file():
            report['status'] = 'missing_png'
        elif _conversion(plan) is None:
            report['status'] = 'missing_conversion'
        else:
            try:
                components = extract_doors(Path(png_dir) / (source_id + '.png'))
            except (OSError, ValueError) as exc:
                report.update(status='invalid_png', error=str(exc))
            else:
                out, report = attach_doors(plan, components, replace_existing=replace_existing,
                                           max_snap_m=max_snap_m)
                return out.get('doors'), report
    return None, report


def _skip_space(text, position):
    while position < len(text) and text[position] in ' \r\n\t':
        position += 1
    return position


def _plan_entries(text):
    """Read top-level plans and their start/closing-brace offsets without re-encoding.

    raw_decode handles quoted braces/escaped keys/nested metadata. Decode each
    plan once, retaining only its dict and offsets, not extra copies
    of the complete library. Validate the rest of the document as well.
    """
    decoder = json.JSONDecoder()
    position = _skip_space(text, 0)
    if text[position:position + 1] != '{':
        raise ValueError('library must be a JSON object with a plans array')
    position += 1
    entries, seen, first_field = [], set(), True
    while True:
        position = _skip_space(text, position)
        if text[position:position + 1] == '}':
            position += 1
            break
        if not first_field:
            if text[position:position + 1] != ',':
                raise ValueError('expected comma between library fields')
            position = _skip_space(text, position + 1)
        key, position = decoder.raw_decode(text, position)
        if not isinstance(key, str) or key in seen:
            raise ValueError('library fields must have unique string keys')
        seen.add(key)
        position = _skip_space(text, position)
        if text[position:position + 1] != ':':
            raise ValueError('expected colon after library key')
        position = _skip_space(text, position + 1)
        if key != 'plans':
            _, position = decoder.raw_decode(text, position)
        else:
            if text[position:position + 1] != '[':
                raise ValueError('plans must be an array')
            position = _skip_space(text, position + 1)
            first_plan = True
            while text[position:position + 1] != ']':
                if not first_plan:
                    if text[position:position + 1] != ',':
                        raise ValueError('expected comma between plans')
                    position = _skip_space(text, position + 1)
                plan, end = decoder.raw_decode(text, position)
                if not isinstance(plan, dict):
                    raise ValueError('every plan must be an object')
                entries.append((plan, position, end - 1))
                position = _skip_space(text, end)
                first_plan = False
            position += 1
        first_field = False
    if 'plans' not in seen or _skip_space(text, position) != len(text):
        raise ValueError('missing plans or trailing JSON data')
    return entries


def _door_spans(text, plan_start):
    """Locate existing door objects, leaving all surrounding JSON bytes intact."""
    decoder = json.JSONDecoder()
    position = _skip_space(text, plan_start + 1)
    spans, array_start, array_end = [], None, None
    while text[position:position + 1] != '}':
        key, position = decoder.raw_decode(text, position)
        position = _skip_space(text, position)
        position = _skip_space(text, position + 1)  # colon
        if key == 'doors':
            array_start = position
            position = _skip_space(text, position + 1)  # opening bracket
            spans = []
            while text[position:position + 1] != ']':
                _, end = decoder.raw_decode(text, position)
                spans.append((position, end))
                position = _skip_space(text, end)
                if text[position:position + 1] == ',':
                    position = _skip_space(text, position + 1)
            array_end = position
            position += 1
        else:
            _, position = decoder.raw_decode(text, position)
        position = _skip_space(text, position)
        if text[position:position + 1] == ',':
            position = _skip_space(text, position + 1)
    return spans, array_start, array_end


def _door_edits(text, plan_start, old_doors, new_doors):
    spans, array_start, array_end = _door_spans(text, plan_start)
    encode = lambda door: json.dumps(door, ensure_ascii=False, separators=(',', ':'))
    native_entries = [i for i, d in enumerate(old_doors) if d.get('source') == GENERATED_ENTRY_SOURCE]
    replaced_entry = (any(d.get('source') == FRONT_DOOR_SOURCE for d in new_doors) and
                      not any(d.get('source') == GENERATED_ENTRY_SOURCE for d in new_doors))
    removed = set(native_entries[1:]) if replaced_entry else set()
    retained = [(old, span) for i, (old, span) in enumerate(zip(old_doors, spans)) if i not in removed]
    edits = [(start, end, encode(new)) for (old, (start, end)), new in zip(retained, new_doors) if old != new]
    # Remove only duplicate native objects and their comma, retaining even the
    # whitespace surrounding unaffected authored objects.
    for index in sorted(removed):
        start, end = spans[index]
        comma = text.index(',', spans[index - 1][1], start)
        edits.extend([(comma, comma + 1, ''), (start, end, '')])
    if len(new_doors) > len(retained):
        position = retained[-1][1][1] if retained else array_start + 1
        addition = (',' if retained else '') + ','.join(map(encode, new_doors[len(retained):]))
        edits.append((position, position, addition))
    return sorted(edits)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library', required=True, type=Path)
    parser.add_argument('--png-dir', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--replace-existing', action='store_true',
                        help='replace matched circulation_graph_selected_v8 doors and attach/replace native entry')
    parser.add_argument('--max-snap-m', type=float, default=MAX_SNAP_M,
                        help='reserved limit for new snap rescues; never limits legacy projection/clamp (default: 1.5)')
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error('--workers must be positive')
    if not math.isfinite(args.max_snap_m) or args.max_snap_m < 0:
        parser.error('--max-snap-m must be finite and non-negative')
    if args.report and args.report.resolve() in {args.library.resolve(), args.out.resolve()}:
        parser.error('--report must differ from --library and --out')
    raw = args.library.read_bytes()
    bom = b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b''
    text = raw[len(bom):].decode('utf-8')
    entries = _plan_entries(text)
    jobs = ((plan, str(args.png_dir), args.replace_existing, args.max_snap_m)
            for plan, _, _ in entries)
    pool = ProcessPoolExecutor(max_workers=args.workers) if args.workers > 1 else None
    results = pool.map(_process_plan, jobs, chunksize=16) if pool else map(_process_plan, jobs)
    reports, statuses, skipped = [], Counter(), Counter()
    try:
        # Write in original order for reproducibility and avoid copying a large
        # library for each individual insertion.
        chunks, cursor = [bom], 0
        for (plan, start, position), (doors, report) in zip(entries, results):
            if report['attached_count']:
                if 'doors' in plan:
                    for door_start, door_end, replacement in _door_edits(text, start, plan['doors'], doors):
                        chunks.append(text[cursor:door_start].encode('utf-8'))
                        chunks.append(replacement.encode('utf-8'))
                        cursor = door_end
                else:
                    chunks.append(text[cursor:position].encode('utf-8'))
                    addition = ',"doors":' + json.dumps(doors, ensure_ascii=False, separators=(',', ':'))
                    chunks.append(addition.encode('utf-8'))
                    cursor = position
            reports.append(report)
            statuses[report['status']] += 1
            skipped.update(report['skipped_reasons'])
        chunks.append(text[cursor:].encode('utf-8'))
    finally:
        if pool:
            pool.shutdown()
    # All jobs must finish before touching output, including --out == --library.
    with args.out.open('wb') as output:
        for chunk in chunks:
            output.write(chunk)
    front_failures = Counter()
    interior_failures = Counter()
    snap_rescued = Counter()
    snap_unrescuable = Counter()
    for report in reports:
        front_failures.update(report['front_door_skipped_reasons'])
        interior_failures.update(report['interior_skipped_reasons'])
        snap_rescued.update(report['interior_rescued_by_snap_reasons'])
        snap_unrescuable.update(report['interior_snap_unrescuable_reasons'])
    summary = dict(plan_count=len(entries), component_count=sum(r['component_count'] for r in reports),
                   attached_count=sum(r['attached_count'] for r in reports),
                   front_door_attached_count=sum(r['front_door_attached_count'] for r in reports),
                   front_door_failure_reasons=dict(sorted(front_failures.items())),
                   interior_direct_attached_count=sum(r['interior_direct_attached_count'] for r in reports),
                   interior_snapped_attached_count=sum(r['interior_snapped_attached_count'] for r in reports),
                   interior_rescued_by_snap_count=sum(r['interior_rescued_by_snap_count'] for r in reports),
                   interior_rescued_by_snap_reasons=dict(sorted(snap_rescued.items())),
                   interior_snap_unrescuable_reasons=dict(sorted(snap_unrescuable.items())),
                   interior_skipped_reasons=dict(sorted(interior_failures.items())),
                   differs_from_native=sum(r['differs_from_native'] for r in reports),
                   matched_by_sample=sum(r['matched_by_sample'] for r in reports),
                   matched_by_instance_overlap=sum(r['matched_by_instance_overlap'] for r in reports),
                   matched_by_nearest_fallback=sum(r['matched_by_nearest_fallback'] for r in reports),
                   statuses=dict(sorted(statuses.items())), skipped_reasons=dict(sorted(skipped.items())))
    summary['real_door_ratio'] = round(
        sum(r['real_door_count'] for r in reports) /
        max(sum(r['door_count'] for r in reports), 1), 6)
    summary['real_door_count'] = sum(r['real_door_count'] for r in reports)
    if args.report:
        args.report.write_text(json.dumps(dict(summary=summary, plans=reports), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
