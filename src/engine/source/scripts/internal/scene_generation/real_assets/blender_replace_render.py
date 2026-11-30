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


sys.path.insert(0, str(Path(__file__).resolve().parent))
from asset_import import *
from source_support import explicit_wall_mount
from assembly_timing import AssemblyTiming, publish_saved_blend
from source_probe_contract import DependencyHashMemo
from collision_frame_identity import tag_gltf_node_indices


class ActualSupportError(ValueError):
    def __init__(self,diagnostic):
        super().__init__('Actual parent support contact invalid: '+diagnostic['supported_entity_id']+
                         ': gap='+str(diagnostic['parent_support_contact_gap_m'])+
                         ', footprint_contained='+str(diagnostic['support_footprint_contained']))
        self.diagnostic = diagnostic


def validate_actual_surface_contact(item,child,parent,contact_hull):
    plo,phi = parent['world_bbox_m']
    clo,chi = child['world_bbox_m']
    gap = clo[2]-parent.get('support_plane_world_z_m',phi[2])
    contained = len(contact_hull) >= 3 and footprint_contains(parent['visual_footprint_polygon_xy_m'],contact_hull)
    child.update(parent_support_contact_gap_m=gap,parent_support_entity_id=parent['entity_id'],
                 support_xy_overlap=min(chi[0],phi[0]) > max(clo[0],plo[0]) and min(chi[1],phi[1]) > max(clo[1],plo[1]),
                 support_contact_footprint_polygon_xy_m=contact_hull,support_contact_footprint_vertical_band_m=.005,
                 support_footprint_contained=contained)
    if abs(gap) > .030001 or not contained:
        diagnostic = {'classification':'layout_pair_incompatible','global_source_rejection':False,
                      'support_reason':'insufficient_actual_support_contact_geometry' if len(contact_hull) < 3 else 'actual_parent_support_contact_invalid',
                      'parent_entity_id':parent['entity_id'],'supported_entity_id':item['entity_id'],
                      'parent_asset_id':parent['asset_id'],'supported_asset_id':item['asset_id'],
                      'parent_world_bbox_m':parent['world_bbox_m'],'child_world_bbox_m':child['world_bbox_m'],
                      'parent_footprint_polygon_xy_m':parent['visual_footprint_polygon_xy_m'],
                      'child_contact_footprint_polygon_xy_m':contact_hull,
                      'parent_support_contact_gap_m':gap,'support_footprint_contained':contained,
                      'gap_threshold_m':.030001,'footprint_tolerance_m':.005,'contact_vertical_band_m':.005,
                      'action':'review measured support evidence and reselect a compatible pair for this layout'}
        raise ActualSupportError(diagnostic)


def load_contract(scene, *, read_only=False):
    scene = Path(scene)
    composition,manifest,report=tuple(json.loads((scene / name).read_text()) for name in
                 ('composition_manifest.runtime.json', 'SceneManifest.v16.json', 'asset_binding_report.json'))
    if composition.get('joint_request'):
        if read_only:
            from metric_layout_freeze import fingerprint
            spec_path = scene / 'metric_layout_spec.json'
            receipt_path = scene / 'metric_freeze_receipt.json'
            if not spec_path.is_file() or not receipt_path.is_file():
                raise ValueError('Frozen metric layout receipt missing before render')
            spec = json.loads(spec_path.read_text())
            receipt = json.loads(receipt_path.read_text())
            if fingerprint(spec) != receipt.get('metric_layout_sha256'):
                raise ValueError('Frozen metric layout hash changed before render')
        else:
            from metric_layout_freeze import assembly_input
            composition=assembly_input(scene,composition)
    return composition,manifest,report


def validate_baseline_removal(report, removed, layout_entity_ids, scene_mode=None):
    if report.get('baseline_mode') == 'layout_shell_v1':
        if (report.get('schema') != 'rhg.layout_shell_blender_report.v1' or report.get('passed') is not True
                or scene_mode != 'layout_shell_v1' or removed or report.get('measurements')
                or any(report.get(key) != 0 for key in ('input_entity_count','imported_count','failed_count'))
                or report.get('layout_entity_ids') != list(layout_entity_ids)
                or report.get('layout_entity_count') != len(layout_entity_ids)):
            raise ValueError('Layout shell report, blend marker or entity contract differs')
        return 'layout_shell_v1'
    if not removed:
        raise ValueError('No baseline furniture identified for removal')
    return 'full_scene'


def write_import_progress(scene,item,measurements,*,stage='entity_import',result='running',elapsed_s=None,
                          support_diagnostic=None):
    progress={'stage':stage,'entity_id':item.get('entity_id'),'asset_id':item.get('asset_id'),
              'completed_measurement_count':len(measurements),'result':result,'elapsed_s':elapsed_s}
    if support_diagnostic is not None:
        progress['support_diagnostic']=support_diagnostic
    write_json(scene/'import_progress.json',progress)


