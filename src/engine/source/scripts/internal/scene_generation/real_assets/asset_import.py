#!/usr/bin/env python3
"""Replace fixed-layout furniture with verified real assets inside Blender."""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import math
import os
import struct
from pathlib import Path
import sys
from types import SimpleNamespace


_dependency_memo = None


def set_dependency_memo(memo):
    global _dependency_memo
    _dependency_memo = memo


def canonical_image_path(filepath, *, blend_filepath=None):
    """Resolve absolute and Blender-relative texture paths to one filesystem identity."""
    raw = str(filepath or '').strip()
    if not raw:
        return ''
    resolved = None
    try:
        import bpy
        resolved = bpy.path.abspath(raw)
    except (ImportError, AttributeError, RuntimeError):
        if raw.startswith('//'):
            base = Path(blend_filepath).expanduser().parent if blend_filepath else Path.cwd()
            resolved = str(base / raw[2:])
        else:
            resolved = raw
    return str(Path(resolved).expanduser().resolve(strict=False))


def sha256(path):
    if _dependency_memo is not None:
        return _dependency_memo.digest(path)
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')
    os.replace(temporary, path)


def validate_entities(entities):
    if not entities:
        raise ValueError('Empty furniture entity contract')
    ids = set()
    for item in entities:
        entity_id = item['entity_id']
        if entity_id in ids:
            raise ValueError(f'Duplicate entity: {entity_id}')
        ids.add(entity_id)
        if str(item.get('asset_id', '')).startswith('procedural') or item.get('suffix') == '.procedural':
            raise ValueError(f'Procedural furniture prohibited: {entity_id}')
        for field, hash_field in [('canonical_path', 'asset_sha256'), ('runtime_path', 'runtime_sha256')]:
            if field == 'runtime_path' and not item.get(field):
                continue
            expected = item.get(hash_field)
            if not isinstance(expected, str) or len(expected) != 64 or sha256(item[field]) != expected:
                raise ValueError(f'{hash_field} mismatch or missing: {entity_id}')
        transform = item.get('canonical_transform', [])
        if len(transform) != 16 or not all(math.isfinite(float(x)) for x in transform):
            raise ValueError(f'Invalid canonical transform: {entity_id}')


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def plain(value):
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    try:
        return [plain(x) for x in value]
    except TypeError:
        return str(value)


