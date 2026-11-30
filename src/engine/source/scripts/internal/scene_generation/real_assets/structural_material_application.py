"""Apply selected PBR finishes only to explicit structural object/material slots."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import re

ROLES = {'interior_wall', 'door_leaf', 'door_frame'}
FLOOR_ROLES = {'floor_dry','floor_wet'}


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def structural_role(object_name, material_name='', entity_id=None):
    name, material = object_name.lower(), material_name.lower()
    if entity_id or name.startswith('entity__'):
        return None
    if any(token in material for token in ('glass','metal','chrome','hardware','handle','hinge')):
        return None
    if name.startswith(('shell_internal_wall_', 'wall__', 'wall_cap_')):
        return 'interior_wall'
    if name.startswith(('interior_door_leaf_', 'door_leaf_', 'door_panel_')):
        return 'door_leaf'
    if name.startswith(('interior_door_frame_', 'door_frame_')):
        return 'door_frame'
    # The header above an interior portal is wall geometry, not the wood frame.
    if name.startswith('interior_door_header_'):
        return 'interior_wall'
    return None


def validate_material_manifest(manifest):
    roles = manifest.get('roles', {})
    room_roles=set(manifest.get('room_wall_roles',{}).values())
    if any(not role.startswith('interior_wall__room__') or role not in roles for role in room_roles):
        raise ValueError('Invalid selected room wall role')
    if not ROLES.issubset(roles) or set(roles)-ROLES-FLOOR_ROLES-room_roles:
        raise ValueError('Structural finishes require wall, door leaf and door frame roles')
    if any(role not in FLOOR_ROLES or role not in roles
           for role in manifest.get('room_floor_roles',{}).values()):
        raise ValueError('Invalid or missing selected room floor role')
    for role, spec in roles.items():
        if not spec.get('material_id') or not spec.get('family_id'):
            raise ValueError('Missing selected material or family identity: ' + role)
        scale = spec.get('texture_scale_m')
        if not isinstance(scale, (list,tuple)) or len(scale) != 2 or not all(math.isfinite(float(v)) and float(v) > 0 for v in scale):
            raise ValueError('Invalid physical texture scale: ' + role)
        channels = spec.get('channels', {})
        required={'baseColor','roughness','normal'} if role in FLOOR_ROLES else {'baseColor','roughness'}
        if not required.issubset(channels):
            raise ValueError('Missing required selected source channels: ' + role)
        if 'normal' in channels and spec.get('normal_convention') != 'OpenGL':
            raise ValueError('Selected normals require declared OpenGL convention')
        for channel, record in channels.items():
            path = Path(record['source_path'])
            if not path.is_file() or sha256(path) != record.get('sha256'):
                raise ValueError('Selected texture source changed: ' + role + '/' + channel)
            conversion = record.get('conversion')
            if conversion and (sha256(conversion['source_path']) != conversion['source_sha256']
                               or conversion['sha256'] != record['sha256']):
                raise ValueError('Selected normal conversion source changed: ' + role)
    leaf, frame = roles['door_leaf'], roles['door_frame']
    if any(leaf.get(key) != frame.get(key) for key in ('family_id','material_id','channels','texture_scale_m')):
        raise ValueError('Door leaf and frame must use the same selected source family')


def floor_assignment_failures(manifest):
    required=manifest.get('room_floor_roles',{})
    assignments=manifest.get('assignments',[])
    failures=[]
    continuous = manifest.get('floor_geometry_schema') == 'rhg.continuous-room-partitioned-floor.v1'
    for room,role in required.items():
        if role not in FLOOR_ROLES or role not in manifest.get('roles',{}):
            failures.append({'invalid_selected_floor_role':room})
        expected_object = 'floor__whole_house' if continuous else 'floor__'+room
        matching = [row for row in assignments if row.get('room_id') == room
                    and row.get('role') == role and row.get('object_name') == expected_object]
        if continuous:
            rooms = manifest.get('floor_region_room_ids', [])
            expected_index = rooms.index(room) + 1 if room in rooms else None
            matching = [row for row in matching if row.get('material_slot_index') == expected_index]
        if len(matching) != 1:
            failures.append({'selected_room_floor_assignment_missing':room})
    for row in assignments:
        expected_object = 'floor__whole_house' if continuous else 'floor__'+str(row.get('room_id'))
        if row.get('role') in FLOOR_ROLES and (required.get(row.get('room_id')) != row['role']
                or row.get('object_name') != expected_object):
            failures.append({'unexpected_floor_assignment':row.get('object_name')})
    return failures


def ensure_image_readable(image, role):
    if image is None:
        raise ValueError('Selected structural image is missing: ' + role)
    if not image.has_data:
        try:
            _ = image.pixels[0]
        except (RuntimeError, IndexError) as error:
            raise ValueError('Selected structural image failed to decode: ' + role) from error
    if not image.has_data or min(image.size) <= 0:
        raise ValueError('Selected structural image failed to decode: ' + role)


def _build_material(bpy, original, role, spec, renderer):
    material = original.copy()
    material.name = 'RHG_Selected_' + role + '_' + re.sub(r'[^a-zA-Z0-9_]', '_', spec['material_id'])
    material.use_nodes = True
    material.node_tree.nodes.clear()
    bsdf = material.node_tree.nodes.new('ShaderNodeBsdfPrincipled')
    bsdf.name = 'Principled BSDF'
    bsdf.inputs['Roughness'].default_value = float(spec.get('roughness_default', .65))
    output = material.node_tree.nodes.new('ShaderNodeOutputMaterial')
    material.node_tree.links.new(bsdf.outputs['BSDF'], output.inputs['Surface'])
    keys = {'baseColor':'base_color_texture_path','normal':'normal_texture_path','roughness':'roughness_texture_path'}
    target = {keys[channel]:record['source_path'] for channel,record in spec['channels'].items() if channel in keys}
    target['normal_strength'] = float(spec.get('normal_strength', 1.0))
    touched, missing, connected = renderer._apply_asset_library_pbr_nodes_v10_49(bpy, material, target)
    required={'base_color','roughness','normal'} if role in FLOOR_ROLES else {'base_color','roughness'}
    if not touched or missing or not required.issubset(connected):
        raise ValueError('Selected structural PBR application failed: ' + role)
    geometry = material.node_tree.nodes.new('ShaderNodeNewGeometry')
    mapping = material.node_tree.nodes.new('ShaderNodeMapping')
    sx, sy = spec['texture_scale_m']
    mapping.inputs['Scale'].default_value = (1/float(sx),1/float(sy),1/float(sy))
    material.node_tree.links.new(geometry.outputs['Position'],mapping.inputs['Vector'])
    for node in material.node_tree.nodes:
        if node.bl_idname != 'ShaderNodeTexImage':
            continue
        for link in list(node.inputs['Vector'].links):
            material.node_tree.links.remove(link)
        material.node_tree.links.new(mapping.outputs['Vector'],node.inputs['Vector'])
        node.projection = 'BOX'
        node.projection_blend = .05
        ensure_image_readable(node.image, role)
    material['structural_material_role'] = role
    material['structural_material_id'] = spec['material_id']
    material['structural_family_id'] = spec['family_id']
    return material


def room_wall_face_role(manifest,center,normal):
    """Classify only a room's inward vertical wall face, never the opposite side."""
    x,y,_=center; nx,ny,nz=normal
    if abs(nz)>.15:return None
    tolerance=.35
    for rid,bounds in manifest.get('room_wall_bounds',{}).items():
        x0,y0,x1,y1=bounds
        if ((abs(x-x0)<=tolerance and y0-1e-5<=y<=y1+1e-5 and nx>.85) or
            (abs(x-x1)<=tolerance and y0-1e-5<=y<=y1+1e-5 and nx<-.85) or
            (abs(y-y0)<=tolerance and x0-1e-5<=x<=x1+1e-5 and ny>.85) or
            (abs(y-y1)<=tolerance and x0-1e-5<=x<=x1+1e-5 and ny<-.85)):
            return manifest['room_wall_roles'][rid]
    return None


