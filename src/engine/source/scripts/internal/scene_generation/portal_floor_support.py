"""Physical support only across declared internal openings in measured room slabs."""
from __future__ import annotations

import copy
import json
import math


OVERLAP_M = .02
MAX_GAP_M = .6
MAX_HEIGHT_DIFFERENCE_M = .001
THICKNESS_M = .032
MESH_READBACK_TOLERANCE_M = .00001


def bridge_bounds(portal, floors):
    owners = portal['room_ids']
    if len(owners) == 1:
        return None
    if len(owners) != 2 or len(set(owners)) != 2 or any(owner not in floors for owner in owners):
        raise ValueError('Opening needs two measured room floors')
    a, b = [floors[owner] for owner in owners]
    p, q = portal['opening_segment_xy_m']
    width = float(portal['clear_width_m'])
    if len(p) != 2 or len(q) != 2 or not all(math.isfinite(v) for v in [*a, *b, *p, *q, width]):
        raise ValueError('Nonfinite or invalid opening geometry')
    if width <= 0 or abs(math.dist(p, q) - width) > .002:
        raise ValueError('Opening width does not match contract')
    if abs(p[0] - q[0]) < 1e-6:
        left, right = sorted((a, b), key=lambda bounds: bounds[0])
        low, high = sorted((p[1], q[1]))
        if low < max(a[1], b[1]) - .001 or high > min(a[3], b[3]) + .001:
            raise ValueError('Opening is outside measured room floors')
        gap = right[0] - left[2]
        if gap <= .001:
            return None
        if gap > MAX_GAP_M + 1e-9 or not left[2] <= p[0] <= right[0]:
            raise ValueError('Invalid opening floor gap')
        return [left[2] - OVERLAP_M, low, right[0] + OVERLAP_M, high]
    if abs(p[1] - q[1]) < 1e-6:
        lower, upper = sorted((a, b), key=lambda bounds: bounds[1])
        low, high = sorted((p[0], q[0]))
        if low < max(a[0], b[0]) - .001 or high > min(a[2], b[2]) + .001:
            raise ValueError('Opening is outside measured room floors')
        gap = upper[1] - lower[3]
        if gap <= .001:
            return None
        if gap > MAX_GAP_M + 1e-9 or not lower[3] <= p[1] <= upper[1]:
            raise ValueError('Invalid opening floor gap')
        return [low, lower[3] - OVERLAP_M, high, upper[1] + OVERLAP_M]
    raise ValueError('Only axis-aligned authored openings are supported')


def _measure(obj):
    if obj is None or obj.type != 'MESH':
        raise ValueError('Missing actual room floor mesh')
    points = [tuple(obj.matrix_world @ vertex.co) for vertex in obj.data.vertices]
    if not points or not all(math.isfinite(v) for point in points for v in point):
        raise ValueError('Invalid actual room floor vertices')
    low = [min(p[i] for p in points) for i in range(3)]
    high = [max(p[i] for p in points) for i in range(3)]
    if any(high[i] <= low[i] for i in range(3)):
        raise ValueError('Degenerate actual room floor mesh')
    return dict(name=obj.name, bounds_xy_m=[*low[:2], *high[:2]], top_z_m=high[2],
                thickness_m=high[2] - low[2])


def apply_portal_floor_support(bpy, manifest, add_cube):
    """Create missing bridges, or verify and reuse bridges loaded from a shell."""
    rooms = manifest.get('floor_plan', {}).get('rooms', manifest.get('rooms', []))
    portals = manifest.get('metric_layout_contract', {}).get('portals', manifest.get('portals', []))
    slab = bpy.data.objects.get('floor__whole_house')
    if slab is not None:
        from floor_slab import audit_floor_slab
        plan = manifest.get('floor_plan')
        if not isinstance(plan, dict):
            raise ValueError('Continuous floor slab verification requires its floor plan')
        audit = audit_floor_slab(bpy, plan)
        return {'schema': 'rhg.continuous-room-partitioned-floor.v1', 'passed': True,
                'object_name': slab.name, 'portal_count': len(portals),
                'bridge_count': 0, 'floor_slab_audit': audit}
    bpy.context.view_layer.update()
    measured = {room['room_id']: _measure(bpy.data.objects.get('floor__' + room['room_id']))
                for room in rooms}
    bounds = {room: row['bounds_xy_m'] for room, row in measured.items()}
    records, seen = [], set()
    for portal in portals:
        if len(portal.get('room_ids', [])) == 1:
            continue
        if portal.get('kind') not in {'door', 'open_passage'}:
            raise ValueError('Unsupported internal portal kind')
        portal_id = portal['portal_id']
        if not portal_id or portal_id in seen:
            raise ValueError('Missing or duplicate internal portal identity')
        seen.add(portal_id)
        bridge = bridge_bounds(portal, bounds)
        if bridge is None:
            continue
        owners = portal['room_ids']
        heights = [measured[owner]['top_z_m'] for owner in owners]
        if max(heights) - min(heights) > MAX_HEIGHT_DIFFERENCE_M + 1e-9:
            raise ValueError('Opening floor heights require a real ramp')
        records.append(dict(name='floor__portal_bridge__' + portal_id, portal_id=portal_id,
                            room_ids=list(owners), bounds_xy_m=bridge,
                            top_z_m=sum(heights) / len(heights), thickness_m=THICKNESS_M,
                            overlap_with_each_room_m=OVERLAP_M, collision_enabled=True,
                            geometry_source='actual_room_floor_mesh_vertices_world',
                            room_floor_measurements={owner: copy.deepcopy(measured[owner]) for owner in owners}))
    # Validate all authored openings before introducing any new physical mesh.
    for row in records:
        obj = bpy.data.objects.get(row['name'])
        reference = bpy.data.objects['floor__' + row['room_ids'][0]]
        if obj is None:
            x0, y0, x1, y1 = row['bounds_xy_m']
            material = next(iter(reference.data.materials), None)
            obj = add_cube(row['name'], ((x0+x1)/2, (y0+y1)/2, row['top_z_m']-THICKNESS_M/2),
                           (x1-x0, y1-y0, THICKNESS_M), material, '01_Floors',
                           {'kind': 'physical_portal_floor_bridge', 'portal_id': row['portal_id'],
                            'collision_enabled': True})
        bpy.context.view_layer.update()
        actual = _measure(obj)
        expected = [*row['bounds_xy_m'], row['top_z_m'], THICKNESS_M]
        found = [*actual['bounds_xy_m'], actual['top_z_m'], actual['thickness_m']]
        if (obj.get('kind') != 'physical_portal_floor_bridge' or obj.get('portal_id') != row['portal_id']
                or obj.get('entity_id') or any(abs(a-b) > MESH_READBACK_TOLERANCE_M for a, b in zip(expected, found))):
            raise ValueError('Portal floor bridge geometry differs from measured contract')
        row['bridge_mesh_measurement'] = actual
        obj.data.materials.clear()
        for material in reference.data.materials:
            obj.data.materials.append(material)
    bpy.context.view_layer.update()
    return records


def write_shell_evidence(scene_dir, records):
    for name in ('composition_manifest.runtime.json', 'SceneManifest.v16.json'):
        path = scene_dir / name
        document = json.loads(path.read_text(encoding='utf-8'))
        document['portal_floor_support'] = copy.deepcopy(records)
        path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
