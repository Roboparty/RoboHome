"""Room-level layout rules (content, circulation, tidiness, proportions) and whole-home rules.

Added to layout_conventions_audit.RULES at call time (layout_conventions_audit.audit imports this module lazily).
Standard: 房间布局与外观审计标准 (F = failure, W = warning). Pure geometry on the saved manifest; no rendering.
"""
import math

from shapely.geometry import Point
from shapely.ops import unary_union

import layout_conventions_audit as base

ROOM_DEFAULTS = dict(
    path_min_m=0.60, path_main_m=0.80, path_min_by_class=dict(bathroom=0.45), path_main_by_class=dict(bathroom=0.60), entry_probe_m=0.45, target_probe_m=0.30, adjacency_overlap_m=0.8, adjacency_gap_m=0.6, door_reach_m=0.25, target_slack_m=0.05,
    occupancy_warn=dict(bedroom=.45, living=.40, dining=.45, kitchen=.50, bathroom=.55), occupancy_fail_extra=.15,
    balance_warn_ratio=.35, wardrobe_max_long_ratio=.50, bed_max_short_ratio=.60,
    yaw_tolerance_deg=3., sliver_gap_min_m=.01, sliver_gap_max_m=.10, back_sliver_min_m=.05,
    media_console_wall_warn_m=.30, media_console_wall_fail_m=.60, tv_facing_warn_dot=.5,
    balcony_table_max_m=.80, balcony_chairs_max=2,
    min_items=dict(bedroom=2, living=3, dining=2, kitchen=2, bathroom=2),
)

ROOM_CLASSES = (('bedroom', 'bedroom'), ('living', 'living'), ('dining', 'dining'), ('kitchen', 'kitchen'),
                ('bath', 'bathroom'), ('balcony', 'balcony'))
SANITARY = {'toilet', 'shower', 'bathroom_sink'}
COOKING = {'stove', 'kitchen_counter', 'kitchen_sink', 'refrigerator'}
CONTENT = dict(
    bedroom=dict(required={'bed'}, forbidden=SANITARY | COOKING | {'dining_table', 'sofa', 'coffee_table'}),
    living=dict(required={'sofa', 'coffee_table', 'television'}, forbidden=SANITARY | COOKING | {'bed'}),
    dining=dict(required={'dining_table'}, forbidden=SANITARY | {'bed', 'sofa', 'stove'}),
    kitchen=dict(required=set(), forbidden=SANITARY | {'bed', 'sofa', 'wardrobe', 'dining_table'}),
    bathroom=dict(required=set(), forbidden=COOKING | {'bed', 'sofa', 'wardrobe', 'dining_table', 'dining_chair'}),
    balcony=dict(required=set(), forbidden=SANITARY | COOKING | {'bed', 'wardrobe', 'sofa'}),
)
OPEN_CLASSES = {'living', 'dining', 'kitchen'}   # rooms of the public zone are open to each other; a balcony opens onto any neighbour
NOT_FURNITURE = {'rug', 'carpet', 'lamp', 'plant'}
CHAIRS = {'dining_chair', 'desk_chair', 'chair'}
BIG = {'wardrobe', 'kitchen_counter', 'refrigerator', 'media_console', 'bookcase', 'cabinet', 'bed', 'sofa', 'desk'}
REACHABLE = {'wardrobe', 'kitchen_counter', 'stove', 'refrigerator', 'toilet', 'bathroom_sink', 'shower', 'desk'}
BACK_ON_WALL = {'wardrobe', 'kitchen_counter', 'toilet', 'bathroom_sink'}


def room_class(scene, room_id):
    rtype = scene.rooms.get(room_id, {}).get('room_type', '') or ''
    for key, cls in ROOM_CLASSES:
        if key in rtype:
            return cls
    return None


def floor_items(scene, room_id, include_small=True):
    out = []
    for e in scene.entities:
        if e['room_id'] != room_id or e.get('base_z_m', 0) > 0.05 or e.get('role') in ('rug', 'carpet'):
            continue
        if not include_small and e.get('role') in NOT_FURNITURE | CHAIRS:
            continue
        out.append(e)
    return out


def inner_dims(scene, room_id):
    b = scene.inner(room_id).bounds
    return sorted((b[2] - b[0], b[3] - b[1]))


