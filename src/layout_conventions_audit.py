"""Conventional-home-layout audit of a generated scene. Read-only; geometry comes from the saved composition manifest.

The existing acceptance (geometry, collision, visibility) says nothing about whether the furniture is arranged the way
a person would arrange a home. This audit measures that, one named rule at a time, with the measured value next to the
threshold so every verdict can be checked by hand.

Footprint  : rectangle dimensions_m[0] x dimensions_m[1] rotated by yaw_deg about center_xy_m (checked against
             wall_anchor on real scenes: a yaw-90 bed with a west anchor touches the west wall only in this reading).
Front      : world_front_vector_xy (unit). Back = -front.
Walls      : room bounds_m moved inward by wall_thickness_m / 2.
Severity   : 'fail' = a configured static proxy threshold is violated; 'warn' = unusual or tight.
             Neither verdict verifies physical/dynamic use. Saved projections are diagnostic evidence only.
Usage      : python3 layout_conventions_audit.py --manifest composition_manifest.runtime.json [--shell shell.json]
                    [--config thresholds.json] --out report.json
"""
import argparse
import json
import math
from pathlib import Path

from shapely.affinity import rotate
from shapely.geometry import LineString, Polygon, box

DEFAULTS = dict(
    wall_gap_m=0.10,             # back / headboard counts as "against the wall" up to this gap
    probe_depth_m=1.6,           # how far a clearance probe looks
    bed_side_access_fail_m=0.40, bed_side_access_warn_m=0.60,
    bed_foot_warn_m=0.50,
    nightstand_gap_m=0.35,
    wardrobe_front_fail_m=0.50, wardrobe_front_warn_m=0.60,
    counter_front_fail_m=0.75, counter_front_warn_m=0.90,
    stove_margin_fail_m=0.0, stove_end_warn_m=0.15,
    stove_fridge_fail_m=0.10, stove_fridge_warn_m=0.30,
    floor_range_counter_gap_m=0.12, range_front_fail_m=0.60, range_front_warn_m=0.75,
    toilet_front_fail_m=0.45, toilet_front_warn_m=0.55,
    sink_front_fail_m=0.50, sink_front_warn_m=0.60,
    shower_front_fail_m=0.40, shower_front_warn_m=0.50,
    sofa_tv_angle_warn_deg=25.0, sofa_tv_angle_fail_deg=45.0,
    coffee_gap_min_m=0.25, coffee_gap_max_m=1.20,
    chair_gap_fail_m=0.30, chair_gap_warn_m=0.15, chair_facing_dot_fail=0.5, chair_facing_dot_warn=0.85,
    lateral_overlap_m=0.02,
    front_tolerance_m=0.01,      # measured clearances are float/poses on a grid; 1 cm below a hard limit is not a violation
    kitchen_sink_required=False,  # becomes True once the index holds enough verified counter+sink pairs (today: 1 native pair)
    wall_relax_max_m=0.42,       # flush fixtures the solver had to pull off the wall: warning up to this gap (solver limit 0.40 m
                                 # measured to its wall inset, which is 5 mm inside the wall face the audit measures to)
)

CLEARANCE_ROLES_IGNORED = {'rug', 'carpet', 'lamp', 'plant'}   # may sit in a clear strip without blocking it


# --------------------------------------------------------------------------------------------------------- geometry
def footprint(entity):
    bbox = entity.get('world_bbox_m')
    yaw = float(entity.get('yaw_deg', 0.0))
    if bbox and abs(yaw / 90.0 - round(yaw / 90.0)) < 1e-6:
        # asset origin is not the bbox centre; the saved world bbox is the real extent for quarter-turn poses
        return box(bbox[0][0], bbox[0][1], bbox[1][0], bbox[1][1])
    w, d = entity['dimensions_m'][:2]
    cx, cy = entity['center_xy_m'][:2]
    return rotate(box(cx - w / 2, cy - d / 2, cx + w / 2, cy + d / 2), entity.get('yaw_deg', 0.0), origin=(cx, cy))


