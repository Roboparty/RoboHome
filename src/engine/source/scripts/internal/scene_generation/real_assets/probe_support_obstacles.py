"""Read full parent mesh projections above a measured support plane."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import asset_import as adapter
from layout_surface_feedback import identity
from probe_floor_body_geometry import clip_below
from stage_checkpoint import atomic_json,HashMemo


def main():
    import bpy
    p=argparse.ArgumentParser();p.add_argument('--input',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);code=Path(__file__).resolve().parent;helpers=code.parent
    os.environ['RHG_BASE_BLENDER_SCRIPT']=str(helpers/'base/rhg_fullhome_test_blender_v2.py')
    os.environ['RHG_BLENDER_COMPOSER_PATH']=str(helpers/'base/blender_compose_asset_first_scene.py')
    os.environ['RHG_PRESERVE_ASSET_MATERIALS']='1'
    sys.path.insert(0,str(helpers));sys.path.insert(0,str(helpers/'base'))
    comp=adapter.load_module('support_obstacle_compositor',helpers/'base/blender_compose_asset_first_scene.py')
    records={};failures=[];memo=HashMemo()
    for source in json.loads(a.input.read_text()):
        key=source['pool_candidate_key']
        try:
            for path,digest in (('canonical_path','asset_sha256'),('runtime_path','runtime_sha256')):
                if memo.digest(source[path])!=source[digest]:raise ValueError('Prepared source bytes changed')
            item=dict(source,entity_id='support_obstacle_probe',role='furniture',room_id='probe',uniform_scale=1.,
                center_xy_m=[0,0],base_z_m=0.,yaw_deg=0.,dimensions_m=source['source_dimensions_m'])
            bpy.ops.wm.read_factory_settings(use_empty=True)
            measured=comp._import_entity(item);meshes=[bpy.data.objects[n] for n in measured['mesh_object_names']]
            bottom=min((obj.matrix_world@v.co).z for obj in meshes for v in obj.data.vertices)
            height=source['_support_plane_m'];threshold=height+.005;polygons=[]
            for obj in meshes:
                obj.data.calc_loop_triangles()
                for triangle in obj.data.loop_triangles:
                    points=[obj.matrix_world@obj.data.vertices[i].co for i in triangle.vertices]
                    if max(v.z-bottom for v in points)<=threshold:continue
                    # Include vertical faces and faces crossing the plane,
                    # which an upward-normal-only support index cannot retain.
                    clipped=clip_below([[float(v.x),float(v.y),-float(v.z-bottom)] for v in points],-threshold)
                    if clipped:polygons.append([[v[0],v[1]] for v in clipped])
            if any(abs(x-y)>max(.002,.002*abs(y)) for x,y in zip(measured['canonical_dimensions_m'],item['dimensions_m'])):
                raise ValueError('Native geometry differs from prepared dimensions')
            records[key]={'identity':identity(source),'plane_height_m':height,'projection_parts_xy_m':polygons,
                'source_plane_evidence':source['_source_plane_evidence'],'source_geometry_modified':False,
                'contact_tolerance_m':.005,'method':'all_native_faces_clipped_above_measured_support_plane_plus_5mm'}
        except Exception as exc:failures.append({'candidate_key':key,'asset_id':source['asset_id'],'error':str(exc)})
        atomic_json(a.out,{'schema':'rhg.support_obstacle_parts.v1','records':records,'failures':failures,
            'producer_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
        print(json.dumps({'key':key,'passed':key in records}),flush=True)
    return 1 if failures else 0


if __name__=='__main__':sys.exit(main())
