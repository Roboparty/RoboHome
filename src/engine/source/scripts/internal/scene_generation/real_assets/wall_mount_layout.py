"""Place wall installations against measured frozen-shell faces, not room boxes."""
import copy


def align(pose, room, plan, inner, bounds, front_vector):
    walls = plan.get('_wall_mesh_bounds')
    if walls is None:
        return pose, inner  # Legacy standalone callers without a shell readback.
    front = front_vector(pose)
    axis = 0 if abs(front[0]) > abs(front[1]) else 1
    tangent = 1 - axis
    positive = front[axis] < 0
    side = ('E' if positive else 'W') if axis == 0 else ('N' if positive else 'S')
    rb = room['bounds_m']
    boundary = rb[axis + (2 if positive else 0)]
    lines = [boundary]
    orientation = 'V' if axis == 0 else 'H'
    for adj in plan.get('topology_adjacencies', []):
        if room['room_id'] not in adj.get('room_ids', []) or adj['wall_orientation'] != orientation:
            continue
        line = float(adj['wall_line_m'])
        if (line > (rb[axis] + rb[axis+2])/2) == positive:
            lines.append(line)
    box = bounds(pose)
    z0 = pose.get('base_z_m', 0)
    z1 = z0 + pose['dimensions_m'][2]
    candidates = []
    for name, (lo, hi) in walls.items():
        # Only faces on this room's declared exterior/shared wall lines.
        if abs(hi[axis]-lo[axis]-float(plan.get('wall_thickness_m', .2))) > .002:
            continue
        if min(abs((lo[axis]+hi[axis])/2-line) for line in lines) > .002:
            continue
        if lo[tangent] > box[tangent]+.001 or hi[tangent] < box[tangent+2]-.001:
            continue
        if lo[2] > z0+.001 or hi[2] < z1-.001:
            continue
        face = lo[axis] if positive else hi[axis]
        target = face + (-.005 if positive else .005)
        delta = target - box[axis + (2 if positive else 0)]
        candidates.append((abs(delta), name, delta, face, lo, hi))
    if not candidates:
        return None
    _, name, delta, face, lo, hi = min(candidates)
    updated = copy.copy(pose)
    updated['center_xy_m'] = list(pose['center_xy_m'])
    updated['center_xy_m'][axis] += delta
    adjusted_inner = list(inner)
    adjusted_inner[axis + (2 if positive else 0)] = face + (-.005 if positive else .005)
    updated['measured_wall_mount'] = {
        'object_name': name, 'bbox_m': [lo, hi], 'side': side,
        'face_coordinate_m': face, 'clearance_m': .005,
        'layout_delta_m': delta, 'evidence': 'frozen_shell_mesh_readback',
    }
    return updated, adjusted_inner