def front_of(entity):
    v = entity.get('world_front_vector_xy') or entity.get('applied_world_front_vector_xy')
    if not v:
        return None
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n > 1e-9 else None


def room_portals(plan):
    """Explicit doors and open connections in one read-only local audit/render format."""
    portals = [dict(d, portal_kind='door', portal_id=d.get('door_id')) for d in plan.get('doors', [])]
    for index, adjacency in enumerate(plan.get('topology_adjacencies', [])):
        interval = adjacency.get('overlap_interval_m')
        if not adjacency.get('open_connection') or not interval:
            continue
        portals.append(dict(adjacency, portal_kind='open_connection', door_interval_m=interval,
                            portal_id=adjacency.get('portal_id') or 'open__%s__%d' %
                            ('__'.join(adjacency.get('room_ids', [])), index)))
    return portals


def _frame(poly, front):
    """u along front, v perpendicular (left of front). Returns functions and the footprint's u/v ranges."""
    ux, uy = front
    vx, vy = -uy, ux
    pts = list(poly.exterior.coords)
    us = [x * ux + y * uy for x, y in pts]
    vs = [x * vx + y * vy for x, y in pts]
    return (ux, uy, vx, vy), (min(us), max(us)), (min(vs), max(vs))


def _strip(frame, u0, u1, v0, v1):
    ux, uy, vx, vy = frame
    return Polygon([(u * ux + v * vx, u * uy + v * vy) for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))])


def free_depth(poly, front, obstacles, depth, direction='front', lateral_trim=0.0):
    """Free distance from one side of poly, along the front axis or the side axes, up to `depth`.

    obstacles: list of shapely polygons. For direction 'front'/'back' the strip has the footprint's width; for
    'left'/'right' it has the footprint's length, using the axis perpendicular to front.
    """
    frame, (u0, u1), (v0, v1) = _frame(poly, front)
    ux, uy, vx, vy = frame
    if direction == 'front':
        strip, axis, start, sign = _strip(frame, u1, u1 + depth, v0 + lateral_trim, v1 - lateral_trim), (ux, uy), u1, 1
    elif direction == 'back':
        strip, axis, start, sign = _strip(frame, u0 - depth, u0, v0 + lateral_trim, v1 - lateral_trim), (ux, uy), u0, -1
    elif direction == 'left':
        strip, axis, start, sign = _strip(frame, u0 + lateral_trim, u1 - lateral_trim, v1, v1 + depth), (vx, vy), v1, 1
    else:
        strip, axis, start, sign = _strip(frame, u0 + lateral_trim, u1 - lateral_trim, v0 - depth, v0), (vx, vy), v0, -1
    nearest = depth
    for obstacle in obstacles:
        hit = strip.intersection(obstacle)
        if hit.is_empty or hit.area < 1e-6:
            continue
        pts = []
        for geom in getattr(hit, 'geoms', [hit]):
            if geom.geom_type == 'Polygon':
                pts += list(geom.exterior.coords)
        if not pts:
            continue
        along = [(x * axis[0] + y * axis[1]) for x, y in pts]
        gap = (min(along) - start) if sign > 0 else (start - max(along))
        nearest = min(nearest, max(0.0, gap))
    return nearest