# ------------------------------------------------------------------------------------------------ 1. content
def rule_room_content(scene):
    out, c = [], scene.cfg
    for rid in scene.rooms:
        cls = room_class(scene, rid)
        if cls is None:
            continue
        spec = CONTENT[cls]
        items = [e for e in scene.entities if e['room_id'] == rid]
        kinds = [base._kind(scene, e) for e in items]
        for need in sorted(spec['required']):
            if need not in kinds:
                out.append(base._finding('room_content_required', None, 'fail', '%s %s has no %s' % (cls, rid, need),
                                         room_id=rid, missing=need))
        if cls == 'dining' and 'dining_table' in kinds and kinds.count('dining_chair') < 2:
            out.append(base._finding('room_content_required', None, 'fail', 'dining room %s has fewer than two chairs' % rid,
                                     room_id=rid, missing='dining_chair>=2'))
        for e, kind in zip(items, kinds):
            if kind in spec['forbidden']:
                out.append(base._finding('room_content_forbidden', e, 'fail', '%s does not belong in a %s' % (kind, cls),
                                         kind=kind, room_class=cls))
            if cls == 'balcony' and kind == 'dining_table' and max(e['dimensions_m'][:2]) > balcony_table_limit(scene,e):
                out.append(base._finding('room_content_forbidden', e, 'fail',
                                         'a %.2f m dining table on a balcony (limit %.2f m)' % (max(e['dimensions_m'][:2]), balcony_table_limit(scene,e)),
                                         kind='large_table_on_balcony', size_m=max(e['dimensions_m'][:2]),
                                          limit_m=balcony_table_limit(scene,e), function=e.get('furnishing_function')))
        if cls == 'balcony' and kinds.count('dining_chair') > c['balcony_chairs_max']:
            out.append(base._finding('room_content_forbidden', None, 'warn', 'balcony %s has %d chairs' % (rid, kinds.count('dining_chair')),
                                     room_id=rid, chairs=kinds.count('dining_chair')))
        minimum = c['min_items'].get(cls)
        furniture = [k for e, k in zip(items, kinds) if e.get('role') not in NOT_FURNITURE and e.get('base_z_m', 0) <= 0.05]
        if minimum and len(furniture) < minimum:
            out.append(base._finding('room_sparse', None, 'warn', '%s %s has only %d furniture pieces' % (cls, rid, len(furniture)),
                                     room_id=rid, count=len(furniture)))
    return out


# ------------------------------------------------------------------------------------------------ 2. circulation
def door_points(scene, room_id):
    """Probe inside every explicit door or open connection, using the same inner-wall offset."""
    x0, y0, x1, y1 = scene.rooms[room_id]['bounds_m']
    half = scene.half_wall
    off = scene.cfg['entry_probe_m']
    pts = []
    for d in scene.portals:
        if room_id not in d.get('room_ids', []) or not d.get('door_interval_m'):
            continue
        mid = sum(d['door_interval_m']) / 2
        line = d['wall_line_m']
        if d.get('wall_orientation') == 'V':
            near_low = abs(line - x0) < abs(line - x1)
            pts.append(Point(x0 + half + off if near_low else x1 - half - off, mid))
        else:
            near_low = abs(line - y0) < abs(line - y1)
            pts.append(Point(mid, y0 + half + off if near_low else y1 - half - off))
    return pts


def _components(geometry):
    if geometry.is_empty:
        return []
    return list(getattr(geometry, 'geoms', [geometry]))


def _target_points(scene, e, kind):
    front = base.front_of(e)
    if front is None:
        return []
    poly = scene.poly[e['entity_id']]
    fx, fy = front
    coords = list(poly.exterior.coords)
    cx, cy = poly.centroid.x, poly.centroid.y
    probe = scene.cfg['target_probe_m']
    if kind == 'bed':   # a bed is entered from either long side
        nx, ny = -fy, fx
        half = max(abs((x - cx) * nx + (y - cy) * ny) for x, y in coords)
        return [Point(cx + sign * nx * (half + probe), cy + sign * ny * (half + probe)) for sign in (1, -1)]
    reach = max((x - cx) * fx + (y - cy) * fy for x, y in coords)
    return [Point(cx + fx * (reach + probe), cy + fy * (reach + probe))]


