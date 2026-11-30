"""Render the saved open public space and hallway bathroom entrance, without scene edits."""
from pathlib import Path
from types import SimpleNamespace
import argparse,sys,json
import bpy
p=argparse.ArgumentParser()
for key in ('tree','scene','output'):p.add_argument('--'+key,type=Path,required=True)
p.add_argument('--view',choices=('all','living','bath'),default='all')
a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);sys.path.insert(0,str(a.tree/'engine'))
from real_test import render_wholehouse as native
before=native.snapshot(a.scene);mp,m,blend=native.load_inputs(a)
receipt=json.loads((a.scene/'connection_revision_receipt.json').read_text())
assert receipt['passed'] and receipt['source_blend_sha256']==native.digest(blend) and receipt['source_manifest_sha256']==native.digest(mp)
binding=dict(scene_id=m['scene_id'],source_sha256=native.digest(blend),source_manifest_sha256=native.digest(mp))
args=SimpleNamespace(scene=a.scene,plan=None,width=1200,height=900,device='CPU',samples=32,denoise=True)
plan=native.resolve_plan(args,m,binding['source_sha256'],binding['source_manifest_sha256'])
bpy.ops.wm.open_mainfile(filepath=str(blend));execution=native.configure(bpy,args,plan)
indices,_=native.assign_indices(bpy,plan);room_indices,_=native.assign_room_indices(bpy,plan,m['floor_plan'],binding)
living=next(c for c in plan['cameras'] if c['camera_id']=='room_living')
bath=next(c for c in plan['cameras'] if c['camera_id']=='room_bath')
cameras=[dict(living,camera_id='dining_to_living_open',location=[12.30,4.25,1.68],target=[9.8,8.9,1.22],lens_mm=18.,projection='PERSP'),
         dict(bath,camera_id='hallway_to_bathroom',location=[6.60,7.50,1.65],target=[6.87,4.95,1.05],lens_mm=18.,projection='PERSP')]
if a.view!='all':cameras=[cameras[0 if a.view=='living' else 1]]
a.output.mkdir(parents=True,exist_ok=False);views=[]
for camera in cameras:
    view=native.render_view(bpy,camera,a.output/camera['camera_id'],plan,indices,binding,75.,room_indices)
    views.append(view);native.save(a.output/'progress.json',dict(views=views,**binding))
assert native.snapshot(a.scene)==before
native.save(a.output/'render_receipt.json',dict(scope='Two interior views of the saved connection revision; no hidden walls or extra lighting',source_unchanged=True,execution=execution,views=views,**binding))
print(json.dumps(dict(rendered_views=len(views),output=str(a.output),source_unchanged=True)))