class Scene:
    def __init__(self, manifest, shell=None, config=None):
        self.cfg = dict(DEFAULTS, **(config or {}))
        plan = manifest['floor_plan']
        self.plan = plan
        self.shell = shell
        self.half_wall = float(plan.get('wall_thickness_m', 0.2)) / 2
        self.rooms = {r['room_id']: r for r in plan['rooms']}
        self.doors = plan.get('doors', [])
        self.portals = room_portals(plan)
        self.circulation_diagnostics = {}
        self.passability_diagnostics = {}
        self.entities = [e for e in manifest['entities'] if e.get('center_xy_m') and e.get('dimensions_m')]
        self.by_id = {e['entity_id']: e for e in self.entities}
        self.poly = {e['entity_id']: footprint(e) for e in self.entities}
        self.keepouts = []
        for z in (shell or {}).get('door_swing_keepouts', []) or []:
            # real shell files carry 3-D corners: [[x0, y0, z0], [x1, y1, z1]]
            lo, hi = z['bbox_m'][0], z['bbox_m'][1]
            self.keepouts.append(dict(door=z.get('door_id') or z.get('id'), box=box(lo[0], lo[1], hi[0], hi[1])))

    # -- room helpers
    def inner(self, room_id):
        x0, y0, x1, y1 = self.rooms[room_id]['bounds_m']
        h = self.half_wall
        return box(x0 + h, y0 + h, x1 - h, y1 - h)

    def wall_pieces(self, room_id):
        """Thin boxes just outside the inner room faces, so a clearance probe stops at a wall."""
        x0, y0, x1, y1 = self.inner(room_id).bounds
        big, t = 50.0, 0.05
        return [box(x0 - big, y0 - big, x0, y1 + big), box(x1, y0 - big, x1 + big, y1 + big),
                box(x0 - big, y0 - big, x1 + big, y0), box(x0 - big, y1, x1 + big, y1 + big)]

    def obstacles(self, entity, include_walls=True, ignore=()):
        rid = entity['room_id']
        out = list(self.wall_pieces(rid)) if include_walls else []
        for other in self.entities:
            if other['entity_id'] == entity['entity_id'] or other['room_id'] != rid or other['entity_id'] in ignore:
                continue
            if other.get('role') in CLEARANCE_ROLES_IGNORED or other.get('base_z_m', 0) > 0.05:
                continue
            if other.get('supported_by_entity_id') == entity['entity_id'] or other.get('support_entity_id') == entity['entity_id']:
                continue
            out.append(self.poly[other['entity_id']])
        return out

    def in_room(self, room_type_words):
        return [e for e in self.entities
                if any(w in self.rooms.get(e['room_id'], {}).get('room_type', '') for w in room_type_words)]


def _kind(scene, e):
    """Role refined with the entity id / room, because role 'cabinet' and 'sink' cover several different items."""
    role, eid = e.get('role'), e['entity_id']
    rtype = scene.rooms.get(e['room_id'], {}).get('room_type', '')
    if role in ('oven', 'cooktop') or eid == 'stove':
        return 'stove'
    if role == 'sink':
        return 'kitchen_sink' if 'kitchen' in rtype else 'bathroom_sink'
    if role == 'cabinet' and ('counter' in eid or e.get('layout_slot_id') == 'kitchen_counter') and 'kitchen' in rtype:
        return 'kitchen_counter'
    if role == 'cabinet' and 'media' in eid:
        return 'media_console'
    return role


# ----------------------------------------------------------------------------------------------------------- rules
def _finding(rule, e, severity, message, **measured):
    return dict(rule=rule, entity_id=e['entity_id'] if e else None, room_id=e['room_id'] if e else None,
                severity=severity, message=message, measured={k: (round(v, 3) if isinstance(v, float) else v)
                                                              for k, v in measured.items()})


def check_back_to_wall(scene, e, rule, label, relaxable=False):
    front = front_of(e)
    if front is None:
        return [_finding(rule, e, 'fail', label + ' has no front direction, so its back cannot be checked')]
    gap = free_depth(scene.poly[e['entity_id']], front, scene.wall_pieces(e['room_id']), scene.cfg['probe_depth_m'], 'back')
    limit = scene.cfg['wall_gap_m']
    if relaxable and limit < gap <= scene.cfg['wall_relax_max_m']:
        return [_finding(rule, e, 'warn', '%s is %.2f m off the wall behind it (flush relaxed by the solver, limit %.2f m)' % (label, gap, limit),
                         back_gap_m=gap, limit_m=limit, wall_flush_relaxed=True)]
    if gap > limit:
        return [_finding(rule, e, 'fail', '%s is %.2f m away from the wall behind it (limit %.2f m)' % (label, gap, limit),
                         back_gap_m=gap, limit_m=limit, front=list(front), wall_anchor=e.get('wall_anchor'))]
    return []