def _target_diagnostic(scene, target, inner, wide, w_min, w_main):
    record = dict(point_xy_m=[round(target.x, 6), round(target.y, 6)], geometry_basis='legacy_bbox_proxy')
    if not inner.buffer(-0.05).contains(target):
        return dict(record, status='outside_room', reachable_min=None, reachable_main=None)
    # Same probe/slack convention as the original local audit; these are static proxies.
    ok_min = any(p.distance(target) <= w_min / 2 + scene.cfg['target_slack_m'] for p in wide[w_min])
    ok_main = any(p.distance(target) <= w_main / 2 + scene.cfg['target_slack_m'] for p in wide[w_main])
    return dict(record, status='reachable_proxy' if ok_min else 'unreachable_proxy',
                reachable_min=ok_min, reachable_main=ok_main)


def rule_circulation(scene):
    out, c = [], scene.cfg
    for rid in scene.rooms:
        cls = room_class(scene, rid)
        diagnostic = dict(status='not_checked', geometry_basis='legacy_bbox_proxy',
                          physical_passability='not_verified', chair_obstacle_policy='movable_chairs_excluded', targets={})
        scene.circulation_diagnostics[rid] = diagnostic
        if cls is None:
            diagnostic['reason'] = 'unclassified_room'
            continue
        doors = door_points(scene, rid)
        diagnostic['portal_ids'] = [p['portal_id'] for p in scene.portals if rid in p.get('room_ids', [])]
        if not doors:
            diagnostic.update(status='not_verified', reason='no_portal')
            continue
        inner = scene.inner(rid)
        blocking = [scene.poly[e['entity_id']] for e in floor_items(scene, rid) if e.get('role') not in CHAIRS]
        w_min = c['path_min_by_class'].get(cls, c['path_min_m'])
        w_main = max(w_min, c['path_main_by_class'].get(cls, c['path_main_m']))
        free = inner.difference(unary_union(blocking)) if blocking else inner
        wide = {}
        for width in (w_min, w_main):
            parts = _components(free.buffer(-width / 2))
            wide[width] = [p for p in parts if any(p.distance(d) <= c['door_reach_m'] for d in doors)]
        diagnostic.update(status='measured', entry_reachable_proxy=bool(wide[w_min]),
                          path_min_m=w_min, path_main_m=w_main,
                          entry_points_xy_m=[[round(d.x, 6), round(d.y, 6)] for d in doors])
        if not wide[w_min]:
            out.append(base._finding('door_entry_blocked', None, 'fail',
                                     'rectangle proxy: no portal of %s opens onto a free %.2f m path' % (rid, w_min), room_id=rid,
                                     geometry_basis='legacy_bbox_proxy', physical_passability='not_verified'))
        for e in scene.entities:
            if e['room_id'] != rid or e.get('base_z_m', 0) > 0.05:
                continue
            kind = base._kind(scene, e)
            bedside = cls == 'bedroom' and kind == 'side_table'
            balcony_seat = cls == 'balcony' and kind in CHAIRS | {'armchair'}
            if kind not in REACHABLE and kind != 'bed' and not bedside and not balcony_seat:
                continue
            points = _target_points(scene, e, 'bed' if balcony_seat else kind)
            if not points:
                diagnostic['targets'][e['entity_id']] = dict(status='not_verified', reason='missing_front')
                continue
            records = [_target_diagnostic(scene, t, inner, wide, w_min, w_main) for t in points]
            inside_records = [r for r in records if r['status'] != 'outside_room']
            ok_min = any(r['reachable_min'] for r in inside_records)
            ok_main = any(r['reachable_main'] for r in inside_records)
            if kind == 'bed' or balcony_seat:
                diagnostic['targets'][e['entity_id']] = dict(sides=dict(zip(('left', 'right'), records)),
                                                            minimum_access_any_side=ok_min if inside_records else None)
                for side, record in zip(('left', 'right'), records):
                    if record['status'] in ('unreachable_proxy', 'outside_room') or record['reachable_main'] is False:
                        detail = ('route below %.2f m comfort target; minimum met' % w_main if record['reachable_min'] else
                                  'target outside room' if record['status'] == 'outside_room' else
                                  'no %.2f m route' % w_min)
                        out.append(base._finding('seat_side_route' if balcony_seat else 'bed_side_route', e, 'warn',
                                                 'rectangle proxy: %s %s %s' % (kind, side, detail),
                                                 side=side, target=record, path_min_m=w_min, path_main_m=w_main,
                                                 minimum_access_any_side=ok_min, soft_diagnostic=True))
            else:
                diagnostic['targets'][e['entity_id']] = records[0]
            # Missing/outside targets are recorded above, not silently called reachable.
            if not inside_records or balcony_seat:
                continue
            if bedside:
                if not ok_min or not ok_main:
                    out.append(base._finding('nightstand_route', e, 'warn',
                                             'rectangle proxy: bedside table front target has %s entry route' %
                                             ('no minimum-width' if not ok_min else 'a narrow'),
                                             target=records[0], path_min_m=w_min, path_main_m=w_main, soft_diagnostic=True))
                continue
            # Preserve the old minimum rule (any bed side) and its blocked-entry early exit.
            if not wide[w_min]:
                continue
            if not ok_min:
                out.append(base._finding('unreachable', e, 'fail',
                                         'rectangle proxy: %s target is unreachable from a portal along a %.2f m path' % (kind, w_min),
                                         kind=kind, path_min_m=w_min, geometry_basis='legacy_bbox_proxy', physical_passability='not_verified'))
            elif not ok_main:
                out.append(base._finding('narrow_path', e, 'warn', 'rectangle proxy: the route to %s is narrower than %.2f m' % (kind, w_main),
                                         kind=kind, path_main_m=w_main, geometry_basis='legacy_bbox_proxy', physical_passability='not_verified'))
    return out