def audit_actual_support(bpy,comp,composition,measurements,scene_dir,timing):
    measured = {m['entity_id']: m for m in measurements}
    surface_cache={}
    surface_failures=[]
    current = {}
    timing.phase('report_output')
    write_import_progress(scene_dir,current,measurements,stage='support_audit',elapsed_s=timing.snapshot()['elapsed_s'])
    timing.phase('support_and_collision_checks')
    for item in composition['entities']:
        parent_id = item.get('supported_by_entity_id') or item.get('support_entity_id')
        if not parent_id:
            continue
        current = item
        parent = measured[parent_id]
        child = measured[item['entity_id']]
        if item.get('layout_slot_id') == 'kitchen_sink':
            if item.get('native_kitchen_pair'):
                from native_kitchen_contract import verify_installed
                verify_installed(bpy,item,child,parent,composition)
            else:
                mount_inset_sink(bpy, item, child, parent, measured)
            if child['rim_support_contact_error_m'] > .005:
                raise ValueError(f'Sink rim contact invalid: {item["entity_id"]}')
            continue
        relation = str(item.get('layout_relation', '')).lower()
        if explicit_wall_mount(item):
            child['support_contact_exemption'] = {'reason': 'explicit_wall_mount_relation', 'layout_relation': relation,
                                                 'wall_anchor': item['wall_anchor'], 'parent_entity_id': parent_id}
            continue
        if composition.get('joint_request'):
            from surface_contact_readback import validate as validate_surface
            try:
                validate_surface(bpy,item,child,parent,comp,surface_cache)
            except ValueError as error:
                surface_failures.append({'entity_id':item['entity_id'],'error':str(error),
                    'diagnostic':getattr(error,'support_diagnostic',None)})
            continue
        clo, chi = child['world_bbox_m']
        contact_points = []
        for name in child['mesh_object_names']:
            obj = bpy.data.objects[name]
            for vertex in obj.data.vertices:
                world = obj.matrix_world @ vertex.co
                if world.z <= clo[2] + .005:
                    contact_points.append((world.x, world.y))
        contact_hull = [list(point) for point in comp._polygon_hull(contact_points)]
        try:
            validate_actual_surface_contact(item,child,parent,contact_hull)
        except ActualSupportError as error:
            error.import_measurements = measurements
            timing.phase('report_output')
            write_import_progress(scene_dir,item,measurements,stage='support_audit',result='failed',
                elapsed_s=timing.snapshot()['elapsed_s'],support_diagnostic=error.diagnostic)
            raise
    if surface_failures:
        write_json(scene_dir/'actual_surface_failures.json',{'passed':False,'failures':surface_failures})
        error=ValueError('Actual parent surface contact failed for '+str(len(surface_failures))+' entities; see actual_surface_failures.json')
        error.import_measurements=measurements
        raise error
    timing.phase('report_output')
    write_import_progress(scene_dir,current,measurements,stage='support_audit',result='passed',
                          elapsed_s=timing.snapshot()['elapsed_s'])
    timing.phase('support_and_collision_checks')


def segment_intersects_bounds(start, end, low, high, end_fraction=.98):
    near, far = .001, end_fraction
    for axis in range(3):
        delta = end[axis] - start[axis]
        if abs(delta) < 1e-10:
            if start[axis] < low[axis] or start[axis] > high[axis]:
                return False
            continue
        a, b = (low[axis] - start[axis]) / delta, (high[axis] - start[axis]) / delta
        near, far = max(near, min(a, b)), min(far, max(a, b))
        if near > far:
            return False
    return True


def structural_occluder_name(name):
    return name.lower().startswith(('wall__', 'frame__window__', 'glass__window__', 'ceiling_'))


def shell_world_mapping(bpy, materials, role_records):
    roles = {record['material']: record['role'] for record in role_records}
    records = []
    for material in materials:
        role = roles.get(material.name)
        if role is None or not material.node_tree:
            continue
        tree = material.node_tree
        geometry = tree.nodes.new('ShaderNodeNewGeometry')
        geometry.label = 'Shell world coordinates in metres'
        mapping = tree.nodes.new('ShaderNodeMapping')
        tile_m = 2.0 if role == 'wood_floor' else 1.5
        mapping.inputs['Scale'].default_value = (1 / tile_m,) * 3
        tree.links.new(geometry.outputs['Position'], mapping.inputs['Vector'])
        textures = [node for node in tree.nodes if node.bl_idname == 'ShaderNodeTexImage' and node.label.startswith('v10_49_asset_library_')]
        for texture in textures:
            for link in list(texture.inputs['Vector'].links):
                tree.links.remove(link)
            tree.links.new(mapping.outputs['Vector'], texture.inputs['Vector'])
            texture.projection = 'FLAT' if role == 'wood_floor' else 'BOX'
            texture.projection_blend = .05
        records.append({'material': material.name, 'role': role, 'texture_tile_size_m': tile_m,
                        'projection': 'FLAT_WORLD_XY' if role == 'wood_floor' else 'BOX_WORLD_XYZ',
                        'texture_count': len(textures), 'source_image_bytes_unchanged': True})
    return records


def hide_structural_occluders(bpy, shell_names, spec):
    overview = spec['name'] in ('diagnostic_top', 'diagnostic_oblique')
    start = spec['location']
    target = spec.get('target') or spec.get('look_at') or spec.get('focus')
    rays=[]
    if spec.get('visibility_targets') and target:
        direction=[target[i]-start[i] for i in range(3)]
        length=math.sqrt(sum(v*v for v in direction));direction=[v/length for v in direction]
        for point in spec['visibility_targets']:
            if 'ortho_scale' in spec:
                depth=sum((point[i]-start[i])*direction[i] for i in range(3))
                origin=[point[i]-direction[i]*max(.1,depth) for i in range(3)]
            else:origin=start
            rays.append((origin,point))
    hidden = []
    for name in shell_names:
        obj = bpy.data.objects[name]
        if not structural_occluder_name(name):
            continue
        low, high = mesh_bounds([obj])
        if overview:
            hide = 'lintel' in name.lower() or 'soffit' in name.lower() or (not name.lower().startswith('wall__') and high[2] > 1.05)
        else:
            hide = any(segment_intersects_bounds(a,b,low,high,end_fraction=.999) for a,b in rays) if rays else target is not None and segment_intersects_bounds(start, target, low, high)
        if hide:
            obj.hide_render = True
            hidden.append(name)
    for name in shell_names:
        obj=bpy.data.objects[name]
        parent=obj.get('derived_from_door_leaf')
        if parent and bpy.data.objects[parent].hide_render:
            obj.hide_render=True
            if name not in hidden:hidden.append(name)
    return sorted(hidden)