def check_front_clear(scene, e, rule, label, fail_m, warn_m, ignore=()):
    front = front_of(e)
    if front is None:
        return [_finding(rule, e, 'fail', label + ' has no front direction, so its front clearance cannot be checked')]
    depth = free_depth(scene.poly[e['entity_id']], front, scene.obstacles(e, ignore=ignore), scene.cfg['probe_depth_m'], 'front',
                       lateral_trim=scene.cfg['lateral_overlap_m'])
    if depth < fail_m - scene.cfg['front_tolerance_m']:
        return [_finding(rule, e, 'fail', '%s has only %.2f m free in front (needs %.2f m)' % (label, depth, fail_m),
                         front_clear_m=depth, fail_below_m=fail_m)]
    if depth < warn_m:
        return [_finding(rule, e, 'warn', '%s has %.2f m free in front (comfortable is %.2f m)' % (label, depth, warn_m),
                         front_clear_m=depth, warn_below_m=warn_m)]
    return []


def rule_bedroom(scene):
    out, c = [], scene.cfg
    for e in scene.entities:
        if _kind(scene, e) != 'bed':
            continue
        poly, front = scene.poly[e['entity_id']], front_of(e)
        if front is None:
            out.append(_finding('bed_headboard_on_wall', e, 'fail', 'bed has no front direction'))
            continue
        # front of a bed points away from the headboard (verified on real scenes: 10 of 10 anchored beds)
        out += check_back_to_wall(scene, e, 'bed_headboard_on_wall', 'bed headboard')
        obstacles = scene.obstacles(e)
        # bedside tables stand beside the head on purpose; they do not take away the side a person gets in from
        side_ignore = {n['entity_id'] for n in scene.entities if n['room_id'] == e['room_id'] and _kind(scene, n) == 'side_table'}
        side_obstacles = scene.obstacles(e, ignore=side_ignore)
        left = free_depth(poly, front, side_obstacles, c['probe_depth_m'], 'left', c['lateral_overlap_m'])
        right = free_depth(poly, front, side_obstacles, c['probe_depth_m'], 'right', c['lateral_overlap_m'])
        best = max(left, right)
        if best < c['bed_side_access_fail_m']:
            out.append(_finding('bed_side_access', e, 'fail', 'neither side of the bed has %.2f m free (left %.2f, right %.2f)' %
                                (c['bed_side_access_fail_m'], left, right), left_m=left, right_m=right))
        elif best < c['bed_side_access_warn_m']:
            out.append(_finding('bed_side_access', e, 'warn', 'best bed side access is only %.2f m' % best, left_m=left, right_m=right))
        foot = free_depth(poly, front, obstacles, c['probe_depth_m'], 'front', c['lateral_overlap_m'])
        if foot < c['bed_foot_warn_m']:
            out.append(_finding('bed_foot_clear', e, 'warn', 'only %.2f m free at the foot of the bed' % foot, foot_clear_m=foot))
        for n in scene.entities:
            if n['room_id'] == e['room_id'] and _kind(scene, n) == 'side_table':
                gap = scene.poly[n['entity_id']].distance(poly)
                if gap > c['nightstand_gap_m']:
                    out.append(_finding('nightstand_beside_bed', n, 'fail', 'bedside table is %.2f m from the bed' % gap, gap_m=gap))
    return out


def rule_storage(scene):
    out, c = [], scene.cfg
    for e in scene.entities:
        k = _kind(scene, e)
        if k == 'wardrobe':
            out += check_back_to_wall(scene, e, 'wardrobe_back_on_wall', 'wardrobe', relaxable=True)
            out += check_front_clear(scene, e, 'wardrobe_front_clear', 'wardrobe', c['wardrobe_front_fail_m'], c['wardrobe_front_warn_m'])
    return out