# ------------------------------------------------------------------------------------------------ 3. tidiness and proportions
def rule_tidiness(scene):
    out, c = [], scene.cfg
    for rid in scene.rooms:
        cls = room_class(scene, rid)
        items = floor_items(scene, rid)
        if cls is None or not items:
            continue
        for e in items:
            if e.get('role') in NOT_FURNITURE | CHAIRS:
                continue
            yaw = float(e.get('yaw_deg', 0.)) % 90
            off = min(yaw, 90 - yaw)
            if off > c['yaw_tolerance_deg']:
                out.append(base._finding('yaw_not_axis_aligned', e, 'warn', 'rotated %.1f deg off the wall grid' % off, off_deg=off))
        big = [e for e in items if base._kind(scene, e) in BIG]
        for i, a in enumerate(big):
            for b in big[i + 1:]:
                gap = scene.poly[a['entity_id']].distance(scene.poly[b['entity_id']])
                if c['sliver_gap_min_m'] < gap < c['sliver_gap_max_m']:
                    out.append(base._finding('sliver_gap', a, 'warn', 'a %.0f cm gap to %s' % (gap * 100, b['entity_id']),
                                             gap_m=gap, other=b['entity_id']))
        for e in items:
            kind = base._kind(scene, e)
            front = base.front_of(e)
            if kind in BACK_ON_WALL | {'bed'} and front is not None:
                gap = base.free_depth(scene.poly[e['entity_id']], front, scene.wall_pieces(rid), c['probe_depth_m'], 'back')
                if c['back_sliver_min_m'] < gap <= c['wall_gap_m']:
                    out.append(base._finding('back_sliver_gap', e, 'warn', '%s stands %.0f cm off the wall behind it' % (kind, gap * 100),
                                             back_gap_m=gap))
        furniture = floor_items(scene, rid, include_small=False)
        inner = scene.inner(rid)
        if furniture and cls in c['occupancy_warn']:
            share = unary_union([scene.poly[e['entity_id']] for e in furniture]).intersection(inner).area / inner.area
            limit = c['occupancy_warn'][cls]
            if share > limit + c['occupancy_fail_extra']:
                out.append(base._finding('occupancy', None, 'fail', '%s %s is %.0f%% covered (limit %.0f%%)' %
                                         (cls, rid, share * 100, (limit + c['occupancy_fail_extra']) * 100), room_id=rid, share=share))
            elif share > limit:
                out.append(base._finding('occupancy', None, 'warn', '%s %s is %.0f%% covered (comfortable up to %.0f%%)' %
                                         (cls, rid, share * 100, limit * 100), room_id=rid, share=share))
        short, long_ = inner_dims(scene, rid)
        if len(furniture) >= 3:
            centre = unary_union([scene.poly[e['entity_id']] for e in furniture]).centroid
            offset = math.hypot(centre.x - inner.centroid.x, centre.y - inner.centroid.y) / ((short + long_) / 2)
            if offset > c['balance_warn_ratio']:
                out.append(base._finding('unbalanced', None, 'warn', 'furniture in %s is pushed to one side (%.0f%% of the mean room side)' %
                                         (rid, offset * 100), room_id=rid, offset_ratio=offset))
        for e in items:
            kind = base._kind(scene, e)
            if kind == 'wardrobe' and max(e['dimensions_m'][:2]) > c['wardrobe_max_long_ratio'] * long_:
                out.append(base._finding('oversized', e, 'warn', 'wardrobe is %.2f m in a room %.2f m long' %
                                         (max(e['dimensions_m'][:2]), long_), size_m=max(e['dimensions_m'][:2])))
            if kind == 'bed' and min(e['dimensions_m'][:2]) > c['bed_max_short_ratio'] * short:
                out.append(base._finding('oversized', e, 'warn', 'bed is %.2f m wide in a room %.2f m across' %
                                         (min(e['dimensions_m'][:2]), short), size_m=min(e['dimensions_m'][:2])))
    return out


