"""Rotate/reposition five original dining assets in a saved connected public space."""
from pathlib import Path
from array import array
import argparse,copy,hashlib,json,math,sys
import bpy
from mathutils import Matrix,Vector

p=argparse.ArgumentParser(description=__doc__)
for key in ('tree','scene','output'):p.add_argument('--'+key,type=Path,required=True)
p.add_argument('--table-center-y',type=float,default=6.)
a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
code=a.tree/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(a.tree),str(a.tree/'engine'),str(code),str(code.parent)]
from dining_wall_layout import plan_group,point_after
from real_test.render_wholehouse import digest,save,snapshot,load_inputs
import verify_scene_geometry as geometry
from door_motion_envelope import from_blender

mp,m,blend=load_inputs(a);source_snapshot=snapshot(a.scene)
parent=json.loads((a.scene/'connection_revision_receipt.json').read_text())
assert parent['passed'] and parent['source_blend_sha256']==digest(blend) and parent['source_manifest_sha256']==digest(mp)
assert not a.output.exists() and a.output.resolve()!=a.scene.resolve()
plan=m['floor_plan'];public=next(q for q in plan['topology_adjacencies'] if set(q['room_ids'])=={'living','dining'})
assert public.get('partition_removed') and public['open_connection']
rooms={r['room_id']:r for r in plan['rooms']};half=plan['wall_thickness_m']/2
west=rooms['dining']['bounds_m'][0]+half
selected={e['entity_id']:e for e in m['entities'] if e['room_id']=='dining'}
layout=plan_group(list(selected.values()),west_wall_x=west,table_center_y=a.table_center_y)
bpy.ops.wm.open_mainfile(filepath=str(blend))

def fingerprint(o):
    h=hashlib.sha256(repr((o.type,tuple(tuple(r) for r in o.matrix_world),o.hide_render,
       tuple(s.material.name if s.material else None for s in o.material_slots),o.parent.name if o.parent else None)).encode())
    if o.type=='MESH':
        vs=array('f',[0.])*(len(o.data.vertices)*3);o.data.vertices.foreach_get('co',vs);h.update(vs.tobytes())
        h.update(repr([(tuple(p.vertices),p.material_index) for p in o.data.polygons]).encode())
    return h.hexdigest()
def objects(eid):return [o for o in bpy.context.scene.objects if o.type=='MESH' and o.get('entity_id')==eid]
def bbox(obs):
    vs=[o.matrix_world@Vector(v) for o in obs for v in o.bound_box]
    return [[min(v[i] for v in vs) for i in range(3)],[max(v[i] for v in vs) for i in range(3)]]
def unchanged():return {o.name:fingerprint(o) for o in bpy.context.scene.objects if o.get('entity_id') not in selected}
before=unchanged();history={};records=[]
connected_inner=[west,rooms['dining']['bounds_m'][1]+half,rooms['living']['bounds_m'][2]-half,rooms['living']['bounds_m'][3]-half]
for eid,pose in layout['poses'].items():
    e=selected[eid];old=copy.deepcopy(e);obs=objects(eid)
    assert obs and all(o.parent is None for o in obs),'Unexpected furniture hierarchy'
    pivot=pose['old_bbox_center_xy_m'];target=pose['center_xy_m']
    delta=Matrix.Translation((*target,0))@Matrix.Rotation(math.pi/2,4,'Z')@Matrix.Translation((-pivot[0],-pivot[1],0))
    for o in obs:o.matrix_world=delta@o.matrix_world
    bpy.context.view_layer.update();b=bbox(obs);xy=[b[0][0],b[0][1],b[1][0],b[1][1]]
    assert max(abs(v-w) for v,w in zip(xy,pose['bounds_xy_m']))<2e-5
    history[eid]={k:e.pop(k) for k in ('_adaptive_relations','layout_slot_id','real_dimension_layout','measured_wall_mount',
        'floor_body_geometry_evidence','functional_fit_corrections','wall_fit_correction_xy_m','wall_fit_remaining_gap_m',
        'operation_space_xy_m','front_clearance_box_xy_m','wall_anchor','placement_side') if k in e}
    e['center_xy_m']=point_after(old['center_xy_m'],pose)
    e['actual_center_xy_m']=point_after(old['actual_center_xy_m'],pose)
    e['yaw_deg']=pose['yaw_deg'];e['contract_yaw_deg']=old['contract_yaw_deg']+90.
    e['world_front_vector_xy']=e['applied_world_front_vector_xy']=pose['front'];e['world_bbox_m']=b
    e['visual_footprint_polygon_xy_m']=[point_after(q,pose) for q in old['visual_footprint_polygon_xy_m']]
    e['room_inner_bounds_m']=connected_inner;e['placement_space_room_ids']=['dining','living']
    e['layout_authority']='explicit_dining_wall_group_revision'
    if eid==layout['table_id']:e['wall_anchor']='W';e['placement_side']='W'
    records.append(dict(entity_id=eid,asset_id=e['asset_id'],old_yaw_deg=old['yaw_deg'],new_yaw_deg=e['yaw_deg'],
       old_bbox_m=old['world_bbox_m'],new_bbox_m=b,dimensions_preserved=e['dimensions_m']==old['dimensions_m'],scale_preserved=e['uniform_scale']==old['uniform_scale']))
