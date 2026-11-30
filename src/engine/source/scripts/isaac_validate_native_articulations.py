"""Automatically cycle every supported native joint and read real PhysX body poses."""
import argparse
import json
import math
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def save(path, value):
    path.write_text(json.dumps(value, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--gpu', type=int, default=0)
    parser.add_argument('--block-first-joint', action='store_true')
    parser.add_argument('--existing-scene', type=Path)
    parser.add_argument('--asset-root', default='/World/Asset')
    parser.add_argument('--floor-plane', action='store_true', help='Include physical floor contact for floor-standing derived cabinets.')
    parser.add_argument('--contact-diagnostics', action='store_true', help='Record body-pair forces without changing physical acceptance.')
    parser.add_argument('--context-contact-details', action='store_true', help='Include scene obstacles and sparse measured contact points for failure diagnosis.')
    parser.add_argument('--operation-order', choices=['simultaneous', 'doors_then_drawers'], default='simultaneous',
                        help='Explicit operating protocol for drawers enclosed behind hinged doors.')
    parser.add_argument('--readback-frames', choices=['authored', 'usd_resolved'], default='authored',
                        help='Resolve joint frames and ancestor rigid bodies with the USD physics frame rules.')
    parser.add_argument('--anchor-frame-mode', choices=['authored_matrix','rigid_pose'], default='authored_matrix')
    parser.add_argument('--drive-wakeup', choices=['source_default','per_step'], default='source_default')
    parser.add_argument('--phase-seconds', type=float, default=5.)
    args = parser.parse_args()
    if args.context_contact_details and not (args.contact_diagnostics and args.existing_scene):
        raise ValueError('Context contact details require an existing scene and contact diagnostics')
    if not math.isfinite(args.phase_seconds) or not 5. <= args.phase_seconds <= 60.:
        raise ValueError('Declared phase duration must be between 5 and 60 seconds')
    phase_steps = round(args.phase_seconds*120)
    args.out.mkdir(parents=True, exist_ok=False)
    from physics_app import make_app, simulation_options, runtime_mode
    app = make_app({'headless': True, 'active_gpu': args.gpu, 'multi_gpu': False}, args.out)
    import omni.usd
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, PhysxSchema
    from isaacsim.core.api import SimulationContext
    from isaacsim.core.simulation_manager import SimulationManager
    from packages.asset_registry.articulation import bind_native, inspect_native, sha256, resolve_joint_frame

    receipt = json.loads((args.bundle / 'receipt.json').read_text())
    native = args.bundle / receipt['runtime_path']
    if sha256(native) != receipt['runtime_sha256']:
        raise ValueError('Prepared native USD changed')
    for name, digest in receipt['resource_sha256'].items():
        target = (args.bundle / name).resolve()
        if not target.is_relative_to(args.bundle.resolve()) or sha256(target) != digest:
            raise ValueError('Prepared native dependency changed: ' + name)
    omni.usd.get_context().new_stage()
    stage = omni.usd.get_context().get_stage()
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    UsdGeom.SetStageUpAxis(stage, 'Z')
    UsdGeom.Xform.Define(stage, '/World')
    stage.SetDefaultPrim(stage.GetPrimAtPath('/World'))
    physics = UsdPhysics.Scene.Define(stage, '/World/Physics')
    physics.CreateGravityDirectionAttr(Gf.Vec3f(0, 0, -1))
    physics.CreateGravityMagnitudeAttr(9.81)
    physx = PhysxSchema.PhysxSceneAPI.Apply(physics.GetPrim())
    physx.CreateEnableGPUDynamicsAttr(False)
    physx.CreateBroadphaseTypeAttr('MBP')
    physx.CreateTimeStepsPerSecondAttr(120)
    placement = Gf.Matrix4d(1.)
    placement.SetRotate(Gf.Rotation(Gf.Vec3d(0, 0, 1), 37.))
    placement.SetTranslateOnly(Gf.Vec3d(1.2, -.5, .0))
    if args.existing_scene:
        omni.usd.get_context().open_stage(str(args.existing_scene))
        app.update()
        stage=omni.usd.get_context().get_stage()
        binding={'instance':args.asset_root,'pipeline_scene':str(args.existing_scene),'llm_calls':0}
    else:
        binding = bind_native(stage, native, args.asset_root, placement, args.anchor_frame_mode)
    if args.floor_plane:
        ground=UsdGeom.Cube.Define(stage,'/World/QualificationGround');ground.CreateSizeAttr(1.)
        ground.AddTranslateOp().Set(Gf.Vec3d(0,0,-.05));ground.AddScaleOp().Set(Gf.Vec3d(1000,1000,.1))
        UsdPhysics.CollisionAPI.Apply(ground.GetPrim())
    source = inspect_native(native)
    configs = []
    for definition in source['joints']:
        if not definition['movable'] or not definition['enabled']:
            continue
        row = dict(definition)
        for key in ('body0', 'body1'):
            row[key] = [str(Sdf.Path(p).ReplacePrefix(Sdf.Path(source['default_prim']), Sdf.Path(args.asset_root))) for p in row[key]]
        row['path'] = str(Sdf.Path(row['path']).ReplacePrefix(Sdf.Path(source['default_prim']), Sdf.Path(args.asset_root)))
        if args.readback_frames == 'usd_resolved':
            row['authored_readback'] = {key: row[key] for key in
                ('body0', 'body1', 'local_pos0', 'local_pos1', 'local_rot0_wxyz', 'local_rot1_wxyz')}
            for side in (0, 1):
                body, position, q = resolve_joint_frame(stage, UsdPhysics.Joint(stage.GetPrimAtPath(row['path'])), side)
                row[f'body{side}'] = [body] if body else []
                row[f'local_pos{side}'] = list(position)
                row[f'local_rot{side}_wxyz'] = [float(q.GetReal()), *map(float, q.GetImaginary())]
        row['linear'] = row['type'] == 'PhysicsPrismaticJoint'
        absolute_tolerance = .005 if row['linear'] else 2.
        row['endpoint_tolerance'] = (min(absolute_tolerance, .1*(row['upper']-row['lower']))
                                     if args.anchor_frame_mode == 'rigid_pose' else absolute_tolerance)
        row['closed'] = min((row['lower'], row['upper']), key=abs)
        row['open'] = max((row['lower'], row['upper']), key=abs)
        if abs(row['closed']) > (0.005 if row['linear'] else 2.):
            raise ValueError('Native limits do not identify a closed zero pose: ' + row['path'])
        drive_name = 'linear' if row['linear'] else 'angular'
        prim = stage.GetPrimAtPath(row['path'])
        drive = UsdPhysics.DriveAPI(prim, drive_name)
        row['drive_added'] = not prim.HasAPI(UsdPhysics.DriveAPI, drive_name)
        if row['drive_added']:
            drive = UsdPhysics.DriveAPI.Apply(prim, drive_name)
            drive.CreateTypeAttr('acceleration')
            drive.CreateStiffnessAttr(10.)
            drive.CreateDampingAttr(10.)
        drive.CreateTargetPositionAttr(row['closed'])
        configs.append(row)
    if not configs:
        raise ValueError('No enabled native movable joints')
    save(args.out / 'readback_frames.json', {'mode': args.readback_frames, 'joints': configs})
    if args.contact_diagnostics:
        for row in configs:
            for path in row['body1']:
                PhysxSchema.PhysxContactReportAPI.Apply(stage.GetPrimAtPath(path)).CreateThresholdAttr(0.)
    anchors={}
    reference_base_paths=[]
    if args.anchor_frame_mode == 'rigid_pose':
        # A free dynamic carcass still has to retain its placed pose. An empty
        # world-fixed/kinematic set must not make free fall pass vacuously.
        driven={p for row in configs for p in row['body1']}
        reference_base_paths=sorted({p for row in configs for p in row['body0']}-driven)
        for path in reference_base_paths:
            anchors[path]=list(UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(path)).ExtractTranslation())
    # Kinematic carcasses are fixed bases too. They need real tensor readback,
    # even when no redundant world-fixed joint is authored for that body.
    for row in configs:
        for path in row['body0']:
            prim=stage.GetPrimAtPath(path)
            body=UsdPhysics.RigidBodyAPI(prim)
            if body and body.GetKinematicEnabledAttr().Get():
                anchors[path]=list(UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation())
    for prim in Usd.PrimRange(stage.GetPrimAtPath(args.asset_root)):
        if prim.IsA(UsdPhysics.FixedJoint):
            fixed=UsdPhysics.FixedJoint(prim)
            if not fixed.GetBody0Rel().GetTargets():
                for path in fixed.GetBody1Rel().GetTargets():
                    anchors[str(path)]=list(UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(path)).ExtractTranslation())
    anchor_rotations = {}
    for path in anchors:
        q = Gf.Transform(UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(path))).GetRotation().GetQuat()
        anchor_rotations[path] = [*map(float,q.GetImaginary()),float(q.GetReal())]
    if args.block_first_joint:
        # Lock the existing physical body as a negative control, without editing
        # the tested joint's limits or drive. The commanded opening must fail.
        row = configs[0]
        body = stage.GetPrimAtPath(row['body1'][0])
        pose = UsdGeom.XformCache().GetLocalToWorldTransform(body)
        lock = UsdPhysics.FixedJoint.Define(stage, '/World/NegativeControlLock')
        lock.CreateBody1Rel().SetTargets([body.GetPath()])
        lock.CreateLocalPos0Attr(Gf.Vec3f(pose.ExtractTranslation()))
        lock.CreateLocalRot0Attr(Gf.Quatf(pose.ExtractRotationQuat()))
    # Flatten the assembled runtime so source references cannot disappear later.
    stage.Flatten().Export(str(args.out / 'scene.usdc'))
    portable=Usd.Stage.Open(str(args.out / 'scene.usdc'))
    for prim in portable.Traverse():
        for attr in prim.GetAttributes():
            value=attr.Get()
            if isinstance(value,Sdf.AssetPath) and value.path:
                resolved=Path(value.resolvedPath or value.path)
                if resolved.is_absolute() and resolved.is_relative_to(args.bundle.resolve()):
                    attr.Set(Sdf.AssetPath(Path(os.path.relpath(resolved,args.out)).as_posix()))
    portable.GetRootLayer().Save()
    omni.usd.get_context().open_stage(str(args.out / 'scene.usdc'))
    app.update()
    stage = omni.usd.get_context().get_stage()
    drives = {row['path']: UsdPhysics.DriveAPI(stage.GetPrimAtPath(row['path']),
              'linear' if row['linear'] else 'angular') for row in configs}
    physics_paths=[str(p.GetPath()) for p in stage.Traverse() if p.IsA(UsdPhysics.Scene)]
    if len(physics_paths)!=1:raise ValueError('Expected exactly one delivered physics scene: '+str(physics_paths))
    sim = SimulationContext(physics_dt=1/120, rendering_dt=1/60, stage_units_in_meters=1., physics_prim_path=physics_paths[0], **simulation_options())
    sim.reset()
    sim.play()
    for _ in range(4):
        SimulationManager.step()
    import omni.physics.tensors as tensors
    view = tensors.create_simulation_view('numpy', stage_id=omni.usd.get_context().get_stage_id())
    view.set_subspace_roots('/World')
    bodies = {p: view.create_rigid_body_view(p) for row in configs for p in row['body0'] + row['body1']}
    bodies.update({p:view.create_rigid_body_view(p) for p in anchors if p not in bodies})
    if any(len(body.prim_paths) != 1 for body in bodies.values()):
        raise ValueError('Native joint body is absent from the running physics scene')
    contact_views = {}
    contact_filters = {}
    context_filters = {}
    body_properties = {}
    sleep_reader = None
    if args.contact_diagnostics:
        from omni.physx import get_physx_simulation_interface
        from pxr import PhysicsSchemaTools
        sleep_reader = get_physx_simulation_interface()
        sleep_stage = omni.usd.get_context().get_stage_id()
        if args.context_contact_details:
            for prim in stage.Traverse():
                path = str(prim.GetPath())
                if prim.HasAPI(UsdPhysics.RigidBodyAPI) or (path.startswith('/World/Static/') and prim.HasAPI(UsdPhysics.CollisionAPI)):
                    attribute = prim.GetAttribute('rhg:sourceObject')
                    context_filters[path] = {'source_object':attribute.Get() if attribute else None}
        for row in configs:
            path = row['body1'][0]
            filters = sorted(set(p for r in configs for p in r['body0'] + r['body1'] if p != path))
            if args.floor_plane:
                filters.append('/World/QualificationGround')
            if args.context_contact_details:
                filters = sorted(set(filters)|set(context_filters)-{path})
            contact_filters[path] = filters
            contact_views[path] = view.create_rigid_contact_view(path, filter_patterns=filters,
                max_contact_data_count=8192 if args.context_contact_details else 0)
            body_properties[path] = {'mass_kg':bodies[path].get_masses().tolist(),
                'center_of_mass_pose':bodies[path].get_coms().tolist(),
                'inertia_at_com_in_body_frame':bodies[path].get_inertias().tolist(),
                'sleep_threshold':PhysxSchema.PhysxRigidBodyAPI(stage.GetPrimAtPath(path)).GetSleepThresholdAttr().Get()}
    contact_trace = []
    def contact_details():
        details = {}
        for path, contacts in contact_views.items():
            forces, points, normals, separations, counts, starts = contacts.get_contact_data(dt=1/120)
            entries = []
            for index, count in enumerate(counts[0]):
                if not count:
                    continue
                first = int(starts[0,index]);last=min(first+int(count),len(forces))
                entries.append({'other':contact_filters[path][index], 'reported_points':int(count),
                    'buffer_truncated':last-first!=int(count), 'forces_n':forces[first:last].tolist(),
                    'points_m':points[first:last].tolist(), 'normals':normals[first:last].tolist(),
                    'separations_m':separations[first:last].tolist()})
            if entries:
                details[path] = entries
        return details
    wake_bodies = None
    if args.drive_wakeup == 'per_step':
        from omni.physx import get_physx_simulation_interface
        from pxr import PhysicsSchemaTools
        wake_bodies = (get_physx_simulation_interface(), omni.usd.get_context().get_stage_id(),
            sorted({PhysicsSchemaTools.sdfPathToInt(p) for row in configs for p in row['body1']}))

    def frame(local_position, local_rotation, body_path):
        q = local_rotation
        local = Gf.Matrix4d(1.)
        local.SetRotate(Gf.Quatd(q[0], Gf.Vec3d(*q[1:])))
        local.SetTranslateOnly(Gf.Vec3d(*local_position))
        if not body_path:
            return local
        pose = bodies[body_path[0]].get_transforms()[0]
        world = Gf.Matrix4d(1.)
        world.SetRotate(Gf.Quatd(float(pose[6]), Gf.Vec3d(*map(float, pose[3:6]))))
        world.SetTranslateOnly(Gf.Vec3d(*map(float, pose[:3])))
        return local * world

    def measure():
        result = {}
        for row in configs:
            a = frame(row['local_pos0'], row['local_rot0_wxyz'], row['body0'])
            b = frame(row['local_pos1'], row['local_rot1_wxyz'], row['body1'])
            relative = b * a.GetInverse()
            translation = relative.ExtractTranslation()
            q = relative.ExtractRotationQuat()
            axis = 'XYZ'.index(row['axis'])
            angle = math.degrees(2 * math.atan2(float(q.GetImaginary()[axis]), float(q.GetReal())))
            angle = (angle + 180) % 360 - 180
            value = float(translation[axis]) if row['linear'] else angle
            residual = math.sqrt(sum(float(translation[k])**2 for k in range(3) if not row['linear'] or k != axis))
            result[row['path']] = {'value': value, 'axis_error_m': residual}
        return result

    def base_rotation_error():
        errors = []
        for path, expected in anchor_rotations.items():
            actual = list(map(float,bodies[path].get_transforms()[0][3:7]))
            if not all(math.isfinite(v) for v in actual):
                return float('inf')
            denominator = math.sqrt(sum(v*v for v in actual)*sum(v*v for v in expected))
            if denominator == 0:
                return float('inf')
            cosine = abs(sum(a*b for a,b in zip(actual,expected)))/denominator
            errors.append(math.degrees(2*math.acos(min(1.,cosine))))
        return max(errors,default=0.)

    trace, phases = [], []
    initial_time = SimulationManager.get_simulation_time()
    for cycle in range(2):
        if args.operation_order == 'simultaneous':
            schedule = [(name, name, configs) for name in
                        ('close', 'open', 'close', 'lower_limit', 'upper_limit', 'restore_closed')]
        else:
            angular = [row for row in configs if not row['linear']]
            linear = [row for row in configs if row['linear']]
            if not angular or not linear:
                raise ValueError('Ordered enclosed-drawer protocol requires both angular and linear joints')
            schedule = [('initial_close', 'close', configs), ('doors_open', 'open', angular),
                        ('drawers_open', 'open', linear), ('drawers_close', 'close', linear),
                        ('doors_close', 'close', angular), ('doors_clearance_open', 'open', angular),
                        ('drawers_lower_limit', 'lower_limit', linear), ('drawers_upper_limit', 'upper_limit', linear),
                        ('drawers_restore_closed', 'restore_closed', linear),
                        ('doors_lower_limit', 'lower_limit', angular), ('doors_upper_limit', 'upper_limit', angular),
                        ('doors_restore_closed', 'restore_closed', angular)]
        targets = {row['path']: row['closed'] for row in configs}
        for phase, action, active in schedule:
            # Untouched members hold their last target. Their measured state is
            # still checked, so enclosing doors cannot silently close on drawers.
            for row in active:
                if action == 'open': target = row['open']
                elif action == 'lower_limit': target = row['lower']
                elif action == 'upper_limit': target = row['upper']
                else: target = row['closed']
                margin = (row['upper'] - row['lower']) / 6
                command = target + (-margin if action == 'lower_limit' else margin if action == 'upper_limit' else 0)
                drives[row['path']].GetTargetPositionAttr().Set(command)
                targets[row['path']] = target
            app.update()
            for step in range(phase_steps):
                if wake_bodies:
                    interface, stage_id, paths = wake_bodies
                    for path in paths:
                        interface.wake_up(stage_id, path)
                SimulationManager.step()
                if step % 12 == 0 or step == phase_steps-1:
                    if contact_views:
                        contact_trace.append({'cycle':cycle, 'phase':phase, 'step':step,
                            'force_vectors_n':{p:c.get_contact_force_matrix(dt=1/120).tolist()
                                               for p,c in contact_views.items()},
                            'sleeping':{p:bool(sleep_reader.is_sleeping(sleep_stage, PhysicsSchemaTools.sdfPathToInt(p)))
                                        for p in contact_views},
                            'velocities':{p:bodies[p].get_velocities().tolist() for p in contact_views}})
                        if args.context_contact_details:
                            contact_trace[-1]['contact_points'] = contact_details()
                    trace.append({'cycle': cycle, 'phase': phase,
                        'time_s': SimulationManager.get_simulation_time(), 'joints': measure(),
                        'bodies':{p:list(map(float,body.get_transforms()[0])) for p,body in bodies.items()},
                        'base_rotation_error_deg':base_rotation_error(),
                        'base_error_m':max((math.dist(bodies[p].get_transforms()[0][:3], xyz) for p,xyz in anchors.items()),default=0.)})
            checks = {row['path']: {**trace[-1]['joints'][row['path']], 'target': targets[row['path']],
                'passed': abs(trace[-1]['joints'][row['path']]['value']-targets[row['path']]) <= row['endpoint_tolerance']
                    and trace[-1]['joints'][row['path']]['axis_error_m'] <= .003} for row in configs}
            phases.append({'cycle': cycle, 'phase': phase, 'joints': checks})
            save(args.out / 'progress.json', phases)
    elapsed = SimulationManager.get_simulation_time() - initial_time
    sim.stop()
    results = []
    for row in configs:
        values = [t['joints'][row['path']] for t in trace]
        tol = row['endpoint_tolerance']
        bounded = all(math.isfinite(v['value']) and row['lower']-tol <= v['value'] <= row['upper']+tol and v['axis_error_m'] <= .003 for v in values)
        observed_span = max(v['value'] for v in values)-min(v['value'] for v in values)
        span_covered = args.anchor_frame_mode != 'rigid_pose' or observed_span >= .8*(row['upper']-row['lower'])
        results.append({'path': row['path'], 'type': row['type'], 'limits': [row['lower'], row['upper']],
            'passed': bounded and span_covered and all(p['joints'][row['path']]['passed'] for p in phases),
            'endpoint_tolerance':tol, 'observed_span':observed_span, 'span_coverage_passed':span_covered,
            'range': [min(v['value'] for v in values), max(v['value'] for v in values)],
            'max_axis_error_m': max(v['axis_error_m'] for v in values), 'drive_added': row['drive_added']})
    save(args.out / 'trace.json', trace)
    if args.contact_diagnostics:
        save(args.out / 'contact_diagnostics.json', {'acceptance_unchanged':True,
            'body_filters':contact_filters, 'context_objects':context_filters,
            'body_properties':body_properties, 'trace':contact_trace})
    max_base_error=max(t['base_error_m'] for t in trace)
    max_base_rotation=max(t['base_rotation_error_deg'] for t in trace)
    report = {'schema': 'rhg.native_articulation_physics.v1', 'floor_contact_included':args.floor_plane, 'passed': all(r['passed'] for r in results) and elapsed >= len(phases)*phase_steps/120-.01 and max_base_error<=.003 and (args.anchor_frame_mode!='rigid_pose' or max_base_rotation<=.1),
        'maximum_base_error_m':max_base_error,
        'maximum_base_rotation_error_deg':max_base_rotation,
        'observed_base_paths':sorted(anchors),
        'reference_base_paths':reference_base_paths,
        'endpoint_tolerance_policy':('absolute_capped_at_ten_percent_with_eighty_percent_span'
                                     if args.anchor_frame_mode=='rigid_pose' else 'legacy_absolute'),
        'anchor_frame_mode':args.anchor_frame_mode,
        'drive_wakeup':args.drive_wakeup,
        'phase_seconds':phase_steps/120,
        'prepared_sleep_attributes_unchanged':True,
        'base_rotation_acceptance_deg':.1 if args.anchor_frame_mode=='rigid_pose' else None,
        'source_sha256': receipt['source_sha256'], 'runtime_sha256': receipt['runtime_sha256'],
        'context_scene_sha256':sha256(args.existing_scene) if args.existing_scene else None,
        'joint_denominator': len(configs), 'joints': results, 'phases': phases, 'cycles': 2,
        'operation_order': args.operation_order,
        'readback_frame_mode': args.readback_frames,
        'readback_implementation': 'direct_schema_OpenUSD25.11_joint_frame_rules' if args.readback_frames=='usd_resolved' else 'authored_local_frames',
        'runtime_mode': runtime_mode(),
        'resource_allocation':json.loads(os.environ.get('RHG_RESOURCE_ALLOCATION','null')),
        'elapsed_simulation_s': elapsed, 'saved_stage_reopened': True, 'binding': binding,
        'readback': 'PhysX rigid body tensors projected into original joint frames',
        'native_limits_preserved': True, 'native_colliders_preserved': True, 'robot_manipulation': False,
        'scope':'joint motion and fixed-base placement only; collision-shape quality requires separate qualification',
        'negative_control': args.block_first_joint, 'llm_calls': 0,
        'evidence_sha256': {name: sha256(args.out / name) for name in ('scene.usdc', 'trace.json', 'readback_frames.json')}}
    if args.contact_diagnostics:
        report['evidence_sha256']['contact_diagnostics.json'] = sha256(args.out / 'contact_diagnostics.json')
    save(args.out / 'report.json', report)
    print(json.dumps({k: report[k] for k in ('passed', 'joint_denominator', 'joints', 'elapsed_simulation_s')}), flush=True)
    app.close()
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