# ------------------------------------------------------------------------------------------------ 3b. television wall
def rule_television(scene):
    out, c = [], scene.cfg
    for rid in scene.rooms:
        if room_class(scene, rid) != 'living':
            continue
        sofas = [e for e in scene.entities if e['room_id'] == rid and base._kind(scene, e) == 'sofa']
        for e in scene.entities:
            if e['room_id'] != rid:
                continue
            kind = base._kind(scene, e)
            front = base.front_of(e)
            if kind == 'media_console' and front is not None:
                gap = base.free_depth(scene.poly[e['entity_id']], front, scene.wall_pieces(rid), c['probe_depth_m'], 'back')
                if gap > c['media_console_wall_fail_m']:
                    out.append(base._finding('media_console_not_on_wall', e, 'fail', 'the TV cabinet stands %.2f m from the wall behind it' % gap, back_gap_m=gap))
                elif gap > c['media_console_wall_warn_m']:
                    out.append(base._finding('media_console_not_on_wall', e, 'warn', 'the TV cabinet stands %.2f m from the wall behind it' % gap, back_gap_m=gap))
            if kind == 'television' and front is not None and sofas:
                poly = scene.poly[e['entity_id']]
                best = max(((s.centroid.x - poly.centroid.x) * front[0] + (s.centroid.y - poly.centroid.y) * front[1])
                           / max(1e-9, math.hypot(s.centroid.x - poly.centroid.x, s.centroid.y - poly.centroid.y))
                           for s in (scene.poly[x['entity_id']] for x in sofas))
                if best < 0:
                    out.append(base._finding('television_faces_away', e, 'fail', 'the television faces away from the sofa', facing_dot=best))
                elif best < c['tv_facing_warn_dot']:
                    out.append(base._finding('television_faces_away', e, 'warn', 'the television is turned %.0f deg off the sofa' % math.degrees(math.acos(max(-1, min(1, best)))), facing_dot=best))
    return out


# ------------------------------------------------------------------------------------------------ 4. whole home
def balcony_table_limit(scene, entity):
    # The explicit outdoor function uses the selection dimensional contract.
    if entity.get('furnishing_function') == 'outdoor_surface':
        from furnishing_suitability import OUTDOOR_TABLE_HARD_MAX_M
        return OUTDOOR_TABLE_HARD_MAX_M
    return scene.cfg['balcony_table_max_m']


