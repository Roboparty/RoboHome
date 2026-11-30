"""Static whole-home passability proxies from the entrance to room and door targets.

Neither rectangle nor saved visual projection results verify physical/dynamic use.

Free space comes from the saved geometry: the floor of every room minus the wall boxes (the doors are gaps in the wall boxes) minus the
open door leaves minus every furniture footprint that reaches into the walking height band. It is then eroded by the body radius, so a
7 cm gap between a table and a wall is not a passage. Without a shell file the walls are rebuilt from the room rectangles and the door
and open-connection records (an approximation, used by tests and by checks on bare manifests).

Radii: G1 body 0.175 m; carrying something 0.55 m wide needs a 0.55 m passage (radius 0.275).
"""
import math

from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

BODY_RADIUS_M = 0.175
CARRY_RADIUS_M = 0.275
WALK_BAND_M = (0.05, 1.8)           # furniture entirely above or below this band does not block walking
NOT_OBSTACLES = {'rug', 'carpet', 'curtain'}
DOOR_PROBE_M = 0.45                  # probe point this far from the door line on each side


def obstacle_polygons(entities, footprint):
    """Footprints of everything a body can bump into. `footprint(entity)` returns a shapely polygon."""
    out = []
    for e in entities:
        if e.get('role') in NOT_OBSTACLES or not e.get('dimensions_m') or not e.get('center_xy_m'):
            continue
        base = float(e.get('base_z_m', 0.0) or 0.0)
        top = base + (float(e['dimensions_m'][2]) if len(e['dimensions_m']) > 2 else 1.0)    # height unknown: assume it blocks
        if top <= WALK_BAND_M[0] or base >= WALK_BAND_M[1]:
            continue
        out.append(footprint(e))
    return out


def _wall_boxes(shell):
    return [box(b[0][0], b[0][1], b[1][0], b[1][1]) for b in (shell.get('wall_mesh_bounds') or {}).values()
            if b[1][2] - b[0][2] > 1.0]       # full-height wall pieces only (not sill or lintel bands)


def _floor_boxes(shell):
    return [box(b[0][0], b[0][1], b[1][0], b[1][1]) for b in (shell.get('floor_mesh_bounds') or {}).values()]


def _door_leaves(shell):
    out = []
    for z in shell.get('door_swing_keepouts') or []:
        if z.get('kind') != 'authored_open_door_leaf':      # the swing keep-out markers are areas, not obstacles
            continue
        b = z['bbox_m']
        out.append(box(b[0][0], b[0][1], b[1][0], b[1][1]))
    return out


def _approximate_space(plan):
    """Rooms (their bounds are already the inner faces, to within 3 cm), door gaps and open connections from the plan alone."""
    reach = float(plan.get('wall_thickness_m', 0.2))      # gaps between rooms are at most about one wall thick
    parts = [box(*r['bounds_m']) for r in plan['rooms']]
    for d in plan.get('doors', []):
        lo, hi = d['door_interval_m']
        line = d['wall_line_m']
        parts.append(box(line - reach, lo, line + reach, hi) if d['wall_orientation'] == 'V' else box(lo, line - reach, hi, line + reach))
    for a in plan.get('topology_adjacencies', []):
        if not a.get('open_connection') or not a.get('overlap_interval_m'):
            continue
        lo, hi = a['overlap_interval_m']
        line = a['wall_line_m']
        parts.append(box(line - reach, lo, line + reach, hi) if a['wall_orientation'] == 'V' else box(lo, line - reach, hi, line + reach))
    return unary_union(parts)


def free_space(plan, entities, footprint, shell=None):
    """Walkable area before erosion."""
    if shell and shell.get('door_leaf_fallback') is not None:
        from pathlib import Path
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parent/'engine/source/scripts/internal/scene_generation/real_assets'))
        from door_leaf_fallback import retained_doors
        retained=retained_doors(plan,shell['door_leaf_fallback'])
        actual={z.get('portal_id') for z in shell.get('door_swing_keepouts',[]) if z.get('kind')=='authored_open_door_leaf'}
        if actual!={d['door_id'] for d in retained}:raise ValueError('Passability door leaves differ from fallback receipt')
    if shell and shell.get('floor_mesh_bounds') and shell.get('wall_mesh_bounds'):
        space = unary_union(_floor_boxes(shell)).difference(unary_union(_wall_boxes(shell)))
        leaves = _door_leaves(shell)
        if leaves:
            space = space.difference(unary_union(leaves))
    else:
        space = _approximate_space(plan)
    obstacles = obstacle_polygons(entities, footprint)
    return space.difference(unary_union(obstacles)) if obstacles else space


def _components(region):
    return list(getattr(region, 'geoms', [region]))


def _component_of(components, point):
    for i, c in enumerate(components):
        if c.contains(point) or c.distance(point) < 1e-6:
            return i
    return None


