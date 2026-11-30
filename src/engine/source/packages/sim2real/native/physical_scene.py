"""Promote the exact saved target mesh into a free dynamic rigid body."""
import argparse
import copy
import gzip
import json
from pathlib import Path

from packages.sim2real.geometry.collision_usd import build, digest


def split_target(payload, entity_id, origin):
    static=copy.deepcopy(payload)
    target=[r for r in static['meshes'] if r['entity_id']==entity_id]
    if not target: raise ValueError('Saved target mesh is missing')
    static['meshes']=[r for r in static['meshes'] if r['entity_id']!=entity_id]
    static['mesh_count']=len(static['meshes'])
    static['triangle_count']=sum(len(r['triangles']) for r in static['meshes'])
    for row in target:
        row['vertices']=[[float(v[i]-origin[i]) for i in range(3)] for v in row['vertices']]
    return static,target


def prepare(mesh_path, task_path, output):
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade
    output.mkdir(parents=True,exist_ok=False)
    task=json.loads(task_path.read_text())
    with gzip.open(mesh_path,'rt') as stream: payload=json.load(stream)
    origin=task['pick']['position_xyz_m']
    static,target=split_target(payload,task['movable_object_entity_id'],origin)
    static_path=output/'static_meshes.json.gz'
    with gzip.open(static_path,'wt') as stream: json.dump(static,stream)
    house=build(static_path,output/'collision_usd')
    path=output/'target.usdc'
    stage=Usd.Stage.CreateNew(str(path))
    root=UsdGeom.Xform.Define(stage,'/TaskObject')
    stage.SetDefaultPrim(root.GetPrim())
    UsdGeom.SetStageUpAxis(stage,UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage,1.)
    UsdPhysics.RigidBodyAPI.Apply(root.GetPrim()).CreateRigidBodyEnabledAttr(True)
    UsdPhysics.MassAPI.Apply(root.GetPrim()).CreateMassAttr(.2)
    root.GetPrim().AddAppliedSchema('PhysxRigidBodyAPI')
    root.GetPrim().CreateAttribute('physxRigidBody:solverPositionIterationCount',Sdf.ValueTypeNames.Int).Set(16)
    root.GetPrim().CreateAttribute('physxRigidBody:solverVelocityIterationCount',Sdf.ValueTypeNames.Int).Set(4)
    material=UsdShade.Material.Define(stage,'/TaskObject/Material')
    physics=UsdPhysics.MaterialAPI.Apply(material.GetPrim())
    physics.CreateStaticFrictionAttr(.8)
    physics.CreateDynamicFrictionAttr(.6)
    physics.CreateRestitutionAttr(0.)
    for i,row in enumerate(target):
        mesh=UsdGeom.Mesh.Define(stage,f'/TaskObject/Mesh_{i:04d}')
        mesh.CreatePointsAttr([Gf.Vec3f(*v) for v in row['vertices']])
        mesh.CreateFaceVertexCountsAttr([3]*len(row['triangles']))
        mesh.CreateFaceVertexIndicesAttr([i for t in row['triangles'] for i in t])
        mesh.CreateSubdivisionSchemeAttr('none')
        mesh.CreateDisplayColorAttr([Gf.Vec3f(.85,.18,.12)])
        UsdPhysics.CollisionAPI.Apply(mesh.GetPrim()).CreateCollisionEnabledAttr(True)
        UsdPhysics.MeshCollisionAPI.Apply(mesh.GetPrim()).CreateApproximationAttr('convexDecomposition')
        mesh.GetPrim().AddAppliedSchema('PhysxConvexDecompositionCollisionAPI')
        mesh.GetPrim().CreateAttribute('physxConvexDecompositionCollision:maxConvexHulls',Sdf.ValueTypeNames.Int).Set(64)
        mesh.GetPrim().CreateAttribute('physxConvexDecompositionCollision:hullVertexLimit',Sdf.ValueTypeNames.Int).Set(64)
        mesh.GetPrim().AddAppliedSchema('PhysxCollisionAPI')
        mesh.GetPrim().CreateAttribute('physxCollision:contactOffset',Sdf.ValueTypeNames.Float).Set(.001)
        mesh.GetPrim().CreateAttribute('physxCollision:restOffset',Sdf.ValueTypeNames.Float).Set(0.)
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material,materialPurpose='physics')
    stage.GetRootLayer().Save()
    receipt=dict(schema='rhg.dynamic-saved-target.v1',task_sha256=digest(task_path),
        input_meshes_sha256=digest(mesh_path),source_blend_sha256=payload['source_blend_sha256'],
        target_entity_id=task['movable_object_entity_id'],origin_world_xyz_m=origin,
        target_sha256=digest(path),house_usd_sha256=house['usd_sha256'],
        static_target_copies=0,mesh_geometry_preserved=True,
        collision_approximation='PhysX convexDecomposition',maximum_convex_hulls=64,
        mass_kg=.2,static_friction=.8,dynamic_friction=.6,material_parameters_measured=False,
        attachments=False,whole_task_acceptance=False,
        local_collision_source_vertices=[v for row in target for v in row['vertices']])
    (output/'dynamic_target.json').write_text(json.dumps(receipt,indent=2)+'\n')
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('meshes','task','out'): parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(prepare(args.meshes,args.task,args.out)))