def face_distance_measurement(vertices,distance_to_surface,*,area_m2):
    """Measure the vertex-mean face centre, keeping doubles until the BVH query.

    Area is supplied from the original face in world square metres; longest
    edge uses the polygon boundary. No tessellation samples are queried.
    """
    center=tuple(math.fsum(p[i] for p in vertices)/len(vertices) for i in range(3))
    distance=distance_to_surface(center)
    return dict(distance_m=distance if math.isfinite(distance) else math.inf,area_m2=area_m2,
                longest_edge_m=max(math.dist(a,b) for a,b in zip(vertices,vertices[1:]+vertices[:1])),
                point_type='vertex_mean')


_FLOAT32_EPS = 2 ** -23
_DEGENERATE_FACE_AREA_M2 = 1e-12


def _vector_sub(a, b):
    return tuple(float(a[i]) - float(b[i]) for i in range(3))


def _vector_dot(a, b):
    return math.fsum(float(a[i]) * float(b[i]) for i in range(3))


def _vector_cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _vector_normalized(vector):
    length = math.sqrt(_vector_dot(vector, vector))
    if not math.isfinite(length) or length <= 1e-12:
        return None
    return tuple(float(value) / length for value in vector)


def _polygon_area(vertices):
    if len(vertices) < 3:
        return 0.0
    origin = vertices[0]
    area_vector = [0.0, 0.0, 0.0]
    for index in range(1, len(vertices) - 1):
        cross = _vector_cross(_vector_sub(vertices[index], origin),
                              _vector_sub(vertices[index + 1], origin))
        for axis in range(3):
            area_vector[axis] += cross[axis]
    return .5 * math.sqrt(_vector_dot(area_vector, area_vector))