def rule_kitchen(scene):
    out, c = [], scene.cfg
    for rid, room in scene.rooms.items():
        if 'kitchen' not in room.get('room_type', ''):
            continue
        items = [e for e in scene.entities if e['room_id'] == rid]
        kinds = {_kind(scene, e): e for e in items}
        for need, label in (('kitchen_counter', 'counter / cabinets'), ('stove', 'stove'), ('kitchen_sink', 'sink'),
                            ('refrigerator', 'refrigerator')):
            if need not in kinds:
                severity = 'warn' if need == 'kitchen_sink' and not c['kitchen_sink_required'] else 'fail'
                out.append(_finding('kitchen_completeness', None, severity, 'kitchen %s has no %s' % (rid, label), room_id=rid, missing=need))
        counter, stove, fridge = kinds.get('kitchen_counter'), kinds.get('stove'), kinds.get('refrigerator')
        if counter:
            out += check_back_to_wall(scene, counter, 'counter_back_on_wall', 'kitchen counter', relaxable=True)
            out += check_front_clear(scene, counter, 'counter_front_clear', 'kitchen counter', c['counter_front_fail_m'],
                                     c['counter_front_warn_m'])
        stove_is_floor_range = bool(stove) and stove.get('cooking_appliance_mode') == 'floor_range'
        if counter and stove and stove_is_floor_range:
            # a free-standing range stands on the floor in the counter's run: same wall, touching or within a hand's width
            cp, sp = scene.poly[counter['entity_id']], scene.poly[stove['entity_id']]
            gap = cp.distance(sp)
            front_c, front_s = front_of(counter), front_of(stove)
            same_side = bool(front_c and front_s and front_c[0] * front_s[0] + front_c[1] * front_s[1] > .9)
            on_floor = stove.get('base_z_m', 0.) <= .02
            if gap > c['floor_range_counter_gap_m'] or not same_side or not on_floor:
                out.append(_finding('range_in_counter_run', stove, 'fail',
                                    'free-standing range is not in the counter run (gap %.2f m, same side %s, on floor %s)' % (gap, same_side, on_floor),
                                    gap_m=gap, same_side=same_side, on_floor=on_floor))
            out += check_back_to_wall(scene, stove, 'range_back_on_wall', 'free-standing range', relaxable=True)
            out += check_front_clear(scene, stove, 'range_front_clear', 'free-standing range', c['range_front_fail_m'], c['range_front_warn_m'])
        elif counter and stove:
            cp, sp = scene.poly[counter['entity_id']], scene.poly[stove['entity_id']]
            inside = cp.buffer(c['stove_margin_fail_m'] + 1e-6).contains(sp)
            supported = stove.get('supported_by_entity_id') == counter['entity_id'] or stove.get('support_entity_id') == counter['entity_id']
            if not (inside and supported):
                out.append(_finding('stove_on_counter', stove, 'fail', 'stove is not fully on the counter top',
                                    supported_by_counter=supported, footprint_inside_counter=inside))
            else:
                end_gap = _end_gap(cp, sp)
                if end_gap < c['stove_end_warn_m']:
                    out.append(_finding('stove_not_at_counter_end', stove, 'warn',
                                        'stove is %.2f m from the end of the counter' % end_gap, end_gap_m=end_gap))
        if stove and fridge:
            gap = scene.poly[stove['entity_id']].distance(scene.poly[fridge['entity_id']])
            if gap < c['stove_fridge_fail_m']:
                out.append(_finding('stove_fridge_separation', stove, 'fail', 'stove is %.2f m from the refrigerator' % gap, gap_m=gap))
            elif gap < c['stove_fridge_warn_m']:
                out.append(_finding('stove_fridge_separation', stove, 'warn', 'stove is only %.2f m from the refrigerator' % gap, gap_m=gap))
        sink = kinds.get('kitchen_sink')
        if counter and sink and not scene.poly[counter['entity_id']].buffer(0.05).intersects(scene.poly[sink['entity_id']]):
            out.append(_finding('kitchen_sink_on_counter', sink, 'fail', 'kitchen sink is not on the counter'))
    return out


