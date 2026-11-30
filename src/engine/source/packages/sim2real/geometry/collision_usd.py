"""Author exact, static saved house triangles as an isolated collision diagnostic."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path



def digest(path):
    value=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):value.update(chunk)
    return value.hexdigest()


def build(meshes, out):
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade
    from types import SimpleNamespace
    args = SimpleNamespace(meshes=Path(meshes), out=Path(out))
    if args.out.exists():raise ValueError('Output already exists')
    with gzip.open(args.meshes,'rt') as stream:data=json.load(stream)
    args.out.mkdir(parents=True)
    path=args.out/'house.usdc';stage=Usd.Stage.CreateNew(str(path))
    root=UsdGeom.Xform.Define(stage,'/House');stage.SetDefaultPrim(root.GetPrim())
    UsdGeom.SetStageUpAxis(stage,UsdGeom.Tokens.z);UsdGeom.SetStageMetersPerUnit(stage,1.)
    material=UsdShade.Material.Define(stage,'/House/DiagnosticMaterial')
    physics=UsdPhysics.MaterialAPI.Apply(material.GetPrim())
    physics.CreateStaticFrictionAttr(.8);physics.CreateDynamicFrictionAttr(.6);physics.CreateRestitutionAttr(0.)
    material.GetPrim().AddAppliedSchema('PhysxMaterialAPI')
    material.GetPrim().CreateAttribute('physxMaterial:frictionCombineMode',Sdf.ValueTypeNames.Token).Set('multiply')
    material.GetPrim().CreateAttribute('physxMaterial:restitutionCombineMode',Sdf.ValueTypeNames.Token).Set('multiply')
    mapping={};rows=[]
    for i,row in enumerate(data['meshes']):
        identifier=row['entity_id'] or '__shell__'
        group='E_'+hashlib.sha256(identifier.encode()).hexdigest()[:16]
        mesh=UsdGeom.Mesh.Define(stage,f'/House/{group}/Mesh_{i:04d}')
        mesh.CreatePointsAttr([Gf.Vec3f(*p) for p in row['vertices']])
        mesh.CreateFaceVertexCountsAttr([3]*len(row['triangles']))
        mesh.CreateFaceVertexIndicesAttr([v for t in row['triangles'] for v in t])
        mesh.CreateSubdivisionSchemeAttr('none');mesh.CreateDoubleSidedAttr(True)
        mesh.CreateDisplayColorAttr([Gf.Vec3f(.65,.67,.68)])
        UsdPhysics.CollisionAPI.Apply(mesh.GetPrim()).CreateCollisionEnabledAttr(True)
        UsdPhysics.MeshCollisionAPI.Apply(mesh.GetPrim()).CreateApproximationAttr('none')
        mesh.GetPrim().AddAppliedSchema('PhysxCollisionAPI')
        mesh.GetPrim().CreateAttribute('physxCollision:contactOffset',Sdf.ValueTypeNames.Float).Set(.002)
        mesh.GetPrim().CreateAttribute('physxCollision:restOffset',Sdf.ValueTypeNames.Float).Set(0.)
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material,materialPurpose='physics')
        mapping.setdefault(identifier,[]).append(str(mesh.GetPath()))
        rows.append(dict(name=row['name'],entity_id=row['entity_id'],prim_path=str(mesh.GetPath()),
                         vertices=len(row['vertices']),triangles=len(row['triangles'])))
    stage.GetRootLayer().Save()
    check=Usd.Stage.Open(str(path))
    if sum(p.IsA(UsdGeom.Mesh) for p in check.Traverse())!=data['mesh_count']:
        raise ValueError('USD mesh count changed')
    result=dict(schema='rhg.saved-house-collision-usd.v1',usd=path.name,usd_sha256=digest(path),
        source_meshes_sha256=digest(args.meshes),source_blend_sha256=data['source_blend_sha256'],
        mesh_count=data['mesh_count'],triangle_count=data['triangle_count'],entity_prim_paths=mapping,
        entities=data['entities'],meshes=rows,static_friction=.8,dynamic_friction=.6,
        friction_calibrated=False,all_furniture_static=True,material_conversion=False,
        scope='exact_saved_house_static_collision_only_navigation_diagnostic')
    (args.out/'manifest.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    print(json.dumps(dict(mesh_count=result['mesh_count'],triangle_count=result['triangle_count'],usd_sha256=result['usd_sha256'])))


    return result

