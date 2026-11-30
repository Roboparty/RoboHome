"""Measure actual clear wall edges against the declared opening interval."""


def measure_opening(opening,wall_bounds,z):
    axis=0 if opening['orient']=='H' else 1
    perpendicular=1-axis
    middle=(opening['lo']+opening['hi'])/2
    intervals=[]
    for name,low,high in wall_bounds:
        if low[perpendicular]-.001 <= opening['const'] <= high[perpendicular]+.001 and low[2] < z < high[2]:
            intervals.append((low[axis],high[axis],name))
    return measure_intervals(opening,intervals,z,'generated_wall_mesh_world_vertices_at_opening_slice')


def measure_intervals(opening,intervals,z,basis):
    axis=0 if opening['orient']=='H' else 1
    middle=(opening['lo']+opening['hi'])/2
    blockers=[name for lo,hi,name in intervals if lo+.001 < middle < hi-.001]
    left=max((hi for lo,hi,_ in intervals if hi <= middle+.001),default=None)
    right=min((lo for lo,hi,_ in intervals if lo >= middle-.001),default=None)
    width=right-left if left is not None and right is not None and not blockers else None
    expected=opening['hi']-opening['lo']
    edges_match=(left is not None and right is not None
                 and abs(left-opening['lo']) < .001 and abs(right-opening['hi']) < .001)
    return {'opening_id':opening.get('door_id') or opening.get('portal_id') or opening.get('window',{}).get('window_id'),
            'axis':axis,'slice_z_m':z,'wall_edge_lo_m':left,'wall_edge_hi_m':right,
            'actual_clear_width_m':width,'declared_interval_width_m':expected,'blocking_walls':blockers,
            'declared_interval_m':[opening['lo'],opening['hi']],'wall_edges_match_declared_interval':edges_match,
            'measurement_basis':basis,
            'passed':width is not None and abs(width-expected) < .001 and edges_match}


def stable_ray_hits(cast_hits, coordinate, *, nudge_m=2e-4, mesh_is_closed=False,
                    error_message='Wall opening ray intersects an unclosed structural mesh'):
    """Recover a ray that lands on a coplanar mesh-partition edge.

    A material-only face partition can put an opening's wall line exactly on a
    shared edge. Blender's ray cast may then report one cap hit instead of the
    two hits from the unchanged closed solid. Even hit sequences retain the
    legacy pairing behavior for both closed and open meshes. Recovery is
    deliberately narrow: only a single-hit ray on a closed mesh is retried,
    and both neighbouring samples must return the same non-empty even hit
    sequence.
    """
    primary = list(cast_hits(coordinate))
    if len(primary) % 2 == 0:
        return primary, coordinate
    if len(primary) != 1 or nudge_m <= 0 or not mesh_is_closed:
        raise ValueError(error_message)
    candidates = []
    for shifted in (coordinate - nudge_m, coordinate + nudge_m):
        hits = list(cast_hits(shifted))
        if len(hits) == 0 or len(hits) % 2:
            continue
        candidates.append((shifted, hits))
    if len(candidates) != 2:
        raise ValueError(error_message)
    first_coordinate, first_hits = candidates[0]
    _, second_hits = candidates[1]
    if len(first_hits) != len(second_hits):
        raise ValueError(error_message)
    tolerance = 1e-5
    if any(abs(a - b) > tolerance for a, b in zip(first_hits, second_hits)):
        raise ValueError(error_message)
    return first_hits, first_coordinate


def _cross(first, second):
    return (first[1] * second[2] - first[2] * second[1],
            first[2] * second[0] - first[0] * second[2],
            first[0] * second[1] - first[1] * second[0])


def _dot(first, second):
    return sum(float(a) * float(b) for a, b in zip(first, second))


def _sub(first, second):
    return tuple(float(a) - float(b) for a, b in zip(first, second))


