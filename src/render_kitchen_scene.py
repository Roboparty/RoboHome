"""Render two kitchen views from the saved revision without editing source files."""
from pathlib import Path
from types import SimpleNamespace
import argparse,sys,json
import bpy
p=argparse.ArgumentParser()
for key in ('tree','scene','output'):p.add_argument('--'+key,type=Path,required=True)
p.add_argument('--view',choices=('all','worktop','fridge'),default='all')
a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);sys.path.insert(0,str(a.tree/'engine'))
from real_test import render_wholehouse as native
before=native.snapshot(a.scene);mp,m,blend=native.load_inputs(a)
binding=dict(scene_id=m['scene_id'],source_sha256=native.digest(blend),source_manifest_sha256=native.digest(mp))
args=SimpleNamespace(scene=a.scene,plan=None,width=1200,height=900,device='CPU',samples=32,denoise=True)
plan=native.resolve_plan(args,m,binding['source_sha256'],binding['source_manifest_sha256'])
bpy.ops.wm.open_mainfile(filepath=str(blend));execution=native.configure(bpy,args,plan)
indices,_=native.assign_indices(bpy,plan);room_indices,_=native.assign_room_indices(bpy,plan,m['floor_plan'],binding)
room=next(r for r in m['floor_plan']['rooms'] if r['room_type']=='kitchen');x0,y0,x1,y1=room['bounds_m']
half=m['floor_plan']['wall_thickness_m']/2;x0+=half;y0+=half;x1-=half;y1-=half
base=next(c for c in plan['cameras'] if c['camera_id']=='room_'+room['room_id'])
# Interior views retain walls, window scenery, materials and all source objects.
cameras=[dict(base,camera_id='kitchen_entry_view',location=[(x0+x1)/2,y1-.14,1.70],target=[(x0+x1)/2,y0+.65,1.05],lens_mm=18.,projection='PERSP'),
         dict(base,camera_id='kitchen_fridge_view',location=[x0+.28,y0+1.05,1.70],target=[x1-.65,y1-.45,1.05],lens_mm=18.,projection='PERSP')]
if a.view!='all':cameras=[cameras[0 if a.view=='worktop' else 1]]
a.output.mkdir(parents=True,exist_ok=False);views=[]
for camera in cameras:
    view=native.render_view(bpy,camera,a.output/camera['camera_id'],plan,indices,binding,75.,room_indices)
    views.append(view);native.save(a.output/'progress.json',dict(views=views,**binding))
assert native.snapshot(a.scene)==before
native.save(a.output/'render_receipt.json',dict(scope='Saved kitchen visual review; manually selected interior camera views, not full-house visibility acceptance',source_unchanged=True,execution=execution,views=views,**binding))
print(json.dumps(dict(rendered_views=len(views),output=str(a.output),source_unchanged=True)))
