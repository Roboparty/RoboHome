"""Render an existing resource-complete scene without modifying its saved blend."""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_replace_render import (load_contract, load_module, configure_gpu, sha256,
                                    write_json, material_record, geometry_signature,
                                    hide_structural_occluders,mesh_bounds)
from presentation_windows import OVERVIEW_VIEW_NAMES
from assembly_timing import AssemblyTiming


def _normalize_view_names(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = [] if not value.strip() else value.split(',')
    if not isinstance(value, (list, tuple)):
        raise ValueError('Views must be a comma-separated string or a list of names')
    names = [str(item).strip() for item in value]
    if any(not name for name in names):
        raise ValueError('Views must not contain empty names')
    return names


def select_profile_specs(specs, profile, views=None):
    if profile == 'none':
        selected = []
    elif profile in {'diagnostic','presentation'}:
        selected = specs
    elif profile == 'overview':
        selected = [spec for spec in specs if spec['name'] in OVERVIEW_VIEW_NAMES]
        if {s['name'] for s in selected}!=set(OVERVIEW_VIEW_NAMES) or len(selected)!=len(OVERVIEW_VIEW_NAMES):
            raise ValueError('Overview requires fixed top and oblique specifications')
    else:
        raise ValueError('Unknown render profile')
    names = _normalize_view_names(views)
    if names is None:
        return selected
    available = [spec['name'] for spec in selected]
    missing = [name for name in names if name not in available]
    if missing:
        available_text = ', '.join(available) if available else '(none)'
        raise ValueError('Unknown view name(s): ' + ', '.join(missing) +
                         '; available names: ' + available_text)
    by_name = {spec['name']: spec for spec in selected}
    return [by_name[name] for name in names]


def resolve_view_fallbacks(specs, profile, views):
    names = _normalize_view_names(views)
    if names is None or profile not in {'diagnostic', 'presentation'}:
        return names, {}
    available = [spec['name'] for spec in specs]
    fallbacks = {}
    resolved = []
    for name in names:
        if name == 'diagnostic_living_human_view' and name not in available:
            fallback = next((candidate for candidate in available
                             if candidate.endswith('_human_view')), None)
            if fallback is None:
                available_text = ', '.join(available) if available else '(none)'
                raise ValueError('View diagnostic_living_human_view is unavailable and no *_human_view '
                                 'fallback exists; available names: ' + available_text)
            fallbacks[name] = fallback
            resolved.append(fallback)
        else:
            resolved.append(name)
    return resolved, fallbacks


def fitted_ortho_scale(horizontal, vertical, width, height, margin=1.08):
    # AUTO sensor fit uses the larger image dimension. Portrait frames need
    # their horizontal extent converted to the vertical scale convention.
    aspect = width / height
    return max(horizontal, vertical * aspect) / min(1., aspect) * margin


def progress(scene_dir, stage, **fields):
    write_json(scene_dir / 'render_progress.json',
               dict(stage=stage, timestamp=time.time(), monotonic=time.monotonic(), **fields))


def room_frame_coverage(bpy, camera, rooms):
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector
    evidence = {}
    for room_id, room in rooms.items():
        x0, y0, x1, y1 = room['bounds_m']
        projected = [list(world_to_camera_view(bpy.context.scene, camera, Vector((x, y, .03))))
                     for x, y in ((x0,y0), (x1,y0), (x1,y1), (x0,y1))]
        evidence[room_id] = {'projected_floor_corners': projected,
                             'all_corners_in_frame': all(0 <= x <= 1 and 0 <= y <= 1 and z > 0
                                                        for x, y, z in projected),
                             'evidence_scope': 'geometric_frame_projection',
                             'semantic_visibility': 'pending'}
    return evidence


def image_evidence(bpy, path, width, height):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        if list(image.size) != [width, height]:
            raise ValueError('Rendered image dimensions differ')
        values = list(image.pixels)
        rgb = [value for index, value in enumerate(values) if index % 4 != 3]
        if not rgb or max(rgb) < .005 or max(rgb) - min(rgb) < .005:
            raise ValueError('Rendered image is blank or black')
        return {'decoded': True, 'dimensions': [width, height], 'nonblank': True,
                'semantic_review': 'pending'}
    finally:
        bpy.data.images.remove(image)


def run(args):
    timing = AssemblyTiming()
    import bpy
    from mathutils import Vector
    scene_dir = Path(args.scene)
    composition, scene_manifest, _ = load_contract(scene_dir, read_only=True)
    audit = json.loads((scene_dir / 'real_asset_import_audit.json').read_text())
    verification = json.loads((scene_dir / 'saved_blend_verification.json').read_text())
    blend = scene_dir / (composition['scene_id'] + '.blend')
    before_hash = sha256(blend)
    if not audit.get('passed') or not verification.get('passed') or verification.get('blend_sha256') != before_hash:
        raise ValueError('Rendering requires a verified saved scene')
    startup = time.monotonic()
    timing.phase('load_saved_scene')
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    loaded_monotonic = time.monotonic()
    progress(scene_dir, 'loaded', profile=args.profile, startup_load_seconds=loaded_monotonic - startup,loaded_monotonic=loaded_monotonic)
    if args.profile == 'none':
        requested_views = _normalize_view_names(args.views)
        write_json(scene_dir / 'camera_manifest.json', {'scene_id': composition['scene_id'], 'profile': 'none',
                                                       'requested_views': requested_views, 'actual_views': [],
                                                       'view_fallbacks': {}, 'views': [], 'cameras': [],
                                                       'diagnostic_paths': {}})
        result = {'passed': False, 'profile': 'none', 'visual_review_status': 'skipped',
                  'requested_views': requested_views, 'actual_views': [], 'view_fallbacks': {},
                  'semantic_review_status': 'pending', 'blend_sha256': before_hash}
        write_json(scene_dir / 'render_audit.json', result)
        return result
    timing.phase('verify_loaded_geometry_and_materials')
    shell_names = set(audit['shell_object_names'])
    shell_geometry = {name: geometry_signature(bpy.data.objects[name]) for name in shell_names}
    materials_before = {name: material_record(bpy.data.materials[name])['signature_sha256']
                        for name in audit['material_signatures']}
    if materials_before != audit['material_signatures'] or shell_geometry != audit['shell_geometry_sha256']:
        raise ValueError('Loaded scene differs from verified assembly')
    helpers = Path(args.helpers_dir)
    sys.path.insert(0, str(helpers))
    sys.path.insert(0, str(helpers / 'base'))
    renderer = load_module('saved_scene_renderer', Path(args.render_module))
    v16 = load_module('saved_scene_v16', helpers / 'build_native_shell_blender_v16_1g.py')
    shell_state_before = renderer._snapshot_preview_objects(bpy, sorted(shell_names))
    active_materials = {slot.material for obj in bpy.context.scene.objects for slot in obj.material_slots if slot.material}
    active_signatures_before = {material.name: material_record(material)['signature_sha256'] for material in active_materials}
    timing.phase('configure_gpu')
    device=getattr(args,'device','GPU')
    gpu = configure_gpu(bpy,getattr(args,'gpu_backend',None)) if device=='GPU' else {'backend':'CPU','devices':[],'execution_device':'CPU'}
    timing.phase('configure_renderer')
    config = renderer.build_cinematic_render_config(
        {'render': {'samples': args.samples, 'resolution_x': args.width, 'resolution_y': args.height,
                    'device': device, 'denoise': True}, 'color_management': {'view_transform': 'AgX'},
         'environment': {'mode': 'hdri', 'hdri_path': renderer.ASSET_LIBRARY_HDRI_SUN_BLUE_SKY}},
        profile='v10_49_realasset')
    renderer.configure_blender_scene(bpy, config)
    bpy.context.scene.cycles.device=device
    rooms = {r['room_id']: r for r in scene_manifest['rooms']}
    timing.phase('publication_lights')
    publication=None
    if getattr(args,'quality','preview') == 'publication':
        from publication_render import configure
        publication=configure(bpy,rooms,float(composition['floor_plan']['wall_height_m']),composition['floor_plan'])
    timing.phase('window_scenery')
    scenery=None
    if getattr(args,'window_scenery',None):
        from presentation_windows import create
        scenery=create(bpy,composition['floor_plan'],args.window_scenery,
                       persistent=bool(bpy.context.scene.get('rhg_scene_delivery')),seed=composition.get('seed',0))
    timing.phase('plan_cameras')
    render_started = loaded_monotonic
    render_completed = None
    cameras, diagnostics = [], {}
    bounds = (min(r['bounds_m'][0] for r in rooms.values()), min(r['bounds_m'][1] for r in rooms.values()),
              max(r['bounds_m'][2] for r in rooms.values()), max(r['bounds_m'][3] for r in rooms.values()))
    detailed=args.profile in {'diagnostic','presentation'}
    requested_rooms=set(rooms) if args.profile=='diagnostic' else {e['room_id'] for e in composition['entities']}
    reference_specs = v16.plan_reference_camera_specs(composition, bounds, 'full') if args.profile=='diagnostic' else []
    span = max(bounds[2] - bounds[0], bounds[3] - bounds[1])
    center = [(bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2, .4]
    specs = [{'name': 'diagnostic_top', 'location': [center[0], center[1], span * 1.55], 'target': center, 'ortho_scale': span * 1.30},
             {'name': 'diagnostic_oblique', 'location': [center[0] + span * .62, center[1] - span * .86, span * .78], 'target': center, 'ortho_scale': span * 1.20}]
    represented = set()
    if args.profile=='presentation':
        from presentation_views import room_specs
        specs.extend(room_specs(composition,rooms,args.width,args.height))
        represented.update(requested_rooms)
    for spec in reference_specs:
        room_id = spec.get('room_id')
        if room_id not in rooms or room_id not in requested_rooms:
            continue
        represented.add(room_id)
        specs.append({'name': spec['name'], 'room_id': room_id, 'location': spec['location'], 'target': spec['focus'], 'ortho_scale': spec['ortho_scale']})
        human = v16.human_room_view_specs_v16_21p(spec, composition)
        if human:
            name, focus, loc, _, _ = human
            specs.append({'name': name, 'room_id': room_id, 'location': list(loc), 'look_at': list(focus), 'lens_mm': 24, 'sensor_width_mm': 36})
    for room_id in (requested_rooms - represented if detailed else []):
        spec = renderer.single_room_view_spec_from_manifests(rooms[room_id], composition, config=config)
        spec['name'] = f'diagnostic_{room_id}_human_view'
        specs.append(spec)
    requested_views = _normalize_view_names(args.views)
    effective_views, view_fallbacks = resolve_view_fallbacks(specs, args.profile, requested_views)
    specs = select_profile_specs(specs, args.profile, effective_views)
    selected_view_names = [spec['name'] for spec in specs]
    for view_index,spec in enumerate(specs):
        timing.phase('prepare_camera_and_cutaway')
        if time.monotonic() - render_started > args.render_deadline_s:
            raise TimeoutError('Render stage deadline exceeded')
        if spec['name'] == 'diagnostic_top':
            spec['ortho_scale'] = fitted_ortho_scale(bounds[2]-bounds[0],bounds[3]-bounds[1],args.width,args.height,1.15)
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
        if args.profile=='overview' and spec['name']=='diagnostic_oblique':
            # Fit the whole occupied house in the fixed view, including tall
            # furniture. Moving the camera is unnecessary for orthographic fit.
            bpy.context.view_layer.update()
            inverse=camera.matrix_world.inverted()
            points=[inverse@(obj.matrix_world@Vector(corner))
                    for obj in bpy.context.scene.objects if obj.type=='MESH' and not obj.get('presentation_only')
                    for corner in obj.bound_box]
            horizontal=max(abs(p.x) for p in points)*2
            vertical=max(abs(p.y) for p in points)*2
            camera.data.ortho_scale=fitted_ortho_scale(horizontal,vertical,args.width,args.height)
            spec['ortho_scale']=camera.data.ortho_scale
        path = scene_dir / f'{composition["scene_id"]}_{spec["name"]}.png'
        bpy.context.view_layer.update()
        entity_frame=None
        if args.profile=='presentation' and spec.get('room_id'):
            from presentation_views import fit_and_measure
            entity_frame=fit_and_measure(bpy,camera,composition,spec['room_id'],natural_view=spec.get('natural_eye_level',False))
        orthographic_origin=None
        if publication and camera.data.type=='ORTHO':
            # A wide orthographic frame can start rays inside walls when its
            # origin is close to the furniture. Moving along the optical axis
            # preserves projection and scale while clearing the whole scene.
            inverse=camera.matrix_world.inverted()
            max_z=max((inverse@(obj.matrix_world@Vector(corner))).z
                      for obj in bpy.data.objects if obj.type=='MESH'
                      for corner in obj.bound_box)
            retreat=max(0.,max_z+camera.data.clip_start+.25)
            original=list(camera.location)
            camera.location+=camera.matrix_world.to_3x3()@Vector((0,0,retreat))
            spec['location']=list(camera.location)
            bpy.context.view_layer.update()
            orthographic_origin={'original_location':original,'retreat_m':retreat,
                'projection_and_scale_unchanged':True,'minimum_scene_depth_m':retreat-max_z}
        snapshot = renderer._snapshot_preview_objects(bpy, sorted(shell_names))
        if args.profile=='presentation' and spec.get('room_id') and 'ortho_scale' in spec:
            targets=[]
            for entity in composition['entities']:
                if entity['room_id']!=spec['room_id']:continue
                low,high=entity['world_bbox_m']
                targets.extend([[x,y,z] for x in (low[0],high[0]) for y in (low[1],high[1])
                    for z in (low[2]+.001,(low[2]+high[2])/2,high[2]-.001)])
            spec['visibility_targets']=targets
        if spec['name'] in ('diagnostic_top', 'diagnostic_oblique'):
            renderer.apply_overview_wall_cutaway(bpy, config)
        else:
            renderer.apply_room_cutaway_for_camera(bpy, spec, config)
        hidden_occluders = hide_structural_occluders(bpy, shell_names, spec)
        from scene_delivery import preserve_doors
        preserve_doors(bpy)
        wall_overlap=None
        if publication:
            from presentation_wall_overlap import apply
            wall_overlap=apply(bpy,composition['floor_plan'],shell_names,mesh_bounds,material_record)
        visible_window_scenery=[]
        if scenery:
            from presentation_windows import show_for_view
            visible_window_scenery=show_for_view(bpy,scenery,spec)
        record = {'name': spec['name'], 'room_id': spec.get('room_id'), 'spec': spec, 'location': list(camera.location),
                  'rotation_euler': list(camera.rotation_euler), 'lens_mm': camera.data.lens, 'projection': camera.data.type, 'path': str(path),
                  'temporarily_hidden_structural_occluders': hidden_occluders}
        record['photographic_window_views']=visible_window_scenery
        record['coplanar_wall_overlap_adaptation']=wall_overlap
        record['orthographic_origin_clearance']=orthographic_origin
        if entity_frame is not None:
            record['entity_frame_coverage']=entity_frame
            record['final_ortho_scale']=camera.data.ortho_scale if camera.data.type=='ORTHO' else None
        try:
            record['room_frame_coverage'] = room_frame_coverage(bpy, camera, rooms)
            if publication:
                timing.phase('exposure_scout')
                from publication_render import exposure_scout
                record['exposure_scout']=exposure_scout(bpy,scene_dir/'exposure_scout'/(spec['name']+'.exr'),timing=timing)
                bpy.context.scene.view_settings.exposure=record['exposure_scout']['exposure_ev']
            timing.phase('final_render')
            bpy.context.scene.render.filepath = str(path)
            progress(scene_dir, 'rendering', profile=args.profile, view=spec['name'],
                     loaded_monotonic=loaded_monotonic,render_started_monotonic=render_started, render_deadline_s=args.render_deadline_s)
            timing.call(spec['name']+'.final_render',bpy.ops.render.render,write_still=True)
            render_completed = time.monotonic()
            progress(scene_dir,'rendered',profile=args.profile,loaded_monotonic=loaded_monotonic,render_completed_monotonic=render_completed,
                     view=spec['name'],final_view=view_index == len(specs)-1)
            if render_completed-loaded_monotonic > args.render_deadline_s:
                raise TimeoutError('Render stage deadline exceeded after scene load')
            timing.phase('verify_rendered_image')
            record['image_evidence'] = image_evidence(bpy, path, args.width, args.height)
            record['sha256'] = sha256(path)
            diagnostics[spec['name']] = str(path)
            cameras.append(record)
        finally:
            timing.phase('restore_view_state')
            if scenery:
                from presentation_windows import hide
                hide(bpy,scenery)
            renderer._restore_preview_objects(bpy, snapshot)
            bpy.context.view_layer.update()

    timing.phase('verify_unchanged_scene')
    materials_after = {name: material_record(bpy.data.materials[name])['signature_sha256']
                       for name in materials_before}
    shell_after = {name: geometry_signature(bpy.data.objects[name]) for name in shell_names}
    shell_state_after = renderer._snapshot_preview_objects(bpy, sorted(shell_names))
    active_signatures_after = {material.name: material_record(material)['signature_sha256'] for material in active_materials}
    if shell_state_after != shell_state_before or active_signatures_after != active_signatures_before:
        raise ValueError('Render changed shell state or scene materials')
    if materials_after != materials_before or shell_after != shell_geometry:
        raise ValueError('Render changed source materials or shell geometry')
    if sha256(blend) != before_hash:
        raise ValueError('Durable saved scene changed during render')
    coverage = all(room['all_corners_in_frame'] for camera in cameras if camera['name']=='diagnostic_top'
                   for room in camera['room_frame_coverage'].values()) if args.profile == 'overview' else True
    if not coverage:
        raise ValueError('Overview omits room floor corners')
    result = {'passed': True, 'profile': args.profile, 'visual_review_status': 'evidence_ready',
              'actual_render_engine':bpy.context.scene.render.engine,'actual_cycles_samples':bpy.context.scene.cycles.samples,
              'presentation_window_scenery':scenery,
              'quality':getattr(args,'quality','preview'),'publication_settings':publication,
              'requested_views': requested_views, 'actual_views': selected_view_names,
              'view_fallbacks': view_fallbacks,
              'semantic_review_status': 'pending', 'blend_sha256': before_hash, 'gpu': gpu,
              'material_signatures_before': materials_before, 'material_signatures_after': materials_after,
              'all_material_signatures_before': active_signatures_before, 'all_material_signatures_after': active_signatures_after,
              'shell_object_names': sorted(shell_names), 'shell_state_restored': shell_state_after == shell_state_before,
              'shell_geometry_restored': shell_after == shell_geometry, 'camera_views': cameras,
              'render_seconds': time.monotonic() - render_started, 'deadline_s': args.render_deadline_s}
    result['timing'] = dict(timing.snapshot(),schema='rhg.render_timing.v1')
    write_json(scene_dir / 'render_timing.json',result['timing'])
    write_json(scene_dir / 'camera_manifest.json', {
        'scene_id': composition['scene_id'], 'profile': args.profile,
        'requested_views': requested_views, 'actual_views': selected_view_names,
        'view_fallbacks': view_fallbacks,
        'views': cameras, 'cameras': cameras, 'diagnostic_paths': diagnostics,
    })
    write_json(scene_dir / 'render_audit.json', result)
    progress(scene_dir, 'complete', profile=args.profile,loaded_monotonic=loaded_monotonic,render_completed_monotonic=render_completed)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('scene', 'helpers-dir', 'render-module'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--profile', choices=('overview', 'diagnostic', 'presentation', 'none'), default='overview')
    parser.add_argument('--quality',choices=('preview','publication'),default='publication')
    parser.add_argument('--views', help='Comma-separated view names to render in the requested order')
    parser.add_argument('--device',choices=('GPU','CPU'),default='GPU')
    parser.add_argument('--gpu-backend',choices=('OPTIX','CUDA'))
    parser.add_argument('--window-scenery',type=Path)
    parser.add_argument('--samples', type=int, default=16)
    parser.add_argument('--width', type=int, default=960)
    parser.add_argument('--height', type=int, default=640)
    parser.add_argument('--render-deadline-s', type=float, default=30)
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    args = parser.parse_args(argv)
    try:
        run(args)
    except Exception as error:
        write_json(Path(args.scene) / 'render_audit.json',
                   {'passed': False, 'profile': args.profile, 'visual_review_status': 'visual_review_pending',
                    'semantic_review_status': 'pending', 'reason': str(error)})
        raise


if __name__ == '__main__':
    main()