def configure_gpu(bpy,preferred=None):
    preferences = bpy.context.preferences.addons['cycles'].preferences
    for backend in ([preferred] if preferred else ('OPTIX', 'CUDA', 'HIP', 'METAL', 'ONEAPI')):
        try:
            preferences.compute_device_type = backend
            preferences.get_devices()
            devices = [d for d in preferences.devices if d.type == backend]
            if devices:
                for device in preferences.devices:
                    device.use = device.type == backend
                return {'backend': backend, 'devices': [d.name for d in devices]}
        except (TypeError, RuntimeError):
            continue
    raise RuntimeError('Cycles GPU device unavailable')


def run(args):
    timing = AssemblyTiming()
    import bpy
    from mathutils import Vector
    scene_dir, baseline = Path(args.scene), Path(args.baseline_scene)
    dependency_memo = DependencyHashMemo()
    set_dependency_memo(dependency_memo)
    composition, scene_manifest, binding = load_contract(scene_dir)
    timing.phase('input_validation')
    timing.call('validate_entities',validate_entities,composition['entities'])
    original_report = json.loads((baseline / 'blender_report.json').read_text())
    blends = list(baseline.glob('*.blend'))
    original_blend = baseline / Path(original_report.get('blend_path', '')).name
    if not original_blend.is_file():
        if len(blends) != 1:
            raise ValueError('Baseline blend ambiguous or absent')
        original_blend = blends[0]
    helpers = Path(args.helpers_dir)
    sys.path.insert(0, str(helpers))
    sys.path.insert(0, str(helpers / 'base'))
    os.environ['RHG_BASE_BLENDER_SCRIPT'] = str(helpers / 'base/rhg_fullhome_test_blender_v2.py')
    os.environ['RHG_BLENDER_COMPOSER_PATH'] = str(helpers / 'base/blender_compose_asset_first_scene.py')
    os.environ['RHG_PRESERVE_ASSET_MATERIALS'] = '1'
    comp = load_module('fixed_layout_compositor', helpers / 'base/blender_compose_asset_first_scene.py')
    v16 = load_module('fixed_layout_v16', helpers / 'build_native_shell_blender_v16_1g.py')
    renderer = load_module('fixed_layout_renderer', Path(args.render_module))
    material_compat = load_module('fixed_layout_material_compat', Path(__file__).with_name('usd_material_compat.py'))
    original_material_hash = dependency_memo.digest
    material_compat.sha256 = lambda path:timing.call('material_file_hash',original_material_hash,path)
    timing.phase('baseline_load')
    bpy.ops.wm.open_mainfile(filepath=str(original_blend))
    timing.phase('shell_reset_and_geometry')
    entity_ids = {e['entity_id'] for e in composition['entities']}
    original_names = {name for m in original_report['measurements'] for name in m.get('mesh_object_names', [])}
    removed = []
    for obj in list(bpy.data.objects):
        if obj.name in original_names or obj.get('entity_id') in entity_ids:
            removed.append(obj.name)
            bpy.data.objects.remove(obj, do_unlink=True)
    baseline_manifest = json.loads((baseline/'composition_manifest.runtime.json').read_text())
    validation_manifest=baseline_manifest
    if (scene_dir/'task_entity_completion.json').is_file():
        from task_entity_completion import validate_source
        validation_manifest=validate_source(baseline,scene_dir,original_blend,original_report)
    if (baseline/'request_projection.json').is_file():
        from stage_checkpoint import fingerprint
        projection=json.loads((baseline/'request_projection.json').read_text())
        validation_manifest=json.loads((baseline/'original_template/composition_manifest.runtime.json').read_text())
        if (fingerprint(validation_manifest['floor_plan'])!=projection['floor_plan_sha256'] or
            baseline_manifest['floor_plan']!=validation_manifest['floor_plan'] or
            sha256(original_blend)!=sha256(baseline/'original_template'/original_blend.name) or
            original_report!=json.loads((baseline/'original_template/blender_report.json').read_text()) or
            any(obj.get('entity_id') for obj in bpy.context.scene.objects)):
            raise ValueError('Explicit request projection changed the original empty shell')
    baseline_mode = validate_baseline_removal(original_report,removed,
        [entity['entity_id'] for entity in validation_manifest['entities']],bpy.context.scene.get('rhg_baseline_mode'))
    from structural_finish_correction import apply as apply_finish_correction
    finish_correction=apply_finish_correction(bpy,os.environ.get('RHG_STRUCTURAL_FINISH_POLICY','legacy'),geometry_signature,composition['floor_plan'])
    write_json(scene_dir/'structural_finish_correction.json',finish_correction)
    from door_kinematics import apply as apply_door_kinematics
    hinge_contract=apply_door_kinematics(bpy,composition['floor_plan'])
    write_json(scene_dir/'door_hinge_contract.json',hinge_contract)
    if 'door_leaf_fallback' in hinge_contract:
        composition['door_leaf_fallback']=hinge_contract['door_leaf_fallback']
        scene_manifest['door_leaf_fallback']=hinge_contract['door_leaf_fallback']
        shell_path=scene_dir/'shell_geometry_input.json'
        from door_leaf_fallback import decision_identity,retained_doors
        if shell_path.is_file():
            probe_fallback=json.loads(shell_path.read_text()).get('door_leaf_fallback')
            retained_doors(composition['floor_plan'],probe_fallback)
        if shell_path.is_file() and (probe_fallback is None or decision_identity(probe_fallback)!=decision_identity(composition['door_leaf_fallback'])):
            raise ValueError('Door fallback differs between solver probe and final assembly')
    from door_design import apply as apply_door_design
    door_design=apply_door_design(bpy,composition['floor_plan'],
        os.environ.get('RHG_DOOR_DESIGN_POLICY','none'),geometry_signature)
    write_json(scene_dir/'door_design_receipt.json',door_design)
    from bed_head_window_contract import verify_generated_bed_windows
    baseline_plan=baseline_manifest.get('floor_plan',{})
    window_changes=timing.call('generated_bed_head_window_geometry',verify_generated_bed_windows,
                               bpy,baseline_plan,composition.get('floor_plan',{}))
    opening_geometry=None
    if composition.get('fixed_layout_real_asset_binding',{}).get('selection_policy') == 'content_diverse_v1':
        from shell_opening_geometry import opening_records_from_plan,audit_blender_openings
        opening_geometry={'passed':True,'records':timing.call('actual_opening_geometry',audit_blender_openings,
                           bpy,opening_records_from_plan(composition.get('floor_plan',{})),
                           float(composition.get('floor_plan',{}).get('wall_thickness_m',.2)))}
    floor_slab_audit=None
    if bpy.data.objects.get('floor__whole_house') is not None:
        from floor_slab import audit_floor_slab
        floor_slab_audit=timing.call('continuous_floor_slab_audit',audit_floor_slab,
                                     bpy,composition.get('floor_plan',{}))
    shell_names = {obj.name for obj in bpy.context.scene.objects if obj.type == 'MESH'}
    shell_geometry = {name: geometry_signature(bpy.data.objects[name]) for name in shell_names}
    measurements, material_signatures = [], {}
    rooms = {r['room_id']: r for r in scene_manifest['rooms']}
    for item in composition['entities']:
        print(f'IMPORT_START {item["entity_id"]} {item["asset_id"]}', flush=True)
        timing.phase('report_output')
        write_import_progress(scene_dir,item,measurements,elapsed_s=timing.snapshot()['elapsed_s'])
        before = set(bpy.data.objects)
        timing.phase('entity_import')
        with tag_gltf_node_indices(item):
            measurement = timing.call('import_entity',comp._import_entity,item)
        meshes = [bpy.data.objects[name] for name in measurement['mesh_object_names']]
        measurement['source_reflection_winding_correction'] = correct_verified_reflection_winding(item, meshes)
        timing.phase('source_material_compatibility')
        measurement['source_material_compatibility'] = timing.call('material_compatibility',material_compat.apply_source_material_compatibility,item,meshes,bpy)
        timing.phase('dependency_hashing')
        measurement['source_dependency_sha256'] = timing.call('source_dependencies',material_compat.source_dependencies,item,meshes,measurement['source_material_compatibility'],bpy)
        timing.phase('entity_geometry_checks')
        for obj in list(bpy.data.objects):
            if obj not in before and obj.type != 'MESH':
                for child in list(obj.children):
                    world = child.matrix_world.copy()
                    child.parent = None
                    child.matrix_world = world
                bpy.data.objects.remove(obj, do_unlink=True)
        low, high = mesh_bounds(meshes)
        if item.get('source_support_plane_offset_m') is not None and item.get('layout_slot_id') != 'kitchen_sink':
            expected_plane = low[2] + float(item['source_support_plane_offset_m']) * float(item['uniform_scale'])
            planes = upward_planes(meshes)
            area_floor = (high[0] - low[0]) * (high[1] - low[1]) * .10
            candidates = [plane for plane in planes if plane['area_m2'] >= area_floor]
            if not candidates:
                raise ValueError(f'No significant actual support plane: {item["entity_id"]}')
            actual_plane = min(candidates, key=lambda plane: abs(plane['height_m'] - expected_plane))
            if abs(actual_plane['height_m'] - expected_plane) > .005:
                raise ValueError(f'Actual worktop differs from certified support plane: {item["entity_id"]}')
            measurement['support_plane_world_z_m'] = actual_plane['height_m']
            measurement['source_support_plane_offset_m'] = item['source_support_plane_offset_m']
            measurement['support_plane_evidence'] = actual_plane
        expected = item['dimensions_m']
        actual = measurement['canonical_dimensions_m']
        ratios = [actual[i] / float(expected[i]) for i in range(3)]
        if any(not math.isfinite(x) or abs(actual[i] - float(expected[i])) > max(.003, .05 * float(expected[i])) for i, x in enumerate(ratios)):
            raise ValueError(f'Actual source geometry differs from bound dimensions: {item["entity_id"]}: {ratios}')
        bounds = rooms[item['room_id']]['bounds_m']
        room_error = max(bounds[0] - low[0], bounds[1] - low[1], high[0] - bounds[2], high[1] - bounds[3], 0)
        if room_error > .12:
            raise ValueError(f'Asset outside fixed room: {item["entity_id"]}: {room_error:.3f} m')
        mesh_mappings = []
        timing.phase('source_material_audit')
        for obj in meshes:
            source_name = obj.name.split(f'entity__{item["entity_id"]}__', 1)[-1]
            obj['source_mesh_name'] = source_name
            records = [material_record(slot.material) for slot in obj.material_slots]
            if not records:
                raise ValueError(f'Imported mesh lacks source material: {obj.name}')
            for slot, record in zip(obj.material_slots, records):
                if any(not image['loaded'] or min(image['size']) <= 0 for image in record['images']):
                    raise ValueError(f'Material image failed to load: {obj.name}')
                material_signatures[slot.material.name] = record['signature_sha256']
            mesh_mappings.append({'object_name': obj.name, 'source_mesh_name': source_name, 'materials': records})
        measurement.update({'role': item['role'], 'room_id': item['room_id'], 'dimensions_m': actual,
                            'world_bbox_m': [low, high], 'support_contact_error_m': abs(low[2] - item['base_z_m']),
                            'room_bounds_m': bounds, 'room_fit_error_m': room_error, 'source_dimensions_m': item['source_dimensions_m'],
                            'uniform_scale': item['uniform_scale'], 'mesh_source_mappings': mesh_mappings})
        expected_front = item.get('world_front_vector_xy')
        if expected_front:
            actual_front = measurement['applied_world_front_vector_xy']
            dot = sum(float(a) * float(b) for a, b in zip(actual_front, expected_front)) / max(1e-12, math.hypot(*expected_front))
            measurement['front_alignment_dot'] = dot
            if dot < .999:
                raise ValueError(f'Front orientation mismatch: {item["entity_id"]}')
        if measurement['support_contact_error_m'] > .005:
            raise ValueError(f'Support contact invalid: {item["entity_id"]}')
        item.update({'dimensions_m': actual, 'world_bbox_m': [low, high], 'visual_footprint_polygon_xy_m': measurement['visual_footprint_polygon_xy_m'],
                     'actual_center_xy_m': measurement['center_xy_m'], 'applied_world_front_vector_xy': measurement['applied_world_front_vector_xy']})
        measurements.append(measurement)
        print(f'IMPORT_DONE {item["entity_id"]} dimensions={actual}', flush=True)
    from support_reconciliation import FloorCoverReconciliationError, reconcile_floor_cover_supports
    (scene_dir/'support_reconciliation_input.json').write_bytes((scene_dir/'composition_manifest.runtime.json').read_bytes())
    try:
        support_reconciliation = timing.call('support_reconciliation',
            reconcile_floor_cover_supports, bpy, composition['entities'], measurements)
    except FloorCoverReconciliationError as error:
        write_json(scene_dir/'floor_cover_reconciliation_failure.json', error.record)
        raise
    composition['support_reconciliation'] = support_reconciliation
    write_json(scene_dir/'support_reconciliation.json', support_reconciliation)
    if composition.get('joint_request'):
        from layout_surface_feedback import capture
        capture(bpy,composition,measurements,scene_dir/'layout_support_surface_feedback.json',upward_planes)
    audit_actual_support(bpy,comp,composition,measurements,scene_dir,timing)
    measured = {m['entity_id']: m for m in measurements}
    lookup = {e['entity_id']: e for e in composition['entities']}
    overlaps = audit_ground_overlaps(composition, measured, helpers)
    write_json(scene_dir / 'actual_ground_overlap_audit.json', overlaps)
    if overlaps['blocking']:
        raise ValueError(f'Unrelated ground furniture overlaps: {overlaps["blocking"]}')
    for item in scene_manifest['entities']:
        actual = lookup[item['entity_id']]
        for field in ('asset_id', 'dimensions_m', 'world_bbox_m', 'center_xy_m', 'actual_center_xy_m', 'visual_footprint_polygon_xy_m', 'applied_world_front_vector_xy',
                      'base_z_m', 'mount_type', 'source_support_plane_offset_m', 'rim_mount_correction_m', 'source_aperture_alignment',
                      'support_reconciliation', 'selected_support_surface'):
            if field in actual:
                item[field] = actual[field]
    scene_manifest['support_reconciliation'] = support_reconciliation
    for anchor in scene_manifest.get('interaction_anchors', []):
        geometry = measured.get(anchor.get('entity_id'))
        if geometry:
            anchor['position_xyz_m'] = [*geometry['center_xy_m'], geometry['world_max_z_m']]
            anchor['geometry_source'] = 'actual_imported_mesh_center_and_top'
            anchor['physical_grasp_verified'] = False
    composition['scene_manifest_v16'] = scene_manifest
    if composition.get('fixed_layout_real_asset_binding',{}).get('selection_policy') == 'content_diverse_v1':
        from bed_head_window_contract import actual_bed_window_conflicts
        conflicts=timing.call('actual_imported_bed_window_geometry',actual_bed_window_conflicts,
                              composition.get('floor_plan',{}),composition['entities'],measurements)
        if conflicts:raise ValueError('Actual imported bed overlaps retained head-wall window: '+json.dumps(conflicts))
        window_changes['actual_imported_bed_window_conflicts']=conflicts
        window_changes['actual_bed_geometry_checked']=True
    timing.phase('structural_materials_and_environment')
    gpu = {'status': 'deferred_to_render'} if args.skip_render else configure_gpu(bpy)
    config = renderer.build_cinematic_render_config({'render': {'samples': args.samples, 'resolution_x': args.width, 'resolution_y': args.height,
                                                               'device': 'GPU', 'denoise': True}, 'color_management': {'view_transform': 'AgX'},
                                                     'environment': {'mode': 'hdri', 'hdri_path': renderer.ASSET_LIBRARY_HDRI_SUN_BLUE_SKY}},
                                                     profile='v10_49_realasset')
    environment = renderer.configure_blender_scene(bpy, config)
    if not environment.get('applied') or environment.get('mode') != 'hdri':
        raise ValueError(f'HDRI setup failed: {environment}')
    shell_objects = [bpy.data.objects[name] for name in shell_names]
    shell_materials = set()
    for obj in shell_objects:
        for slot in obj.material_slots:
            if slot.material:
                slot.material = slot.material.copy()
                shell_materials.add(slot.material)
    structural_bpy = SimpleNamespace(data=SimpleNamespace(materials=list(shell_materials), objects=shell_objects, images=bpy.data.images),
                                     context=SimpleNamespace(scene=SimpleNamespace(objects=shell_objects)))
    shell_material_report = renderer.apply_asset_library_surface_materials_v10_49(structural_bpy, config)
    shell_material_report['world_mapping'] = shell_world_mapping(bpy, shell_materials, shell_material_report.get('updated_materials', []))
    if shell_material_report.get('missing_texture_count'):
        raise ValueError(f'Structural PBR textures missing: {shell_material_report}')
    structural_manifest = None
    if getattr(args, 'structural_materials', None):
        from structural_material_application import apply_structural_materials
        selected = json.loads(Path(args.structural_materials).read_text())
        if selected.get('scene_id') != composition['scene_id']:
            raise ValueError('Structural material selection belongs to another scene')
        structural_manifest = apply_structural_materials(bpy, selected, shell_names, renderer, material_record)
        for partition in structural_manifest.get('wall_surface_partitions',[]):
            if partition.get('geometry_preserved') is not True:
                raise ValueError('Unverified room wall surface partition')
            name=partition['object_name']
            shell_geometry[name]=geometry_signature(bpy.data.objects[name])
        structural_path = scene_dir / 'structural_material_manifest.json'
        write_json(structural_path, structural_manifest)
        reference = {'path': structural_path.name, 'sha256': sha256(structural_path)}
        composition['structural_material_manifest'] = reference
        scene_manifest['structural_material_manifest'] = reference
    from scene_delivery import prepare
    delivery = prepare(bpy, composition, scene_manifest, getattr(args,'window_scenery',None))
    new_shell = {obj.name for obj in bpy.context.scene.objects if obj.type == 'MESH' and not obj.get('entity_id')}
    for name in new_shell - shell_names:
        shell_geometry[name] = geometry_signature(bpy.data.objects[name])
    for correction in delivery['wall_overlap']['records']:
        name=correction['object'];shell_geometry[name]=geometry_signature(bpy.data.objects[name])
    # All wall partitioning and delivery corner corrections finish before
    # unique surface ownership. This preserves the final room finish regions.
    from structural_surface_resolution import apply as resolve_structural_surfaces
    surface_resolution=resolve_structural_surfaces(bpy,composition.get('floor_plan',{}))
    write_json(scene_dir/'structural_surface_resolution.json',surface_resolution)
    shell_names = {obj.name for obj in bpy.context.scene.objects if obj.type == 'MESH' and not obj.get('entity_id')}
    shell_geometry = {name:geometry_signature(bpy.data.objects[name]) for name in shell_names}
    if structural_manifest:
        structural_manifest['pre_surface_resolution_assignments'] = structural_manifest['assignments']
        structural_manifest['assignments'] = [row for row in structural_manifest['assignments'] if row['object_name'] in bpy.data.objects]
        structural_manifest['surface_resolution'] = surface_resolution
        structural_manifest['application']['assignment_sha256'] = hashlib.sha256(json.dumps(structural_manifest['assignments'],sort_keys=True).encode()).hexdigest()
        write_json(structural_path,structural_manifest)
        composition['structural_material_manifest']['sha256']=sha256(structural_path)
        scene_manifest['structural_material_manifest']=composition['structural_material_manifest']
    write_json(scene_dir/'scene_delivery.json',delivery)
    for name, signature in material_signatures.items():
        if material_record(bpy.data.materials[name])['signature_sha256'] != signature:
            raise ValueError(f'Source material changed during setup: {name}')
    if shell_names != {obj.name for obj in bpy.context.scene.objects if obj.type == 'MESH' and not obj.get('entity_id')}:
        raise ValueError('Structural shell mesh identities changed')
    audit = {'schema': 'fixed_layout_real_asset_audit.v1', 'scene_id': composition['scene_id'], 'passed': True,
             'baseline_input_mode':baseline_mode,
             'baseline_blend_sha256': sha256(original_blend), 'removed_baseline_objects': removed, 'shell_object_names': sorted(shell_names),
             'input_entity_count': len(entity_ids), 'imported_count': len(measurements), 'procedural_entity_count': 0,
             'failed_count': 0, 'import_fallback_count': 0, 'measurements': measurements, 'gpu': gpu, 'environment': environment,
             'material_signatures': material_signatures, 'shell_material_report': shell_material_report,
             'shell_geometry_sha256': shell_geometry, 'actual_ground_overlap_audit': overlaps}
    audit['structural_surface_resolution']=surface_resolution
    audit['bed_head_window_geometry']=window_changes
    if composition.get('door_leaf_fallback') is not None:
        from door_leaf_fallback import validate_saved
        audit['door_leaf_fallback_readback']=validate_saved(bpy,composition)
        audit['door_leaf_fallback']=composition['door_leaf_fallback']
    audit['support_reconciliation']=support_reconciliation
    if opening_geometry is not None:audit['opening_geometry']=opening_geometry
    if floor_slab_audit is not None:audit['floor_slab']=floor_slab_audit
    if structural_manifest:
        audit['structural_material_manifest'] = composition['structural_material_manifest']
        audit['structural_material_signatures'] = {item['material_name']: item['material_signature_sha256']
                                                  for item in structural_manifest['assignments']}
    timing.phase('report_output')
    write_json(scene_dir / 'composition_manifest.runtime.json', composition)
    write_json(scene_dir / 'SceneManifest.v16.json', scene_manifest)
    binding['actual_geometry'] = {m['entity_id']: {field: m[field] for field in ('dimensions_m', 'world_bbox_m', 'base_z_m', 'mount_type', 'source_support_plane_offset_m') if field in m} for m in measurements}
    write_json(scene_dir / 'asset_binding_report.json', binding)
    blend_path = scene_dir / (composition['scene_id'] + '.blend')
    timing.phase('camera_setup_and_optional_render')
    cameras, diagnostics = [], {}
    bounds = (min(r['bounds_m'][0] for r in rooms.values()), min(r['bounds_m'][1] for r in rooms.values()),
              max(r['bounds_m'][2] for r in rooms.values()), max(r['bounds_m'][3] for r in rooms.values()))
    reference_specs = v16.plan_reference_camera_specs(composition, bounds, 'full')
    span = max(bounds[2] - bounds[0], bounds[3] - bounds[1])
    center = [(bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2, .4]
    specs = [{'name': 'diagnostic_top', 'location': [center[0], center[1], span * 1.55], 'target': center, 'ortho_scale': span * 1.30},
             {'name': 'diagnostic_oblique', 'location': [center[0] + span * .62, center[1] - span * .86, span * .78], 'target': center, 'ortho_scale': span * 1.20}]
    represented = set()
    for spec in reference_specs:
        room_id = spec.get('room_id')
        if room_id not in rooms:
            continue
        represented.add(room_id)
        specs.append({'name': spec['name'], 'room_id': room_id, 'location': spec['location'], 'target': spec['focus'], 'ortho_scale': spec['ortho_scale']})
        human = v16.human_room_view_specs_v16_21p(spec, composition)
        if human:
            name, focus, loc, _, _ = human
            specs.append({'name': name, 'room_id': room_id, 'location': list(loc), 'look_at': list(focus), 'lens_mm': 24, 'sensor_width_mm': 36})
    for room_id in set(rooms) - represented:
        spec = renderer.single_room_view_spec_from_manifests(rooms[room_id], composition, config=config)
        spec['name'] = f'diagnostic_{room_id}_human_view'
        specs.append(spec)
    for spec in ([] if args.skip_render else specs):
        camera = renderer._set_camera_from_spec(bpy, spec) if 'ortho_scale' not in spec else None
        if camera is None:
            camera_data = bpy.data.cameras.new(spec['name'])
            camera = bpy.data.objects.new(spec['name'], camera_data)
            bpy.context.scene.collection.objects.link(camera)
            camera.location = spec['location']
            camera.rotation_euler = (Vector(spec['target']) - camera.location).to_track_quat('-Z', 'Y').to_euler()
            camera_data.type = 'ORTHO'
            camera_data.ortho_scale = spec['ortho_scale']
            bpy.context.scene.camera = camera
        path = scene_dir / f'{composition["scene_id"]}_{spec["name"]}.png'
        bpy.context.view_layer.update()
        snapshot = renderer._snapshot_preview_objects(bpy, sorted(shell_names))
        if spec['name'] in ('diagnostic_top', 'diagnostic_oblique'):
            renderer.apply_overview_wall_cutaway(bpy, config)
        else:
            renderer.apply_room_cutaway_for_camera(bpy, spec, config)
        hidden_occluders = hide_structural_occluders(bpy, shell_names, spec)
        record = {'name': spec['name'], 'room_id': spec.get('room_id'), 'spec': spec, 'location': list(camera.location),
                  'rotation_euler': list(camera.rotation_euler), 'lens_mm': camera.data.lens, 'projection': camera.data.type, 'path': str(path),
                  'temporarily_hidden_structural_occluders': hidden_occluders}
        if not args.skip_render:
            bpy.context.scene.render.filepath = str(path)
            bpy.ops.render.render(write_still=True)
            record['sha256'] = sha256(path)
            diagnostics[spec['name']] = str(path)
        cameras.append(record)
        renderer._restore_preview_objects(bpy, snapshot)
        bpy.context.view_layer.update()
    for name, signature in material_signatures.items():
        if material_record(bpy.data.materials[name])['signature_sha256'] != signature:
            raise ValueError(f'Source material changed during render: {name}')
    for name, signature in shell_geometry.items():
        if geometry_signature(bpy.data.objects[name]) != signature:
            raise ValueError(f'Structural geometry changed: {name}')
    audit['diagnostic_paths'] = diagnostics
    audit['blend_path'] = str(blend_path)
    audit['render_skipped'] = args.skip_render
    audit['materials_preserved'] = True
    audit['render_config'] = config
    audit['camera_views'] = cameras
    external = {}
    timing.phase('image_provenance_hashing')
    active_materials = {slot.material for obj in bpy.context.scene.objects for slot in obj.material_slots if slot.material}
    trees = [material.node_tree for material in active_materials if material.node_tree]
    if bpy.context.scene.world and bpy.context.scene.world.node_tree:
        trees.append(bpy.context.scene.world.node_tree)
    active_images = set()
    visited = set()
    while trees:
        tree = trees.pop()
        if tree.as_pointer() in visited:
            continue
        visited.add(tree.as_pointer())
        for node in tree.nodes:
            if getattr(node, 'image', None):
                active_images.add(node.image)
            if getattr(node, 'node_tree', None):
                trees.append(node.node_tree)
    for image in active_images:
        if image.source != 'FILE' or not image.filepath:
            continue
        path = Path(bpy.path.abspath(image.filepath))
        if path.is_file():
            external[str(path)] = {'path': str(path), 'sha256': sha256(path), 'size_bytes': path.stat().st_size,
                                   'image_name': image.name, 'packed': bool(image.packed_file)}
        elif not image.packed_file:
            raise ValueError(f'External image unavailable: {image.name}: {path}')
    audit['external_texture_provenance'] = list(external.values())
    audit['external_resource_sha256'] = {path: record['sha256'] for path, record in external.items()}
    audit['material_compatibility_script_sha256'] = sha256(Path(__file__).with_name('usd_material_compat.py'))
    material_reports=[measurement['source_material_compatibility'] for measurement in measurements]
    if any(report.get('material_execution') not in {'load_verify_bind','preserve_native_graph'}
           or report.get('mdl_compile_requests')!=0 for report in material_reports):
        raise ValueError('Whole-house material execution must only load, verify and bind offline results')
    audit['offline_material_integration']={
        'passed':True,'mdl_compile_requests':0,
        'loaded_library_count':sum(report['material_execution']=='load_verify_bind' for report in material_reports),
        'native_graph_count':sum(report['material_execution']=='preserve_native_graph' for report in material_reports),
        'artifacts':[report['prepared_material_artifact'] for report in material_reports if report.get('prepared_material_artifact')],
        'acceptance_scope':'integration preserves independently accepted offline graph and image content'}
    for measurement in measurements:
        audit['external_resource_sha256'].update(measurement['source_dependency_sha256'])
        for material in measurement['source_material_compatibility']['translated_materials']:
            audit['external_resource_sha256'][material['mdl_template_path']] = material['mdl_template_sha256']
    packed_resources = []
    timing.phase('image_packing_and_packed_hashing')
    for image in active_images:
        if not image.packed_file:
            image.pack()
        if not image.packed_file:
            raise ValueError(f'Image packing failed: {image.name}')
        packed_resources.append({'image_name': image.name, 'source_filepath': image.filepath,
                                 'packed_sha256': hashlib.sha256(bytes(image.packed_file.data)).hexdigest(),
                                 'packed_bytes': image.packed_file.size})
    audit['packed_image_resources'] = packed_resources
    audit['packed_image_count'] = len(packed_resources)
    audit['blend_publication'] = publish_saved_blend(blend_path,
        lambda path:bpy.ops.wm.save_as_mainfile(filepath=str(path),check_existing=False,relative_remap=False),timing=timing)
    timing.phase('report_output')
    audit['assembly_timing'] = timing.snapshot()
    write_json(scene_dir / 'real_asset_import_audit.json', audit)
    write_json(scene_dir / 'blender_report.json', {
        'schema':'rhg.real_asset_blender_report.v2',
        **{key:audit[key] for key in ('scene_id','passed','input_entity_count','imported_count',
                                    'procedural_entity_count','failed_count','import_fallback_count','assembly_timing')},
        'blend_path':str(blend_path),
        **({'door_leaf_fallback':composition['door_leaf_fallback'],
            'portal_detail_report':{'door_leaf_count':len(hinge_contract['doors']),
                'door_hinge_count':len(hinge_contract['doors']),'door_handle_count':len(hinge_contract['doors'])}}
           if composition.get('door_leaf_fallback') is not None else {}),
        'full_audit':{'path':str(scene_dir/'real_asset_import_audit.json'),
                      'sha256':sha256(scene_dir/'real_asset_import_audit.json')},
        'measurements_stored_in_full_audit':True})
    write_json(scene_dir / 'camera_manifest.json', {'scene_id': composition['scene_id'], 'views': cameras, 'cameras': cameras, 'diagnostic_paths': diagnostics})
    write_json(scene_dir/'assembly_timing.json',timing.snapshot())
    from support_reconciliation import seal_artifacts
    seal_artifacts(scene_dir)
    return audit


def main():
    parser = argparse.ArgumentParser()
    for name in ('baseline-scene', 'scene', 'helpers-dir', 'render-module'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--samples', type=int, default=64)
    parser.add_argument('--width', type=int, default=1600)
    parser.add_argument('--height', type=int, default=1100)
    parser.add_argument('--skip-render', action='store_true')
    parser.add_argument('--structural-materials', type=Path)
    parser.add_argument('--window-scenery', type=Path)
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    args = parser.parse_args(argv)
    try:
        run(args)
    except Exception as error:
        progress_path = Path(args.scene) / 'import_progress.json'
        progress = json.loads(progress_path.read_text()) if progress_path.is_file() else {}
        audit = {'passed': False, 'error': str(error), 'failed_count': 1,'failed_import_context': progress,
                 'support_diagnostic':getattr(error,'diagnostic',None)}
        if hasattr(error,'import_measurements'):
            audit['measurements'] = error.import_measurements
            audit['imported_count'] = len(error.import_measurements)
        full_audit = Path(args.scene) / 'real_asset_import_audit.json'
        write_json(full_audit, audit)
        progress.update(result='failed',full_audit={'path':str(full_audit),'sha256':sha256(full_audit)})
        write_json(progress_path,progress)
        raise


if __name__ == '__main__':
    main()