def material_record(material, seen=None):
    if material is None:
        raise ValueError('Empty material slot in imported furniture')
    nodes, links, images = [], [], []
    tree = material.node_tree
    seen = set() if seen is None else set(seen)
    if tree and tree.as_pointer() in seen:
        raise ValueError(f'Cyclic material node group: {material.name}')
    if tree:
        seen.add(tree.as_pointer())
        if hasattr(material, 'bl_rna') and material.use_nodes:
            outputs = [node for node in tree.nodes if node.bl_idname == 'ShaderNodeOutputMaterial' and getattr(node, 'is_active_output', True)]
            if not any(node.inputs.get('Surface') and node.inputs['Surface'].is_linked for node in outputs):
                raise ValueError(f'Imported source material has no connected surface shader: {material.name}')
    if tree:
        for node in tree.nodes:
            properties = {}
            for prop in node.bl_rna.properties:
                if prop.identifier in {'rna_type', 'name', 'label', 'location', 'dimensions', 'width', 'height', 'select', 'parent'}:
                    continue
                if prop.type in {'BOOLEAN', 'INT', 'FLOAT', 'STRING', 'ENUM'}:
                    try:
                        properties[prop.identifier] = plain(getattr(node, prop.identifier))
                    except (AttributeError, TypeError):
                        pass
            record = {'name': node.name, 'type': node.bl_idname, 'properties': properties,
                      'inputs': [{'name': s.name, 'value': plain(s.default_value)} for s in node.inputs if hasattr(s, 'default_value')]}
            if getattr(node, 'image', None):
                image = node.image
                connected = any(link.from_node == node for link in tree.links)
                blend_filepath = ''
                try:
                    import bpy
                    blend_filepath = str(getattr(bpy.data, 'filepath', '') or '')
                except (ImportError, AttributeError, RuntimeError):
                    pass
                entry = {'node': node.name, 'path': canonical_image_path(image.filepath, blend_filepath=blend_filepath), 'size': list(image.size),
                         'loaded': bool(image.has_data), 'connected': connected,
                         'packed': bool(image.packed_file), 'color_space': image.colorspace_settings.name}
                images.append(entry)
                record['image'] = {key: value for key, value in entry.items() if key not in ('loaded', 'packed')}
            elif node.bl_idname == 'ShaderNodeTexImage':
                raise ValueError(f'Missing image in material {material.name}, node {node.name}')
            if getattr(node, 'color_ramp', None):
                record['color_ramp'] = [(e.position, list(e.color)) for e in node.color_ramp.elements]
            if getattr(node, 'node_tree', None):
                group = SimpleNamespace(name=node.node_tree.name, node_tree=node.node_tree, use_nodes=True, diffuse_color=(0, 0, 0, 0))
                nested = material_record(group, seen)
                record['node_group'] = nested['node_graph']
                images.extend(nested['images'])
            nodes.append(record)
        links = sorted((l.from_node.name, l.from_socket.identifier, l.to_node.name, l.to_socket.identifier) for l in tree.links)
    signature = {'use_nodes': material.use_nodes, 'diffuse_color': list(material.diffuse_color),
                 'nodes': sorted(nodes, key=lambda x: x['name']), 'links': links}
    return {'name': material.name, 'signature_sha256': hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest(),
            'images': images, 'node_graph': signature}


def mesh_bounds(meshes):
    points = [tuple(obj.matrix_world @ vertex.co) for obj in meshes for vertex in obj.data.vertices]
    if len(points) < 3:
        raise ValueError('Imported mesh geometry is empty')
    low = [min(p[i] for p in points) for i in range(3)]
    high = [max(p[i] for p in points) for i in range(3)]
    return low, high


def geometry_signature(obj):
    digest = hashlib.sha256()
    for row in obj.matrix_world:
        digest.update(struct.pack('4d', *row))
    for vertex in obj.data.vertices:
        digest.update(struct.pack('3d', *vertex.co))
    for polygon in obj.data.polygons:
        digest.update(struct.pack(f'{len(polygon.vertices)}I', *polygon.vertices))
    return digest.hexdigest()


COUNTER_COMPONENT_SHA256 = '54cb9e726301972d2cbb45b2cb887abccda7503cd42c765c2f5d959b833c8bcd'


def reflected_counter_winding_required(item):
    matrix = item['canonical_transform']
    determinant = (matrix[0] * (matrix[5] * matrix[10] - matrix[6] * matrix[9])
                   - matrix[1] * (matrix[4] * matrix[10] - matrix[6] * matrix[8])
                   + matrix[2] * (matrix[4] * matrix[9] - matrix[5] * matrix[8]))
    if determinant >= 0:
        return False
    variant = item.get('source_geometry_variant', {})
    scale = float(item.get('uniform_scale', 1))
    expected = [-scale, 0, 0, 0, 0, scale, 0, 0, 0, 0, scale, 0, 0, 0, 0, 1]
    if (variant.get('kind') != 'counter_long_axis_reflection'
            or variant.get('source_wrapper_sha256') != COUNTER_COMPONENT_SHA256
            or item.get('runtime_sha256') != COUNTER_COMPONENT_SHA256
            or item.get('layout_slot_id') != 'kitchen_counter'
            or item.get('canonical_front_axis') != '+Y'
            or any(abs(float(a) - b) > 1e-7 for a, b in zip(matrix, expected))):
        raise ValueError('Unverified negative-determinant source geometry variant')
    return True