def _projected_point_in_polygon(point, polygon, normal, tolerance):
    """Test a 3-D point against an original planar face in its dominant 2-D projection."""
    axis = max(range(3), key=lambda index: abs(normal[index]))
    tangential = [index for index in range(3) if index != axis]
    px, py = (point[index] for index in tangential)
    projected = [(vertex[tangential[0]], vertex[tangential[1]]) for vertex in polygon]
    inside = False
    for first, second in zip(projected, projected[1:] + projected[:1]):
        ax, ay = first
        bx, by = second
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if length > 0:
            cross = (px - ax) * dy - (py - ay) * dx
            if abs(cross) <= tolerance * max(1.0, length):
                if (min(ax, bx) - tolerance <= px <= max(ax, bx) + tolerance
                        and min(ay, by) - tolerance <= py <= max(ay, by) + tolerance):
                    return True
        if (ay > py) != (by > py):
            intersection_x = ax + (py - ay) * dx / (by - ay)
            if px <= intersection_x + tolerance:
                inside = not inside
    return inside


def _point_to_segment_distance(point, first, second):
    """Return the exact double-precision distance from a point to a segment."""
    edge = _vector_sub(second, first)
    length_squared = _vector_dot(edge, edge)
    if length_squared <= 1e-24:
        return math.dist(point, first)
    offset = _vector_sub(point, first)
    parameter = max(0.0, min(1.0, _vector_dot(offset, edge) / length_squared))
    closest = tuple(float(first[index]) + parameter * edge[index] for index in range(3))
    return math.dist(point, closest)


def _point_to_face_distance(point, source_face):
    """Measure point-to-polygon distance without a float32 spatial index."""
    polygon = [tuple(map(float, value)) for value in source_face.get('points', ())]
    normal = _vector_normalized(source_face.get('normal', ()))
    if len(polygon) < 3 or normal is None:
        return math.inf
    signed_distance = _vector_dot(_vector_sub(point, polygon[0]), normal)
    projection = tuple(float(point[index]) - signed_distance * normal[index]
                       for index in range(3))
    if _projected_point_in_polygon(projection, polygon, normal, 1e-9):
        return abs(signed_distance)
    return min(_point_to_segment_distance(point, first, second)
               for first, second in zip(polygon, polygon[1:] + polygon[:1]))


def exact_face_surface_distance(vertices, source_face):
    """Return the maximum exact distance of face vertices to their source face.

    The source face is the correspondence selected by the projection/plane
    matcher.  This keeps the check tied to the original face rather than to a
    float32 nearest-surface query that may choose another wall side.
    """
    return max((_point_to_face_distance(tuple(map(float, point)), source_face)
                for point in vertices), default=math.inf)