assert unchanged()==before
volumes=from_blender(bpy,plan)
door_checks=[]
for e in selected.values():
    for v in volumes:
        b=e['world_bbox_m'];q=v['bounds_xyz_m'];overlap=all(min(b[1][i],q[1][i])-max(b[0][i],q[0][i])>1e-6 for i in range(3))
        if overlap:raise ValueError(('Dining asset enters door motion envelope',e['entity_id'],v['door_id'],v['opening_range_deg']))
    door_checks.append(dict(entity_id=e['entity_id'],clear_of_all_continuous_door_envelopes=True))

a.output.mkdir(parents=True)
material_file=a.scene/m['structural_material_manifest']['path'];assert digest(material_file)==m['structural_material_manifest']['sha256']
(a.output/'structural_material_manifest.json').write_bytes(material_file.read_bytes())
m['structural_material_manifest']['path']='structural_material_manifest.json'
binding=dict(source_scene=str(a.scene),parent_manifest_sha256=digest(mp),parent_blend_sha256=digest(blend),
    implementation_sha256={n:digest(a.tree/n) for n in ('dining_wall_layout.py','revise_dining_group.py')})
m['dining_layout_revision']=dict(**binding,layout=layout,records=records,wholehouse_physics_qualified=False)
m['connection_revision']['status']='retained_with_dining_wall_revision'
output_blend=a.output/(m['scene_id']+'.blend')
bpy.ops.wm.save_as_mainfile(filepath=str(output_blend));bpy.ops.wm.open_mainfile(filepath=str(output_blend))
assert unchanged()==before,'Unrelated saved objects changed'