def _end_gap(counter_poly, child_poly):
    """Distance from the child footprint to the nearer end of the counter along the counter's long axis."""
    coords = list(counter_poly.minimum_rotated_rectangle.exterior.coords)[:4]
    e0 = math.dist(coords[0], coords[1]); e1 = math.dist(coords[1], coords[2])
    p, q = (coords[0], coords[1]) if e0 >= e1 else (coords[1], coords[2])
    ax, ay = (q[0] - p[0]), (q[1] - p[1]); n = math.hypot(ax, ay) or 1.0
    ax, ay = ax / n, ay / n
    cpts = [x * ax + y * ay for x, y in counter_poly.exterior.coords]
    spts = [x * ax + y * ay for x, y in child_poly.exterior.coords]
    return min(min(spts) - min(cpts), max(cpts) - max(spts))


def rule_bathroom(scene):
    out, c = [], scene.cfg
    for rid, room in scene.rooms.items():
        if 'bath' not in room.get('room_type', ''):
            continue
        items = [e for e in scene.entities if e['room_id'] == rid]
        kinds = {_kind(scene, e): e for e in items}
        for need in ('toilet', 'bathroom_sink', 'shower'):
            if need not in kinds:
                out.append(_finding('bathroom_completeness', None, 'fail', 'bathroom %s has no %s' % (rid, need), room_id=rid, missing=need))
        toilet, sink, shower = kinds.get('toilet'), kinds.get('bathroom_sink'), kinds.get('shower')
        if toilet:
            out += check_back_to_wall(scene, toilet, 'toilet_back_on_wall', 'toilet', relaxable=True)
            out += check_front_clear(scene, toilet, 'toilet_front_clear', 'toilet', c['toilet_front_fail_m'], c['toilet_front_warn_m'])
        if sink:
            out += check_back_to_wall(scene, sink, 'bathroom_sink_back_on_wall', 'bathroom sink', relaxable=True)
            out += check_front_clear(scene, sink, 'bathroom_sink_front_clear', 'bathroom sink', c['sink_front_fail_m'], c['sink_front_warn_m'])
        if shower:
            poly = scene.poly[shower['entity_id']]
            inner = scene.inner(rid).bounds
            gaps = sorted([poly.bounds[0] - inner[0], poly.bounds[1] - inner[1], inner[2] - poly.bounds[2], inner[3] - poly.bounds[3]])
            touching = sum(1 for g in gaps if g <= c['wall_gap_m'])
            if touching == 0:
                out.append(_finding('shower_on_wall', shower, 'fail', 'shower touches no wall (nearest %.2f m)' % gaps[0], nearest_wall_m=gaps[0]))
            elif touching == 1:
                out.append(_finding('shower_in_corner', shower, 'warn', 'shower touches one wall only; a shower stall normally sits in a corner',
                                    walls_touched=touching))
            out += check_front_clear(scene, shower, 'shower_front_clear', 'shower', c['shower_front_fail_m'], c['shower_front_warn_m'])
    return out


def _chair_table_facing(chair_poly, table_poly, front):
    """Facing a reachable point on the table proxy, not necessarily its centre.

    An offset chair can face straight into a long table edge. A forward ray hit
    therefore has alignment 1. If it misses, the best vertex direction gives
    the smallest angular miss for this convex footprint; the miss still warns.
    This is a static diagnostic, not an occupancy or movement certificate.
    """
    evidence=dict(facing_dot=None,center_facing_dot=None,front_ray_hits_table=None,
                  facing_basis='saved_front_ray_to_table_footprint')
    if front is None:return evidence
    origin=chair_poly.centroid;target=table_poly.centroid
    dx,dy=target.x-origin.x,target.y-origin.y
    norm=math.hypot(dx,dy)
    evidence['center_facing_dot']=(dx*front[0]+dy*front[1])/norm if norm else None
    vectors=[(x-origin.x,y-origin.y) for x,y in table_poly.exterior.coords]
    length=max(math.hypot(x,y) for x,y in vectors)+1e-9
    ray=LineString([(origin.x,origin.y),
                    (origin.x+front[0]*length,origin.y+front[1]*length)])
    hit=ray.intersects(table_poly)
    alignment=1. if hit else max((x*front[0]+y*front[1])/math.hypot(x,y)
                                  for x,y in vectors if math.hypot(x,y)>1e-9)
    evidence.update(facing_dot=max(-1.,min(1.,alignment)),front_ray_hits_table=hit)
    return evidence


