"""Export saved household physical meshes, excluding explicit planning overlays."""
import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from collision_policy import classify_collision_mesh
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'scripts/internal/scene_generation/real_assets'))
from collision_frame_identity import resolve_frame_identity, bind_mesh_roles


def main():
    import bpy
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scene',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    if args.out.exists():raise ValueError('Output already exists')
    args.scene = args.scene.resolve()
    args.out = args.out.resolve()
    if args.scene == args.out or args.scene in args.out.parents:
        raise ValueError('Output cannot be inside source scene')
    before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in args.scene.rglob('*') if p.is_file()}
    from measured_pose import validate_saved_pose, polygon_hull, polygon_centroid
    from types import SimpleNamespace
    comp = SimpleNamespace(_polygon_hull=polygon_hull, _polygon_centroid=polygon_centroid)
    runtime=json.loads((args.scene/'composition_manifest.runtime.json').read_text())
    blend=args.scene/(runtime['scene_id']+'.blend')
    source_sha=hashlib.sha256(blend.read_bytes()).hexdigest()
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    identities={e['entity_id']:resolve_frame_identity(e) for e in runtime['entities']}
    rows=[];excluded=[];points_by_entity={e['entity_id']:[] for e in runtime['entities']}
    for obj in bpy.context.scene.objects:
        if obj.type!='MESH':continue
        decision=classify_collision_mesh(obj.name,obj.get('kind'),hidden_render=obj.hide_render,
                                         hidden_viewport=obj.hide_viewport,
                                         delivery_visual_only=bool(obj.get('delivery_visual_only')))
        if not decision['include_in_physical_collision']:
            excluded.append(decision)
            continue
        points=[tuple(obj.matrix_world@v.co) for v in obj.data.vertices]
        if not points:continue
        obj.data.calc_loop_triangles()
        triangles=[list(t.vertices) for t in obj.data.loop_triangles]
        if not triangles:raise ValueError('Mesh has no triangles: '+obj.name)
        identifier=obj.get('entity_id')
        if identifier in points_by_entity:points_by_entity[identifier].extend(points)
        row=dict(name=obj.name,entity_id=identifier,vertices=points,triangles=triangles,
                 hidden_render=bool(obj.hide_render),hidden_viewport=bool(obj.hide_viewport))
        if obj.get('source_node_index') is not None:
            for key in ('source_node_index','source_node_entity_id','source_node_asset_id','source_node_runtime_sha256'):
                row[key]=obj.get(key)
        rows.append(row)
    representations={}
    for entity in runtime['entities']:
        identity=identities[entity['entity_id']]
        if identity is not None:
            representations[entity['entity_id']]=bind_mesh_roles(entity,
                [row for row in rows if row['entity_id']==entity['entity_id']],identity)
    checks={}
    for entity in runtime['entities']:
        points=points_by_entity[entity['entity_id']]
        if not points:raise ValueError('Missing entity meshes: '+entity['entity_id'])
        theta=math.radians(entity['yaw_deg']);c,s=math.cos(theta),math.sin(theta)
        native=[(x*c+y*s,-x*s+y*c,z) for x,y,z in points]
        dims=[max(p[i] for p in native)-min(p[i] for p in native) for i in range(3)]
        hull=comp._polygon_hull([(x,y) for x,y,z in points])
        checks[entity['entity_id']]=validate_saved_pose(entity,dict(base_z_m=min(p[2] for p in points),
            dimensions_m=dims,center_xy_m=comp._polygon_centroid(hull),footprint_xy_m=hull))
    require_sha=hashlib.sha256(blend.read_bytes()).hexdigest()
    if require_sha!=source_sha:raise ValueError('Source blend changed')
    after = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in args.scene.rglob('*') if p.is_file()}
    if before != after:
        raise ValueError('Source scene changed during export')
    manifest=dict(schema='rhg.v6.saved-house-collision-meshes.v1',source_blend=str(blend),
        source_blend_sha256=source_sha,source_runtime_sha256=hashlib.sha256((args.scene/'composition_manifest.runtime.json').read_bytes()).hexdigest(),scene_id=runtime['scene_id'],entity_pose_checks=checks,
        entities=[{k:e.get(k) for k in ('entity_id','asset_id','asset_sha256','runtime_sha256','category',
                  'dimensions_m','actual_center_xy_m','center_xy_m','base_z_m')} for e in runtime['entities']],
        meshes=rows,mesh_count=len(rows),triangle_count=sum(len(r['triangles']) for r in rows),
        collision_representations=representations,
        excluded_meshes=excluded,excluded_mesh_count=len(excluded),
        collision_policy='Exclude kind=door_swing_keepout_v9 and delivery_visual_only presentation backdrops; render/viewport visibility does not determine collision.',
        collision_policy_sha256=hashlib.sha256(Path(__file__).with_name('collision_policy.py').read_bytes()).hexdigest(),
        blend_saved=False,geometry_modified=False,world_vertices=True,
        limits='Saved physical meshes, static collision-only navigation diagnostic; explicit planning overlays excluded; no material or object dynamics acceptance.')
    args.out.parent.mkdir(parents=True,exist_ok=True)
    with gzip.open(args.out,'wt') as stream:json.dump(manifest,stream,allow_nan=False)
    print(json.dumps({k:manifest[k] for k in ('mesh_count','triangle_count','excluded_mesh_count','blend_saved')}),flush=True)


if __name__=='__main__':main()