def door_probes(door):
    """Points just inside each side of a door (or the one side of an entrance door)."""
    lo, hi = door['door_interval_m']
    mid, line = (lo + hi) / 2, door['wall_line_m']
    d = DOOR_PROBE_M
    if door['wall_orientation'] == 'V':
        return [Point(line - d, mid), Point(line + d, mid)]
    return [Point(mid, line - d), Point(mid, line + d)]


def analyse(plan, entities, footprint, shell=None, radius=BODY_RADIUS_M):
    """Reachability from the entrance with a body of the given radius.

    Returns dict(entrance_ok, reachable_room_fraction, unreachable_doors, unreachable_rooms, components, disconnected_by)."""
    return analyse_space(plan, free_space(plan, entities, footprint, shell), radius)


def precompute_plan(plan):
    """Precompute immutable door probes and room core boxes for repeated analyse_space calls."""
    rooms = {r['room_id']: r for r in plan['rooms']}
    doors = list(plan.get('doors', []))
    door_items = []
    entrances = []
    for d in doors:
        probes = tuple(door_probes(d))
        is_entrance = len(d.get('room_ids', [])) == 1
        door_items.append((d.get('door_id'), is_entrance, probes))
        if is_entrance:
            x0, y0, x1, y1 = rooms[d['room_ids'][0]]['bounds_m']
            in_room = tuple(p for p in probes if x0 <= p.x <= x1 and y0 <= p.y <= y1)
            entrances.append((d.get('door_id'), in_room))
    room_cores = {}
    for rid, r in rooms.items():
        x0, y0, x1, y1 = r['bounds_m']
        room_cores[rid] = box(x0 + 0.3, y0 + 0.3, x1 - 0.3, y1 - 0.3)
    return {
        'rooms': rooms,
        'sorted_rooms': sorted(rooms),
        'entrances': tuple(entrances),
        'doors': tuple(door_items),
        'room_cores': room_cores,
    }


def _entrance_component(plan, comps, entrance_id=None, precomputed=None):
    if precomputed is not None:
        start = None
        selected = None
        for did, probes in precomputed['entrances']:
            if entrance_id is not None and did != entrance_id:
                continue
            selected = did
            for p in probes:
                start = _component_of(comps, p)
            if start is not None:
                break
        return start, selected
    rooms = {r['room_id']: r for r in plan['rooms']}
    entrances = [d for d in plan.get('doors', []) if len(d.get('room_ids', [])) == 1]
    start = None
    selected = None
    for d in entrances:
        if entrance_id is not None and d.get('door_id') != entrance_id:
            continue
        selected = d.get('door_id')
        x0, y0, x1, y1 = rooms[d['room_ids'][0]]['bounds_m']
        for p in door_probes(d):
            if x0 <= p.x <= x1 and y0 <= p.y <= y1:       # the probe on the room side of the entrance door
                start = _component_of(comps, p)
        if start is not None:
            break
    return start, selected


def analyse_space(plan, space, radius=BODY_RADIUS_M, entrance_id=None, precomputed=None):
    """Static 2-D proxy on precomputed free space; optional entrance pin for paired diagnostics."""
    eroded = space.buffer(-radius)
    comps = _components(eroded) if not eroded.is_empty else []
    pre = precomputed
    if pre is not None:
        rooms = pre['rooms']
        has_entrances = bool(pre['entrances'])
        start, _ = _entrance_component(plan, comps, entrance_id, precomputed=pre)
        result = dict(radius_m=radius, entrance_found=has_entrances, entrance_ok=start is not None, components=len(comps),
                      unreachable_doors=[], unreachable_rooms=[], reachable_room_fraction=None)
        if start is None:
            result['unreachable_rooms'] = list(pre['sorted_rooms'])
            result['reachable_room_fraction'] = 0.0 if has_entrances else None
            return result
        for did, is_entrance, probes in pre['doors']:
            sides = [_component_of(comps, p) for p in probes]
            ok = (start in sides) if is_entrance else all(i == start for i in sides)
            if not ok:
                result['unreachable_doors'].append(did)
        reached = set()
        start_comp = comps[start] if comps else None
        for rid, core in pre['room_cores'].items():
            if start_comp is None or start_comp.intersection(core).area > 0.25:
                reached.add(rid)
        result['unreachable_rooms'] = [rid for rid in pre['sorted_rooms'] if rid not in reached]
        result['reachable_room_fraction'] = round(len(reached) / len(rooms), 3) if rooms else None
        return result
    rooms = {r['room_id']: r for r in plan['rooms']}
    entrances = [d for d in plan.get('doors', []) if len(d.get('room_ids', [])) == 1]
    start, _ = _entrance_component(plan, comps, entrance_id)
    result = dict(radius_m=radius, entrance_found=bool(entrances), entrance_ok=start is not None, components=len(comps),
                  unreachable_doors=[], unreachable_rooms=[], reachable_room_fraction=None)
    if start is None:
        result['unreachable_rooms'] = sorted(rooms)
        result['reachable_room_fraction'] = 0.0 if entrances else None
        return result
    for d in plan.get('doors', []):
        probes = door_probes(d)
        sides = [_component_of(comps, p) for p in probes]
        if len(d.get('room_ids', [])) == 1:                  # entrance: only the room side exists
            ok = start in sides
        else:
            ok = all(i == start for i in sides)
        if not ok:
            result['unreachable_doors'].append(d.get('door_id'))
    reached = set()
    for rid, r in rooms.items():
        x0, y0, x1, y1 = r['bounds_m']
        core = box(x0 + 0.3, y0 + 0.3, x1 - 0.3, y1 - 0.3)
        if not comps or comps[start].intersection(core).area > 0.25:
            reached.add(rid)
    result['unreachable_rooms'] = sorted(set(rooms) - reached)
    result['reachable_room_fraction'] = round(len(reached) / len(rooms), 3) if rooms else None
    return result


