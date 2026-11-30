"""Remove legacy raised decorative seams when using source PBR floor finishes.

The authored room slabs, walls, windows and portal geometry are retained. The
removed items are the generator's thin procedural groove/grout overlay meshes,
not pieces of imported furniture or source textures.
"""
from stage_checkpoint import fingerprint


def apply(bpy,policy,geometry_signature,plan=None):
    if policy=='legacy':return {'policy':policy,'changed':False,'removed':[]}
    if policy!='pbr_floor_v1':raise ValueError('Unknown structural finish policy')
    prefixes=('wood_plank_groove__','tile_grout_x__','tile_grout_y__')
    floors={o.name:geometry_signature(o) for o in bpy.context.scene.objects if o.type=='MESH' and o.name.startswith('floor__')}
    structures={o.name:geometry_signature(o) for o in bpy.context.scene.objects if o.type=='MESH' and o.name.startswith(('wall__','door_','door__','frame__window__','glass__window__'))}
    removed=[];thresholds=[]
    for obj in list(bpy.context.scene.objects):
        if not obj.name.startswith(prefixes):continue
        if obj.type!='MESH' or obj.get('entity_id'):raise ValueError('Decorative floor prefix belongs to an unexpected object')
        points=[obj.matrix_world@v.co for v in obj.data.vertices]
        low=[min(p[i] for p in points) for i in range(3)];high=[max(p[i] for p in points) for i in range(3)]
        if low[2]<-.01 or high[2]>.025 or min(high[i]-low[i] for i in (0,1))>.025:
            raise ValueError('Floor detail geometry is outside the documented thin overlay envelope')
        removed.append({'object_name':obj.name,'world_bbox_m':[low,high],
            'geometry_sha256':geometry_signature(obj),'materials':[s.material.name if s.material else None for s in obj.material_slots],
            'reason':'legacy_raised_decorative_overlay_duplicates_source_PBR_floor_detail'})
        bpy.data.objects.remove(obj,do_unlink=True)
    doors={d['door_id']:d for d in (plan or {}).get('doors',[])}
    for obj in bpy.context.scene.objects:
        if obj.type!='MESH' or not obj.name.startswith('threshold__'):continue
        door=doors.get(obj.name[len('threshold__'):])
        if door is None or float(door.get('sill_height_m',0))!=0:continue
        points=[obj.matrix_world@v.co for v in obj.data.vertices];high=max(v.z for v in points);low=min(v.z for v in points)
        if high<=.001:continue
        if high>.06 or high-low>.06:raise ValueError('Unexpected threshold outside the legacy decorative envelope')
        before=geometry_signature(obj);matrix=obj.matrix_world.copy();matrix.translation.z-=high;obj.matrix_world=matrix
        thresholds.append({'object_name':obj.name,'door_id':door['door_id'],'old_top_z_m':high,'new_top_z_m':0.,
            'before_geometry_sha256':before,'after_geometry_sha256':geometry_signature(obj),
            'reason':'align_decorative_threshold_top_with_existing_declared_zero_sill; opening_topology_unchanged'})
    if floors!={o.name:geometry_signature(o) for o in bpy.context.scene.objects if o.type=='MESH' and o.name.startswith('floor__')}:
        raise ValueError('Floor slabs changed during decorative overlay correction')
    if structures!={o.name:geometry_signature(o) for o in bpy.context.scene.objects if o.type=='MESH' and o.name.startswith(('wall__','door_','door__','frame__window__','glass__window__'))}:
        raise ValueError('Wall/door/window geometry changed during floor correction')
    return {'policy':policy,'changed':bool(removed),'removed':removed,'removed_count':len(removed),
        'threshold_corrections':thresholds,
        'floor_slabs_sha256':fingerprint(floors),'wall_door_window_sha256':fingerprint(structures),
        'floor_slabs_unchanged':True,'wall_door_window_unchanged':True,'material_textures_modified':False}
