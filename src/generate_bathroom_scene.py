"""Apply solver-selected bathroom poses to a saved full-house copy, then read back.

Blender --background --python this.py -- --tree TREE --scene SOURCE
    --layout POSE_PROBE --output NEW_DIRECTORY
Uses original mesh assets and materials. This is a room revision, not a new
whole-house asset selection or dynamic/closed-volume qualification.
"""
from pathlib import Path
from array import array
import argparse,copy,hashlib,json,math,sys
import bpy
from mathutils import Matrix,Vector

p=argparse.ArgumentParser(description=__doc__)
for key in ('tree','scene','layout','output'):p.add_argument('--'+key,type=Path,required=True)
p.add_argument('--material-manifest',type=Path)
a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
code=a.tree/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(code),str(code.parent),str(a.tree/'engine'),str(a.tree)]
import joint_layout as joint
import verify_scene_geometry as geometry
import bathroom_relations as bathroom
from real_test.render_wholehouse import digest,snapshot,save,load_inputs

mp,manifest,blend=load_inputs(a)
source_files=snapshot(a.scene)
material_ref=manifest['structural_material_manifest']
material_file=a.material_manifest or a.scene/material_ref['path']
assert digest(material_file)==material_ref['sha256'],'Structural material sidecar differs'
probe=json.loads(a.layout.read_text())
assert probe['source_manifest_sha256']==digest(mp),'Layout belongs to another saved scene'
assert probe['profile_sha256']==digest(a.tree/'residential_rules.json')
assert all(digest(code/n)==sha for n,sha in probe['implementation_sha256'].items())
case=probe['cases'][0];chosen=case['on'];rid=case['room']['room_id']
assert chosen['feasible_pose_layout'] and not chosen['final_native_pose_errors']
assert case['room']==next(r for r in manifest['floor_plan']['rooms'] if r['room_id']==rid)
entities={e['entity_id']:e for e in manifest['entities']}
poses={e['entity_id']:e for e in chosen['entities']}
assert set(poses)=={e['entity_id'] for e in manifest['entities'] if e['room_id']==rid}
assert not a.output.exists() and a.output.resolve()!=a.scene.resolve()
bpy.ops.wm.open_mainfile(filepath=str(blend))

def fingerprint(obj):
    h=hashlib.sha256()
    h.update(repr((obj.type,tuple(tuple(r) for r in obj.matrix_world),obj.hide_render,
                   tuple(s.material.name if s.material else None for s in obj.material_slots))).encode())
    if obj.type=='MESH':
        vertices=array('f',[0.])*(len(obj.data.vertices)*3);obj.data.vertices.foreach_get('co',vertices)
        loops=array('i',[0])*len(obj.data.loops);obj.data.loops.foreach_get('vertex_index',loops)
        h.update(vertices.tobytes());h.update(loops.tobytes())
        h.update(repr([(p.loop_start,p.loop_total,p.material_index) for p in obj.data.polygons]).encode())
    return h.hexdigest()

def objects(eid):return [o for o in bpy.context.scene.objects if o.type=='MESH' and o.get('entity_id')==eid]
def bbox(obs):
    vs=[o.matrix_world@Vector(v) for o in obs for v in o.bound_box]
    assert vs
    return [[min(v[i] for v in vs) for i in range(3)],[max(v[i] for v in vs) for i in range(3)]]
def close(actual,expected,tol=2e-5):
    assert max(abs(x-y) for b,c in zip(actual,expected) for x,y in zip(b,c))<tol,(actual,expected)
def static_fingerprints():return {o.name:fingerprint(o) for o in bpy.context.scene.objects if o.get('entity_id') not in poses}

unchanged=static_fingerprints();records=[];historical_entities={}
stale_keys=('real_dimension_layout','measured_wall_mount','floor_body_geometry_evidence','functional_fit_corrections',
            'wall_fit_correction_xy_m','wall_fit_remaining_gap_m','_adaptive_relations')
