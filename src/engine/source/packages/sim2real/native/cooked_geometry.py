"""Export the native PhysX collision representation for the dynamic target."""
import json


def target_collision_representation(stage):
    from pxr import Usd,UsdGeom,UsdUtils,PhysicsSchemaTools
    from omni.physx import get_physx_cooking_interface
    from omni.physx.bindings._physx import PhysxCollisionRepresentationResult
    result=[]
    target=stage.GetPrimAtPath('/World/envs/env_0/TaskObject')
    for prim in Usd.PrimRange(target):
        if not prim.IsA(UsdGeom.Mesh): continue
        received=[]
        def callback(status,hulls):
            if status!=PhysxCollisionRepresentationResult.RESULT_VALID:
                raise ValueError('Invalid native target collision representation: '+str(status))
            data=[dict(vertices=[list(v) for v in hull.vertices],indices=list(hull.indices),
                polygons=[dict(plane=list(p.plane),num_vertices=p.num_vertices,index_base=p.index_base)
                          for p in hull.polygons]) for hull in hulls]
            received.extend(sorted(data,key=lambda h:json.dumps(h,sort_keys=True)))
        get_physx_cooking_interface().request_convex_collision_representation(
            stage_id=UsdUtils.StageCache.Get().GetId(stage).ToLongInt(),
            collision_prim_id=PhysicsSchemaTools.sdfPathToInt(prim.GetPath()),
            run_asynchronously=False,on_result=callback)
        if not received: raise ValueError('Native target collider query returned no hulls')
        result.append(dict(prim_path=str(prim.GetPath()),hull_count=len(received),hulls=received))
    if not result: raise ValueError('Dynamic target has no native collision meshes')
    return dict(schema='rhg.native-cooked-target.v1',meshes=result)