def _ray_triangle_hit(origin, direction, triangle, epsilon=1e-10):
    """Return (distance, face normal) for a double-precision ray hit."""
    first, second, third = triangle
    edge_one = _sub(second, first)
    edge_two = _sub(third, first)
    normal = _cross(edge_one, edge_two)
    determinant = _dot(edge_one, _cross(direction, edge_two))
    if abs(determinant) <= epsilon:
        return None
    inverse = 1.0 / determinant
    offset = _sub(origin, first)
    barycentric_u = inverse * _dot(offset, _cross(direction, edge_two))
    if barycentric_u < -epsilon or barycentric_u > 1.0 + epsilon:
        return None
    cross_offset = _cross(offset, edge_one)
    barycentric_v = inverse * _dot(direction, cross_offset)
    if barycentric_v < -epsilon or barycentric_u + barycentric_v > 1.0 + epsilon:
        return None
    distance = inverse * _dot(edge_two, cross_offset)
    if distance < -epsilon:
        return None
    return max(0.0, distance), normal


def _mesh_ray_hits(vertices, faces, origin, direction):
    hits = []
    for face_index, face in enumerate(faces):
        indices = tuple(face)
        if len(indices) < 3:
            continue
        for triangle_index in range(1, len(indices) - 1):
            triangle = (vertices[indices[0]], vertices[indices[triangle_index]],
                        vertices[indices[triangle_index + 1]])
            result = _ray_triangle_hit(origin, direction, triangle)
            if result is not None:
                distance, normal = result
                hits.append((distance, normal, face_index))
    return sorted(hits, key=lambda hit: hit[0])


def mesh_ray_intervals(vertices, faces, *, origin, direction, axis,
                       cluster_tolerance=1e-7):
    """Pair exact mesh crossings into solid intervals along an axis ray.

    Adjacent triangles on a coplanar partition edge can report duplicate hits.
    A narrow, double-precision clustering tolerance removes only arithmetic
    duplicates; the outward face normal then determines whether the ray enters
    or exits the closed solid. It deliberately does not reuse the old 0.1 mm
    dedupe window, which could erase a real thin interval.
    """
    hits = _mesh_ray_hits(vertices, faces, tuple(map(float, origin)),
                          tuple(map(float, direction)))
    clusters = []
    for hit in hits:
        if not clusters or hit[0] - clusters[-1][-1][0] > cluster_tolerance:
            clusters.append([hit])
        else:
            clusters[-1].append(hit)
    events = []
    for cluster in clusters:
        signed = [_dot(hit[1], direction) for hit in cluster
                  if abs(_dot(hit[1], direction)) > 1e-10]
        if not signed:
            continue
        entering = sum(value < 0.0 for value in signed)
        exiting = sum(value > 0.0 for value in signed)
        if entering == exiting:
            continue
        events.append((sum(hit[0] for hit in cluster) / len(cluster),
                      -1 if entering > exiting else 1))
    intervals = []
    start = None
    for distance, crossing in events:
        coordinate = float(origin[axis]) + distance * float(direction[axis])
        if crossing < 0:
            if start is None:
                start = coordinate
        elif start is not None:
            if coordinate > start + cluster_tolerance:
                intervals.append((start, coordinate))
            start = None
    if start is not None:
        raise ValueError('Ray exits without a matching mesh crossing')
    return intervals


def enforce_opening_contract(openings,measure,repair=None):
    result=[]
    for opening in openings:
        width=opening['hi']-opening['lo']
        if not opening.get('balcony_connection') and abs(width-1) > .001:
            raise ValueError('Ordinary openings require a one-metre declared interval')
        evidence=measure(opening)
        correction=None
        if not evidence['passed'] and repair is not None:
            correction=repair(opening)
            evidence=measure(opening)
        if not evidence['passed']:
            raise ValueError('Incompatible actual opening geometry: '+str(evidence))
        result.append(dict(evidence,kind=opening.get('kind','door'),repair=correction))
    return result


