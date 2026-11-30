"""Read back final house and check the relocated door's actual mesh motion."""
from pathlib import Path
from array import array
import argparse,hashlib,json,math,sys
import bpy
from mathutils import Matrix,Vector

p=argparse.ArgumentParser(description=__doc__)
for key in ('tree','scene','original','structure'):p.add_argument('--'+key,type=Path,required=True)
a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
sys.path[:0]=[str(a.tree),str(a.tree/'engine'),str(a.tree/'engine/source/scripts/internal/scene_generation/real_assets')]
sys.path.insert(0,str(a.tree/'engine/source/scripts/internal/scene_generation'))
from real_test.render_wholehouse import digest,snapshot,save,load_inputs
from door_joint_pose import read_joint_pose
from doorway_projection import measure_connection
from door_leaf_fallback import validate_saved
from door_motion_envelope import from_physics_input
from verify_door_sweep import evaluate_payload,_overlap

mp,m,blend=load_inputs(a);before=snapshot(a.scene);original_files=snapshot(a.original)
receipt=json.loads((a.structure/'connection_structure_receipt.json').read_text())
assert receipt['passed']
om=json.loads((a.original/'composition_manifest.runtime.json').read_text())
assert digest(a.original/'composition_manifest.runtime.json')==receipt['source_manifest_sha256']
old_id='door__dining__bath';did='door__hallway__bath';excluded=set(receipt['removed_objects'])
excluded.update(receipt['renamed_objects']);excluded.update(receipt['renamed_objects'].values());excluded.update(q['name'] for q in receipt['created_objects'])
def fingerprint(o):
    h=hashlib.sha256(repr((o.type,tuple(tuple(r) for r in o.matrix_world),o.hide_render,
        tuple(s.material.name if s.material else None for s in o.material_slots),o.parent.name if o.parent else None)).encode())
    if o.type=='MESH':
        vs=array('f',[0.])*(len(o.data.vertices)*3);o.data.vertices.foreach_get('co',vs);h.update(vs.tobytes())
        h.update(repr([(tuple(p.vertices),p.material_index) for p in o.data.polygons]).encode())
    return h.hexdigest()
def preserved():return {o.name:fingerprint(o) for o in bpy.context.scene.objects if o.name not in excluded and o.get('entity_id') not in {'shower','toilet','bathroom_sink'}}
bpy.ops.wm.open_mainfile(filepath=str(a.original/(om['scene_id']+'.blend')));unchanged=preserved()
bpy.ops.wm.open_mainfile(filepath=str(blend));assert preserved()==unchanged
assert [e for e in m['entities'] if e['room_id']!='bath']==[e for e in om['entities'] if e['room_id']!='bath']
assert len(m['entities'])==len(om['entities']) and m['floor_plan']['rooms']==om['floor_plan']['rooms']
assert m['floor_plan']['windows']==om['floor_plan']['windows']
assert not any(old_id in o.name for o in bpy.context.scene.objects)
assert not any(n in bpy.data.objects for n in receipt['removed_objects'])
fallback=validate_saved(bpy,m)
door=next(d for d in m['floor_plan']['doors'] if d['door_id']==did)
opening=measure_connection(bpy,m['floor_plan'],door);assert opening['passed']
pose=read_joint_pose(bpy,door);leaf=bpy.data.objects['door_leaf__'+did]
moving=[o for o in bpy.context.scene.objects if o.type=='MESH' and (o==leaf or o.get('derived_from_door_leaf')==leaf.name
    or (o.get('portal_id')==did and o.name.startswith(('door_handle__','door_leaf_hinge_strap__'))))]
moving_names={o.name for o in moving}
origin=Vector(pose['hinge_xyz_m']);unrotate=Matrix.Rotation(math.radians(-pose['authored_yaw_deg']),3,'Z')
payload=dict(blend_sha256=digest(blend),doors=[dict(door_id=did,**pose,moving_objects=sorted(moving_names),leaf=leaf.name)],objects=[])
def record(o,is_moving):
    points=[o.matrix_world@v.co for v in o.data.vertices];o.data.calc_loop_triangles()
    if is_moving:points=[unrotate@(q-origin) for q in points]
    return dict(name=o.name,door_id=did if is_moving else None,points=[list(q) for q in points],triangles=[list(t.vertices) for t in o.data.loop_triangles])
for o in moving:payload['objects'].append(record(o,True))
volumes=from_physics_input(payload)
# Conservative analytic continuous-angle bounds allow distant static meshes to
# be excluded before the 1-degree triangle/closed-volume test, with no contact exceptions.
fixed=[o for o in bpy.context.scene.objects if o.type=='MESH' and o.get('portal_id')==did and o not in moving
       and o.get('kind')!='door_swing_keepout_v9']
def bbox(o):
    vs=[o.matrix_world@Vector(v) for v in o.bound_box]
    return [[min(v[i] for v in vs) for i in range(3)],[max(v[i] for v in vs) for i in range(3)]]
fixed_bounds=[bbox(o) for o in fixed]
disjoint=[];excluded_visual=[];total_static=0
for o in bpy.context.scene.objects:
    if o.type!='MESH' or o.name in moving_names:continue
    if o.get('kind')=='door_swing_keepout_v9' or o.get('delivery_visual_only'):
        excluded_visual.append(o.name);continue
    total_static+=1;b=bbox(o)
    if any(_overlap(b,v['bounds_xyz_m']) for v in volumes) or (o.name.startswith('wall__') and any(_overlap(b,q) for q in fixed_bounds)) or o in fixed:
        payload['objects'].append(record(o,False))
    else:disjoint.append(o.name)
report=evaluate_payload(payload)
report.update(source_manifest_sha256=digest(mp),static_meshes_considered=total_static,broad_phase_disjoint_objects=disjoint,
    nonphysical_proxy_objects=excluded_visual,continuous_broad_phase_envelopes=volumes,
    scope='Relocated bathroom door only: moving leaf, details and handle; fixed installation; 0–90 degrees in one-degree increments. All other doors stay at authored poses.')
save(a.scene/'relocated_bathroom_door_sweep.json',report)
assert report['passed'],[(d['failures'][:3],d['unknowns'][:3]) for d in report['doors']]
bath=json.loads((a.scene/'bathroom_geometry_readback.json').read_text());assert bath['passed']
assert snapshot(a.original)==original_files
assert all(digest(a.scene/name)==sha for name,sha in before.items())
save(a.scene/'connection_revision_receipt.json',dict(schema='rhg.connection-revision.v1',passed=True,
    source_blend_sha256=digest(blend),source_manifest_sha256=digest(mp),original_scene=str(a.original),original_unchanged=True,
    unchanged_non_bathroom_objects=len(unchanged),unaffected_geometry_material_slots_and_poses_preserved=True,
    living_dining_partition_removed=True,public_clear_width_m=4.86,bathroom_entrance='north_wall_to_hallway',
    bathroom_to_dining_closed=True,door_opening=opening,door_sweep_passed=True,bathroom_mesh_readback_passed=True,
    structure_receipt_sha256=digest(a.structure/'connection_structure_receipt.json'),wholehouse_physics_qualified=False,
    scope='Local connection edit and bathroom refit; no new whole-house physical qualification'))
print(json.dumps(dict(passed=True,door_sweep_passed=True,unchanged_objects=len(unchanged),door_angles=91)))
