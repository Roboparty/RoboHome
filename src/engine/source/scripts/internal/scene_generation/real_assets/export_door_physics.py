"""Export exact saved-scene triangles and authored door pivots for PhysX."""
import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main():
    import bpy
    from mathutils import Matrix,Vector
    from door_joint_pose import read_joint_pose
    p=argparse.ArgumentParser();p.add_argument('--scene',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
    m=json.loads((a.scene/'composition_manifest.runtime.json').read_text())
    blend=a.scene/(m['scene_id']+'.blend')
    digest=hashlib.sha256(blend.read_bytes()).hexdigest()
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    from door_leaf_fallback import validate_saved,retained_doors
    fallback_readback=validate_saved(bpy,m)
    doors=[];moving={}
    for d in retained_doors(m['floor_plan'],m.get('door_leaf_fallback')):
        name='door_leaf__'+d['door_id'];leaf=bpy.data.objects.get(name)
        if leaf is None:raise ValueError('Declared door missing: '+name)
        pose=read_joint_pose(bpy,d)
        hinge=pose['hinge_xyz_m'];sign=pose['opening_sign']
        closed_yaw=pose['closed_yaw_deg'];open_yaw=pose['authored_yaw_deg']
        names=[]
        for o in bpy.context.scene.objects:
            if o.type!='MESH':continue
            if (o==leaf or o.get('derived_from_door_leaf')==leaf.name
                or (o.get('portal_id')==d['door_id'] and o.name.startswith(('door_handle__','door_leaf_hinge_strap__')))):
                names.append(o.name);moving[o.name]=d['door_id']
        doors.append({'door_id':d['door_id'],'hinge_xyz_m':hinge,'axis':'Z',
            'closed_yaw_deg':closed_yaw,'authored_yaw_deg':open_yaw,'opening_sign':sign,
            'limits_deg':pose['limits_deg'],'authored_opening_deg':pose['authored_opening_deg'],
            'pose_source':pose['pose_source'],'moving_objects':names,
            'leaf':name,'source_opening':d,'mass_kg':20.,
            'mass_provenance':'declared engineering test parameter, not measured product mass'})
    lookup={d['door_id']:d for d in doors};objects=[]
    for obj in bpy.context.scene.objects:
        if obj.type!='MESH' or obj.get('kind')=='door_swing_keepout_v9' or obj.get('delivery_visual_only'):continue
        obj.data.calc_loop_triangles()
        points=[obj.matrix_world@v.co for v in obj.data.vertices]
        if not points:continue
        lo=[min(v[i] for v in points) for i in range(3)];hi=[max(v[i] for v in points) for i in range(3)]
        did=moving.get(obj.name)
        if did:
            d=lookup[did];origin=Vector(d['hinge_xyz_m']);rotation=Matrix.Rotation(math.radians(-d['authored_yaw_deg']),3,'Z')
            points=[rotation@(v-origin) for v in points]
        color=[.65,.65,.65]
        if obj.data.materials and obj.data.materials[0]:color=list(obj.data.materials[0].diffuse_color[:3])
        objects.append({'name':obj.name,'door_id':did,'portal_id':obj.get('portal_id'),
            'kind':obj.get('kind'),'entity_id':obj.get('entity_id'),'points':[list(v) for v in points],
            'triangles':[list(t.vertices) for t in obj.data.loop_triangles],
            'authored_world_bbox_m':[lo,hi],'display_color':color})
    payload={'schema':'rhg.door_physics_input.v1','scene_id':m['scene_id'],'blend_sha256':digest,
        'manifest_sha256':hashlib.sha256((a.scene/'composition_manifest.runtime.json').read_bytes()).hexdigest(),
        'doors':doors,'objects':objects,'door_denominator':len(doors),'entity_denominator':len(m['entities']),
        'door_leaf_fallback':m.get('door_leaf_fallback'),'door_leaf_fallback_readback':fallback_readback,
        'original_door_count':len(m['floor_plan']['doors']),
        'physics_scope':'all declared doors, exact mesh obstacles; direct joint actuation, no robot manipulation'}
    a.out.parent.mkdir(parents=True,exist_ok=True)
    with gzip.open(a.out,'wt') as f:json.dump(payload,f,separators=(',',':'))
    if hashlib.sha256(blend.read_bytes()).hexdigest()!=digest:raise ValueError('Source scene changed')
    print(json.dumps({'doors':len(doors),'objects':len(objects),'bytes':a.out.stat().st_size}),flush=True)


if __name__=='__main__':main()
