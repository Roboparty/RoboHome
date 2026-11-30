"""Apply the explicitly reviewed November 13 home changes to a saved scene copy."""
import argparse,copy,hashlib,json,sys
from pathlib import Path
from array import array
import bpy
from mathutils import Vector
p=argparse.ArgumentParser(description=__doc__)
for key in ('tree','scene','output'):p.add_argument('--'+key,type=Path,required=True)
a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
code=a.tree/'engine/source/scripts/internal/scene_generation'
sys.path[:0]=[str(a.tree),str(a.tree/'engine'),str(code),str(code/'real_assets'),str(code/'base')]
from real_test.render_wholehouse import digest,load_inputs,snapshot,save
from asset_import import mesh_bounds,material_record
from structural_surface_resolution import apply as fix_surfaces
from structural_material_application import ensure_image_readable
from door_leaf_fallback import SCENE_KEY,make_receipt
from window_sheer_revision import apply as apply_window_sheers
mp,m,blend=load_inputs(a);parent=json.loads((a.scene/'decoration_receipt.json').read_text())
assert parent['passed'] and parent['source_blend_sha256']==digest(blend) and parent['source_manifest_sha256']==digest(mp)
assert not a.output.exists(),'Keep the reviewed source and outputs immutable'
source_files=snapshot(a.scene);source_entities=copy.deepcopy(m['entities']);parent_plan=copy.deepcopy(m['floor_plan'])
bpy.ops.wm.open_mainfile(filepath=str(blend))
def fp(o):
 h=hashlib.sha256(repr((o.type,tuple(tuple(r) for r in o.matrix_world),o.hide_render,o.parent.name if o.parent else None,[s.material.name if s.material else None for s in o.material_slots])).encode())
 if o.type=='MESH':
  vals=array('f',[0.])*(len(o.data.vertices)*3);o.data.vertices.foreach_get('co',vals);h.update(vals.tobytes());h.update(repr([(tuple(p.vertices),p.material_index) for p in o.data.polygons]).encode())
 return h.hexdigest()
original={o.name:(o.get('entity_id'),fp(o)) for o in bpy.context.scene.objects if o.get('entity_id')}
floor_fp=fp(bpy.data.objects['floor__whole_house'])
receipts={}
for name in ('master_room_revision','children_room_enrichment','north_bedroom_mirror','living_wall_decor_revision','coffee_seat_spacing_revision','dining_chair_revision','balcony_window_revision','kitchen_stove_correction','kitchen_sliding_door','hallway_open_revision','bathroom_mode_revision','room_main_lighting'):
 print('HOME_REVISION_STAGE',name,flush=True)
 module=__import__(name);receipts[name]=module.apply(bpy,m,a.tree)
