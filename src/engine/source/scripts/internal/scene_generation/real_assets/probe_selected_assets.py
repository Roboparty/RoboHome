#!/usr/bin/env python3
"""Measure selected source assets in Blender, without trusting registry dimensions."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
from pathlib import Path
import sys


def render_source_previews(bpy, adapter, record, out):
    from mathutils import Vector
    meshes = [obj for obj in bpy.data.objects if obj.type == 'MESH']
    for obj in list(bpy.data.objects):
        if obj.type != 'MESH':
            for child in list(obj.children):
                world = child.matrix_world.copy()
                child.parent = None
                child.matrix_world = world
            bpy.data.objects.remove(obj, do_unlink=True)
    low, high = adapter.mesh_bounds(meshes)
    center = Vector([(a + b) / 2 for a, b in zip(low, high)])
    span = max(b - a for a, b in zip(low, high))
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 8
    scene.cycles.use_denoising = True
    scene.render.resolution_x = scene.render.resolution_y = 512
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.world = bpy.data.worlds.new('SourceProbeWorld')
    scene.world.use_nodes = True
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value = (.35, .35, .35, 1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .8
    scene.view_settings.view_transform = 'AgX'
    bpy.ops.object.light_add(type='AREA', location=center + Vector((span, span, span * 2)))
    light = bpy.context.object
    light.data.energy = 250 * span * span
    light.data.shape = 'DISK'
    light.data.size = span * 2
    light.rotation_euler = (center - light.location).to_track_quat('-Z', 'Y').to_euler()
    preview_dir = out.parent / 'source_probe_views'
    preview_dir.mkdir(exist_ok=True)
    previews = []
    views = [('canonical_front_oblique', (1.1, 1.5, 1.0)), ('canonical_top', (0, 0, 2))]
    if record['key'] == 'sink_mount_probe':
        views.append(('installation_opposite_oblique', (-1.1, -1.5, 1.0)))
    for name, offset in views:
        bpy.ops.object.camera_add(location=center + Vector(offset) * span)
        camera = bpy.context.object
        camera.rotation_euler = (center - camera.location).to_track_quat('-Z', 'Y').to_euler()
        camera.data.type = 'ORTHO'
        camera.data.ortho_scale = span * 1.8
        scene.camera = camera
        path = preview_dir / f'{record["key"][:16]}_{name}.png'
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        previews.append({'name': name, 'path': str(path), 'sha256': adapter.sha256(path), 'location': list(camera.location),
                         'look_at': list(center), 'ortho_scale': camera.data.ortho_scale})
    return previews


def unscaled_transform(transform, scale):
    scale = float(scale)
    if not math.isfinite(scale) or scale <= 0 or len(transform) != 16:
        raise ValueError('Invalid uniform scale or canonical transform')
    result = list(transform)
    for offset in (0, 4, 8):
        for index in range(offset, offset + 3):
            result[index] = float(result[index]) / scale
    return result


def source_key(item, transform):
    identity = {'canonical_path': item['canonical_path'], 'runtime_path': item.get('runtime_path') or item['canonical_path'],
                'asset_sha256': item.get('asset_sha256'), 'runtime_sha256': item.get('runtime_sha256') or item.get('asset_sha256'),
                'canonical_transform': transform}
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def cached_materials_valid(record):
    for mesh in record.get('mesh_material_records', []):
        for material in mesh.get('materials', []):
            graph = material.get('node_graph', {})
            if not graph.get('use_nodes'):
                continue
            outputs = {node['name'] for node in graph.get('nodes', []) if node.get('type') == 'ShaderNodeOutputMaterial'}
            if not any(link[2] in outputs and link[3] == 'Surface' for link in graph.get('links', [])):
                return False
    return bool(record.get('mesh_material_records'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--helpers-dir', required=True)
    parser.add_argument('--render-source-previews', action='store_true')
    parser.add_argument('--render-new-source-previews', action='store_true')
    parser.add_argument('--sink-mount-probe', action='store_true')
    parser.add_argument('--sink-mount-probe-previews', action='store_true',
                        help='Explicitly save a probe blend and render diagnostic source views')
    values = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    args = parser.parse_args(values)
    import bpy
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import asset_import as adapter
    import usd_material_compat as material_compat
    from source_probe_contract import implementation_signature, dependency_hashes_match, DependencyHashMemo, record_implementation_matches, record_preparation_scope
    dependency_memo = DependencyHashMemo()
    adapter.set_dependency_memo(dependency_memo)
    helpers = Path(args.helpers_dir)
    implementation = implementation_signature(Path(__file__).parent, helpers)
    sys.path.insert(0, str(helpers / 'base'))
    comp = adapter.load_module('source_probe_compositor', helpers / 'base/blender_compose_asset_first_scene.py')
    manifest = json.loads(Path(args.manifest).read_text())
    out = Path(args.out)
    if args.sink_mount_probe:
        sink = next(e for e in manifest['entities'] if e.get('layout_slot_id') == 'kitchen_sink')
        parent_id = sink['supported_by_entity_id']
        parent = next(e for e in manifest['entities'] if e['entity_id'] == parent_id)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        measurements = {}
        for item in (parent, sink):
            adapter.validate_entities([item])
            measurement = comp._import_entity(item)
            meshes = [bpy.data.objects[name] for name in measurement['mesh_object_names']]
            measurement['source_reflection_winding_correction'] = adapter.correct_verified_reflection_winding(item, meshes)
            measurement['source_material_compatibility'] = material_compat.apply_source_material_compatibility(item, meshes, bpy)
            measurement['world_bbox_m'] = list(adapter.mesh_bounds([bpy.data.objects[name] for name in measurement['mesh_object_names']]))
            measurements[item['entity_id']] = measurement
        adapter.mount_inset_sink(bpy, sink, measurements[sink['entity_id']], measurements[parent_id], measurements)
        source_hashes = {
            item['entity_id']: {
                'canonical_path': item['canonical_path'],
                'runtime_path': item.get('runtime_path') or item['canonical_path'],
                'asset_sha256': item.get('asset_sha256'),
                'runtime_sha256': item.get('runtime_sha256') or item.get('asset_sha256'),
            }
            for item in (parent, sink)
        }
        pair_identity = hashlib.sha256(json.dumps(source_hashes, sort_keys=True).encode()).hexdigest()
        record = {'key': 'sink_mount_probe', 'passed': True, 'measurements': list(measurements.values()),
                  'source_hashes': source_hashes, 'pair_source_identity': pair_identity,
                  'probe_implementation_sha256': implementation}
        if args.sink_mount_probe_previews or args.render_source_previews:
            bpy.ops.wm.save_as_mainfile(filepath=str(out.with_suffix('.blend')))
            record['previews'] = render_source_previews(bpy, adapter, record, out)
        adapter.write_json(out, record)
        print('SINK_MOUNT_PROBE_PASSED', flush=True)
        return
    cached = json.loads(out.read_text()).get('lookup', {}) if out.is_file() else {}
    for record in cached.values():
        if record.get('passed') and not cached_materials_valid(record):
            record['passed'] = False
            record['error'] = 'Imported source material has no connected surface shader (cached graph audit)'
    report = {'schema': 'real_asset_source_geometry_probe.v2', 'manifest_sha256': adapter.sha256(args.manifest),
              'blender_version': bpy.app.version_string,
              'records': list(cached.values()), 'lookup': dict(cached), 'entity_sources': {}, 'passed': False,
              'probe_implementation_sha256': implementation}
    processed = {}
    for entity in manifest['entities']:
        source_started = time.monotonic()
        transform = unscaled_transform(entity['canonical_transform'], entity['uniform_scale'])
        key = source_key(entity, transform)
        report['entity_sources'][entity['entity_id']] = key
        if key in processed:
            continue
        record = {'key': key, 'asset_id': entity['asset_id'], 'canonical_path': entity['canonical_path'],
                  'runtime_path': entity.get('runtime_path') or entity['canonical_path'],
                  'asset_sha256': entity['asset_sha256'], 'runtime_sha256': entity.get('runtime_sha256') or entity['asset_sha256'],
                  'canonical_transform': transform, 'canonical_front_axis': entity.get('canonical_front_axis'),
                  'metadata_dimensions_m': entity.get('source_dimensions_m'), 'passed': False,
                  'blender_version': bpy.app.version_string,
                  'source_frame_contract': {name: entity.get(name) for name in ('canonical_front_axis', 'units', 'up_axis')},
                  'probe_implementation_sha256': implementation}
        print(f'SOURCE_PROBE_START {entity["entity_id"]} {entity["asset_id"]}', flush=True)
        try:
            item = dict(entity, canonical_transform=transform, uniform_scale=1, yaw_deg=0, center_xy_m=[0, 0], base_z_m=0)
            item['dimensions_m'] = entity['source_dimensions_m']
            adapter.validate_entities([item])
            needs_support_plane = ((entity.get('layout_slot_id') == 'kitchen_sink' or entity.get('source_support_plane_offset_m') is not None)
                                   and not cached.get(key, {}).get('source_support_plane_evidence'))
            compatible_cache = (record_implementation_matches(cached.get(key, {}),implementation)
                                and cached[key].get('blender_version') == bpy.app.version_string
                                and cached[key].get('source_frame_contract') == record['source_frame_contract']
                                and dependency_hashes_match(cached[key], dependency_memo))
            record['source_dependency_sha256'] = cached[key]['source_dependency_sha256'] if compatible_cache else material_compat.source_dependencies(item)
            if compatible_cache and cached[key].get('rejection_schema') == 'source_rejection.v1' and not cached[key].get('passed'):
                raise ValueError(cached[key]['error'])
            if cached.get(key, {}).get('passed') and compatible_cache and not args.render_source_previews and not needs_support_plane:
                record = dict(cached[key], cache_hit=True)
            else:
                bpy.ops.wm.read_factory_settings(use_empty=True)
                measurement = comp._import_entity(item)
                imported_meshes = [bpy.data.objects[name] for name in measurement['mesh_object_names']]
                measurement['source_reflection_winding_correction'] = adapter.correct_verified_reflection_winding(item, imported_meshes)
                compatibility = material_compat.apply_source_material_compatibility(item, imported_meshes, bpy)
                record['source_material_compatibility'] = compatibility
                if compatibility.get('prepared_material_artifact'):
                    record['prepared_material_artifact']=compatibility['prepared_material_artifact']
                record['source_dependency_sha256'] = material_compat.source_dependencies(item, imported_meshes, compatibility, bpy)
                record['compatibility_script_sha256'] = compatibility['compatibility_script_sha256']
                if key in cached and cached[key].get('previews'):
                    record['previews'] = cached[key]['previews']
                dimensions = measurement['canonical_dimensions_m']
                record.update({'dimensions_m': dimensions, 'measurement': measurement,
                               'metadata_dimension_ratios': [dimensions[i] / entity['source_dimensions_m'][i] for i in range(3)]})
                meshes = [bpy.data.objects[name] for name in measurement['mesh_object_names']]
                record['upward_planes_m'] = adapter.upward_planes(meshes)
                if entity.get('layout_slot_id') == 'kitchen_sink':
                    low, high = adapter.mesh_bounds(meshes)
                    rim = adapter.choose_rim_plane(record['upward_planes_m'], low, high)
                    record['source_support_plane_offset_m'] = rim['height_m'] - low[2]
                    record['source_support_plane_evidence'] = rim
                elif entity.get('source_support_plane_offset_m') is not None:
                    low, high = adapter.mesh_bounds(meshes)
                    expected_plane = low[2] + float(entity['source_support_plane_offset_m'])
                    area_floor = dimensions[0] * dimensions[1] * .10
                    planes = [plane for plane in record['upward_planes_m'] if plane['area_m2'] >= area_floor]
                    if not planes:
                        raise ValueError('No significant source worktop plane')
                    worktop = min(planes, key=lambda plane: abs(plane['height_m'] - expected_plane))
                    if abs(worktop['height_m'] - expected_plane) > .005:
                        raise ValueError('Source worktop geometry differs from certified component support plane')
                    record['source_support_plane_offset_m'] = worktop['height_m'] - low[2]
                    record['source_support_plane_evidence'] = worktop
                records = []
                for name in measurement['mesh_object_names']:
                    mesh = bpy.data.objects[name]
                    materials = [adapter.material_record(slot.material) for slot in mesh.material_slots]
                    if not materials:
                        raise ValueError(f'No source materials: {name}')
                    for material in materials:
                        if any(not image['loaded'] or min(image['size']) <= 0 for image in material['images']):
                            raise ValueError(f'Unloaded source image: {name}')
                    records.append({'source_mesh_name': name.split(f'entity__{item["entity_id"]}__', 1)[-1],
                                    'materials': materials, 'vertex_count': len(mesh.data.vertices),
                                    'world_bbox_m': adapter.mesh_bounds([mesh]),
                                    'matrix_world': [list(row) for row in mesh.matrix_world],
                                    'geometry_sha256': adapter.geometry_signature(mesh)})
                if any(not math.isfinite(float(d)) or float(d) <= .0001 for d in dimensions):
                    raise ValueError(f'Invalid measured dimensions: {dimensions}')
                record.update({'dimensions_m': dimensions, 'measurement': measurement, 'mesh_material_records': records,
                               'material_images': [image for mesh in records for material in mesh['materials'] for image in material['images']],
                               'passed': True})
                record['metadata_dimension_ratios'] = [dimensions[i] / entity['source_dimensions_m'][i] for i in range(3)]
                if args.render_source_previews or args.render_new_source_previews and (key not in cached or compatibility['translated_materials'] or not cached[key].get('passed')):
                    record['previews'] = render_source_previews(bpy, adapter, record, out)
            print(f'SOURCE_PROBE_DONE {entity["asset_id"]} dimensions={record["dimensions_m"]}', flush=True)
        except Exception as error:
            record['passed'] = False
            record['rejection_schema'] = 'source_rejection.v1'
            record['error'] = str(error)
            print(f'SOURCE_PROBE_FAILED {entity["asset_id"]}: {error}', flush=True)
        record['probe_implementation_scope'] = record_preparation_scope(record)
        record['probe_implementation_sha256'] = implementation
        processed[key] = record
        report['lookup'][key] = record
        print(json.dumps({'event':'source_preparation_progress','completed_count':len(processed),
                          'entity_id':entity['entity_id'],'asset_id':entity['asset_id'],'passed':record['passed'],
                          'elapsed_s':round(time.monotonic()-source_started,3)}),flush=True)
    summary_keys = ('key','asset_id','canonical_path','runtime_path','passed','dimensions_m','error','cache_hit')
    report['records'] = [{name:record[name] for name in summary_keys if name in record}
                         for record in report['lookup'].values()]
    report['records_are_summaries'] = True
    report['serialization'] = {'full_cache_write_count':1,'full_record_location':'lookup',
                               'progress_contains_full_measurements':False}
    report['source_count'] = len(report['lookup'])
    report['selected_source_count'] = len(processed)
    report['failed_count'] = sum(not r['passed'] for r in processed.values())
    report['historical_failed_count'] = sum(not r['passed'] for r in report['lookup'].values())
    report['passed'] = report['failed_count'] == 0
    from stage_checkpoint import atomic_json
    atomic_json(out, report)
    if not report['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