def opening_records_from_plan(plan):
    records=[]
    height=float(plan.get('wall_height_m',3.5))
    for adjacency in plan.get('topology_adjacencies',[]):
        interval=(adjacency.get('open_interval_m') or adjacency.get('overlap_interval_m')) if adjacency.get('open_connection') else adjacency.get('door_interval_m')
        if not interval:continue
        room_values=set(adjacency.get('room_ids',[])) | set(adjacency.get('room_types',[]))
        records.append({'kind':'open_passage' if adjacency.get('open_connection') else 'door',
                        'door_id':adjacency.get('door_id'),'portal_id':'open__'+'__'.join(adjacency.get('room_ids',[])),
                        'orient':adjacency['wall_orientation'],'const':float(adjacency['wall_line_m']),
                        'lo':float(interval[0]),'hi':float(interval[1]),
                        'height':min(height,float(adjacency.get('opening_height_m',2.4))),
                        'balcony_connection':bool(adjacency.get('open_connection') and 'balcony' in room_values)})
    for door in plan.get('doors',[]):
        if not (door.get('exterior') or len(door.get('room_ids',[])) == 1):continue
        interval=door['door_interval_m']
        records.append({'kind':'door','door_id':door['door_id'],'orient':door['wall_orientation'],
                        'const':float(door['wall_line_m']),'lo':float(interval[0]),'hi':float(interval[1]),
                        'height':min(height,float(door.get('opening_height_m',door.get('door_height_m',2.4))))})
    return records


def measure_blender_opening(bpy,opening,thickness):
    from mathutils import Vector
    import bmesh
    bpy.context.view_layer.update()
    depsgraph=bpy.context.evaluated_depsgraph_get()
    objects=[obj.evaluated_get(depsgraph) for obj in bpy.context.scene.objects
             if obj.type == 'MESH' and obj.name.startswith('wall__')]
    closed_cache={}
    def mesh_is_closed(obj):
        if obj.name not in closed_cache:
            mesh=bmesh.new()
            try:
                mesh.from_mesh(obj.data)
                closed_cache[obj.name]=bool(mesh.edges) and all(edge.is_manifold for edge in mesh.edges)
            finally:
                mesh.free()
        return closed_cache[obj.name]
    axis=0 if opening['orient']=='H' else 1
    perpendicular=1-axis
    z=float(opening.get('slice_z_m',min(1.0,opening['height']/2)))
    direction=Vector((1,0,0) if axis == 0 else (0,1,0))
    slices=[]
    for offset in (-thickness*.49,0,thickness*.49):
        intervals=[]
        for obj in objects:
            bounds=[obj.matrix_world @ Vector(point) for point in obj.bound_box]
            if not min(p[2] for p in bounds) < z < max(p[2] for p in bounds):continue
            object_is_closed=mesh_is_closed(obj)
            start=min(p[axis] for p in bounds)-1.0
            end=max(p[axis] for p in bounds)+1.0
            world_origin=[0.0,0.0,z]
            world_origin[axis]=start
            world_origin[perpendicular]=opening['const']+offset
            world_direction=tuple(direction)
            if object_is_closed:
                world_vertices=[tuple(obj.matrix_world @ vertex.co) for vertex in obj.data.vertices]
                ray_intervals=mesh_ray_intervals(
                    world_vertices,
                    [tuple(poly.vertices) for poly in obj.data.polygons],
                    origin=world_origin,
                    direction=world_direction,
                    axis=axis,
                )
                intervals.extend((low,high,obj.name) for low,high in ray_intervals)
                continue

            # Preserve the legacy Blender path for meshes that are not
            # topologically closed. Even intersections remain valid; only an
            # odd sequence is rejected by stable_ray_hits.
            inverse=obj.matrix_world.inverted()
            local_direction=(inverse.to_3x3() @ direction).normalized()

            def cast_hits(perpendicular_coordinate):
                origin=Vector((0,0,z))
                origin[axis]=start
                origin[perpendicular]=perpendicular_coordinate
                hits=[]
                for _ in range(64):
                    local_origin=inverse @ origin
                    world_end=origin+direction*(end-origin[axis])
                    found,location,normal,index=obj.ray_cast(
                        local_origin,
                        local_direction,
                        distance=(inverse @ world_end-local_origin).length,
                    )
                    if not found:
                        break
                    point=obj.matrix_world @ location
                    if not hits or abs(point[axis]-hits[-1]) > .0001:
                        hits.append(float(point[axis]))
                    origin=point+direction*.0002
                    if origin[axis] >= end:
                        break
                else:
                    raise ValueError('Wall opening ray intersections exceed bounded geometry limit')
                return hits

            hits,_=stable_ray_hits(
                cast_hits,
                opening['const']+offset,
                mesh_is_closed=False,
                error_message='Wall opening ray intersects an unclosed structural mesh: '+obj.name,
            )
            intervals.extend((hits[index],hits[index+1],obj.name)
                             for index in range(0,len(hits),2))
        record=measure_intervals(opening,intervals,z,'evaluated_wall_mesh_ray_intersections')
        record['wall_depth_offset_m']=offset
        slices.append(record)
    widths=[row['actual_clear_width_m'] for row in slices]
    valid=all(width is not None for width in widths)
    result=dict(slices[1])
    result['actual_clear_width_m']=min(widths) if valid else None
    result['wall_depth_slices']=slices
    result['passed']=valid and all(row['passed'] for row in slices)
    return result