# Every physical opening is finalized before resolving coincident surfaces.
print('HOME_REVISION_STAGE structural_surface_resolution',flush=True)
receipts['structural_surface_resolution']=fix_surfaces(bpy,m['floor_plan'])
print('HOME_REVISION_STAGE window_sheer_revision',flush=True)
receipts['window_sheer_revision']=apply_window_sheers(bpy,m,a.tree)
# Refresh all active plan/joint records; retain old evidence only as history.
if isinstance(m.get('task_contract_v16'),dict) and 'SpatialPlan' in m['task_contract_v16']:m['task_contract_v16']['SpatialPlan']=copy.deepcopy(m['floor_plan'])
# Bathroom/sliding modules can add special portals outside the hinged doors list.
m['door_leaf_fallback']=make_receipt(m['floor_plan'],[],'open_internal_v1')
bpy.context.scene[SCENE_KEY]=json.dumps(m['door_leaf_fallback'],sort_keys=True)
allowed={'stove','bedroom_1__work_surface__01','bedroom_1__desk_seating__01','balcony__outdoor_surface__01','balcony__outdoor_seating__01','balcony__outdoor_seating__02','balcony__outdoor_greenery__01','dining__marked_greenery__01'}
allowed.update(receipts['north_bedroom_mirror']['moved_existing_entities'])
allowed.update(row['entity_id'] for row in receipts['living_wall_decor_revision']['moved_existing_entities'])
allowed.update(receipts['bathroom_mode_revision'].get('moved_existing_entities',[]))
allowed.update(receipts['coffee_seat_spacing_revision']['moved_existing_entities'])
allowed.update(receipts['dining_chair_revision']['moved_existing_entities'])
assert receipts['coffee_seat_spacing_revision']['changed'],'Expected current sofa seat profile to be recognized'
# Actual scene entities must agree with every manifest row after all modules.
def verify_entities():
 ids=[e['entity_id'] for e in m['entities']];assert len(ids)==len(set(ids))
 checks=[]
 for e in m['entities']:
  oo=[o for o in bpy.context.scene.objects if o.type=='MESH' and o.get('entity_id')==e['entity_id']]
  assert oo,('Entity has no mesh',e['entity_id'])
  box=mesh_bounds(oo);error=max(abs(box[k][i]-e['world_bbox_m'][k][i]) for k in range(2) for i in range(3))
  assert error<4e-5,(e['entity_id'],error,box,e['world_bbox_m'])
  checks.append(dict(entity_id=e['entity_id'],bbox_max_error_m=error))
 for name,(eid,h) in original.items():
  if eid not in allowed:assert name in bpy.data.objects and fp(bpy.data.objects[name])==h,('Unrequested entity changed',eid,name)
 assert floor_fp==fp(bpy.data.objects['floor__whole_house']),'Flat continuous floor geometry/materials changed'
 return checks
entity_checks=verify_entities()
# Reconcile material assignments with actual slots (removed wall/threshold
# records are history, never current qualification for absent objects).
reference=m['structural_material_manifest'];material_path=a.scene/reference['path'];assert digest(material_path)==reference['sha256']
sm=json.loads(material_path.read_text());old_assignments=copy.deepcopy(sm['assignments']);active=[];seen=set()
for row in old_assignments:
 obj=bpy.data.objects.get(row['object_name']);i=row.get('material_slot_index',0)
 if obj is None or obj.type!='MESH' or i>=len(obj.material_slots):continue
 mat=obj.material_slots[i].material
 if mat is None:continue
 row['material_name']=mat.name;row['material_signature_sha256']=material_record(mat)['signature_sha256'];active.append(row);seen.add((obj.name,i))
wall_template=next(r for r in old_assignments if r.get('role')=='interior_wall')
for obj in bpy.context.scene.objects:
 if obj.type!='MESH' or not obj.name.startswith('wall__'):continue
 for i,slot in enumerate(obj.material_slots):
  if (obj.name,i) in seen or slot.material is None:continue
  row=copy.deepcopy(wall_template);row.update(object_name=obj.name,material_slot_index=i,material_name=slot.material.name,material_signature_sha256=material_record(slot.material)['signature_sha256'])
  row['surface_id']=hashlib.sha256(json.dumps([m['scene_id'],obj.name,i],separators=(',',':')).encode()).hexdigest()
  active.append(row)
assert len({(r['object_name'],r.get('material_slot_index',0)) for r in active})==len(active)
assert len({r['surface_id'] for r in active})==len(active)
sm['assignments']=active
sm['home_revision_parent_assignments']=old_assignments
sm['application']=dict(passed=True,scope='Current saved-scene structural bindings after explicitly authorized geometry revision',assignment_sha256=hashlib.sha256(json.dumps(active,sort_keys=True).encode()).hexdigest())
# Remove stale selected-floor usage records left by the earlier decoration revision.
sm['home_revision_parent_usage_choices']=copy.deepcopy(sm.get('usage_choices',[]))
for usage in sm.get('usage_choices',[]):
 if isinstance(usage,dict) and usage.get('surface_role')=='floor_wet':
  spec=sm['roles']['floor_wet']
  usage.update(asset_id='structural_material:floor_wet:'+spec['asset_id'],family_id=spec['family_id'],
               source_content_identity='material_decoded_sha256:'+spec['decoded_content_sha256'])
