"""Drive every generated house door through close/open/close in actual PhysX."""
import argparse
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time


def save(path,data):
    Path(path).write_text(json.dumps(data,indent=2))


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True);p.add_argument('--gpu',type=int,default=0)
    p.add_argument('--block-first-door',action='store_true',help='Negative control: place an obstacle in the first door sweep')
    a=p.parse_args();a.out.mkdir(parents=True,exist_ok=False)
    with gzip.open(a.input,'rt') as f:data=json.load(f)
    if data['schema']!='rhg.door_physics_input.v1':raise ValueError('Unsupported door physics input')
    from physics_app import make_app, simulation_options, runtime_mode
    app=make_app({'headless':True,'active_gpu':a.gpu,'multi_gpu':False,'disable_viewport_updates':True},a.out)
    import carb
    import omni.usd
    import omni.timeline
    import omni.physx
    from pxr import Gf,UsdGeom,UsdPhysics,PhysxSchema,Sdf,Usd
    from isaacsim.core.api import SimulationContext
    from isaacsim.core.simulation_manager import SimulationManager
    settings=carb.settings.get_settings()
    settings.set_bool('/physics/updateToUsd',True)
    settings.set_bool('/physics/updateVelocitiesToUsd',True)
    omni.usd.get_context().new_stage();stage=omni.usd.get_context().get_stage()
    UsdGeom.SetStageMetersPerUnit(stage,1.);UsdGeom.SetStageUpAxis(stage,UsdGeom.Tokens.z)
    UsdGeom.Xform.Define(stage,'/World');stage.SetDefaultPrim(stage.GetPrimAtPath('/World'))
    physics=UsdPhysics.Scene.Define(stage,'/World/Physics')
    physics.CreateGravityDirectionAttr(Gf.Vec3f(0,0,-1));physics.CreateGravityMagnitudeAttr(9.81)
    phys=PhysxSchema.PhysxSceneAPI.Apply(physics.GetPrim());phys.CreateEnableGPUDynamicsAttr(False)
    phys.CreateBroadphaseTypeAttr('MBP');phys.CreateTimeStepsPerSecondAttr(120)
    doors={d['door_id']:d for d in data['doors']};bodies={};drives={}
    for i,d in enumerate(data['doors']):
        path=f'/World/Doors/Door_{i}';body=UsdGeom.Xform.Define(stage,path)
        body.AddTranslateOp().Set(Gf.Vec3d(*d['hinge_xyz_m']))
        yaw=d['authored_yaw_deg'];body.AddOrientOp().Set(Gf.Quatf(Gf.Rotation(Gf.Vec3d(0,0,1),yaw).GetQuat()))
        UsdPhysics.RigidBodyAPI.Apply(body.GetPrim());mass=UsdPhysics.MassAPI.Apply(body.GetPrim());mass.CreateMassAttr(20.)
        rb=PhysxSchema.PhysxRigidBodyAPI.Apply(body.GetPrim());rb.CreateSolverPositionIterationCountAttr(32);rb.CreateSolverVelocityIterationCountAttr(8)
        joint=UsdPhysics.RevoluteJoint.Define(stage,f'/World/Joints/Door_{i}')
        joint.CreateBody1Rel().SetTargets([Sdf.Path(path)])
        joint.CreateAxisAttr('Z');joint.CreateLocalPos0Attr(Gf.Vec3f(*d['hinge_xyz_m']));joint.CreateLocalPos1Attr(Gf.Vec3f(0,0,0))
        joint.CreateLocalRot0Attr(Gf.Quatf(Gf.Rotation(Gf.Vec3d(0,0,1),d['closed_yaw_deg']).GetQuat()))
        joint.CreateLocalRot1Attr(Gf.Quatf(1.))
        joint.CreateLowerLimitAttr(min(0.,90.*d['opening_sign']));joint.CreateUpperLimitAttr(max(0.,90.*d['opening_sign']))
        joint.CreateCollisionEnabledAttr(False)
        drive=UsdPhysics.DriveAPI.Apply(joint.GetPrim(),'angular');drive.CreateTypeAttr('force')
        drive.CreateStiffnessAttr(300.);drive.CreateDampingAttr(80.);drive.CreateMaxForceAttr(150.)
        drive.CreateTargetPositionAttr(90.*d['opening_sign']);drives[d['door_id']]=drive
        bodies[d['door_id']]=path
    object_paths={};disabled=[]
    for i,obj in enumerate(data['objects']):
        did=obj['door_id'];path=(bodies[did] if did else '/World/Static')+f'/Mesh_{i}'
        mesh=UsdGeom.Mesh.Define(stage,path);mesh.CreatePointsAttr([Gf.Vec3f(*v) for v in obj['points']])
        mesh.CreateFaceVertexCountsAttr([3]*len(obj['triangles']));mesh.CreateFaceVertexIndicesAttr([k for tri in obj['triangles'] for k in tri])
        mesh.CreateSubdivisionSchemeAttr('none');mesh.CreateDisplayColorAttr([Gf.Vec3f(*obj['display_color'])])
        mesh.GetPrim().CreateAttribute('rhg:sourceObject',Sdf.ValueTypeNames.String).Set(obj['name'])
        object_paths[obj['name']]=path
        # Own hinge hardware intentionally intersects its joint anchor. Retain
        # its visible mesh but exclude only these declared attachment fittings.
        hardware=obj['name'].startswith(('door_hinge_pin__','door_hinge_plate__','door_hinge_continuous_bridge__','door_leaf_hinge_strap__','door_leaf_detail__'))
        if hardware:disabled.append({'object':obj['name'],'reason':'declared_joint_attachment_or_sub5mm_surface_detail'});continue
        UsdPhysics.CollisionAPI.Apply(mesh.GetPrim())
        mc=UsdPhysics.MeshCollisionAPI.Apply(mesh.GetPrim());mc.CreateApproximationAttr('convexHull' if did else 'none')
        pc=PhysxSchema.PhysxCollisionAPI.Apply(mesh.GetPrim());pc.CreateContactOffsetAttr(.001);pc.CreateRestOffsetAttr(0.)
    if a.block_first_door:
        d=data['doors'][0];angle=math.radians(d['closed_yaw_deg']+d['opening_sign']*45.)
        blocker=UsdGeom.Cube.Define(stage,'/World/NegativeControlBlocker');blocker.CreateSizeAttr(1.)
        blocker.AddTranslateOp().Set(Gf.Vec3d(d['hinge_xyz_m'][0]+.55*math.cos(angle),d['hinge_xyz_m'][1]+.55*math.sin(angle),1.))
        blocker.AddScaleOp().Set(Gf.Vec3f(.18,.18,.7));UsdPhysics.CollisionAPI.Apply(blocker.GetPrim())
    stage.GetRootLayer().Export(str(a.out/'articulated_scene.usdc'))
    # Test the durable runtime stage after reopening it, not only the builder's
    # in-memory scene. Joint bindings and shapes must survive serialization.
    omni.usd.get_context().open_stage(str(a.out/'articulated_scene.usdc'))
    app.update();stage=omni.usd.get_context().get_stage()
    drives={d['door_id']:UsdPhysics.DriveAPI(stage.GetPrimAtPath(f'/World/Joints/Door_{i}'),'angular')
            for i,d in enumerate(data['doors'])}
    sim=SimulationContext(physics_dt=1/120,rendering_dt=1/60,stage_units_in_meters=1.,physics_prim_path='/World/Physics',**simulation_options())
    sim.reset();sim.play()
    for _ in range(4):SimulationManager.step()
    import omni.physics.tensors as tensors
    view=tensors.create_simulation_view('numpy',stage_id=omni.usd.get_context().get_stage_id());view.set_subspace_roots('/World')
    body_view=view.create_rigid_body_view('/World/Doors/*')
    names=list(body_view.prim_paths);indices={did:names.index(path) for did,path in bodies.items()}
    dt=1/120;trace=[];phases=[]
    initial_time=SimulationManager.get_simulation_time()
    def measure():
        transforms=body_view.get_transforms().copy();rows={}
        for did,d in doors.items():
            pose=transforms[indices[did]];qx,qy,qz,qw=map(float,pose[3:7])
            yaw=math.degrees(math.atan2(2*(qw*qz+qx*qy),1-2*(qy*qy+qz*qz)))
            angle=((yaw-d['closed_yaw_deg']+180)%360-180)*d['opening_sign']
            rows[did]={'angle_deg':angle,'hinge_error_m':math.dist(pose[:3],d['hinge_xyz_m']),
                       'position':list(map(float,pose[:3])),'quaternion_xyzw':list(map(float,pose[3:7]))}
        return rows
    for cycle in range(2):
        for phase,target,command in [('close',0.,0.),('open',90.,90.),('close',0.,0.),
                                      ('lower_limit',0.,-15.),('upper_limit',90.,105.),('restore_open',90.,90.)]:
            for did,drive in drives.items():drive.GetTargetPositionAttr().Set(command*doors[did]['opening_sign'])
            # Kit must process USD change notices before physics-only stepping.
            app.update()
            samples=[]
            for frame in range(600):
                SimulationManager.step()
                if frame%6==0 or frame==599:
                    value=measure();samples.append(value);trace.append({'cycle':cycle,'phase':phase,'step':frame,'simulation_time':SimulationManager.get_simulation_time(),'target_deg':target,'measured':value})
            final=samples[-1]
            phases.append({'cycle':cycle,'phase':phase,'target_deg':target,'command_deg':command,'doors':{did:{**r,'passed':abs(r['angle_deg']-target)<=2. and r['hinge_error_m']<=.003} for did,r in final.items()}})
            save(a.out/'progress.json',{'phases':phases,'readback':'PhysX rigid body tensor transforms'})
    elapsed_simulation=SimulationManager.get_simulation_time()-initial_time
    sim.stop()
    save(a.out/'trace.json',trace)
    results=[]
    for did in doors:
        rows=[x['measured'][did] for x in trace]
        checks=[p['doors'][did]['passed'] for p in phases]
        bounded=all(math.isfinite(r['angle_deg']) and -2<=r['angle_deg']<=92 and r['hinge_error_m']<=.003 for r in rows)
        results.append({'door_id':did,'passed':all(checks) and bounded,'phases':[{'cycle':p['cycle'],'phase':p['phase'],**p['doors'][did]} for p in phases],
            'observed_angle_range_deg':[min(r['angle_deg'] for r in rows),max(r['angle_deg'] for r in rows)],
            'maximum_hinge_error_m':max(r['hinge_error_m'] for r in rows)})
    report={'schema':'rhg.door_physics_validation.v1','runtime_mode':runtime_mode(),'passed':all(r['passed'] for r in results) and elapsed_simulation>=29.,'door_denominator':len(doors),'doors':results,
        'input_sha256':hashlib.sha256(a.input.read_bytes()).hexdigest(),'source_blend_sha256':data['blend_sha256'],
        'resource_allocation':json.loads(os.environ.get('RHG_RESOURCE_ALLOCATION','null')),
        'readback':'PhysX rigid body tensor transforms; no commanded pose readback','physics_dt_s':dt,
        'cycles':2,'steps':7200,'elapsed_simulation_s':elapsed_simulation,'saved_stage_reopened':True,
        'limit_overdrive_commands_deg':[-15.,105.],'excluded_attachment_colliders':disabled,'simulation':'Isaac Sim PhysX CPU dynamics',
        'direct_joint_actuation':True,'robot_manipulation':False,'negative_control_blocker':a.block_first_door,
        'collision_scope':'actual static source triangles and dynamic leaf convex hull; attachment fitting exclusions recorded'}
    save(a.out/'report.json',report);print(json.dumps(report),flush=True);app.close()
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
