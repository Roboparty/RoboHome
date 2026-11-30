"""Reopen a delivered blend and verify entities, materials and packed resources."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def packed_resource_failures(expected, actual):
    wanted = {resource['image_name']: resource['packed_sha256'] for resource in expected}
    found = {resource['image_name']: resource.get('packed_sha256') for resource in actual}
    failures = []
    if len(wanted) != len(expected) or len(found) != len(actual):
        failures.append({'duplicate_packed_resource_identity': True})
    for name in sorted(set(wanted) | set(found)):
        if name not in wanted or name not in found or wanted[name] != found[name]:
            failures.append({'packed_resource_content_changed': name})
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scene', required=True, type=Path)
    parser.add_argument('--report-name',default='saved_blend_verification.json')
    values = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    args = parser.parse_args(values)
    if Path(args.report_name).name!=args.report_name:raise ValueError('Report name must be a basename')
    import bpy
    sys.path.insert(0, str(Path(__file__).parent))
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import blender_replace_render as adapter
    audit = json.loads((args.scene / 'real_asset_import_audit.json').read_text())
    manifest = json.loads((args.scene / 'composition_manifest.runtime.json').read_text())
    blend = args.scene / (manifest['scene_id'] + '.blend')
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    failures = [];door_readback=None
    if manifest.get('door_leaf_fallback') is not None or bpy.context.scene.get('rhg_door_leaf_fallback_json'):
        try:
            from door_leaf_fallback import validate_saved
            door_readback=validate_saved(bpy,manifest)
        except ValueError as error:
            failures.append({'saved_door_leaf_fallback_failed':str(error)})
    else:door_readback=None
    if manifest.get('floor_slab', {}).get('schema') == 'rhg.continuous-room-partitioned-floor.v1':
        try:
            from floor_slab import audit_floor_slab
            audit_floor_slab(bpy, manifest.get('floor_plan', {}))
        except ValueError as error:
            failures.append({'saved_floor_slab_failed': str(error)})
    opening_geometry=None
    if manifest.get('fixed_layout_real_asset_binding',{}).get('selection_policy') == 'content_diverse_v1':
        sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
        from shell_opening_geometry import opening_records_from_plan,audit_blender_openings
        try:
            opening_geometry={'passed':True,'records':audit_blender_openings(bpy,opening_records_from_plan(manifest.get('floor_plan',{})),
                              float(manifest.get('floor_plan',{}).get('wall_thickness_m',.2)))}
        except ValueError as error:
            failures.append({'saved_actual_opening_geometry_failed':str(error)})
    expected = {entity['entity_id'] for entity in manifest['entities']}
    actual = {obj.get('entity_id') for obj in bpy.context.scene.objects
              if obj.type == 'MESH' and obj.get('entity_id')}
    if expected != actual:
        failures.append({'entity_ids_differ': {'missing': sorted(expected - actual), 'unexpected': sorted(actual - expected)}})
    for name, signature in audit['shell_geometry_sha256'].items():
        obj = bpy.data.objects.get(name)
        if obj is None or adapter.geometry_signature(obj) != signature:
            failures.append({'structural_geometry_changed': name})
    active = {slot.material for obj in bpy.context.scene.objects for slot in obj.material_slots if slot.material}
    trees = [material.node_tree for material in active if material.node_tree]
    if bpy.context.scene.world and bpy.context.scene.world.node_tree:
        trees.append(bpy.context.scene.world.node_tree)
    images, visited = set(), set()
    while trees:
        tree = trees.pop()
        if tree.as_pointer() in visited:
            continue
        visited.add(tree.as_pointer())
        for node in tree.nodes:
            if getattr(node, 'image', None):
                images.add(node.image)
            if getattr(node, 'node_tree', None):
                trees.append(node.node_tree)
    resources = []
    for image in images:
        if image.source == 'FILE' and not image.packed_file:
            failures.append({'unpacked_active_resource': image.name})
        try:
            if not image.has_data:
                _ = image.pixels[0]
            if min(image.size) <= 0 or not image.has_data:
                failures.append({'unreadable_active_resource': image.name})
        except (RuntimeError, IndexError) as error:
            failures.append({'unreadable_active_resource': image.name, 'error': str(error)})
        resources.append({'image_name': image.name, 'packed': bool(image.packed_file), 'size': list(image.size),
                          'packed_sha256': hashlib.sha256(bytes(image.packed_file.data)).hexdigest() if image.packed_file else None})
    failures.extend(packed_resource_failures(audit['packed_image_resources'], resources))
    for name, signature in audit['material_signatures'].items():
        material = bpy.data.materials.get(name)
        if material is None or adapter.material_record(material)['signature_sha256'] != signature:
            failures.append({'source_material_changed_after_reopen': name})
    structural = manifest.get('structural_material_manifest')
    if structural:
        structural_path = (args.scene / structural['path']).resolve()
        if not structural_path.is_relative_to(args.scene.resolve()) or adapter.sha256(structural_path) != structural['sha256']:
            failures.append({'structural_material_manifest_changed': True})
        else:
            selected = json.loads(structural_path.read_text())
            from structural_material_application import floor_assignment_failures
            failures.extend(floor_assignment_failures(selected))
            for assignment in selected.get('assignments', []):
                obj = bpy.data.objects.get(assignment['object_name'])
                index = assignment['material_slot_index']
                if obj is None or index >= len(obj.material_slots):
                    failures.append({'structural_surface_missing': assignment['surface_id']})
                    continue
                material = obj.material_slots[index].material
                if material is None or adapter.material_record(material)['signature_sha256'] != assignment['material_signature_sha256']:
                    failures.append({'structural_material_changed_after_reopen': assignment['surface_id']})
    result = {'passed': not failures, 'failures': failures, 'scene_id': manifest['scene_id'],
              'blend_sha256': adapter.sha256(blend), 'entity_count': len(actual),
              'import_audit_sha256': adapter.sha256(args.scene / 'real_asset_import_audit.json'),
              'structural_mesh_count': len(audit['shell_geometry_sha256']),
              'source_material_count': len(audit['material_signatures']), 'active_resources': resources,
              'blender_version': bpy.app.version_string}
    if door_readback is not None:result['door_leaf_fallback_readback']=door_readback
    metric_path=args.scene/'metric_layout_spec.json'
    if metric_path.is_file():
        import math
        frozen=json.loads(metric_path.read_text());readbacks=[];metric_errors=[]
        for item in frozen['entities']:
            meshes=[obj for obj in bpy.context.scene.objects if obj.type=='MESH' and obj.get('entity_id')==item['entity_id']]
            points=[obj.matrix_world@vertex.co for obj in meshes for vertex in obj.data.vertices]
            if not points:
                metric_errors.append({'entity_id':item['entity_id'],'reason':'mesh_missing'});continue
            low=[min(p[i] for p in points) for i in range(3)];high=[max(p[i] for p in points) for i in range(3)]
            from source_support import polygon_hull
            hull=polygon_hull([(p.x,p.y) for p in points])
            area=sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(hull,hull[1:]+hull[:1]))
            if abs(area)<1e-10:
                metric_errors.append({'entity_id':item['entity_id'],'reason':'degenerate_footprint'});continue
            center=[sum((a[i]+b[i])*(a[0]*b[1]-b[0]*a[1]) for a,b in zip(hull,hull[1:]+hull[:1]))/(3*area) for i in (0,1)]
            angle=math.radians(-item['yaw_deg']);co,si=math.cos(angle),math.sin(angle)
            local=[(co*p.x-si*p.y,si*p.x+co*p.y,p.z) for p in points]
            dims=[max(p[i] for p in local)-min(p[i] for p in local) for i in range(3)]
            center_error=math.dist(center,item['center_xy_m'])
            dimensions_error=[abs(dims[i]-item['dimensions_m'][i]) for i in range(3)]
            from source_support import transform_polygon
            expected_hull=transform_polygon(item['source_visual_footprint_polygon_xy_m'],item)
            def distance_to_edges(p,polygon):
                values=[]
                for a,b in zip(polygon,polygon[1:]+polygon[:1]):
                    dx,dy=b[0]-a[0],b[1]-a[1];length2=dx*dx+dy*dy
                    t=max(0.,min(1.,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/length2)) if length2 else 0.
                    values.append(math.dist(p,(a[0]+t*dx,a[1]+t*dy)))
                return min(values)
            footprint_error=max([distance_to_edges(p,expected_hull) for p in hull]+[distance_to_edges(p,hull) for p in expected_hull])
            passed=center_error<=.003 and footprint_error<=.003 and abs(low[2]-item.get('base_z_m',0))<=.005 and all(d<=max(.003,.003*item['dimensions_m'][i]) for i,d in enumerate(dimensions_error))
            row={'entity_id':item['entity_id'],'center_xy_m':center,'dimensions_m':dims,'base_z_m':low[2],
                 'center_error_m':center_error,'dimension_errors_m':dimensions_error,'footprint_boundary_error_m':footprint_error,
                 'orientation_scope':'frozen_yaw_projected_source_footprint; symmetric footprints alone do not identify semantic front',
                 'passed':passed}
            readbacks.append(row)
            if not passed:metric_errors.append(row)
        result['metric_layout_readback']={'passed':not metric_errors,'source':'reopened_actual_world_mesh_vertices',
            'entities':readbacks,'failures':metric_errors,'frozen_layout_sha256':adapter.sha256(metric_path)}
        failures.extend({'metric_layout_mismatch':row} for row in metric_errors)
        result['passed']=not failures
    if opening_geometry is not None:result['opening_geometry']=opening_geometry
    adapter.write_json(args.scene / args.report_name, result)
    print(json.dumps(result), flush=True)
    if failures:
        raise RuntimeError('Saved Blender scene verification failed')


if __name__ == '__main__':
    main()