m['home_revision']=dict(schema='rhg.home-revision-20261113.v1',parent_scene=str(a.scene),parent_blend_sha256=digest(blend),parent_manifest_sha256=digest(mp),stages=receipts,wholehouse_physics_qualified=False)
# Exact horizontal wall sections for a plan drawing after room-internal partitions.
segments=[];by_object={}
for o in bpy.context.scene.objects:
 if o.type!='MESH' or not o.name.startswith('wall__'):continue
 o.data.calc_loop_triangles();vv=[o.matrix_world@v.co for v in o.data.vertices]
 for tri in o.data.loop_triangles:
  pts=[vv[i] for i in tri.vertices];cuts=[]
  for u,v in zip(pts,pts[1:]+pts[:1]):
   if (u.z-1.1)*(v.z-1.1)<0:
    t=(1.1-u.z)/(v.z-u.z);cuts.append([u.x+(v.x-u.x)*t,u.y+(v.y-u.y)*t])
  if len(cuts)==2:
   segments.append(cuts);by_object.setdefault(o.name,[]).append(cuts)
m['saved_wall_sections']=dict(z_m=1.1,segments_m=segments,object_segments_m=by_object)
a.output.mkdir(parents=True);out=a.output/(m['scene_id']+'.blend')
bpy.ops.wm.save_as_mainfile(filepath=str(out),relative_remap=False)
bpy.ops.wm.open_mainfile(filepath=str(out));entity_checks=verify_entities()
from verify_home_revision_blender import apply as verify_final_saved_scene
final_geometry=verify_final_saved_scene(bpy,m,a.tree)
# Reopen all active shader textures and detect missing packed/source images.
images=set()
for o in bpy.context.scene.objects:
 for slot in o.material_slots:
  if slot.material and slot.material.use_nodes:
   for node in slot.material.node_tree.nodes:
    if node.type=='TEX_IMAGE' and node.image and node.image.name not in images:
     ensure_image_readable(node.image,o.name);images.add(node.image.name)
# No-op second run proves saved geometry remains recognized and idempotent.
repeat=fix_surfaces(bpy,m['floor_plan']);assert not repeat['groups'] and not repeat['thresholds']
save(a.output/'structural_material_manifest.json',sm);reference.update(path='structural_material_manifest.json',sha256=digest(a.output/'structural_material_manifest.json'))
save(a.output/'composition_manifest.runtime.json',m)
source_names=['revise_home_scene.py','hallway_open_revision.py',*[(name+'.py') for name in receipts if name!='structural_surface_resolution']]
source_names+=['engine/source/scripts/internal/scene_generation/structural_surface_resolution.py','verify_home_revision_blender.py']
save(a.output/'home_revision_receipt.json',dict(passed=True,source_blend_sha256=digest(out),source_manifest_sha256=digest(a.output/'composition_manifest.runtime.json'),final_geometry=final_geometry,
 implementation_sha256={n:digest(a.tree/n) for n in source_names},source_inventory_sha256=digest(a.tree/'engine/BASE_SHA256SUMS'),
 entity_count=len(m['entities']),entity_checks=entity_checks,unrequested_furniture_preserved=True,floor_preserved=True,decoded_image_count=len(images),
 source_directory_unchanged=True,structural_resolution_saved_reopen_idempotent=True,wholehouse_physics_qualified=False))
save(a.output/'parent_revision_evidence.json',dict(status='Historical only',decoration=parent,original_floor_plan=parent_plan))
assert snapshot(a.scene)==source_files
print('HOME_REVISION_PASSED',str(out),flush=True)
