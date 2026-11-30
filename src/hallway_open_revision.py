"""Open the living/hallway connection to the hallway's full clear width."""
import copy,json

def revise_plan(plan):
    p=copy.deepcopy(plan);did='door__hallway__living'
    a=next(x for x in p['topology_adjacencies'] if set(x['room_ids'])=={'hallway','living'})
    t=float(p['wall_thickness_m']);lo,hi=a['overlap_interval_m'];clear=[round(lo+t/2,5),round(hi-t/2,5)]
    a.update(open_connection=True,open_interval_m=clear,opening_height_m=float(p['wall_height_m']),head_height_m=float(p['wall_height_m']),connection_kind='full_width_open_hallway')
    a.pop('door_interval_m',None);a.pop('door_id',None)
    p['doors']=[d for d in p['doors'] if d['door_id']!=did]
    return p,dict(removed_door_id=did,clear_interval_m=clear,clear_width_m=round(clear[1]-clear[0],5),wall_line_m=a['wall_line_m'])

def apply(bpy,manifest,tree=None):
    from mathutils import Vector
    plan,receipt=revise_plan(manifest['floor_plan']);did=receipt['removed_door_id'];removed=[];changed=[]
    lo,hi=receipt['clear_interval_m']
    for obj in list(bpy.context.scene.objects):
        if obj.get('entity_id'):continue
        if did in obj.name or obj.get('portal_id')==did:
            removed.append(obj.name);bpy.data.objects.remove(obj,do_unlink=True)
    for name in ['wall__interior__hallway__living__0','wall__interior__hallway__living__1']:
        o=bpy.data.objects.get(name)
        if o is None:continue
        pp=[o.matrix_world@v.co for v in o.data.vertices];low=min(v.y for v in pp);high=max(v.y for v in pp)
        # Preserve only the corner mass flush with the bounding transverse wall.
        keep=(low,min(high,lo)) if low<lo else (max(low,hi),high)
        if keep[1]-keep[0]<1e-5:removed.append(name);bpy.data.objects.remove(o,do_unlink=True);continue
        inv=o.matrix_world.inverted();o.data=o.data.copy()
        for v,p in zip(o.data.vertices,pp):
            p.y=keep[0]+(p.y-low)/(high-low)*(keep[1]-keep[0]);v.co=inv@p
        o.data.update();changed.append(name)
    manifest['floor_plan']=plan
    # Refresh operational-door evidence, removing the obsolete hinged joint.
    if 'door_leaf_fallback' in manifest:
        from door_leaf_fallback import make_receipt,SCENE_KEY
        manifest['door_leaf_fallback']=make_receipt(plan,[],'open_internal_v1')
        bpy.context.scene[SCENE_KEY]=json.dumps(manifest['door_leaf_fallback'],sort_keys=True)
    bpy.context.view_layer.update()
    receipt.update(removed_objects=removed,changed_objects=changed)
    manifest['hallway_open_revision']=receipt
    return receipt
