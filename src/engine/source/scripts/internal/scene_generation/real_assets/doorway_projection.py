"""Restore planned door apertures through the actual connected room wall depth."""
import hashlib
import json
import math


def wall_snapshot(bpy):
    rows = {}
    for obj in bpy.context.scene.objects:
        if obj.type == 'MESH' and obj.name.startswith(('wall__','baseboard__')):
            geometry = dict(vertices=[list(obj.matrix_world@v.co) for v in obj.data.vertices],
                            polygons=[list(p.vertices) for p in obj.data.polygons])
            rows[obj.name] = hashlib.sha256(json.dumps(geometry,sort_keys=True).encode()).hexdigest()
    return rows


def connection_profile(plan, door, bpy=None):
    axis = 0 if door['wall_orientation'] == 'H' else 1
    normal = 1-axis
    low, high = sorted(map(float, door['door_interval_m']))
    line = float(door['wall_line_m'])
    half = float(plan.get('wall_thickness_m', .2))/2
    if not all(math.isfinite(v) for v in (low, high, line, half)) or high <= low or half <= 0:
        raise ValueError('Invalid planned doorway dimensions')
    edges = [line]
    owners = set(door.get('room_ids', []))
    for room in plan.get('rooms', []):
        if room['room_id'] not in owners:
            continue
        bounds = room['bounds_m']
        if min(high, bounds[axis+2])-max(low, bounds[axis]) <= .03:
            raise ValueError('Doorway does not overlap its connected room')
        edge = min((float(bounds[normal]), float(bounds[normal+2])), key=lambda value: abs(value-line))
        # This is a connection through the declared neighboring walls, never
        # permission to cut an unrelated distant room or widen a doorway.
        if abs(edge-line) > .301:
            raise ValueError('Doorway connected wall exceeds supported room gap')
        edges.append(edge)
    normal_bounds = [min(edges)-half, max(edges)+half]
    actual_heads = []
    if bpy is not None:
        prefix = 'wall__door_lintel__'+door['door_id']
        for obj in bpy.context.scene.objects:
            if obj.type != 'MESH' or not (obj.name == prefix or obj.name.startswith(prefix+'__')):
                continue
            points = [obj.matrix_world@v.co for v in obj.data.vertices]
            if not points:
                continue
            if not all(math.isfinite(value) for point in points for value in point):
                raise ValueError('Nonfinite actual door head geometry')
            bounds=[min(p[normal] for p in points),max(p[normal] for p in points)]
            normal_bounds=[min(normal_bounds[0],bounds[0]),max(normal_bounds[1],bounds[1])]
            actual_heads.append(dict(object_name=obj.name,normal_interval_m=bounds))
    return dict(axis=axis, normal_axis=normal, interval_m=[low, high],
                normal_interval_m=normal_bounds, actual_head_depth_sources=actual_heads,
                room_edge_lines_m=sorted(set(edges)),
                height_m=float(door.get('door_height_m', door.get('opening_height_m', 2.4))))


def measure_connection(bpy, plan, door):
    from shell_opening_geometry import measure_blender_opening
    profile = connection_profile(plan, door, bpy)
    axis = profile['axis']; normal = profile['normal_axis']
    lower, upper = profile['normal_interval_m']
    cuts = {lower, upper, *profile['room_edge_lines_m']}
    heights = {.05, min(1., profile['height_m']/2), profile['height_m']-.05}
    for obj in bpy.context.scene.objects:
        if obj.type != 'MESH' or not obj.name.startswith('wall__'):
            continue
        points = [obj.matrix_world@v.co for v in obj.data.vertices]
        if not points or min(p.z for p in points) >= profile['height_m'] or max(p.z for p in points) <= 0:
            continue
        if max(p[axis] for p in points) < profile['interval_m'][0]-.2 or min(p[axis] for p in points) > profile['interval_m'][1]+.2:
            continue
        cuts.update(p[normal] for p in points if lower < p[normal] < upper)
        zlo=max(0.,min(p.z for p in points)); zhi=min(profile['height_m'],max(p.z for p in points))
        if zhi-zlo > .0001:
            heights.add((zlo+zhi)/2)
    cuts = sorted(cuts)
    depths = sorted({*(a+(b-a)/2 for a,b in zip(cuts,cuts[1:]) if b-a > .0001),
                     *(value for value in profile['room_edge_lines_m'] if lower < value < upper)})
    rows = []
    for depth, height in ((d,z) for d in depths for z in sorted(heights)):
        opening = dict(orient=door['wall_orientation'], const=depth,
                       lo=profile['interval_m'][0], hi=profile['interval_m'][1], height=profile['height_m'],slice_z_m=height)
        row = measure_blender_opening(bpy, opening, .00002)
        left, right = row['wall_edge_lo_m'], row['wall_edge_hi_m']
        lo, hi = profile['interval_m']
        row['has_wall_jambs'] = left is not None and right is not None and abs(left-lo) < 1e-5 and abs(right-hi) < 1e-5
        row['depth_m'] = depth
        row['projection_clear'] = (not row['blocking_walls'] and
            (left is None or left <= lo+.00001) and (right is None or right >= hi-.00001))
        rows.append(row)
    return dict(profile, depth_slices=rows, passed=bool(rows) and all(row['projection_clear'] for row in rows),
                qualification='planned_aperture_projection_only_not_door_motion_or_physics')


def restore_doorway_projections(bpy, plan):
    from shell_opening_geometry import trim_blender_opening
    corrections = []; measurements = []
    walls_before = wall_snapshot(bpy)
    for door in plan.get('doors', []):
        before = measure_connection(bpy, plan, door)
        if not before['passed']:
            lower, upper = before['normal_interval_m']
            opening = dict(orient=door['wall_orientation'], const=(lower+upper)/2,
                           lo=before['interval_m'][0], hi=before['interval_m'][1], height=before['height_m'],
                           include_opening_head=True)
            # Place cutter end faces in air, beyond float32 wall surfaces.
            # Coplanar cutter faces otherwise leave duplicate zero-area faces.
            correction = trim_blender_opening(bpy, opening, (upper-lower)/2+.0001)
            corrections.append(dict(door_id=door['door_id'], before=before, **correction))
        after = measure_connection(bpy, plan, door)
        if not after['passed']:
            raise ValueError('Planned doorway remains obstructed through connection depth: '+str(after))
        measurements.append(dict(door_id=door['door_id'], **after))
    return dict(schema='rhg.doorway_projection.v1', wall_corrections=corrections,
                measured_connections=measurements, planned_intervals_unchanged=True,
                wall_geometry_sha256_before=walls_before, wall_geometry_sha256_after=wall_snapshot(bpy),
                authorized_change_scope='exact Boolean differences inside original width and height across connected wall depth; cutter normal end planes extend 0.1mm into air')
