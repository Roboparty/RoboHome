"""Blender structural stage for the reviewed house. Output is intermediate until bathroom refit passes."""
from pathlib import Path
from array import array
import argparse,copy,hashlib,json,math,sys
import bpy
from mathutils import Matrix,Vector

p=argparse.ArgumentParser(description=__doc__)
for key in ('tree','scene','output'):p.add_argument('--'+key,type=Path,required=True)
p.add_argument('--expected-manifest-sha256',required=True)
p.add_argument('--expected-blend-sha256',required=True)
a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
sys.path[:0]=[str(a.tree),str(a.tree/'engine'),str(a.tree/'engine/source/scripts/internal/scene_generation/real_assets')]
from revise_connections_layout import revise_plan
from real_test.render_wholehouse import digest,snapshot,save,load_inputs
from verify_scene_geometry import mesh_record
import door_leaf_fallback

mp,m,blend=load_inputs(a)
assert digest(mp)==a.expected_manifest_sha256 and digest(blend)==a.expected_blend_sha256,'Source binding differs'
assert not a.output.exists() and a.output.resolve()!=a.scene.resolve()
before_files=snapshot(a.scene);old_plan=copy.deepcopy(m['floor_plan']);plan,change=revise_plan(old_plan)
# Guard the geometry preset independently of requested room names.
assert change['old_center_xy_m']==[7.93,5.055] and change['new_center_xy_m']==[6.93,7.06]
assert plan['wall_thickness_m']==.2 and plan['wall_height_m']==3.
material_file=a.scene/m['structural_material_manifest']['path']
assert digest(material_file)==m['structural_material_manifest']['sha256']
materials=json.loads(material_file.read_text())
bpy.ops.wm.open_mainfile(filepath=str(blend))

def fingerprint(o):
    h=hashlib.sha256(repr((o.type,tuple(tuple(r) for r in o.matrix_world),o.hide_render,
        tuple(s.material.name if s.material else None for s in o.material_slots),o.parent.name if o.parent else None)).encode())
    if o.type=='MESH':
        vs=array('f',[0.])*(len(o.data.vertices)*3);o.data.vertices.foreach_get('co',vs);h.update(vs.tobytes())
        h.update(repr([(tuple(p.vertices),p.material_index) for p in o.data.polygons]).encode())
    return h.hexdigest()

def bounds(o):
    vs=[o.matrix_world@v.co for v in o.data.vertices]
    return [[min(v[i] for v in vs) for i in range(3)],[max(v[i] for v in vs) for i in range(3)]]

expected={
 'wall__interior__dining__living__0':[[7.83,6.35,0],[9.96,6.55,3]],
 'wall__interior__dining__living__1':[[10.96,6.35,0],[12.89,6.55,3]],
 'wall__open_passage_lintel__open__dining__living':[[9.96,6.35,2.4],[10.96,6.55,3]],
 'wall__open_passage_lintel__open__dining__living__structural_soffit_shadow':[[9.875,6.332,2.364],[11.045,6.568,2.4]],
 'wall__interior__hallway__bath__0':[[5.83,6.96,0],[8.03,7.16,3]],
 'wall__interior__dining__bath__0':[[7.83,3.76,0],[8.03,4.555,3]],
 'wall__interior__dining__bath__1':[[7.83,5.555,0],[8.03,6.35,3]],
 'wall__exterior__V_7.93_6.45_7.06_2':[[7.83,6.55,0],[8.03,6.96,3]]}
for name,bb in expected.items():
    o=bpy.data.objects.get(name);assert o is not None,name
    assert max(abs(x-y) for u,v in zip(bounds(o),bb) for x,y in zip(u,v))<2e-5,(name,bounds(o))