def rule_living_dining(scene):
    out, c = [], scene.cfg
    for rid in scene.rooms:
        items = [e for e in scene.entities if e['room_id'] == rid]
        kinds = {}
        for e in items:
            kinds.setdefault(_kind(scene, e), []).append(e)
        for sofa in kinds.get('sofa', []):
            for tv in kinds.get('television', []):
                sf, sp, tp = front_of(sofa), scene.poly[sofa['entity_id']].centroid, scene.poly[tv['entity_id']].centroid
                if sf is None:
                    continue
                dx, dy = tp.x - sp.x, tp.y - sp.y
                n = math.hypot(dx, dy) or 1.0
                ang = math.degrees(math.acos(max(-1.0, min(1.0, (dx * sf[0] + dy * sf[1]) / n))))
                if ang > c['sofa_tv_angle_fail_deg']:
                    out.append(_finding('sofa_faces_tv', sofa, 'fail', 'sofa faces %.0f degrees away from the TV' % ang, angle_deg=ang))
                elif ang > c['sofa_tv_angle_warn_deg']:
                    out.append(_finding('sofa_faces_tv', sofa, 'warn', 'sofa is %.0f degrees off the TV direction' % ang, angle_deg=ang))
            for table in kinds.get('coffee_table', []):
                sf = front_of(sofa)
                if sf is None:
                    continue
                gap = scene.poly[sofa['entity_id']].distance(scene.poly[table['entity_id']])
                dx = scene.poly[table['entity_id']].centroid.x - scene.poly[sofa['entity_id']].centroid.x
                dy = scene.poly[table['entity_id']].centroid.y - scene.poly[sofa['entity_id']].centroid.y
                ahead = dx * sf[0] + dy * sf[1] > 0
                if not ahead or not (c['coffee_gap_min_m'] <= gap <= c['coffee_gap_max_m']):
                    out.append(_finding('coffee_table_in_front_of_sofa', table, 'fail' if not ahead else 'warn',
                                        'coffee table is %s the sofa, %.2f m away' % ('in front of' if ahead else 'behind', gap), gap_m=gap, ahead=ahead))
        for chair in [e for e in items if _kind(scene, e) == 'dining_chair']:
            candidates=[e for e in items if _kind(scene,e) in ('dining_table','desk')]
            requested=chair.get('front_target_entity_id')
            if requested:
                table=next((e for e in candidates if e['entity_id']==requested),None)
                selection='explicit_binding'
                if table is None:
                    out.append(_finding('chair_at_table',chair,'warn',
                        'chair table binding is not a saved table or desk in its room',
                        requested_table=requested,table_selection=selection,status='not_verified'))
                    continue
            else:
                table=_nearest(scene,chair,candidates)
                selection='nearest_fallback'
            if table is None:
                out.append(_finding('chair_at_table', chair, 'fail', 'chair has no table or desk in its room'))
                continue
            tp,cp=scene.poly[table['entity_id']],scene.poly[chair['entity_id']]
            gap=cp.distance(tp)
            facing=_chair_table_facing(cp,tp,front_of(chair))
            dot=facing['facing_dot']
            severity=None
            if gap>c['chair_gap_fail_m'] or (dot is not None and dot<c['chair_facing_dot_fail']):
                severity='fail'
            elif (gap>c['chair_gap_warn_m'] or (dot is not None and dot<c['chair_facing_dot_warn'])
                  or facing['front_ray_hits_table'] is False):
                severity='warn'
            if severity:
                description=('front direction unverified' if dot is None else
                             'front ray hits the table footprint' if facing['front_ray_hits_table'] else
                             'front ray misses the table footprint')
                out.append(_finding('chair_at_table',chair,severity,
                    'chair is %.2f m from its table; %s'%(gap,description),
                    gap_m=gap,table=table['entity_id'],table_selection=selection,**facing))
    return out