# Reopened meshes: no additional furniture/wall overlap, actual floor support.
floor=geometry.mesh_record([bpy.data.objects['floor__whole_house']]);contacts=[];supports=[]
physical=[o for o in bpy.context.scene.objects if o.type=='MESH' and o.get('kind')!='door_swing_keepout_v9' and not o.get('delivery_visual_only')]
for eid in selected:
    obs=objects(eid);b=bbox(obs);expected=selected[eid]['world_bbox_m']
    assert max(abs(x-y) for u,v in zip(b,expected) for x,y in zip(u,v))<1e-6
    r=geometry.mesh_record(obs);low=r['low'][2];bottom=[v for v in r['vertices'] if v.z<=low+.005];gaps=[]
    for v in bottom[::max(1,len(bottom)//128)][:128]:
        hit=floor['bvh'].ray_cast(Vector((v.x,v.y,low+.02)),Vector((0,0,-1)),.2)[0]
        gaps.append(None if hit is None else low-hit.z)
    supports.append(dict(entity_id=eid,passed=bool(gaps) and all(g is not None and abs(g)<.005001 for g in gaps),gaps_m=gaps))
    for o in physical:
        if o.get('entity_id')==eid:continue
        q=bbox([o]);depths=[min(b[1][i],q[1][i])-max(b[0][i],q[0][i]) for i in range(3)]
        if min(depths)<=1e-6:continue
        s=geometry.mesh_record([o]);bad=[]
        for ta,tb in r['bvh'].overlap(s['bvh']):
            bad.extend(list(v) for v in geometry.intersection_points([r['vertices'][k] for k in r['triangles'][ta]],[s['vertices'][k] for k in s['triangles'][tb]]))
            if len(bad)>10:break
        contacts.append(dict(entity_id=eid,obstacle=o.name,passed=not bad,intersection_points_m=bad[:10]))
assert all(q['passed'] for q in supports+contacts),(supports,contacts)

# Test two 0.90 m wide public-space routes with conservative square body bounds.
def segment_hits_box(p,q,low,high,radius):
    t0,t1=0.,1.
    for axis in (0,1):
        lo,hi=low[axis]-radius,high[axis]+radius;delta=q[axis]-p[axis]
        if abs(delta)<1e-12:
            if p[axis]<lo or p[axis]>hi:return False
        else:
            u,v=sorted(((lo-p[axis])/delta,(hi-p[axis])/delta));t0=max(t0,u);t1=min(t1,v)
            if t0>t1:return False
    return True
routes=[dict(name='inside_entry_to_living',centerline=[[12.35,4.55],[11.8,4.55],[11.8,6.9],[10.3,6.9],[10.3,7.9]]),
        dict(name='inside_entry_to_kitchen',centerline=[[12.35,4.55],[10.4,4.55],[10.4,4.25],[9.455,4.25],[9.455,3.1]])]
for route in routes:
    blocked=[]
    for o in physical:
        lo,hi=bbox([o])
        if hi[2]<=.03 or lo[2]>=1.80:continue
        if any(segment_hits_box(p,q,lo,hi,.45) for p,q in zip(route['centerline'],route['centerline'][1:])):blocked.append(o.name)
    route.update(width_m=.9,height_m=1.8,blocking_objects=blocked,passed=not blocked)
save(a.output/'dining_geometry_readback.json',dict(passed=all(q['passed'] for q in supports+contacts+routes),supports=supports,contacts=contacts,routes=routes,door_envelope_checks=door_checks))
assert all(q['passed'] for q in routes),routes
save(a.output/'composition_manifest.runtime.json',m)
save(a.output/'parent_dining_evidence.json',dict(status='historical_before_dining_revision',connection_receipt=parent,entity_pose_metadata=history))
final_binding=dict(source_blend_sha256=digest(output_blend),source_manifest_sha256=digest(a.output/'composition_manifest.runtime.json'))
save(a.output/'dining_wall_layout_receipt.json',dict(passed=True,**binding,**final_binding,records=records,unchanged_object_count=len(before),door_envelopes_passed=True,routes=routes))
# Rebind the retained connection state based on exact equality of all structure,
# doors and bathroom objects, plus the new dining checks, rather than copying
# the parent's 519-object preservation claim onto a changed dining room.
save(a.output/'connection_revision_receipt.json',dict(passed=True,**final_binding,parent_receipt_sha256=digest(a.scene/'connection_revision_receipt.json'),
    structural_door_and_bathroom_objects_unchanged=True,unchanged_outside_dining_objects=len(before),
    living_dining_partition_removed=True,bathroom_to_dining_closed=True,bathroom_entrance='north_wall_to_hallway',
    dining_pose_revision_verified=True,wholehouse_physics_qualified=False,
    scope='Parent connection geometry preserved exactly; new dining assets verified for support, intersections, door envelopes and two routes'))
assert snapshot(a.scene)==source_snapshot
print(json.dumps(dict(passed=True,changed_entities=len(selected),unchanged_objects=len(before),table_bounds=selected[layout['table_id']]['world_bbox_m'],output=str(a.output))))
