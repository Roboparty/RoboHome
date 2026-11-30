"""Persist the house presentation contract before saving/exporting a scene.

These are source-side operations. Consumers load their results; they must not
replace materials, invent lights or hide doors to repair a delivered house.
"""
import json
from pathlib import Path


def preserve_doors(bpy):
    names = []
    for obj in bpy.context.scene.objects:
        if (obj.name.startswith(('door_leaf', 'door_handle', 'door_hinge'))
                or obj.get('derived_from_door_leaf')):
            obj.hide_render = False
            obj.hide_viewport = False
            obj.hide_set(False)
            names.append(obj.name)
    return sorted(names)


def connect_floors(bpy, manifest, floor_plan=None):
    """Fill only the measured gap across an existing open passage, at floor z."""
    slab = bpy.data.objects.get('floor__whole_house')
    if slab is not None:
        from floor_slab import audit_floor_slab
        if not isinstance(floor_plan, dict):
            raise ValueError('Continuous floor slab delivery requires its floor plan')
        audit_floor_slab(bpy, floor_plan)
        return []
    from mathutils import Vector
    rooms = {r['room_id']: r for r in manifest['rooms']}
    records = []
    for portal in manifest.get('portals', []):
        if portal['kind'] != 'open_passage' or len(portal['room_ids']) != 2:
            continue
        first, second = [bpy.data.objects.get('floor__'+r) for r in portal['room_ids']]
        if first is None or second is None:
            raise ValueError('Missing actual floor for '+portal['portal_id'])
        def bounds(obj):
            points = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            return [[min(p[i] for p in points) for i in range(3)],
                    [max(p[i] for p in points) for i in range(3)]]
        a, b = bounds(first), bounds(second)
        segment = portal['opening_segment_xy_m']
        axis = 0 if abs(segment[1][0]-segment[0][0]) < 1e-6 else 1
        tangent = 1-axis
        left, right = sorted((a,b), key=lambda v:v[0][axis])
        start, end = left[1][axis], right[0][axis]
        if end-start <= 1e-5:
            continue
        if abs(a[1][2]-b[1][2]) > .002:
            raise ValueError('Passage needs an explicit step design: '+portal['portal_id'])
        lo = [0.,0., min(a[0][2],b[0][2])]
        hi = [0.,0., min(a[1][2],b[1][2])]
        lo[axis], hi[axis] = start, end
        lo[tangent],hi[tangent] = sorted((segment[0][tangent],segment[1][tangent]))
        name = 'floor_connection__'+portal['portal_id']
        obj = bpy.data.objects.get(name)
        if obj is None:
            bpy.ops.mesh.primitive_cube_add(size=1., location=[(x+y)/2 for x,y in zip(lo,hi)])
            obj = bpy.context.object; obj.name = name
            obj.dimensions = [y-x for x,y in zip(lo,hi)]
            bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
            # Reuse the larger room's already selected world-mapped floor finish.
            chosen = max((first,second),key=lambda o: (bounds(o)[1][0]-bounds(o)[0][0])*(bounds(o)[1][1]-bounds(o)[0][1]))
            for slot in chosen.material_slots:
                if slot.material: obj.data.materials.append(slot.material)
            if not obj.data.materials: raise ValueError('Passage floor has no source finish')
            obj['kind']='floor'; obj['delivery_floor_connection']=portal['portal_id']
        actual=bounds(obj)
        if max(abs(actual[j][i]-[lo,hi][j][i]) for j in range(2) for i in range(3)) > 1e-5:
            raise ValueError('Existing passage fill differs from actual floor gap')
        records.append(dict(object=name,portal=portal['portal_id'],bounds_m=actual,
                            width_m=end-start,top_z_m=hi[2],material=obj.data.materials[0].name))
    return records


def prepare(bpy, composition, manifest, scenery_path, *, lighting=True):
    from presentation_windows import create, apply_window_frame_materials, audit_window_scenery
    from publication_render import configure
    from presentation_wall_overlap import apply as trim_wall_overlaps
    from blender_replace_render import mesh_bounds,material_record
    scene=bpy.context.scene
    floors=connect_floors(bpy,manifest,composition.get('floor_plan'))
    wall_proof=trim_wall_overlaps(bpy,composition['floor_plan'],
        {o.name for o in scene.objects if o.type=='MESH' and not o.get('entity_id')},mesh_bounds,material_record)
    wall_proof['scope']='persisted_source_geometry; duplicate occupied union preserved'
    doors=preserve_doors(bpy)
    frames=apply_window_frame_materials(bpy,composition['floor_plan'])
    scenery=None
    if scenery_path:
        scenery=create(bpy,composition['floor_plan'],scenery_path,persistent=True,seed=composition.get('seed',0))
        scenery['coverage']=audit_window_scenery(bpy,composition['floor_plan'],scenery)
    rooms={r['room_id']:r for r in manifest['rooms']}
    lights=configure(bpy,rooms,float(composition['floor_plan']['wall_height_m']),composition['floor_plan']) if lighting else None
    if lighting:
        scene.view_settings.exposure=-.5
        # Interior delivery has a ceiling. Preview cutaways are separate views.
        for obj in scene.objects:
            if obj.name.startswith('ceiling__full_house_top_plate'):
                obj.hide_render=False
    value=dict(schema='rhg.scene_delivery.v1',floor_connections=floors,wall_overlap=wall_proof,visible_doors=doors,
               window_scenery=scenery,window_frames=frames,lighting=lights,
               display=dict(view=scene.view_settings.view_transform,look=scene.view_settings.look,
                            exposure=scene.view_settings.exposure,gamma=scene.view_settings.gamma),
               consumer_policy='load_source_materials_geometry_lights_and_display_without_repair',
               exterior_scope='photographic_backplates_not_reconstructed_outdoor_geometry')
    scene['rhg_scene_delivery']=json.dumps(value,ensure_ascii=False)
    return value
