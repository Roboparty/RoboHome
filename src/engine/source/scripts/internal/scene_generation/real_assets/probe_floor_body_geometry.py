"""Read native lower mesh faces for floor-cover planning without editing sources."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import asset_import as adapter
from layout_surface_feedback import identity
from stage_checkpoint import atomic_json,HashMemo


def clip_below(points,height):
    result=[]
    for a,b in zip(points,points[1:]+points[:1]):
        inside_a=a[2]<=height;inside_b=b[2]<=height
        if inside_a:result.append(a)
        if inside_a!=inside_b:
            t=(height-a[2])/(b[2]-a[2])
            result.append([a[i]+t*(b[i]-a[i]) for i in range(3)])
    return result


def main():
    import bpy
    p=argparse.ArgumentParser();p.add_argument('--input',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);code=Path(__file__).resolve().parent;helpers=code.parent
    os.environ['RHG_BASE_BLENDER_SCRIPT']=str(helpers/'base/rhg_fullhome_test_blender_v2.py')
    os.environ['RHG_BLENDER_COMPOSER_PATH']=str(helpers/'base/blender_compose_asset_first_scene.py')
    os.environ['RHG_PRESERVE_ASSET_MATERIALS']='1'
    sys.path.insert(0,str(helpers));sys.path.insert(0,str(helpers/'base'))
    comp=adapter.load_module('floor_body_compositor',helpers/'base/blender_compose_asset_first_scene.py')
    rows=json.loads(a.input.read_text());memo=HashMemo();records={};failures=[]
    for source in rows:
        key=source['pool_candidate_key']
        try:
            for path,digest in (('canonical_path','asset_sha256'),('runtime_path','runtime_sha256')):
                if memo.digest(source[path])!=source[digest]:raise ValueError('Prepared source bytes changed')
            item=dict(source,entity_id='floor_body_probe',role='furniture',room_id='probe',uniform_scale=1.,
                center_xy_m=[0,0],base_z_m=0.,yaw_deg=0.,dimensions_m=source['source_dimensions_m'])
            bpy.ops.wm.read_factory_settings(use_empty=True)
            measured=comp._import_entity(item)
            meshes=[bpy.data.objects[n] for n in measured['mesh_object_names']]
            vertices=[obj.matrix_world@v.co for obj in meshes for v in obj.data.vertices]
            bottom=min(v.z for v in vertices);triangles=[];original_faces=0
            for obj in meshes:
                obj.data.calc_loop_triangles()
                for face in obj.data.loop_triangles:
                    points=[obj.matrix_world@obj.data.vertices[i].co for i in face.vertices]
                    if min(v.z-bottom for v in points)>.20:continue
                    original_faces+=1
                    polygon=clip_below([[float(v.x),float(v.y),float(v.z-bottom)] for v in points],.20)
                    triangles.extend([polygon[0],polygon[i],polygon[i+1]] for i in range(1,len(polygon)-1))
            if not triangles:raise ValueError('Native floor body has no lower faces')
            actual=measured['canonical_dimensions_m']
            if any(abs(x-y)>max(.002,.002*abs(y)) for x,y in zip(actual,item['dimensions_m'])):
                raise ValueError('Native geometry differs from prepared dimensions')
            records[key]={'identity':identity(source),'triangles_xyz_m':triangles,'band_height_m':.20,
                'source_faces_retained':original_faces,'source_geometry_modified':False,
                'method':'actual_native_mesh_faces_clipped_at_0.20m_above_lowest_vertex',
                'blender_version':bpy.app.version_string}
        except Exception as exc:failures.append({'candidate_key':key,'asset_id':source['asset_id'],'error':str(exc)})
        atomic_json(a.out,{'schema':'rhg.floor_body_meshes.v1','records':records,'failures':failures,
            'producer_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
        print(json.dumps({'key':key,'passed':key in records}),flush=True)
    return 1 if failures else 0


if __name__=='__main__':sys.exit(main())