def rule_home(scene):
    out, c = [], scene.cfg
    tables = [e for e in scene.entities if base._kind(scene, e) == 'dining_table'
              and not (room_class(scene, e['room_id']) == 'balcony' and max(e['dimensions_m'][:2]) <= balcony_table_limit(scene,e))]
    for e in sorted(tables, key=lambda x: (room_class(scene, x['room_id']) != 'dining', x['entity_id']))[1:]:
        out.append(base._finding('duplicate_in_home', e, 'fail', 'a second dining table (%s) in the same home' % e['entity_id'], kind='dining_table'))
    for kind in ('refrigerator', 'stove'):
        rows = sorted((e for e in scene.entities if base._kind(scene, e) == kind), key=lambda x: x['entity_id'])
        for e in rows[1:]:
            out.append(base._finding('duplicate_in_home', e, 'fail', 'a second %s (%s) in the same home' % (kind, e['entity_id']), kind=kind))
    graph = {rid: set() for rid in scene.rooms}
    exterior, with_door = set(), set()
    for d in scene.portals:
        inside = [r for r in d.get('room_ids', []) if r in graph]
        with_door.update(inside)
        if len(inside) == 2:
            graph[inside[0]].add(inside[1])
            graph[inside[1]].add(inside[0])
        elif len(inside) == 1:
            exterior.add(inside[0])
    reach = max(c['adjacency_gap_m'], 2 * scene.half_wall + 0.05)   # rooms are drawn a wall (and a little more) apart
    names = list(graph)
    for ai, a in enumerate(names):
        ax0, ay0, ax1, ay1 = scene.rooms[a]['bounds_m']
        for b in names[ai + 1:]:
            classes = {room_class(scene, a), room_class(scene, b)}
            open_pair = (classes <= OPEN_CLASSES) or 'balcony' in classes
            if not open_pair:
                continue
            bx0, by0, bx1, by1 = scene.rooms[b]['bounds_m']
            side_x = min(abs(ax1 - bx0), abs(bx1 - ax0)) <= reach and min(ay1, by1) - max(ay0, by0) >= c['adjacency_overlap_m']
            side_y = min(abs(ay1 - by0), abs(by1 - ay0)) <= reach and min(ax1, bx1) - max(ax0, bx0) >= c['adjacency_overlap_m']
            if side_x or side_y:
                graph[a].add(b)
                graph[b].add(a)
    if graph:
        start = sorted(exterior)[0] if exterior else sorted(graph)[0]
        seen, stack = {start}, [start]
        while stack:
            for nxt in graph[stack.pop()] - seen:
                seen.add(nxt)
                stack.append(nxt)
        for rid in sorted(set(graph) - seen):
            out.append(base._finding('rooms_not_connected', None, 'fail',
                                     'plan topology proxy: room %s has no portal route from the entrance' % rid, room_id=rid))
    return out


# ------------------------------------------------------------------------------------------------ 5. windows
def _window_rules():
    try:
        import window_rules
    except ImportError:
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent / 'engine/source/scripts/internal/scene_generation'))
        import window_rules
    return window_rules


def _wf(rule, room, severity, message, **measured):
    """Finding that belongs to a room rather than to one entity (so it is listed under the room on its plan)."""
    measured.pop('room_id', None)
    finding = base._finding(rule, None, severity, message, **measured)
    finding['room_id'] = room
    return finding


def _top(e):
    return float(e.get('base_z_m', 0.0)) + float(e['dimensions_m'][2]) if len(e.get('dimensions_m') or []) > 2 else 0.0


def _wall_distance(scene, room_id, window, poly):
    """Distance between the window's wall face and the nearest edge of a footprint, and the overlap with the window interval."""
    x0, y0, x1, y1 = scene.inner(room_id).bounds
    minx, miny, maxx, maxy = poly.bounds
    lo, hi = window['window_interval_m']
    if window['wall_orientation'] == 'V':
        wall = x0 if abs(window['wall_line_m'] - x0) < abs(window['wall_line_m'] - x1) else x1
        dist = minx - wall if wall == x0 else wall - maxx
        overlap = min(hi, maxy) - max(lo, miny)
    else:
        wall = y0 if abs(window['wall_line_m'] - y0) < abs(window['wall_line_m'] - y1) else y1
        dist = miny - wall if wall == y0 else wall - maxy
        overlap = min(hi, maxx) - max(lo, minx)
    return dist, overlap