for eid,new in poses.items():
    e=entities[eid];obs=objects(eid)
    assert obs and all(o.parent is None for o in obs),'Unexpected parenting: use world-root transform handling'
    assert new['asset_id']==e['asset_id'] and new['dimensions_m']==e['dimensions_m'] and new['uniform_scale']==e['uniform_scale']==1.
    close(bbox(obs),e['world_bbox_m'])
    old=copy.deepcopy(e)
    angle=math.radians(new['yaw_deg']-e['yaw_deg'])
    delta=Matrix.Translation((*new['center_xy_m'],new['base_z_m']))@Matrix.Rotation(angle,4,'Z')@Matrix.Translation(tuple(-v for v in (*e['center_xy_m'],e['base_z_m'])))
    matrices={o.name:o.matrix_world.copy() for o in obs}
    for o in obs:o.matrix_world=delta@matrices[o.name]
    bpy.context.view_layer.update()
    b=bbox(obs);expected=[list(new['bounds_m'][:2])+[old['world_bbox_m'][0][2]],list(new['bounds_m'][2:])+[old['world_bbox_m'][1][2]]]
    close(b,expected)
    historical_entities[eid]={k:e.pop(k) for k in stale_keys if k in e}
    for key in ('center_xy_m','yaw_deg','base_z_m','uniform_scale'):e[key]=new[key]
    e['contract_yaw_deg']=old['contract_yaw_deg']+new['yaw_deg']-old['yaw_deg']
    e['world_front_vector_xy']=e['applied_world_front_vector_xy']=new['front']
    fx,fy=new['front'];e['wall_anchor']=('W' if fx>0 else 'E') if abs(fx)>.5 else ('S' if fy>0 else 'N')
    e['placement_side']=e['wall_anchor']
    e['front_clearance_box_xy_m']=e['operation_space_xy_m']=joint.pose_access_box(e,e['wall_anchor'])
    e['world_bbox_m']=b
    actual=delta@Vector((*old['actual_center_xy_m'],old['base_z_m']));e['actual_center_xy_m']=list(actual)[:2]
    if old.get('visual_footprint_polygon_xy_m'):
        e['visual_footprint_polygon_xy_m']=[list(delta@Vector((*q,0)))[:2] for q in old['visual_footprint_polygon_xy_m']]
    e['layout_authority']='bathroom_pair_saved_scene_revision'
    records.append(dict(entity_id=eid,mesh_objects=[o.name for o in obs],old_center_xy_m=old['center_xy_m'],new_center_xy_m=e['center_xy_m'],
                        old_yaw_deg=old['yaw_deg'],new_yaw_deg=e['yaw_deg'],world_bbox_m=b,asset_id=e['asset_id'],uniform_scale=1.))
assert static_fingerprints()==unchanged
# Validate native placement predicates using the selected source frames, before save.
errors=[]
half=manifest['floor_plan']['wall_thickness_m']/2;x0,y0,x1,y1=case['room']['bounds_m']
inner=[x0+half,y0+half,x1-half,y1-half]
validation_rows={eid:dict(entities[eid],_inner=inner,_access=entities[eid]['operation_space_xy_m']) for eid in poses}
for eid in poses:errors+=joint.placement_errors(validation_rows[eid],{k:v for k,v in validation_rows.items() if k!=eid},manifest['floor_plan'],[])
assert not errors,errors
a.output.mkdir(parents=True,exist_ok=False)
(a.output/'structural_material_manifest.json').write_bytes(material_file.read_bytes())
manifest['structural_material_manifest']['path']='structural_material_manifest.json'
output_blend=a.output/(manifest['scene_id']+'.blend')
bpy.ops.wm.save_as_mainfile(filepath=str(output_blend))
bpy.ops.wm.open_mainfile(filepath=str(output_blend))
assert static_fingerprints()==unchanged,'Non-bathroom geometry/material/pose changed'
for row in records:close(bbox(objects(row['entity_id'])),row['world_bbox_m'],1e-6)