def partition_face_correspondence(vertices, normal, original_faces, *, face_index=None):
    """Match a subdivided face to its source without nearest-surface ambiguity.

    ``BVHTree.find_nearest`` can select a thin wall's opposite side or a cap when
    a concave face's vertex mean falls outside its source polygon. Matching uses
    all partition vertices, the source polygon footprint, and its plane. A
    reversed face therefore keeps a geometric match and reports normal error.
    """
    points = [tuple(map(float, point)) for point in vertices]
    partition_normal = _vector_normalized(normal)
    area_m2 = _polygon_area(points)
    result_base = dict(face_index=face_index, area_m2=area_m2,
                       point_type='vertex_plane')
    if partition_normal is None or area_m2 <= _DEGENERATE_FACE_AREA_M2:
        return dict(result_base, skipped=True, skip_reason='degenerate')

    longest_edge_m = max((math.dist(a, b) for a, b in zip(points, points[1:] + points[:1])),
                         default=0.0)
    max_coordinate = max((abs(value) for point in points for value in point), default=0.0)
    tolerance = max(1e-7, 8 * _FLOAT32_EPS * max(1.0, max_coordinate),
                    1e-7 * max(1.0, longest_edge_m))
    candidates = []
    for ordinal, original in enumerate(original_faces):
        original_points = [tuple(map(float, point)) for point in original.get('points', ())]
        original_normal = _vector_normalized(original.get('normal', ()))
        if original_normal is None or len(original_points) < 3:
            continue
        plane_residual = max(abs(_vector_dot(_vector_sub(point, original_points[0]),
                                             original_normal)) for point in points)
        projected_vertices = sum(
            _projected_point_in_polygon(point, original_points, original_normal, tolerance)
            for point in points)
        normal_dot = _vector_dot(partition_normal, original_normal)
        containment_rank = 0 if projected_vertices == len(points) else (1 if projected_vertices else 2)
        candidates.append((containment_rank, plane_residual, -normal_dot, ordinal,
                           original, normal_dot, projected_vertices))

    if not candidates:
        return dict(result_base, skipped=False, distance_m=math.inf,
                    normal_dot=-math.inf, normal_error=math.inf,
                    original_face_index=None, match_method='unmatched',
                    longest_edge_m=longest_edge_m, projected_vertex_count=0,
                    projected_vertex_total=len(points))

    _, plane_residual, _, _, original, normal_dot, projected_vertices = min(
        candidates, key=lambda row: row[:4])
    return dict(result_base, skipped=False, distance_m=plane_residual,
                normal_dot=normal_dot, normal_error=1.0 - normal_dot,
                original_face_index=original.get('face_index'),
                match_method='vertex_projection_and_plane',
                longest_edge_m=longest_edge_m,
                projected_vertex_count=projected_vertices,
                projected_vertex_total=len(points))


def partition_precision_diagnostic(object_name,points,before,after,*,vertex_displacement,
                                   surface_distance,face_distance,normal_error,face_distance_details=None,
                                   face_match_summary=None):
    """Pure numeric gate; length is in world metres, normal error dimensionless.

    Area/volume retain the former max(absolute, relative) comparison, using the
    bounded pointwise tolerance. Their thresholds carry m2/m3;
    the independent vertex/surface/bounds gates always enforce the length cap.
    """
    from structural_surface_resolution import precision_tolerance,PRECISION_CAP_M,json_safe_diagnostic
    tol=precision_tolerance(points)
    metrics=dict(vertex_displacement=vertex_displacement,surface_distance=surface_distance,
                 face_distance=face_distance,normal_error=normal_error)
    # Surface distance is measured against the matched original faces in
    # double precision. Vertex displacement, bounds, area, volume and normals
    # keep their independent, stricter gates.
    metric_thresholds=dict(vertex_displacement=tol,surface_distance=PRECISION_CAP_M,
                           face_distance=PRECISION_CAP_M,normal_error=1e-5)
    thresholds=dict(volume_m3=tol*max(1.,before['volume']),
                    area_m2=tol*max(1.,before['area']),bounds_m=tol,
                    normal_error=metric_thresholds['normal_error'])
    deltas={key:abs(before[key]-after[key]) for key in ('volume','area')}
    deltas['bounds']=max(abs(a-b) for old,new in zip(before['bounds'],after['bounds']) for a,b in zip(old,new))
    failures=[key for key,value in metrics.items()
              if not math.isfinite(value) or value>metric_thresholds[key]]
    failures.extend(key for key,threshold in (('volume',thresholds['volume_m3']),('area',thresholds['area_m2']),('bounds',tol))
                    if not math.isfinite(deltas[key]) or deltas[key]>threshold)
    record=dict(stage='room_wall_partition',object_name=object_name,passed=not failures,
                tolerance_m=tol,absolute_cap_m=PRECISION_CAP_M,
                max_abs_coordinate=max(abs(v) for p in points for v in p),
                metrics=metrics,metric_thresholds=metric_thresholds,
                metric_units=dict(vertex_displacement='m',surface_distance='m',
                                                face_distance='m',normal_error='1'),
                face_distance_details=face_distance_details,
                comparison_tolerances=thresholds,deltas=deltas,before=before,after=after,failures=failures)
    if face_match_summary is not None:
        record['face_match_summary']=face_match_summary
    return json_safe_diagnostic(record)


