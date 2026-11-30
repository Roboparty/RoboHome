"""Render source-bound interiors and a diagnostic cutaway without saving edits."""
import argparse,json,sys
from pathlib import Path
import bpy,bmesh
from mathutils import Vector
p=argparse.ArgumentParser(description=__doc__)
for key in ('tree','scene','output'):p.add_argument('--'+key,type=Path,required=True)
p.add_argument('--view',default='all')
a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
sys.path.insert(0,str(a.tree/'engine'))
from real_test.render_wholehouse import digest,snapshot,load_inputs,save
before=snapshot(a.scene);mp,m,blend=load_inputs(a)
r=json.loads((a.scene/'decoration_receipt.json').read_text())
assert r['passed'] and r['source_blend_sha256']==digest(blend) and r['source_manifest_sha256']==digest(mp)
a.output.mkdir(parents=True,exist_ok=False)
views=[
 ('master_greenery',[3.5,9.4,1.65],[.55,11.,.95],23.),
 ('bedroom3_greenery',[7.2,9.5,1.65],[4.6,11.4,.9],23.),
 ('guest_wood_wardrobe',[5.25,4.05,1.65],[3.4,6.6,1.2],21.),
 ('balcony_tiles_greenery',[12.3,12.2,1.65],[8.75,13.4,.8],22.),
 ('dining_living_greenery',[12.3,4.3,1.65],[8.5,9.,.9],18.),
 ('kitchen_tiles',[10.2,3.1,1.7],[9.1,1.2,.35],19.),
 ('bath_tiles',[6.6,7.5,1.65],[6.85,5.4,.25],18.),
 ('dining_corner_greenery',[10.6,4.6,1.55],[8.42,4.15,.6],25.),
 ('overview',[25.,-28.,29.],[6.5,7.,.35],24.)]
if a.view!='all':
 if a.view not in {v[0] for v in views}:raise ValueError('Unknown render view '+a.view)
 views=[v for v in views if v[0]==a.view]
outputs=[]
for name,loc,target,lens in views:
 bpy.ops.wm.open_mainfile(filepath=str(blend))
 s=bpy.context.scene;s.render.engine='CYCLES';s.cycles.device='CPU';s.cycles.samples=24;s.cycles.use_denoising=True
 s.render.resolution_x=1200 if name=='overview' else 960;s.render.resolution_y=1200 if name=='overview' else 720
 s.render.resolution_percentage=100;s.render.use_border=False;s.render.use_compositing=False
 s.render.image_settings.file_format='PNG';s.render.image_settings.color_mode='RGBA' if name=='overview' else 'RGB'
 bpy.ops.object.camera_add(location=loc);cam=bpy.context.object
 cam.rotation_euler=(Vector(target)-cam.location).to_track_quat('-Z','Y').to_euler()
 cam.data.lens=lens;cam.data.clip_start=.04;cam.data.clip_end=200;s.camera=cam
 changed=[]
 if name=='overview':
  cam.data.type='ORTHO';cam.data.ortho_scale=21.5;s.render.film_transparent=True
  for o in list(bpy.context.scene.objects):
   if o.type!='MESH' or o.get('entity_id'):continue
   vs=[o.matrix_world@v.co for v in o.data.vertices]
   if not vs:continue
   if min(v.z for v in vs)>1.35:
    o.hide_render=True;changed.append(o.name);continue
   if max(v.z for v in vs)>1.35 and o.name.startswith(('wall__','window','door_','interior_door')):
    o.data=o.data.copy();o.data.transform(o.matrix_world);o.matrix_world.identity()
    bm=bmesh.new();bm.from_mesh(o.data)
    bmesh.ops.bisect_plane(bm,geom=list(bm.verts)+list(bm.edges)+list(bm.faces),dist=1e-6,plane_co=(0,0,1.35),plane_no=(0,0,1),clear_outer=True)
    boundary=[e for e in bm.edges if e.is_boundary and all(abs(v.co.z-1.35)<1e-4 for v in e.verts)]
    if boundary:bmesh.ops.holes_fill(bm,edges=boundary,sides=0)
    bm.normal_update();bm.to_mesh(o.data);bm.free();changed.append(o.name)
 else:s.render.film_transparent=False
 filename=a.output/(name+'.png');s.render.filepath=str(filename)
 bpy.ops.render.render(write_still=True)
 outputs.append(dict(name=name,path=str(filename),sha256=digest(filename),cutaway=name=='overview',temporary_cutaway_objects=changed))
 save(a.output/'progress.json',dict(views=outputs))
assert snapshot(a.scene)==before
save(a.output/'render_receipt.json',dict(source_blend_sha256=digest(blend),source_manifest_sha256=digest(mp),source_unchanged=True,views=outputs))