def _nearest(scene, entity, candidates):
    if not candidates:
        return None
    return min(candidates, key=lambda t: scene.poly[t['entity_id']].distance(scene.poly[entity['entity_id']]))


def rule_doors(scene):
    out = []
    for e in scene.entities:
        if e.get('role') in CLEARANCE_ROLES_IGNORED or e.get('base_z_m', 0) > 0.05:
            continue
        for z in scene.keepouts:
            inter = scene.poly[e['entity_id']].intersection(z['box'])
            if not inter.is_empty and inter.area > 1e-4:
                out.append(_finding('door_swing_clear', e, 'fail', 'furniture stands in the swing of door %s (%.3f m2)' % (z['door'], inter.area),
                                    door=z['door'], overlap_m2=inter.area))
    return out


def rule_inside_room(scene):
    out = []
    for e in scene.entities:
        if e.get('base_z_m', 0) > 0.05 or e['room_id'] not in scene.rooms:
            continue
        room = scene.inner(e['room_id'])
        outside = scene.poly[e['entity_id']].difference(room.buffer(0.01)).area
        if outside > 1e-3:
            out.append(_finding('inside_room', e, 'fail', 'footprint sticks %.3f m2 out of its room' % outside, outside_m2=outside))
    return out


RULES = [rule_bedroom, rule_storage, rule_kitchen, rule_bathroom, rule_living_dining, rule_doors, rule_inside_room]


def audit(manifest, shell=None, config=None):
    import room_audit_rules   # room-level and whole-home rules; imported here because it imports this module
    scene = Scene(manifest, shell, dict(room_audit_rules.ROOM_DEFAULTS, **(config or {})))
    findings = []
    for rule in RULES + room_audit_rules.RULES:
        findings += rule(scene)
    fails = [f for f in findings if f['severity'] == 'fail']
    warns = [f for f in findings if f['severity'] == 'warn']
    return dict(schema='rhg.layout-conventions-audit.v1', passed=not fails, fail_count=len(fails), warn_count=len(warns),
                thresholds=scene.cfg, findings=findings,
                geometry_basis='legacy_bbox_proxy', physical_passability='not_verified',
                circulation_diagnostics=scene.circulation_diagnostics,
                passability_diagnostics=scene.passability_diagnostics,
                footprints={eid: [list(p) for p in poly.exterior.coords] for eid, poly in scene.poly.items()},
                rooms={rid: r['bounds_m'] for rid, r in scene.rooms.items()},
                kinds={e['entity_id']: _kind(scene, e) for e in scene.entities},
                fronts={e['entity_id']: front_of(e) for e in scene.entities})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--manifest', required=True, type=Path)
    ap.add_argument('--shell', type=Path)
    ap.add_argument('--config', type=Path)
    ap.add_argument('--plans-dir', type=Path, help='also draw one top-down layout plan PNG per room into this directory')
    ap.add_argument('--out', required=True, type=Path)
    args = ap.parse_args()
    manifest = json.loads(args.manifest.read_text())
    shell = json.loads(args.shell.read_text()) if args.shell and args.shell.is_file() else None
    config = json.loads(args.config.read_text()) if args.config else None
    report = audit(manifest, shell, config)
    report['manifest'] = str(args.manifest)
    if args.plans_dir:
        import room_plan_render
        report['plans'] = room_plan_render.render_room_plans(manifest, args.plans_dir, shell, report['findings'], config)
    args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print(json.dumps(dict(passed=report['passed'], fail=report['fail_count'], warn=report['warn_count'])))
    return 0 if report['passed'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