def rule_windows(scene):
    """Opening rules from 住宅窗户开洞规则与玻璃划分参数: window-to-floor ratio, ventilation, opening geometry, sill protection, glass,
    and furniture that blocks or faces a window. Everything is a warning: the generator decides the openings, the audit reports them."""
    windows = scene.plan.get('windows') or []
    if not windows:
        return []
    wr = _window_rules()
    out = []
    wall_h = float(scene.plan.get('wall_height_m', 3.0))
    thickness = 2 * scene.half_wall
    for rid, room in scene.rooms.items():
        mine = [w for w in windows if w.get('room_id') == rid]
        kind = wr.kind_of(room.get('room_type'), rid)
        rule = wr.ROOM_RULES.get(kind) if kind else None
        if rule is None or kind == 'balcony':
            continue
        if not mine:
            if rule['required']:
                out.append(_wf('window_missing', rid, 'warn', '%s %s has no window' % (kind, rid), room_id=rid, kind=kind))
            continue
        s = wr.room_summary(room, mine, wall_h, thickness, kind)
        if not s['daylight_ok']:
            out.append(_wf('window_floor_ratio_low', rid, 'warn',
                                     '%s %s: window-to-floor ratio %.3f, minimum %.3f (opening %.2f m2 of %.2f m2 needed)'
                                     % (kind, rid, s['window_floor_ratio'], rule['daylight'], s['counted_area_m2'], s['daylight_required_m2']),
                                     room_id=rid, ratio=s['window_floor_ratio'], required_m2=s['daylight_required_m2'], counted_m2=s['counted_area_m2']))
        if not s['ventilation_ok']:
            out.append(_wf('window_ventilation_low', rid, 'warn',
                                     '%s %s: openable window area %.2f m2, needs %.2f m2' % (kind, rid, s['ventilation_area_m2'], s['ventilation_required_m2']),
                                     room_id=rid, openable_m2=s['ventilation_area_m2'], required_m2=s['ventilation_required_m2']))
    for w in windows:
        rid = w.get('room_id')
        room = scene.rooms.get(rid)
        if room is None:
            continue
        kind = wr.kind_of(room.get('room_type'), rid)
        others = [tuple(o['window_interval_m']) for o in windows if o is not w and o.get('room_id') == rid
                  and o.get('wall_orientation') == w.get('wall_orientation') and abs(o['wall_line_m'] - w['wall_line_m']) < 0.28]
        others += [tuple(d['door_interval_m']) for d in scene.doors if rid in d.get('room_ids', []) and d.get('wall_orientation') == w.get('wall_orientation')
                   and abs(d['wall_line_m'] - w['wall_line_m']) < 0.28 and d.get('door_interval_m')]
        for problem in wr.geometry_problems(w, room, others, wall_h):
            out.append(_wf(problem.pop('rule'), rid, 'warn', 'window %s: %s' % (w.get('window_id'), ', '.join('%s=%s' % kv for kv in problem.items())),
                                     room_id=rid, window_id=w.get('window_id'), **problem))
        sill = float(w['sill_height_m'])
        glazing = w.get('glazing')
        expected = wr.glazing(w, wall_h)
        if kind != 'balcony' and sill < wr.GUARD_SILL_M - 1e-6 and not (glazing or expected).get('safety_glass'):
            out.append(_wf('window_sill_unprotected', rid, 'warn', 'window %s has a %.2f m sill and no guard or safety glass' % (w.get('window_id'), sill),
                                     room_id=rid, window_id=w.get('window_id'), sill_m=sill))
        if glazing is not None:
            if expected['safety_glass'] and not glazing.get('safety_glass'):
                out.append(_wf('window_glass_not_safety', rid, 'warn', 'window %s needs safety glass (%s)' % (w.get('window_id'), ', '.join(expected['safety_reasons'])),
                                         room_id=rid, window_id=w.get('window_id'), reasons=expected['safety_reasons']))
            if kind == 'bathroom' and glazing.get('glass_finish') != 'frosted':
                out.append(_wf('bathroom_window_not_frosted', rid, 'warn', 'bathroom window %s has %s glass' % (w.get('window_id'), glazing.get('glass_finish')),
                                         room_id=rid, window_id=w.get('window_id')))
        for e in scene.entities:
            if e['room_id'] != rid or e.get('role') in ('rug', 'carpet') or e.get('base_z_m', 0) > 0.05:
                continue
            dist, overlap = _wall_distance(scene, rid, w, scene.poly[e['entity_id']])
            if overlap <= 0.05 or dist > 0.60:
                continue
            if _top(e) > sill + 0.02 and dist <= 0.25 and base._kind(scene, e) != 'shower':    # a shower cabin under a high bathroom window is fine
                out.append(base._finding('window_blocked_by_furniture', e, 'warn', '%s (top %.2f m) stands in front of window %s (sill %.2f m)'
                                         % (e['entity_id'], _top(e), w.get('window_id'), sill), window_id=w.get('window_id'), top_m=_top(e), sill_m=sill))
            if base._kind(scene, e) == 'stove' and kind == 'kitchen':
                out.append(base._finding('window_faces_cooktop', e, 'warn', 'the cooktop stands against window %s' % w.get('window_id'), window_id=w.get('window_id')))
    return out


