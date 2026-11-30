"""Match shared-wall depth to facing room edges without changing openings."""
import math


def remap_box_points(points, low, high):
    if (len(points) != 8 or any(len(p) != 3 for p in points)
            or not all(math.isfinite(v) for p in [*points, low, high] for v in p)):
        raise ValueError('Expected a finite eight-vertex box')
    before_low = [min(p[i] for p in points) for i in range(3)]
    before_high = [max(p[i] for p in points) for i in range(3)]
    if any(before_high[i] <= before_low[i] or high[i] <= low[i] for i in range(3)):
        raise ValueError('Degenerate box')
    corners = [tuple(int(abs(p[i]-before_high[i]) < 1e-5) for i in range(3)) for p in points]
    if (len(set(corners)) != 8 or any(min(abs(p[i]-before_low[i]), abs(p[i]-before_high[i])) > 1e-5
                                     for p in points for i in range(3))):
        raise ValueError('Structural mesh is not an axis-aligned box')
    return [[high[i] if corner[i] else low[i] for i in range(3)] for corner in corners]


def adjacency_wall_thickness(plan, adjacency):
    nominal = float(plan.get('wall_thickness_m', .2))
    orientation = adjacency['wall_orientation']
    if orientation not in {'H', 'V'}:
        raise ValueError('Invalid shared-wall orientation')
    normal = 1 if orientation == 'H' else 0
    run = 1-normal
    line = float(adjacency['wall_line_m'])
    lo, hi = map(float, adjacency['overlap_interval_m'])
    rooms = {room['room_id']: room for room in plan['rooms']}
    owners = adjacency['room_ids']
    if len(owners) != 2 or len(set(owners)) != 2 or nominal <= 0:
        raise ValueError('A shared wall needs two distinct room owners and positive depth')
    facing, sides = [], []
    for owner in owners:
        bounds = list(map(float, rooms[owner]['bounds_m']))
        if (not all(math.isfinite(v) for v in [*bounds, nominal, line, lo, hi])
                or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]
                or hi <= lo or lo < bounds[run]-.001 or hi > bounds[run+2]+.001):
            raise ValueError('Invalid shared-wall room bounds or overlap interval')
        lower_side = (bounds[normal]+bounds[normal+2])/2 < line
        edge = bounds[normal+2] if lower_side else bounds[normal]
        if (lower_side and edge > line+.001) or (not lower_side and edge < line-.001):
            raise ValueError('Shared-wall center is inside a room instead of between facing edges')
        facing.append(edge)
        sides.append(lower_side)
    if sides[0] == sides[1] or abs(facing[0]-facing[1]) > .6+1e-9:
        raise ValueError('Shared-wall rooms must face each other across a bounded gap')
    return max(nominal, 2*max(abs(edge-line) for edge in facing))


def shared_wall_boxes(plan):
    """Expected structural boxes, including headers, for a saved-scene repair."""
    result = {}
    height = float(plan.get('wall_height_m', 1.35))
    for adjacency in plan.get('topology_adjacencies', []):
        thickness = adjacency_wall_thickness(plan, adjacency)
        nominal = float(plan.get('wall_thickness_m', .2))
        if thickness <= nominal+1e-9:
            continue
        orient = adjacency['wall_orientation']
        normal = 1 if orient == 'H' else 0
        axis = 1-normal
        line = float(adjacency['wall_line_m'])
        lo, hi = map(float, adjacency['overlap_interval_m'])
        opening = ((adjacency.get('open_interval_m') or [lo, hi])
                   if adjacency.get('open_connection') else adjacency.get('door_interval_m'))

        def box(name, a, b, depth, z0, z1):
            low, high = [0., 0., z0], [0., 0., z1]
            low[axis], high[axis] = a, b
            low[normal], high[normal] = line-depth/2, line+depth/2
            result[name] = {'low': low, 'high': high, 'thickness_m': thickness}

        segments = [(lo, hi)]
        if opening:
            a, b = map(float, opening)
            segments = [(x, y) for x, y in ((lo, min(hi, a)), (max(lo, b), hi)) if y > x]
        for index, (a, b) in enumerate(segments):
            protect_a = bool(opening and min(abs(a-v) for v in opening) < .001)
            protect_b = bool(opening and min(abs(b-v) for v in opening) < .001)
            if b-a <= .16 and not protect_a and not protect_b:
                continue
            a -= 0 if protect_a else thickness/2
            b += 0 if protect_b else thickness/2
            name = 'wall__interior__'+'__'.join(adjacency['room_ids'])+'__'+str(index)
            box(name, a, b, thickness, 0., height)
        if opening:
            a, b = map(float, opening)
            record = adjacency
            if not adjacency.get('open_connection'):
                record = next((door for door in plan.get('doors', [])
                               if door.get('door_id') == adjacency.get('door_id')), adjacency)
            raw_height = (record.get('opening_height_m') or record.get('door_height_m')
                          or record.get('head_height_m') or 2.4)
            opening_height = max(.8, min(float(raw_height), height-.05))
            if b-a <= .05 or height-opening_height <= .055:
                continue
            prefix = ('wall__open_passage_lintel__open__'+'__'.join(adjacency['room_ids'])
                      if adjacency.get('open_connection') else
                      'wall__door_lintel__'+adjacency['door_id'])
            box(prefix, a-thickness/2, b+thickness/2, thickness, opening_height, height)
            box(prefix+'__structural_soffit_shadow', a-thickness*.85/2,
                b+thickness*.85/2, thickness*1.18, opening_height-.036, opening_height)
    return result