def correct_verified_reflection_winding(item, meshes):
    if not reflected_counter_winding_required(item):
        return None
    import bmesh
    records = []
    for obj in meshes:
        uv_before = [[tuple(loop.uv) for loop in layer.data] for layer in obj.data.uv_layers]
        editable = bmesh.new()
        editable.from_mesh(obj.data)
        bmesh.ops.reverse_faces(editable, faces=list(editable.faces))
        editable.to_mesh(obj.data)
        editable.free()
        obj.data.update()
        uv_after = [[tuple(loop.uv) for loop in layer.data] for layer in obj.data.uv_layers]
        if [sorted(values) for values in uv_before] != [sorted(values) for values in uv_after]:
            raise ValueError(f'Reflection winding changed authored UV coordinates: {obj.name}')
        records.append({'mesh_object_name': obj.name, 'polygon_count': len(obj.data.polygons), 'uv_coordinates_preserved': True})
    return {'kind': 'verified_counter_reflection_face_winding', 'source_wrapper_sha256': COUNTER_COMPONENT_SHA256,
            'vertex_coordinates_unchanged': True, 'material_graphs_unchanged': True, 'meshes': records}


def footprint_contains(parent, child, tolerance=.005):
    def inside(point):
        x, y = point
        crossing = False
        for a, b in zip(parent, parent[1:] + parent[:1]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            t = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / max(dx * dx + dy * dy, 1e-12)))
            if math.hypot(x - a[0] - t * dx, y - a[1] - t * dy) <= tolerance:
                return True
            if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
                crossing = not crossing
        return crossing
    return bool(parent and child) and all(inside(p) for p in child)


def choose_rim_plane(planes, low, high):
    width, depth = high[0] - low[0], high[1] - low[1]
    candidates = [p for p in planes if p['area_m2'] >= width * depth * .005
                  and p['bbox_m'][1][0] - p['bbox_m'][0][0] >= width * .35
                  and p['bbox_m'][1][1] - p['bbox_m'][0][1] >= depth * .35]
    if not candidates:
        raise ValueError('No significant horizontal sink rim found')
    return max(candidates, key=lambda p: p['height_m'])


def upward_planes(meshes):
    grouped = {}
    for obj in meshes:
        obj.data.update()
        for face in obj.data.polygons:
            if face.normal.z < .95:
                continue
            vertices = [tuple(obj.matrix_world @ obj.data.vertices[index].co) for index in face.vertices]
            if max(v[2] for v in vertices) - min(v[2] for v in vertices) > .003:
                continue
            z = sum(v[2] for v in vertices) / len(vertices)
            key = round(z / .003)
            entry = grouped.setdefault(key, {'area_m2': 0., 'heights': [], 'vertices': []})
            entry['area_m2'] += face.area
            entry['heights'].append((z, face.area))
            entry['vertices'].extend(vertices)
    planes = []
    for entry in grouped.values():
        area = entry['area_m2']
        if area <= 0:
            continue
        vertices = entry['vertices']
        planes.append({'height_m': sum(z * a for z, a in entry['heights']) / area, 'area_m2': area,
                       'bbox_m': [[min(v[i] for v in vertices) for i in range(3)], [max(v[i] for v in vertices) for i in range(3)]]})
    return planes