def analyse_with_sensitivity(plan, entities, shell=None, radius=BODY_RADIUS_M):
    """Compare the legacy rectangle proxy and valid saved visual projections.

    The original bbox result remains unchanged, including its top-level keys. A saved
    visual polygon is a static projection, never physical or dynamic acceptance.
    Missing/invalid polygons fall back explicitly; no polygon repair is performed.
    Both evaluations use the same entrance selected by the original bbox evaluation.
    """
    from layout_conventions_audit import footprint

    bbox_space = free_space(plan, entities, footprint, shell)
    bbox_result = analyse_space(plan, bbox_space, radius)
    eroded = bbox_space.buffer(-radius)
    _, entrance_id = _entrance_component(plan, _components(eroded) if not eroded.is_empty else [])
    valid, missing, invalid = {}, [], []

    def projection_or_bbox(entity):
        eid = entity['entity_id']
        points = entity.get('visual_footprint_polygon_xy_m')
        if points is None or points == []:
            missing.append(eid)
        else:
            try:
                if len(points) < 3 or not all(len(p) == 2 and all(math.isfinite(float(v)) for v in p) for p in points):
                    raise ValueError('invalid XY coordinates')
                polygon = Polygon(points)
                if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
                    raise ValueError('invalid saved polygon')
                valid[eid] = polygon
                return polygon
            except (TypeError, ValueError, OverflowError):
                invalid.append(eid)
        return footprint(entity)

    # Reuse the same obstacle height/role filter as the legacy evaluation.
    projected_space = free_space(plan, entities, projection_or_bbox, shell)
    fallback = sorted(missing + invalid)
    projected_result = analyse_space(plan, projected_space, radius, entrance_id=entrance_id) if valid else None
    shell_saved = bool(shell and shell.get('floor_mesh_bounds') and shell.get('wall_mesh_bounds'))
    fields = ('entrance_ok', 'reachable_room_fraction', 'unreachable_doors', 'unreachable_rooms')
    changed = [key for key in fields if projected_result and bbox_result[key] != projected_result[key]]
    if changed and bbox_result['entrance_found']:
        status = 'geometry_proxy_sensitive'
    elif valid and not fallback and shell_saved and bbox_result['entrance_found']:
        status = 'proxy_agreement'
    else:
        status = 'not_verified'
    return dict(bbox_result, schema='rhg.passability-sensitivity.v1', bbox=bbox_result,
                status=status, physical_passability='not_verified', geometry_basis='legacy_bbox_proxy',
                shell_basis='saved_shell_bounds' if shell_saved else 'plan_approximation',
                saved_projection=dict(status=('partial' if fallback else 'measured') if valid else 'not_verified',
                                      result=projected_result, valid_entity_ids=sorted(valid), fallback_entity_ids=fallback,
                                      missing_entity_ids=sorted(missing), invalid_entity_ids=sorted(invalid),
                                      source_field='visual_footprint_polygon_xy_m'),
                comparison=dict(same_entrance_and_radius=True, entrance_door_id=entrance_id,
                                changed_fields=changed, radius_m=radius),
                limitation='Static 2-D geometry proxies; no height-sliced collision mesh or dynamic body/load verification.')


def blockers(plan, entities, footprint, shell=None, radius=BODY_RADIUS_M, limit=3):
    """Entities whose removal (one at a time) reconnects every door: the likely cause of a blocked home."""
    base = analyse(plan, entities, footprint, shell, radius)
    if not base['unreachable_doors'] and not base['unreachable_rooms']:
        return []
    found = []
    for e in entities:
        if e.get('role') in NOT_OBSTACLES or e.get('role') == 'plant':
            continue
        rest = [x for x in entities if x is not e]
        again = analyse(plan, rest, footprint, shell, radius)
        if len(again['unreachable_doors']) < len(base['unreachable_doors']) or len(again['unreachable_rooms']) < len(base['unreachable_rooms']):
            found.append(e['entity_id'])
        if len(found) >= limit:
            break
    return found
