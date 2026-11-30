"""Apply the user's marked plants, tile floors and wood wardrobe panels."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import rhg_paths
import argparse,copy,hashlib,json,sys
from array import array
from pathlib import Path
import bpy
from mathutils import Matrix,Vector

p=argparse.ArgumentParser(description=__doc__)
for key in ('tree','scene','output','config'):p.add_argument('--'+key,type=Path,required=True)
a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
code=a.tree/'engine/source/scripts/internal/scene_generation'
sys.path[:0]=[str(a.tree),str(a.tree/'engine'),str(code/'real_assets'),str(code),str(code/'base')]
from real_test.render_wholehouse import digest,save,snapshot,load_inputs
from asset_import import load_module,mesh_bounds,material_record
from marked_decoration import validate_placements,overlap
from door_motion_envelope import from_blender
from structural_material_application import _build_material,ensure_image_readable
from stage_checkpoint import fingerprint
import verify_scene_geometry as geometry

mp,m,blend=load_inputs(a);before_files=snapshot(a.scene)
assert not a.output.exists(),'Output exists; do not overwrite a reviewed scene'
cfg=rhg_paths.resolve(json.loads(a.config.read_text()))
assert cfg['schema']=='rhg.marked-decoration.v1'
parent=json.loads((a.scene/'dining_wall_layout_receipt.json').read_text())
assert parent['passed'] and parent['source_blend_sha256']==digest(blend) and parent['source_manifest_sha256']==digest(mp)
bpy.ops.wm.open_mainfile(filepath=str(blend))

def fp(o,materials=True):
    h=hashlib.sha256(repr((o.type,tuple(tuple(r) for r in o.matrix_world),o.hide_render,o.parent.name if o.parent else None)).encode())
    if materials:h.update(repr([s.material.name if s.material else None for s in o.material_slots]).encode())
    if o.type=='MESH':
        v=array('f',[0.])*(len(o.data.vertices)*3);o.data.vertices.foreach_get('co',v);h.update(v.tobytes())
        h.update(repr([(tuple(p.vertices),p.material_index) for p in o.data.polygons]).encode())
    return h.hexdigest()

def obs(eid):return [o for o in bpy.context.scene.objects if o.type=='MESH' and o.get('entity_id')==eid]

floor=bpy.data.objects['floor__whole_house']
panels=[o for o in obs(cfg['wardrobe_entity_id']) if any(s.material and s.material.name in cfg['wardrobe_material_names'] for s in o.material_slots)]
assert len(panels)==2,'Expected the two authored mirror backing/front meshes'
allowed={floor.name,*[o.name for o in panels]}
stable={o.name:fp(o,o.name not in allowed) for o in bpy.context.scene.objects}
original_mats={s.material.name:material_record(s.material)['signature_sha256'] for o in bpy.context.scene.objects for s in o.material_slots if s.material}
retired_materials=set()
def verify_originals():
    assert all(n in bpy.data.objects and fp(bpy.data.objects[n],n not in allowed)==h for n,h in stable.items()),'Original object geometry/pose changed'
    assert all((n not in bpy.data.materials and n in retired_materials) or
               (n in bpy.data.materials and material_record(bpy.data.materials[n])['signature_sha256']==h)
               for n,h in original_mats.items()),'Original shared shader changed'

doors=from_blender(bpy,m['floor_plan'])
added=validate_placements(cfg,m,doors)
compositor=load_module('decoration_native_compositor',code/'base/blender_compose_asset_first_scene.py')
imports=[]
for e in added:
    for name,key in (('canonical_path','asset_sha256'),('runtime_path','runtime_sha256')):
        assert digest(e[name])==e[key],'Plant source changed'
    before=set(bpy.data.objects);record=compositor._import_entity(e)
    oo=[bpy.data.objects[n] for n in record['mesh_object_names']]
    for o in list(bpy.data.objects):
        if o not in before and o.type!='MESH':
            for child in list(o.children):
                matrix=child.matrix_world.copy();child.parent=None;child.matrix_world=matrix
            bpy.data.objects.remove(o,do_unlink=True)
    assert max(abs(x-y) for x,y in zip(record['canonical_dimensions_m'],e['dimensions_m']))<3e-5
    actual=mesh_bounds(oo);expected=e['world_bbox_m'];delta=[expected[0][i]-actual[0][i] for i in range(3)]
    for o in oo:o.matrix_world=Matrix.Translation(delta)@o.matrix_world
    bpy.context.view_layer.update();actual=mesh_bounds(oo)
    assert max(abs(x-y) for aa,bb in zip(actual,expected) for x,y in zip(aa,bb))<3e-5
    e['world_bbox_m']=[list(v) for v in actual]
    e['center_xy_m']=e['actual_center_xy_m']=[record['center_xy_m'][i]+delta[i] for i in (0,1)]
    e['visual_footprint_polygon_xy_m']=[[q[i]+delta[i] for i in (0,1)] for q in record['visual_footprint_polygon_xy_m']]
    e['world_front_vector_xy']=e['applied_world_front_vector_xy']=record['applied_world_front_vector_xy']
    imports.append(dict(entity_id=e['entity_id'],asset_id=e['asset_id'],native_scale=1.,bbox_m=e['world_bbox_m'],source_sha256=e['runtime_sha256'],mesh_object_names=record['mesh_object_names']))

# New shader copies prevent changing other furniture that shares the source.
renderer=load_module('decoration_pbr_renderer',code.parent/'render/rhg_render_cinematic_v0_2_v10_49_asset_library_hdr_pbr.py')
for spec in (cfg['tile'],cfg['wood']):
    for channel in spec['channels'].values():assert digest(channel['source_path'])==channel['sha256']
tile=_build_material(bpy,floor.data.materials[2],'floor_wet',cfg['tile'],renderer)
wood=_build_material(bpy,panels[0].data.materials[0],'wardrobe_door_wood',cfg['wood'],renderer)
wood.node_tree.nodes['Principled BSDF'].inputs['Metallic'].default_value=0.
reference=m['structural_material_manifest'];sp=a.scene/reference['path']
assert digest(sp)==reference['sha256']
sm=json.loads(sp.read_text());floor_changes=[]
for row in sm['assignments']:
    if row.get('object_name')==floor.name and row.get('room_id') in cfg['floor_rooms']:
        i=row['material_slot_index'];old=floor.data.materials[i]
        floor.data.materials[i]=tile
        floor_changes.append(dict(room_id=row['room_id'],slot=i,before=old.name,after=tile.name))
        row.update(material_id=cfg['tile']['material_id'],family_id=cfg['tile']['family_id'],material_name=tile.name,
                   texture_scale_m=cfg['tile']['texture_scale_m'],material_signature_sha256=material_record(tile)['signature_sha256'])
assert {r['room_id'] for r in floor_changes}==set(cfg['floor_rooms'])
panel_changes=[]
for o in panels:
    for i,slot in enumerate(o.material_slots):
        if slot.material and slot.material.name in cfg['wardrobe_material_names']:
            panel_changes.append(dict(object_name=o.name,slot=i,before=slot.material.name,after=wood.name))
            slot.link='OBJECT';slot.material=wood
sm['roles']['floor_wet']=copy.deepcopy(cfg['tile'])
sm['parent_decoration_material_evidence']={k:copy.deepcopy(sm.get(k)) for k in ('application','assignment_fingerprint','usage_choices')}
sm['assignment_fingerprint']=fingerprint(dict(scene_id=sm['scene_id'],seed=sm['seed'],
    roles={role:{k:v for k,v in spec.items() if k not in ('weighted_order','rejected_current_sources')} for role,spec in sm['roles'].items()}))
sm['application']=dict(passed=True,scope='Retained wall/door bindings with three explicitly replaced floor slots and two wardrobe panel overrides',
    furniture_materials_touched=True,assignment_sha256=hashlib.sha256(json.dumps(sm['assignments'],sort_keys=True).encode()).hexdigest())
for spec in (cfg['tile'],cfg['wood']):
    sm['source_dependency_sha256'].update({r['source_path']:r['sha256'] for r in spec['channels'].values()})
sm['decoration_revision']=dict(parent_sha256=digest(sp),floor_changes=floor_changes,furniture_panel_changes=panel_changes,previous_application_evidence_is_historical=True)
sm['furniture_materials_modified']=True
m['entities'].extend(added)
m['decoration_revision']=dict(config_sha256=digest(a.config),parent_blend_sha256=digest(blend),parent_manifest_sha256=digest(mp),
    added_entities=[e['entity_id'] for e in added],floor_changes=floor_changes,wardrobe_changes=panel_changes,
    source_scene=str(a.scene),scope='Five marked plants and explicitly requested finish changes',wholehouse_physics_qualified=False)
still_used={s.material.name for o in bpy.context.scene.objects for s in o.material_slots if s.material}
retired_materials=set(original_mats)-still_used
verify_originals()
new_material_names=[tile.name,wood.name]

a.output.mkdir(parents=True)
out=a.output/(m['scene_id']+'.blend')
bpy.ops.wm.save_as_mainfile(filepath=str(out),relative_remap=False)
bpy.ops.wm.open_mainfile(filepath=str(out));verify_originals()
floor=bpy.data.objects['floor__whole_house']
top=[floor.matrix_world@floor.data.vertices[i].co for f in floor.data.polygons if f.normal.z>.9999 for i in f.vertices]
assert top and all(abs(v.z)<1e-6 for v in top),'Floor became sloped'
floor_record=geometry.mesh_record([floor]);checks=[]
physical=[o for o in bpy.context.scene.objects if o.type=='MESH' and o.get('kind')!='door_swing_keepout_v9' and not o.get('delivery_visual_only')]
for e in added:
    objects=obs(e['entity_id']);b=mesh_bounds(objects)
    assert max(abs(x-y) for aa,bb in zip(b,e['world_bbox_m']) for x,y in zip(aa,bb))<3e-5
    blocked=[o.name for o in physical if o.get('entity_id')!=e['entity_id'] and overlap(b,mesh_bounds([o]))]
    assert not blocked,('New plant intersects geometry',e['entity_id'],blocked)
    rr=geometry.mesh_record(objects);lo=rr['low'][2]
    bottom=[v for v in rr['vertices'] if v.z<=lo+.003];gaps=[]
    for v in bottom[::max(1,len(bottom)//64)][:64]:
        hit=floor_record['bvh'].ray_cast(Vector((v.x,v.y,lo+.02)),Vector((0,0,-1)),.1)[0]
        gaps.append(None if hit is None else lo-hit.z)
    assert gaps and all(g is not None and abs(g)<.0031 for g in gaps)
    checks.append(dict(entity_id=e['entity_id'],floor_support=True,no_geometry_overlap=True,clear_of_all_door_envelopes=True))
for c in floor_changes:assert floor.data.materials[c['slot']].name==c['after']
for c in panel_changes:assert bpy.data.objects[c['object_name']].material_slots[c['slot']].material.name==c['after']
for name in new_material_names:
    material=bpy.data.materials[name]
    for n in material.node_tree.nodes:
        if n.type=='TEX_IMAGE':
            assert n.image,'Missing saved material image'
            ensure_image_readable(n.image,name)
save(a.output/'structural_material_manifest.json',sm)
reference.update(path='structural_material_manifest.json',sha256=digest(a.output/'structural_material_manifest.json'))
save(a.output/'composition_manifest.runtime.json',m)
binding=dict(source_blend_sha256=digest(out),source_manifest_sha256=digest(a.output/'composition_manifest.runtime.json'))
save(a.output/'decoration_receipt.json',dict(passed=True,**binding,**m['decoration_revision'],imports=imports,
    checks=checks,original_object_count=len(stable),original_geometry_preserved=True,original_shared_materials_preserved=True,
    flat_floor_top_z_m=0.,implementation_sha256={n:digest(a.tree/n) for n in ('marked_decoration.py','decorate_saved_scene.py','marked_decoration.json')}))
save(a.output/'parent_revision_evidence.json',dict(status='Historical parent evidence; not current-scene qualification',parent_dining_receipt=parent))
assert snapshot(a.scene)==before_files
print(json.dumps(dict(passed=True,added_plants=len(added),tiled_rooms=cfg['floor_rooms'],wood_panels=len(panel_changes),output=str(out))))