# ------------------------------------------------------------------------------------------------ 6. whole-home passability
def rule_passability(scene):
    """Can a body of the G1's size (radius 0.175 m) walk from the entrance to every door and room, and can a 0.55 m wide load follow?
    Walls come from the saved shell geometry when the audit has it; furniture reduces the free space before it is eroded by the body radius."""
    import passability
    plan = scene.plan
    if not plan.get('rooms') or not plan.get('doors'):
        return []
    out = []
    body = passability.analyse_with_sensitivity(plan, scene.entities, scene.shell, passability.BODY_RADIUS_M)
    scene.passability_diagnostics = dict(body=body)
    if not body['entrance_found']:
        return []
    cause = None
    if not body['entrance_ok']:
        out.append(base._finding('entrance_blocked', None, 'fail', 'rectangle proxy: entrance target is unreachable (body radius %.3f m)' % body['radius_m'],
                                 radius_m=body['radius_m']))
    elif body['unreachable_doors'] or body['unreachable_rooms']:
        cause = passability.blockers(plan, scene.entities, base.footprint, scene.shell, passability.BODY_RADIUS_M)
        for rid in body['unreachable_rooms']:
            out.append(_wf('home_room_unreachable', rid, 'fail', 'rectangle proxy: room %s is unreachable from the entrance at radius %.3f m%s'
                           % (rid, body['radius_m'], (' (proxy blockers: %s)' % ', '.join(cause)) if cause else ''),
                           blockers=cause or [], reachable_room_fraction=body['reachable_room_fraction']))
        for did in body['unreachable_doors']:
            door = next(d for d in plan['doors'] if d.get('door_id') == did)
            out.append(_wf('home_door_unreachable', (door.get('room_ids') or [None])[0], 'fail',
                           'rectangle proxy: door %s is unreachable from the entrance at radius %.3f m' % (did, body['radius_m']), door_id=did))
    if body['entrance_ok'] and not body['unreachable_doors'] and not body['unreachable_rooms']:
        carry = passability.analyse_with_sensitivity(plan, scene.entities, scene.shell, passability.CARRY_RADIUS_M)
        scene.passability_diagnostics['carry'] = carry
        if carry['unreachable_doors'] or carry['unreachable_rooms']:
            cause = passability.blockers(plan, scene.entities, base.footprint, scene.shell, passability.CARRY_RADIUS_M)
            out.append(_wf('home_carry_path_blocked', None, 'warn',
                           'rectangle proxy: 0.55 m route is unavailable to room(s) %s / door(s) %s%s'
                           % (', '.join(carry['unreachable_rooms']) or '-', ', '.join(str(d) for d in carry['unreachable_doors']) or '-',
                              (' (narrowed by %s)' % ', '.join(cause)) if cause else ''),
                           rooms=carry['unreachable_rooms'], doors=carry['unreachable_doors'], blockers=cause or []))
    for finding in out:
        evidence = scene.passability_diagnostics['carry' if finding['rule'] == 'home_carry_path_blocked' else 'body']
        finding['measured'].update(geometry_status=evidence['status'], geometry_basis=evidence['geometry_basis'],
                                   shell_basis=evidence['shell_basis'], physical_passability='not_verified')
        if evidence['status'] == 'geometry_proxy_sensitive':
            finding['message'] += '; saved projection disagrees (geometry_proxy_sensitive); physical use not verified'
    return out


RULES = [rule_room_content, rule_circulation, rule_tidiness, rule_television, rule_home, rule_windows, rule_passability]