def partition_room_wall_slots(obj,manifest,diagnostic_dir=None):
    """Split coplanar faces at room bounds and assign slots without moving surfaces.

    Some exterior walls span rooms. Bisecting at bounds keeps the neighbouring
    room's polygons on their original material and preserves the wall volume.
    """
    if not manifest.get('room_wall_roles'):return {}
    import bmesh
    from mathutils import Vector
    from mathutils.kdtree import KDTree
    from structural_surface_resolution import StructuralPrecisionError,write_precision_diagnostic
    bounds=manifest.get('room_wall_bounds',{})
    world=[obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
    relevant={rid:b for rid,b in bounds.items() if
        min(v.x for v in world)<=b[2]+.35 and max(v.x for v in world)>=b[0]-.35 and
        min(v.y for v in world)<=b[3]+.35 and max(v.y for v in world)>=b[1]-.35}
    if not relevant:return {}
    original_count=len(obj.material_slots)
    wall_slots={i for i,slot in enumerate(obj.material_slots) if slot.material is not None
                and structural_role(obj.name,slot.material.name,obj.get('entity_id'))=='interior_wall'}
    if not wall_slots:return {}
    mesh=bmesh.new();mesh.from_mesh(obj.data)
    mesh.verts.ensure_lookup_table()
    original_vertices=[obj.matrix_world @ vertex.co for vertex in mesh.verts]
    normal_matrix=obj.matrix_world.to_3x3().inverted().transposed()
    determinant=abs(obj.matrix_world.to_3x3().determinant())
    def measurements():
        vertices=[obj.matrix_world @ v.co for v in mesh.verts]
        return dict(volume=abs(mesh.calc_volume())*determinant,
                    area=math.fsum(face.calc_area()*determinant*(normal_matrix @ face.normal).length for face in mesh.faces),
                    bounds=[[min(v[i] for v in vertices),max(v[i] for v in vertices)] for i in range(3)])
    mesh.normal_update()
    mesh.faces.ensure_lookup_table()
    original_faces=[]
    for face in mesh.faces:
        original_points=[tuple(obj.matrix_world @ vertex.co) for vertex in face.verts]
        original_normal=(normal_matrix @ face.normal).normalized()
        original_faces.append(dict(face_index=face.index,points=original_points,
                                   normal=tuple(original_normal)))
    original_faces_by_index={face['face_index']:face for face in original_faces}
    before=measurements()
    inverse=obj.matrix_world.inverted()
    for axis,value in sorted({(axis,b[index]) for b in relevant.values() for axis,index in ((0,0),(0,2),(1,1),(1,3))}):
        point=Vector((0,0,0));point[axis]=value
        normal=Vector((0,0,0));normal[axis]=1
        bmesh.ops.bisect_plane(mesh,geom=list(mesh.verts)+list(mesh.edges)+list(mesh.faces),
            dist=1e-6,plane_co=inverse @ point,
            plane_no=obj.matrix_world.to_3x3().transposed() @ normal,
            clear_inner=False,clear_outer=False)
    mesh.normal_update()
    kd=KDTree(len(mesh.verts))
    for index,vertex in enumerate(mesh.verts):kd.insert(obj.matrix_world @ vertex.co,index)
    kd.balance()
    vertex_displacement=max(kd.find(co)[2] for co in original_vertices)
    mesh.faces.index_update()
    face_measurements=[]
    skipped_degenerate_faces=0
    unmatched_faces=0
    for face in mesh.faces:
        face_points=[tuple(obj.matrix_world @ vertex.co) for vertex in face.verts]
        face_normal=(normal_matrix @ face.normal).normalized()
        match=partition_face_correspondence(face_points,tuple(face_normal),original_faces,
                                             face_index=face.index)
        if match.get('skipped'):
            skipped_degenerate_faces+=1
            continue
        if match.get('original_face_index') is None:
            unmatched_faces+=1
            match['surface_distance_m']=math.inf
        else:
            source_face=original_faces_by_index.get(match['original_face_index'])
            match['surface_distance_m']=(exact_face_surface_distance(face_points,source_face)
                                         if source_face is not None else math.inf)
        match['area_m2']=face.calc_area()*determinant*(normal_matrix @ face.normal).length
        face_measurements.append(match)
    if face_measurements:
        face_distance_details=max(face_measurements,key=lambda record:record['distance_m'])
        face_distance=max(record['distance_m'] for record in face_measurements)
        surface_distance=max(record['surface_distance_m'] for record in face_measurements)
        normal_error=max(record['normal_error'] for record in face_measurements)
    else:
        face_distance_details=dict(face_index=None,distance_m=math.inf,area_m2=0.,
                                   longest_edge_m=0.,point_type='vertex_plane',
                                   match_method='no_nondegenerate_faces')
        face_distance=surface_distance=normal_error=math.inf
    face_match_summary=dict(matched_face_count=len(face_measurements),
                            skipped_degenerate_face_count=skipped_degenerate_faces,
                            unmatched_face_count=unmatched_faces)
    after=measurements()
    diagnostic=partition_precision_diagnostic(obj.name,original_vertices,before,after,
        vertex_displacement=vertex_displacement,surface_distance=surface_distance,
        face_distance=face_distance,normal_error=normal_error,face_distance_details=face_distance_details,
        face_match_summary=face_match_summary)
    try:
        write_precision_diagnostic(diagnostic,diagnostic_dir)
        if not diagnostic['passed']:
            message=('Room wall partition moved original vertices or left original face planes'
                     if any(key in diagnostic['failures'] for key in diagnostic['metrics']) else
                     'Room wall material partition changed wall extent, area or volume')
            raise StructuralPrecisionError(message,diagnostic)
    except Exception:
        mesh.free()
        raise
    mesh.to_mesh(obj.data);mesh.free();obj.data.update()
    manifest.setdefault('wall_surface_partitions',[]).append(dict(object_name=obj.name,
        before=before,after=after,geometry_preserved=True,
        original_vertex_max_distance_m=vertex_displacement,original_surface_max_distance_m=max(surface_distance,face_distance),
        original_plane_normal_max_error=normal_error,precision_diagnostic=diagnostic,
        operation='coplanar_face_subdivision_only'))
    slot_roles={}
    normal_matrix=obj.matrix_world.to_3x3().inverted().transposed()
    role_slots={}
    for face in obj.data.polygons:
        if face.material_index not in wall_slots:continue
        center=obj.matrix_world @ face.center
        normal=(normal_matrix @ face.normal).normalized()
        role=room_wall_face_role(manifest,center,normal)
        if role is None:continue
        if role not in role_slots:
            original=obj.material_slots[face.material_index].material
            obj.data.materials.append(original.copy())
            index=original_count+len(role_slots)
            role_slots[role]=index;slot_roles[index]=role
        face.material_index=role_slots[role]
    return slot_roles


def apply_structural_materials(bpy, manifest, shell_names, renderer, material_record, diagnostic_dir=None):
    validate_material_manifest(manifest)
    result = copy.deepcopy(manifest)
    assignments, materials = [], {}
    counts = {role:0 for role in result['roles']}
    slab_schema = 'rhg.continuous-room-partitioned-floor.v1'
    floor_object = next((obj for obj in bpy.context.scene.objects
                         if obj.name == 'floor__whole_house' and obj.type == 'MESH'), None)
    floor_region_room_ids = []
    if floor_object is not None:
        try:
            floor_region_room_ids = json.loads(floor_object.get('floor_region_room_ids', '[]'))
        except (TypeError, json.JSONDecodeError) as error:
            raise ValueError('Continuous floor slab room mapping is invalid') from error
        if (floor_object.get('floor_slab_schema') != slab_schema
                or not isinstance(floor_region_room_ids, list)
                or any(not isinstance(room_id, str) or not room_id for room_id in floor_region_room_ids)
                or len(floor_object.material_slots) != len(floor_region_room_ids) + 1):
            raise ValueError('Continuous floor slab material regions are invalid')
        if set(floor_region_room_ids) != set(result.get('room_floor_roles', {})):
            raise ValueError('Selected floor roles do not cover every slab room region')
        result['floor_geometry_schema'] = slab_schema
        result['floor_region_room_ids'] = floor_region_room_ids
    for obj in sorted(bpy.context.scene.objects,key=lambda item:item.name):
        if obj.name not in shell_names or obj.type != 'MESH' or obj.get('entity_id'):
            continue
        room_wall_slots=partition_room_wall_slots(obj,result,diagnostic_dir) if structural_role(obj.name)=='interior_wall' else {}
        for index, slot in enumerate(obj.material_slots):
            original = slot.material
            if original is None:
                continue
            role = room_wall_slots.get(index) or structural_role(obj.name,original.name,obj.get('entity_id'))
            room_id = obj.name[len('floor__'):] if obj.name.startswith('floor__') else None
            if obj is floor_object:
                if index == 0:
                    continue
                room_id = floor_region_room_ids[index - 1]
                role = result.get('room_floor_roles', {}).get(room_id)
            elif room_id and not any(token in original.name.lower() for token in ('glass','metal','hardware')):
                role = result.get('room_floor_roles',{}).get(room_id)
            if role in result.get('room_wall_roles',{}).values():
                room_id=next(rid for rid,value in result['room_wall_roles'].items() if value==role)
            if role is None:
                continue
            spec = result['roles'][role]
            if role not in materials:
                materials[role] = _build_material(bpy,original,role,spec,renderer)
            slot.material = materials[role]
            surface_id = hashlib.sha256(json.dumps([result.get('scene_id'),obj.name,index],separators=(',',':')).encode()).hexdigest()
            obj['structural_object_id'] = obj.name
            assignments.append({'surface_id':surface_id,'object_name':obj.name,'material_slot_index':index,'role':role,
                                'object_material_slot_count':len(obj.material_slots),
                                'material_id':spec['material_id'],'family_id':spec['family_id'],
                                'material_name':slot.material.name,
                                'room_id':room_id,
                                'material_signature_sha256':material_record(slot.material)['signature_sha256'],
                                'uv_policy':'world_box_metres','texture_scale_m':spec['texture_scale_m'],
                                'projection':'BOX','projection_blend':.05})
            counts[role] += 1
    if any(counts[role] == 0 for role in ('interior_wall','door_leaf')):
        raise ValueError('Required structural targets absent: ' + str(counts))
    result['assignments'] = assignments
    if floor_assignment_failures(result):
        raise ValueError('Required floor room targets absent')
    result['application'] = {'passed':True,'role_surface_counts':counts,'furniture_materials_touched':False,
                             'target_absent_roles':[role for role,count in counts.items() if count == 0],
                             'target_absence_reasons':{role:('baseline_has_no_door_frame_geometry; existing_door_leaf_oak_no_frame_contract'
                                                       if role=='door_frame' else 'no_matching_inward_room_wall_faces'
                                                       if role in result.get('room_wall_roles',{}).values() else 'no_matching_structural_target')
                                                       for role,count in counts.items() if count == 0},
                             'all_declared_roles_applied':all(count > 0 for count in counts.values()),
                             'application_module_sha256':sha256(__file__),
                             'assignment_sha256':hashlib.sha256(json.dumps(assignments,sort_keys=True).encode()).hexdigest(),
                             'usd_assignment_verification':'pending_actual_export'}
    return result