def trim_blender_opening(bpy,opening,thickness):
    from mathutils import Vector
    axis=0 if opening['orient']=='H' else 1
    perpendicular=1-axis
    low=[0,0,-.001]
    high=[0,0,float(opening['height'])]
    low[axis],high[axis]=opening['lo'],opening['hi']
    low[perpendicular]=opening['const']-thickness
    high[perpendicular]=opening['const']+thickness
    targets=[]
    for obj in bpy.context.scene.objects:
        if obj.type != 'MESH' or not obj.name.startswith(('wall__','baseboard__')):continue
        points=[obj.matrix_world @ Vector(point) for point in obj.bound_box]
        bounds_low=[min(p[i] for p in points) for i in range(3)]
        bounds_high=[max(p[i] for p in points) for i in range(3)]
        slice_z=min(1.0,opening['height']/2)
        lower_wall=bounds_low[2] < slice_z < bounds_high[2]
        trim=obj.name.endswith('__baseboard') or obj.name.startswith('baseboard__')
        if (lower_wall or trim or opening.get('include_opening_head',False)) and all(min(high[i],bounds_high[i])-max(low[i],bounds_low[i]) > .00001 for i in range(3)):
            targets.append(obj)
    previous=bpy.context.view_layer.objects.active
    selected=list(bpy.context.selected_objects)
    cutter=None
    try:
        bpy.ops.mesh.primitive_cube_add(size=1,location=[(low[i]+high[i])/2 for i in range(3)])
        cutter=bpy.context.object
        cutter.name='RHG_temporary_opening_cut'
        cutter.dimensions=[high[i]-low[i] for i in range(3)]
        bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
        for obj in targets:
            bpy.context.view_layer.objects.active=obj
            modifier=obj.modifiers.new('RHG_opening_clearance','BOOLEAN')
            modifier.operation='DIFFERENCE'
            modifier.solver='EXACT'
            modifier.object=cutter
            while obj.modifiers.find(modifier.name) > 0:
                bpy.ops.object.modifier_move_up(modifier=modifier.name)
            bpy.ops.object.modifier_apply(modifier=modifier.name)
    finally:
        if cutter is not None:bpy.data.objects.remove(cutter,do_unlink=True)
        bpy.ops.object.select_all(action='DESELECT')
        for obj in selected:
            if obj.name in bpy.data.objects:obj.select_set(True)
        if previous and previous.name in bpy.data.objects:bpy.context.view_layer.objects.active=previous
        bpy.context.view_layer.update()
    return {'trimmed_wall_names':[obj.name for obj in targets],'opening_cut_world_bbox_m':[low,high],
            'method':'Blender_exact_boolean_difference_only_at_required_opening'}


def audit_blender_openings(bpy,openings,thickness,*,repair=False):
    return enforce_opening_contract(openings,lambda opening:measure_blender_opening(bpy,opening,thickness),
                                    (lambda opening:trim_blender_opening(bpy,opening,thickness)) if repair else None)