def worktop_openings(meshes, height):
    edges = {}
    for obj in meshes:
        for face in obj.data.polygons:
            points = [tuple(obj.matrix_world @ obj.data.vertices[index].co) for index in face.vertices]
            if any(abs(point[2] - height) > .003 for point in points):
                continue
            for a, b in zip(points, points[1:] + points[:1]):
                a, b = tuple(round(value, 5) for value in a[:2]), tuple(round(value, 5) for value in b[:2])
                key = tuple(sorted((a, b)))
                edges[key] = edges.get(key, 0) + 1
    boundary = {edge for edge, count in edges.items() if count == 1}
    loops = []
    while boundary:
        a, b = boundary.pop()
        points = [a, b]
        while points[-1] != points[0]:
            adjacent = next((edge for edge in boundary if points[-1] in edge), None)
            if adjacent is None:
                raise ValueError('Unclosed source worktop boundary')
            boundary.remove(adjacent)
            points.append(adjacent[1] if adjacent[0] == points[-1] else adjacent[0])
        area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:]))) / 2
        loops.append({'polygon_xy_m': points[:-1], 'area_m2': area,
                      'bbox_xy_m': [[min(p[i] for p in points) for i in range(2)], [max(p[i] for p in points) for i in range(2)]]})
    if not loops:
        return []
    outer = max(loops, key=lambda loop: loop['area_m2'])
    return [loop for loop in loops if loop is not outer and loop['area_m2'] > .005
            and footprint_contains(outer['polygon_xy_m'], loop['polygon_xy_m'])]