old_id=change['old_door']['door_id'];new_id=change['new_door']['door_id']
moving=[o for o in bpy.context.scene.objects if old_id in o.name or o.get('portal_id')==old_id]
assert len(moving)>20
moving_names={o.name for o in moving}
assert all(o.parent is None or o.parent.name in moving_names for o in moving)
assert all(c.name in moving_names for o in moving for c in o.children)
excluded=set(expected)|moving_names
unchanged={o.name:fingerprint(o) for o in bpy.context.scene.objects if o.name not in excluded}
furniture={o.name:fingerprint(o) for o in bpy.context.scene.objects if o.get('entity_id')}
base_wall=bpy.data.objects['wall__interior__dining__bath__0'];base_material=base_wall.data.materials[0]
wall_collection=base_wall.users_collection[0]
base_assignment=next(copy.deepcopy(q) for q in materials['assignments'] if q['object_name']==base_wall.name)
created=[]
def wall(name,lo,hi,orientation):
    x0,y0,z0=lo;x1,y1,z1=hi
    vs=[(x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0),(x0,y0,z1),(x1,y0,z1),(x1,y1,z1),(x0,y1,z1)]
    faces=[(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
    mesh=bpy.data.meshes.new(name+'__mesh');mesh.from_pydata(vs,[],faces);mesh.update()
    o=bpy.data.objects.new(name,mesh);wall_collection.objects.link(o);mesh.materials.append(base_material)
    o['wall_orient']=orientation;o['structural_object_id']=name;o['revision']='public_connections_20261113'
    created.append(dict(name=name,bounds=[lo,hi],material_name=base_material.name))
    return o
for name in expected:bpy.data.objects.remove(bpy.data.objects[name],do_unlink=True)
wall('wall__interior__dining__bath__closed', [7.83,3.76,0],[8.03,6.96,3],'V')
wall('wall__interior__hallway__bath__west', [6.03,6.96,0],[6.43,7.16,3],'H')
wall('wall__interior__hallway__bath__east', [7.43,6.96,0],[7.83,7.16,3],'H')

delta=Matrix.Translation((*change['new_center_xy_m'],0))@Matrix.Rotation(math.pi/2,4,'Z')@Matrix.Translation(tuple(-x for x in (*change['old_center_xy_m'],0)))
old_matrices={o.name:o.matrix_world.copy() for o in moving}
old_bounds={o.name:bounds(o) for o in moving if o.type=='MESH'}
rename={o.name:o.name.replace(old_id,new_id) for o in moving}
def depth(o):return 0 if o.parent is None else 1+depth(o.parent)
# Parent first, then explicitly restore each transformed world matrix. This
# avoids moving parented leaf/details twice or detaching the hinge hierarchy.
for o in sorted(moving,key=depth):
    o.matrix_world=delta@old_matrices[o.name];bpy.context.view_layer.update()
for o in moving:
    for key in list(o.keys()):
        value=o[key]
        if isinstance(value,str) and old_id in value:o[key]=value.replace(old_id,new_id)
        elif key in ('hinge_xy_m','hinge_xyz_m'):
            q=list(value);t=delta@Vector(tuple(q) if len(q)==3 else (*q,0));o[key]=list(t)[:len(q)]
        elif key in ('hinge_closed_yaw_deg','closed_yaw_deg'):o[key]=(float(value)+90.)%360.
        elif key in ('door_orient','wall_orient'):o[key]='H'
        elif key=='measured_jamb_objects':o[key]=json.dumps(['wall__interior__hallway__bath__west','wall__interior__hallway__bath__east'])
    o.name=rename[o.name]
bpy.context.view_layer.update()
from door_joint_pose import read_joint_pose
joint_pose=read_joint_pose(bpy,change['new_door'])
assert abs(joint_pose['authored_opening_deg']-90.)<1e-4
assert {o.name:fingerprint(o) for o in bpy.context.scene.objects if o.name in unchanged}==unchanged
assert {o.name:fingerprint(o) for o in bpy.context.scene.objects if o.get('entity_id')}==furniture

def check_structure():
    wall_mesh=mesh_record([o for o in bpy.context.scene.objects if o.type=='MESH' and o.name.startswith('wall__')])
    floor=mesh_record([bpy.data.objects['floor__whole_house']])
    checks=[]
    def ray(label,origin,direction,length,hit_expected):
        hit=wall_mesh['bvh'].ray_cast(Vector(origin),Vector(direction),length)[0]
        checks.append(dict(check=label,origin=origin,direction=direction,length_m=length,passed=(hit is not None)==hit_expected))
    for i in range(25):
        x=8.05+(12.87-8.05)*i/24
        for z in (.1,1.,2.38,2.6,2.99):ray('public_opening',(x,6.30,z),(0,1,0),.30,False)
        for y in (6.30,6.45,6.60):
            hit=floor['bvh'].ray_cast(Vector((x,y,.1)),Vector((0,0,-1)),.2)[0]
            checks.append(dict(check='floor_continuity',xy=[x,y],passed=hit is not None and abs(hit.z)<1e-5))
    for y in (4.58,5.05,5.53,6.40,6.45,6.50):
        for z in (.1,1.2,2.7):ray('old_bath_opening_and_corner_closed',(7.75,y,z),(1,0,0),.36,True)
    for x in (6.50,6.93,7.35):
        for z in (.1,1.2,2.3):ray('new_bath_door_opening',(x,6.90,z),(0,1,0),.32,False)
    for x in (6.2,7.6):ray('new_bath_door_jamb',(x,6.90,1.2),(0,1,0),.32,True)
    assert all(q['passed'] for q in checks),[q for q in checks if not q['passed']]
    return checks

m['floor_plan']=plan
history={k:m.pop(k) for k in ('door_leaf_fallback','bathroom_layout_revision') if k in m}
history['original_floor_plan']=old_plan
assert not history.get('door_leaf_fallback',{}).get('omitted_doors'),'Handle omitted doors explicitly before using this preset'
m['door_leaf_fallback']=door_leaf_fallback.make_receipt(plan,[],'open_internal_v1')
bpy.context.scene[door_leaf_fallback.SCENE_KEY]=json.dumps(m['door_leaf_fallback'],sort_keys=True)
bpy.context.scene['rhg_connection_revision_json']=json.dumps(change,sort_keys=True)
a.output.mkdir(parents=True)
# Retain material choice and signatures; regenerate bindings for changed names.
old_assignments=copy.deepcopy(materials['assignments'])
assignments=[]
for q in old_assignments:
    if q['object_name'] in expected:continue
    q['object_name']=rename.get(q['object_name'],q['object_name'])
    q['surface_id']=hashlib.sha256(json.dumps([materials.get('scene_id'),q['object_name'],q['material_slot_index']],separators=(',',':')).encode()).hexdigest()
    assignments.append(q)
for row in created:
    q=copy.deepcopy(base_assignment);q.update(object_name=row['name'],material_slot_index=0,object_material_slot_count=1)
    q['surface_id']=hashlib.sha256(json.dumps([materials.get('scene_id'),q['object_name'],0],separators=(',',':')).encode()).hexdigest();assignments.append(q)
materials['assignments']=assignments
materials['parent_application_evidence']=materials.pop('application',None)
materials['parent_wall_surface_partitions']=materials.pop('wall_surface_partitions',[])
materials['application']=dict(scope='Retained material slots and new wall bindings; original selection reused',
    passed=all(bpy.data.objects.get(q['object_name']) is not None and q['material_slot_index']<len(bpy.data.objects[q['object_name']].material_slots)
        and bpy.data.objects[q['object_name']].material_slots[q['material_slot_index']].material.name==q['material_name'] for q in assignments),
    furniture_materials_touched=False,assignment_sha256=hashlib.sha256(json.dumps(assignments,sort_keys=True).encode()).hexdigest())
assert materials['application']['passed']
save(a.output/'structural_material_manifest.json',materials)
m['structural_material_manifest'].update(path='structural_material_manifest.json',sha256=digest(a.output/'structural_material_manifest.json'))
save(a.output/'parent_connection_evidence.json',dict(status='historical_before_connection_revision',evidence=history))
binding=dict(source_scene=str(a.scene),source_manifest_sha256=digest(mp),source_blend_sha256=digest(blend),
             implementation_sha256={n:digest(a.tree/n) for n in ('revise_connections_layout.py','revise_connections_scene.py')})
m['connection_revision']=dict(binding,**change,status='structure_complete_bathroom_refit_required',removed_objects=list(expected),created_objects=created)
output_blend=a.output/(m['scene_id']+'.blend')
bpy.ops.wm.save_as_mainfile(filepath=str(output_blend));bpy.ops.wm.open_mainfile(filepath=str(output_blend))
assert {o.name:fingerprint(o) for o in bpy.context.scene.objects if o.name in unchanged}==unchanged,'Unrelated object changed after reopen'
assert not any(old_id in o.name for o in bpy.context.scene.objects)
checks=check_structure()
save(a.output/'composition_manifest.runtime.json',m)
assert snapshot(a.scene)==before_files
save(a.output/'connection_structure_receipt.json',dict(**binding,output_blend_sha256=digest(output_blend),
    source_unchanged=True,unaffected_objects_unchanged=True,unaffected_count=len(unchanged),furniture_unchanged=True,
    renamed_objects=rename,removed_objects=list(expected),created_objects=created,checks=checks,passed=True,
    status='intermediate_requires_bathroom_refit',scope='Saved structural meshes, opening rays and floor continuity; final fixtures and door swing checked separately'))
print(json.dumps(dict(structural_checks=len(checks),passed=True,output=str(a.output))))
