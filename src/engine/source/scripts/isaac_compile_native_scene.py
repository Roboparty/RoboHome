"""Replace selected static copies with their complete, qualified native USD graphs."""
import argparse
import gzip
import json
import math
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',type=Path,required=True);a=p.parse_args()
    from physics_app import make_app
    app=make_app({'headless':True,'multi_gpu':False}, a.input/'launcher')
    from pxr import Gf,Usd,UsdGeom,UsdPhysics
    from packages.asset_registry.articulation import bind_from_catalog
    from scipy.spatial import cKDTree
    import numpy as np
    root=a.input;selection=json.loads((root/'selection.json').read_text())
    with gzip.open(root/'house.json.gz','rt') as f:house=json.load(f)
    output=root/'runtime';output.mkdir(exist_ok=False)
    stage=Usd.Stage.Open(str(root/'house.usdc'));stage.GetRootLayer().Export(str(output/'scene.usdc'))
    stage=Usd.Stage.Open(str(output/'scene.usdc'));bindings=[]
    for i,entry in enumerate(selection['entries']):
        e=entry['entity'];record=entry['catalog_record'];bundle=root/'catalog'/record['bundle']
        receipt=json.loads((bundle/'receipt.json').read_text());native=bundle/receipt['runtime_path']
        source=Usd.Stage.Open(str(native));cache=UsdGeom.XformCache();points=[];guide_meshes=[]
        for prim in source.Traverse():
            if prim.IsA(UsdGeom.Mesh):
                if UsdGeom.Imageable(prim).ComputePurpose()==UsdGeom.Tokens.guide:
                    # Collision guides are not rendered visual geometry. Keep
                    # them in the full native graph and verify their placement.
                    guide_meshes.append(dict(path=str(prim.GetPath()),purpose='guide',
                        collision_api=prim.HasAPI(UsdPhysics.CollisionAPI)))
                    continue
                transform=cache.GetLocalToWorldTransform(prim)
                points.extend([list(transform.Transform(Gf.Vec3d(v))) for v in UsdGeom.Mesh(prim).GetPointsAttr().Get()])
        if not points:raise ValueError('Native asset has no visual mesh vertices: '+e['entity_id'])
        canonical=np.array(e['canonical_transform']).reshape(4,4)[:3,:3]
        yaw=math.radians(e['yaw_deg']);rotation=np.array([[math.cos(yaw),-math.sin(yaw),0],[math.sin(yaw),math.cos(yaw),0],[0,0,1.]])@canonical
        if not np.allclose(rotation.T@rotation,np.eye(3),atol=1e-6) or np.linalg.det(rotation)<.999:
            raise ValueError('Native source needs offline scale/reflection preparation: '+e['entity_id'])
        transformed=np.array(points)@rotation.T
        actual=np.array([v for obj in house['objects'] if obj.get('entity_id')==e['entity_id'] for v in obj['points']])
        if not len(actual):raise ValueError('Native visual entity missing from saved scene')
        translation=(actual.min(axis=0)+actual.max(axis=0)-transformed.min(axis=0)-transformed.max(axis=0))/2
        placed=transformed+translation
        deviation=max(float(cKDTree(actual).query(placed)[0].max()),float(cKDTree(placed).query(actual)[0].max()))
        if deviation>.001:raise ValueError('Native geometry differs from saved visual geometry: '+e['entity_id']+' '+str(deviation))
        matrix=Gf.Matrix4d(1.)
        for r in range(3):matrix.SetRow(r,Gf.Vec4d(*map(float,rotation.T[r]),0.))
        matrix.SetTranslateOnly(Gf.Vec3d(*map(float,translation)))
        path=f'/World/Native/Entity_{i}'
        binding=bind_from_catalog(stage,root/'catalog/catalog.json',e['asset_id'],path,matrix)
        removed=[]
        for prim in list(stage.Traverse()):
            attr=prim.GetAttribute('rhg:sourceObject');name=attr.Get() if attr else None
            if name and name.startswith('entity__'+e['entity_id']+'__'):
                removed.append(str(prim.GetPath()));stage.RemovePrim(prim.GetPath())
        if not removed:raise ValueError('Native static duplicate was not removed')
        prim=stage.GetPrimAtPath(path);prim.GetReferences().ClearReferences()
        prim.GetReferences().AddReference(Path(os.path.relpath(native,output)).as_posix())
        # Native source assets can ship with an open drive target. Start all
        # instances closed; the physical test explicitly commands each motion.
        for child in Usd.PrimRange(prim):
            for attr in child.GetAttributes():
                if attr.GetName().startswith('drive:') and attr.GetName().endswith(':targetPosition'):attr.Set(0.)
        source_root=str(source.GetDefaultPrim().GetPath())
        bound_cache=UsdGeom.XformCache()
        for guide in guide_meshes:
            if not guide['path'].startswith(source_root+'/'):
                raise ValueError('Guide mesh lies outside the native reference root')
            mapped=stage.GetPrimAtPath(path+guide['path'][len(source_root):])
            if (not mapped or UsdGeom.Imageable(mapped).ComputePurpose()!=UsdGeom.Tokens.guide or
                    mapped.HasAPI(UsdPhysics.CollisionAPI)!=guide['collision_api']):
                raise ValueError('Native guide/collision mesh was not preserved: '+guide['path'])
            original=source.GetPrimAtPath(guide['path'])
            original_points=UsdGeom.Mesh(original).GetPointsAttr().Get()
            expected_points=np.array([list(cache.GetLocalToWorldTransform(original).Transform(Gf.Vec3d(v))) for v in original_points])@rotation.T+translation
            mapped_points=UsdGeom.Mesh(mapped).GetPointsAttr().Get()
            actual_points=np.array([list(bound_cache.GetLocalToWorldTransform(mapped).Transform(Gf.Vec3d(v))) for v in mapped_points])
            if expected_points.shape!=actual_points.shape:
                raise ValueError('Native guide topology changed: '+guide['path'])
            guide['maximum_rigid_placement_error_m']=float(np.linalg.norm(expected_points-actual_points,axis=1).max())
            if guide['maximum_rigid_placement_error_m']>.001:
                raise ValueError('Native guide collision geometry did not follow rigid placement: '+guide['path'])
        bound_points=[]
        for child in Usd.PrimRange(prim):
            if child.IsA(UsdGeom.Mesh) and UsdGeom.Imageable(child).ComputePurpose()!=UsdGeom.Tokens.guide:
                world=bound_cache.GetLocalToWorldTransform(child)
                bound_points.extend([list(world.Transform(Gf.Vec3d(v))) for v in UsdGeom.Mesh(child).GetPointsAttr().Get()])
        bound_deviation=max(float(cKDTree(actual).query(bound_points)[0].max()),float(cKDTree(bound_points).query(actual)[0].max()))
        if bound_deviation>.001:raise ValueError('Bound native visual geometry differs from saved scene: '+e['entity_id'])
        bindings.append({**binding,'entity_id':e['entity_id'],'bundle':record['bundle'],
                         'maximum_vertex_deviation_m':deviation,'bound_visual_vertex_deviation_m':bound_deviation,
                         'visual_comparison_excluded_guides':guide_meshes,
                         'guide_collision_meshes_preserved':True,'removed_static_prims':removed})
    stage.GetRootLayer().Save()
    (output/'bindings.json').write_text(json.dumps({'bindings':bindings,'online_llm_calls':0},indent=2))
    app.close()


if __name__=='__main__':main()