def mount_inset_sink(bpy, item, child, parent, measured):
    meshes = [bpy.data.objects[name] for name in child['mesh_object_names']]
    low, high = mesh_bounds(meshes)
    planes = upward_planes(meshes)
    rim = choose_rim_plane(planes, low, high)
    parent_top = parent.get('support_plane_world_z_m', parent['world_bbox_m'][1][2])
    openings = worktop_openings([bpy.data.objects[name] for name in parent['mesh_object_names']], parent_top)
    if openings:
        if len(openings) != 1:
            raise ValueError(f'Unsupported multiple source worktop apertures: {openings}')
        opening = openings[0]
        hole_low, hole_high = opening['bbox_xy_m']
        target = [(hole_low[i] + hole_high[i]) / 2 for i in range(2)]
        original = [(low[i] + high[i]) / 2 for i in range(2)]
        shift = [target[i] - original[i] for i in range(2)]
        if math.hypot(*shift) > .40:
            raise ValueError(f'Source aperture requires excessive sink adjustment: {shift}')
        rim_low, rim_high = rim['bbox_m']
        if any(hole_low[i] < rim_low[i] + shift[i] + .003 or hole_high[i] > rim_high[i] + shift[i] - .003 for i in range(2)):
            raise ValueError('Source aperture cannot fit entirely beneath real sink rim')
        from mathutils import Vector
        for obj in meshes:
            local_shift = obj.matrix_world.inverted().to_3x3() @ Vector((*shift, 0))
            for vertex in obj.data.vertices:
                vertex.co += local_shift
            obj.data.update()
        for box in child['world_bbox_m']:
            for i in range(2):
                box[i] += shift[i]
        for field in ('center_xy_m', 'actual_center_xy_m'):
            if field in child:
                child[field] = [child[field][i] + shift[i] for i in range(2)]
        child['visual_footprint_polygon_xy_m'] = [[point[i] + shift[i] for i in range(2)] for point in child['visual_footprint_polygon_xy_m']]
        item['center_xy_m'] = [item['center_xy_m'][i] + shift[i] for i in range(2)]
        item['actual_center_xy_m'] = child['center_xy_m']
        item['visual_footprint_polygon_xy_m'] = child['visual_footprint_polygon_xy_m']
        child['source_aperture_alignment'] = {'original_center_xy_m': original, 'actual_center_xy_m': target,
                                              'shift_xy_m': shift, 'reason': 'cover_existing_authored_countertop_aperture',
                                              'source_opening': opening, 'existing_opening_covered_by_rim': True}
        item['source_aperture_alignment'] = child['source_aperture_alignment']
        low, high = mesh_bounds(meshes)
    delta = parent_top - rim['height_m']
    source_offset = rim['height_m'] - low[2]
    for obj in meshes:
        for vertex in obj.data.vertices:
            vertex.co.z += delta
        obj.data.update()
    for value in child['world_bbox_m']:
        value[2] += delta
    for field in ('world_min_z_m', 'world_max_z_m', 'base_z_m'):
        child[field] += delta
    item['base_z_m'] += delta
    item['world_bbox_m'] = child['world_bbox_m']
    item['mount_type'] = 'countertop_inset'
    item['source_support_plane_offset_m'] = source_offset / float(item['uniform_scale'])
    item['rim_mount_correction_m'] = delta
    child['mount_type'] = 'countertop_inset'
    child['source_support_plane_offset_m'] = item['source_support_plane_offset_m']
    child['rim_support_plane_m'] = parent_top
    child['rim_support_contact_error_m'] = abs((rim['height_m'] + delta) - parent_top)
    child['rim_surface_evidence'] = {'selected_plane': rim, 'planes_before_mount': planes}
    child['support_contact_error_m'] = child['rim_support_contact_error_m']
    width, depth = (high[0] - low[0]) * .65, (high[1] - low[1]) * .65
    bpy.ops.mesh.primitive_cube_add(size=1, location=((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, parent_top - .115))
    cutter = bpy.context.object
    cutter.name = 'temporary_sink_aperture_cutter'
    cutter.dimensions = (width, depth, .27)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    modified = []
    try:
        for name in parent['mesh_object_names']:
            obj = bpy.data.objects[name]
            obj_low, obj_high = mesh_bounds([obj])
            if obj_high[2] < parent_top - .25 or obj_low[2] > parent_top + .02:
                continue
            if obj_high[0] < cutter.location.x - width / 2 or obj_low[0] > cutter.location.x + width / 2:
                continue
            if obj_high[1] < cutter.location.y - depth / 2 or obj_low[1] > cutter.location.y + depth / 2:
                continue
            signatures = [material_record(slot.material)['signature_sha256'] for slot in obj.material_slots]
            cutter.data.materials.clear()
            for slot in obj.material_slots:
                cutter.data.materials.append(slot.material)
            import bmesh
            editable = bmesh.new()
            editable.from_mesh(obj.data)
            original_vertices = len(editable.verts)
            bmesh.ops.remove_doubles(editable, verts=list(editable.verts), dist=.000001)
            bmesh.ops.recalc_face_normals(editable, faces=list(editable.faces))
            signed_volume = editable.calc_volume(signed=True)
            remaining, component_volumes = set(editable.faces), []
            while remaining:
                pending, faces = [remaining.pop()], []
                while pending:
                    face = pending.pop()
                    faces.append(face)
                    for edge in face.edges:
                        for adjacent in edge.link_faces:
                            if adjacent in remaining:
                                remaining.remove(adjacent)
                                pending.append(adjacent)
                volume = 0.
                for face in faces:
                    vertices = [vertex.co for vertex in face.verts]
                    for index in range(1, len(vertices) - 1):
                        volume += vertices[0].dot(vertices[index].cross(vertices[index + 1])) / 6
                component_volumes.append(volume)
                if volume < 0:
                    bmesh.ops.reverse_faces(editable, faces=faces)
            boundary_edges = sum(not edge.is_manifold for edge in editable.edges)
            if boundary_edges:
                editable.free()
                raise ValueError(f'Counter aperture requires closed welded source geometry: {name}: {boundary_edges} nonmanifold edges')
            welding = {'original_vertex_count': original_vertices, 'welded_vertex_count': len(editable.verts),
                       'merge_tolerance_m': .000001, 'nonmanifold_edges': boundary_edges,
                       'signed_volume_before_orientation_m3': signed_volume,
                       'source_component_signed_volumes_m3': component_volumes,
                       'signed_volume_after_orientation_m3': editable.calc_volume(signed=True)}
            print(f'APERTURE_TOPOLOGY {name} {welding} matrix_determinant={obj.matrix_world.to_3x3().determinant()}', flush=True)
            editable.to_mesh(obj.data)
            editable.free()
            modifier = obj.modifiers.new('functional_sink_aperture', 'BOOLEAN')
            modifier.operation = 'DIFFERENCE'
            modifier.solver = 'EXACT'
            modifier.use_self = True
            modifier.use_hole_tolerant = True
            modifier.object = cutter
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.modifier_apply(modifier=modifier.name)
            if signatures != [material_record(slot.material)['signature_sha256'] for slot in obj.material_slots]:
                raise ValueError(f'Counter material changed during sink aperture: {name}')
            modified.append(name)
            parent.setdefault('aperture_topology_preparation', {})[name] = welding
    finally:
        bpy.data.objects.remove(cutter, do_unlink=True)
    actual_low, actual_high = mesh_bounds([bpy.data.objects[name] for name in parent['mesh_object_names']])
    if any(abs(a - b) > .003 for a, b in zip(actual_low + actual_high, parent['world_bbox_m'][0] + parent['world_bbox_m'][1])):
        raise ValueError(f'Sink aperture changed counter outer bounds: expected={parent["world_bbox_m"]}, actual={[actual_low, actual_high]}, modified={modified}')
    child['countertop_aperture'] = {'parent_entity_id': parent['entity_id'], 'modified_mesh_names': modified,
                                   'cutter_dimensions_m': [width, depth, .27], 'world_z_interval_m': [parent_top - .25, parent_top + .02],
                                   'visible_helper_objects': 0, 'materials_preserved': True}
    if not modified:
        raise ValueError('Sink aperture did not intersect counter geometry')
    parent['functional_geometry_modifications'] = [{'kind': 'bounded_sink_aperture', 'sink_entity_id': child['entity_id'],
                                                    'modified_mesh_names': modified}]


def audit_ground_overlaps(composition, measured, helpers):
    path = helpers / 'rhg_fullhome_geometry_audit_v14.py'
    tree = ast.parse(path.read_text(), filename=str(path))
    # Reuse the standalone auditor's geometry and policy definitions without its filesystem reporting loop.
    definitions = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef))
                   or isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) and t.id.isupper() for t in node.targets)]
    namespace = {}
    exec(compile(ast.Module(body=definitions, type_ignores=[]), str(path), 'exec'), namespace)
    blocking, allowed = [], []
    items = composition['entities']
    for index, a in enumerate(items):
        ma = measured[a['entity_id']]
        for b in items[index + 1:]:
            if a['room_id'] != b['room_id']:
                continue
            mb = measured[b['entity_id']]
            alo, ahi = ma['world_bbox_m']
            blo, bhi = mb['world_bbox_m']
            if min(ahi[2], bhi[2]) - max(alo[2], blo[2]) <= .005:
                continue
            if a['role'] in namespace['FLOOR_DECOR'] or b['role'] in namespace['FLOOR_DECOR']:
                continue
            if a.get('supported_by_entity_id') or b.get('supported_by_entity_id'):
                continue
            if alo[2] > .10 or blo[2] > .10:
                continue
            aa = namespace['aabb'](ma['visual_footprint_polygon_xy_m'])
            bb = namespace['aabb'](mb['visual_footprint_polygon_xy_m'])
            overlap = namespace['area'](namespace['inter'](aa, bb))
            ratio = overlap / max(1e-6, min(namespace['area'](aa), namespace['area'](bb)))
            if overlap <= .035 or ratio <= .12:
                continue
            record = {'a': a['entity_id'], 'b': b['entity_id'], 'room_id': a['room_id'], 'roles': [a['role'], b['role']],
                      'overlap_area_m2': overlap, 'overlap_ratio_min_area': ratio}
            if (a['role'], b['role']) in namespace['FUNCTIONAL_OVERLAP_PAIRS']:
                allowed.append(record)
            else:
                blocking.append(record)
    return {'helper_path': str(path), 'helper_sha256': sha256(path), 'blocking': blocking, 'allowed_functional': allowed}
