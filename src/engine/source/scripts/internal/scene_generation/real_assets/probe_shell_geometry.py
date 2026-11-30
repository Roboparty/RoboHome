"""Read shell geometry and predict assembled door motion without changing sources."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path[:0] = [str(Path(__file__).resolve().parent),
               str(Path(__file__).resolve().parents[1])]
from stage_checkpoint import atomic_json,HashMemo,fingerprint


def main():
    import bpy
    p=argparse.ArgumentParser();p.add_argument('--source-scene',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);memo=HashMemo()
    manifest_path=a.source_scene/'composition_manifest.runtime.json';m=json.loads(manifest_path.read_text());blend=a.source_scene/(m['scene_id']+'.blend')
    initial=memo.digest(blend);bpy.ops.wm.open_mainfile(filepath=str(blend))
    def box(name):
        obj=bpy.data.objects.get(name)
        if obj is None or obj.type!='MESH':raise ValueError('Missing required structural mesh '+name)
        vertices=[obj.matrix_world@v.co for v in obj.data.vertices]
        return [[min(v[i] for v in vertices) for i in range(3)],[max(v[i] for v in vertices) for i in range(3)]]
    def room_floor_bounds(obj):
        room_ids=json.loads(obj.get('floor_region_room_ids','[]'))
        points={room_id:[] for room_id in room_ids}
        for polygon in obj.data.polygons:
            index=polygon.material_index
            if polygon.normal.z < .999999 or index < 1 or index > len(room_ids):
                continue
            room_id=room_ids[index-1]
            points[room_id].extend(obj.matrix_world@obj.data.vertices[i].co for i in polygon.vertices)
        floors={}
        for room_id,vertices in points.items():
            if not vertices:raise ValueError('Continuous floor slab has no top faces for '+room_id)
            floors['floor__'+room_id]=[[min(v[i] for v in vertices) for i in range(3)],
                                       [max(v[i] for v in vertices) for i in range(3)]]
        return floors
    # Static bounds and continuous motion must describe the same prepared scene.
    from door_kinematics import apply as apply_hinges
    from door_design import apply as apply_design
    from door_motion_envelope import from_blender
    hinge_receipt=apply_hinges(bpy,m['floor_plan'])
    apply_design(bpy,m['floor_plan'],os.environ.get('RHG_DOOR_DESIGN_POLICY','none'),
                 lambda obj:fingerprint([list(v.co) for v in obj.data.vertices]))
    bpy.context.view_layer.update()
    windows=[]
    for w in m['floor_plan'].get('windows',[]):
        wid=w['window_id'];axis=0 if w['wall_orientation']=='H' else 1
        glass=box('glass__'+wid);frames={side:box('frame__'+wid+'__'+side) for side in ('left','right','bottom','top')}
        interval=[max(glass[0][axis],frames['left'][1][axis]),min(glass[1][axis],frames['right'][0][axis])]
        vertical=[max(glass[0][2],frames['bottom'][1][2]),min(glass[1][2],frames['top'][0][2])]
        if interval[0]>=interval[1] or vertical[0]>=vertical[1]:raise ValueError('Window frame leaves no visible glazing')
        windows.append({'window_id':wid,'plan_record_sha256':fingerprint(w),'glass_bbox_m':glass,'frame_bboxes_m':frames,
            'visible_interval_m':interval,'visible_vertical_interval_m':vertical,
            'scope':'actual_glass_rectangle_minus_opaque_frame_bands_not_hinge_swept_volume'})
    floors={}
    for obj in bpy.context.scene.objects:
        if obj.type!='MESH' or not obj.name.startswith(('floor__','floor_connection__','wood_plank_groove__','tile_grout_','threshold__')):
            continue
        if obj.get('floor_slab_schema')=='rhg.continuous-room-partitioned-floor.v1':
            floors.update(room_floor_bounds(obj))
        else:
            floors[obj.name]=box(obj.name)
    keepouts=[{'object_name':o.name,'portal_id':str(o.get('portal_id')),'bbox_m':box(o.name),
               'kind':('authored_open_door_leaf' if o.name.startswith('door_leaf__') else 'authored_door_swing_keepout'),
               'evidence':'actual_final_hinge_design_preparation_in_memory'}
              for o in bpy.context.scene.objects if o.type=='MESH'
              and (o.get('kind')=='door_swing_keepout_v9' or o.name.startswith('door_leaf__'))]
    frames=[{'object_name':o.name,'portal_id':str(o['portal_id']),
             'frame_role':str(o['frame_role']),'bbox_m':box(o.name),
             'evidence':'actual_final_hinge_design_preparation_in_memory'}
            for o in bpy.context.scene.objects if o.type=='MESH'
            and o.get('kind')=='solid_generated_metal_door_frame_v1']
    motion_volumes=from_blender(bpy,m['floor_plan'])
    if HashMemo().digest(blend)!=initial:raise ValueError('Shell readback modified source blend')
    atomic_json(a.out,{'schema':'rhg.shell_geometry_input.v1','source_blend':str(blend),'source_blend_sha256':initial,
        'source_manifest_sha256':memo.digest(manifest_path),'floor_plan_sha256':fingerprint(m['floor_plan']),
        'window_glazing':windows,'floor_mesh_bounds':floors,'door_swing_keepouts':keepouts,
        'door_frame_bounds':frames,
        **({'door_leaf_fallback':hinge_receipt['door_leaf_fallback']} if 'door_leaf_fallback' in hinge_receipt else {}),
        'door_motion_volumes':motion_volumes,'door_motion_hinge_preparation':hinge_receipt,
        'door_motion_scope':'same door hinge/design preparation as assembly, in memory only; source blend unchanged',
        'geometry_readback_stage':'after_final_hinge_and_door_design',
        'wall_mesh_bounds':{o.name:box(o.name) for o in bpy.context.scene.objects
                            if o.type=='MESH' and o.name.startswith('wall__')},
        'source_unchanged':True,'blender_version':bpy.app.version_string})


if __name__=='__main__':main()