# Read actual saved mesh support and static surface intersections in this room.
meshes={eid:geometry.mesh_record(objects(eid)) for eid in poses}
shell=geometry.mesh_record([o for o in bpy.context.scene.objects if o.type=='MESH' and not o.get('entity_id')])
supports=[];contacts=[];pair_checks=[]
for eid,r in meshes.items():
    mode=geometry.installation_mode(entities[eid])
    if mode=='wall':
        side=entities[eid]['wall_anchor'];axis=0 if side in ('W','E') else 1
        extreme=r['low'][axis] if side in ('W','S') else r['high'][axis]
        direction=Vector({'W':(-1,0,0),'E':(1,0,0),'S':(0,-1,0),'N':(0,1,0)}[side])
        back=[v for v in r['vertices'] if abs(v[axis]-extreme)<=.005];gaps=[]
        for v in back[::max(1,len(back)//64)][:64]:
            hit,_,_,distance=shell['bvh'].ray_cast(v-direction*.002,direction,.10)
            gaps.append(None if hit is None else distance-.002)
        support=geometry.wall_installation_readback(eid,gaps)
    else:
        assert mode in (None,'floor'),('Unsupported scoped readback',eid,mode)
        low=r['low'][2];bottom=[v for v in r['vertices'] if v.z<=low+.005];gaps=[]
        for v in bottom[::max(1,len(bottom)//128)][:128]:
            hit,_,_,_=shell['bvh'].ray_cast(Vector((v.x,v.y,low+.02)),Vector((0,0,-1)),.2)
            gaps.append(None if hit is None else low-hit.z)
        support=dict(entity_id=eid,installation='floor',passed=bool(gaps) and all(g is not None and abs(g)<=.005001 for g in gaps),floor_contact_gaps_m=gaps)
    supports.append(support)
    bad=[];hits=r['bvh'].overlap(shell['bvh'])
    for ta,tb in hits:
        points=geometry.intersection_points([r['vertices'][k] for k in r['triangles'][ta]],[shell['vertices'][k] for k in shell['triangles'][tb]])
        for point in points:
            allowed=abs(point.z-r['low'][2])<=.005001 and r['low'][2]<=.005001
            if mode=='wall':allowed=allowed or abs(point[axis]-extreme)<=.005001
            if not allowed and len(bad)<30:bad.append(list(point))
        if len(bad)>=30:break
    contacts.append(dict(entity_id=eid,triangle_overlap_pairs=len(hits),blocking_intersection_points_m=bad,passed=not bad))
for eid,r in meshes.items():
    for other in entities:
        if other==eid or (other in poses and other<eid):continue
        ob=bbox(objects(other));depths=[min(r['high'][k],ob[1][k])-max(r['low'][k],ob[0][k]) for k in range(3)]
        separated=min(depths)<-1e-6
        row=dict(entities=[eid,other],aabb_separated=separated,passed=separated)
        if not separated:
            q=meshes.get(other) or geometry.mesh_record(objects(other));bad=[]
            for ta,tb in r['bvh'].overlap(q['bvh']):
                bad.extend(list(v) for v in geometry.intersection_points([r['vertices'][k] for k in r['triangles'][ta]],[q['vertices'][k] for k in q['triangles'][tb]]))
                if len(bad)>=30:break
            row.update(passed=not bad,intersection_points_m=bad[:30])
        pair_checks.append(row)
scoped=dict(schema='rhg.bathroom-saved-mesh-readback.v1',supports=supports,shell_contacts=contacts,entity_pairs=pair_checks,
            passed=all(r['passed'] for r in supports+contacts+pair_checks),
            scope='Saved static mesh support and surface intersections involving bathroom fixtures; closed volumes and dynamic motion not certified')
save(a.output/'bathroom_geometry_readback.json',scoped)
assert scoped['passed'], 'Saved bathroom mesh readback failed; inspect bathroom_geometry_readback.json'

# Old whole-house layout audits are historical and must not certify this revision.
stale_root=('furniture_layout_slots','layout_validation','structured_contract_validation_v16','joint_request','joint_layout_constraint_evidence',
            'fixed_layout_real_asset_binding','support_reconciliation','scene_manifest_v16','relations','metric_layout_contract')
history={k:manifest.pop(k) for k in stale_root if k in manifest}
history['entities']=historical_entities
save(a.output/'parent_layout_evidence.json',dict(status='historical_not_revalidated_for_new_poses',source_manifest_sha256=digest(mp),evidence=history))
binding=dict(source_scene=str(a.scene),source_blend_sha256=digest(blend),source_manifest_sha256=digest(mp),selected_layout_sha256=digest(a.layout),
             implementation_sha256=probe['implementation_sha256'],profile_sha256=probe['profile_sha256'],scene_generator_sha256=digest(Path(__file__)))
manifest['bathroom_layout_revision']=dict(binding,room_id=rid,wholehouse_qualified=False,updated_entities=list(poses))
save(a.output/'composition_manifest.runtime.json',manifest)
cfg=bathroom.validate_config(json.loads((a.tree/'residential_rules.json').read_text())['group_layout']['bathroom'])
room_audit=bathroom.evaluate([entities[eid] for eid in poses],rid,manifest['floor_plan'],inner,
    lambda e:[e['world_bbox_m'][0][0],e['world_bbox_m'][0][1],e['world_bbox_m'][1][0],e['world_bbox_m'][1][1]],
    lambda e:e['world_front_vector_xy'],cfg)
for key in room_audit['unknown_terms']:room_audit['terms'][key]=None
room_audit.update(room_id=rid,net_bounds_m=inner,all_obstacle_geometry_known=True,geometry_basis='reopened_saved_mesh_bounds')
layout_audit=dict(schema='rhg.bathroom-layout-audit.v1',config=cfg,rooms=[room_audit],physical_qualification_claimed=False)
layout_audit['source_manifest_sha256']=digest(a.output/'composition_manifest.runtime.json')
save(a.output/'bathroom_layout_audit.json',layout_audit)
assert snapshot(a.scene)==source_files,'Source scene changed'
receipt=dict(schema='rhg.saved-bathroom-pair.v1',**binding,output_blend_sha256=digest(output_blend),output_scene=str(a.output),
             original_files_unchanged=True,other_objects_unchanged=True,other_object_count=len(unchanged),reopened_saved_bounds_verified=True,
             actual_mesh_readback_passed=True,wholehouse_qualified=False,records=records)
save(a.output/'bathroom_scene_receipt.json',receipt)
print(json.dumps({k:v for k,v in receipt.items() if k not in ('records','implementation_sha256')}))
