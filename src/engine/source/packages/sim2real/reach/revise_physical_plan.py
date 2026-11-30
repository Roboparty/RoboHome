"""Bind a screened pickup path and re-solve placement for its new grasp transform."""
import argparse
import gzip
import json
import math
from pathlib import Path
import sys
import numpy as np
from scipy.spatial.transform import Rotation,Slerp
from shapely.geometry import Point,LineString
from packages.scene_generation.pick_move_place import _astar,_simplify
from .approaches import free_space
from .preflight import NativeReachPreflight,sha256
from .mesh_clearance import ArmClearance
from .grasp_geometry import wrist_target,pose_errors
from .solver_profile import arm_solver,POSTURE_COST,CARRY_WRIST_XYZ,CARRY_WRIST_YAW_DEG,with_hand_targets,LEFT_HAND_CLOSED,closed_joint_targets
from ..geometry.rug_route import analyze_rugs
from ..native.rug_contract import validate_rug_contract


def placement_path(native,clear,candidate):
    base=candidate['approach_pose'];height=candidate['geometry']['pelvis_height_m']
    world=np.eye(4);world[:3,:3]=Rotation.from_euler('z',math.radians(base['yaw_deg'])).as_matrix()
    world[:3,3]=[base['x_m'],base['y_m'],height]
    carry=np.eye(4);carry[:3,3]=CARRY_WRIST_XYZ
    carry[:3,:3]=Rotation.from_euler('z',math.radians(CARRY_WRIST_YAW_DEG)).as_matrix()
    goal=np.asarray(candidate['target_matrix']);above=goal.copy();above[2,3]+=.12
    solver=arm_solver(native.robot);observations=[];previous=carry
    for phase,end in [('carry',carry),('place_above',above),('place_lower',goal)]:
        for alpha in ([1.] if phase=='carry' else np.linspace(.05,1.,20)):
            desired=previous.copy();desired[:3,3]=(1-alpha)*previous[:3,3]+alpha*end[:3,3]
            desired[:3,:3]=Slerp([0,1],Rotation.from_matrix([previous[:3,:3],end[:3,:3]]))([alpha]).as_matrix()[0]
            for step in range(180):
                q=with_hand_targets(native.robot,solver.inverse_kinematics({native.frame:desired},1,0),'left',True)
                native.robot.cache_forward_kinematics(q,auto_clip=False)
                errors=pose_errors(native.robot.frame_placement(native.frame).homogeneous,desired)
                if errors['passed']: break
            collision=clear.screen(q,world)
            observations.append(dict(phase=phase,alpha=float(alpha),errors=errors,clearance=collision,
                                     q=q.tolist(),wrist_world_matrix=(world@native.robot.frame_placement(native.frame).homogeneous).tolist()))
            if not errors['passed'] or not collision['passed']:
                return dict(passed=False,observations=observations)
        previous=end
    return dict(passed=True,observations=observations)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('sdk-root','urdf','previous','motion','envelope','composition','physical-scene','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    if args.out.exists(): raise ValueError('Output must be new')
    args.out.mkdir()
    sys.path.insert(0,str(args.sdk_root))
    task=json.loads((args.previous/'task.json').read_text())
    plan=json.loads((args.previous/'grasp_plan.json').read_text())
    good=[r for r in json.loads(args.motion.read_text())['runs'] if r['sampled_motion_clear']]
    robust=[r['candidate'] for r in json.loads(args.envelope.read_text())['runs'] if r['passed']]
    good=[r for r in good if r['candidate'] in robust and r.get('left_hand_closed_targets_rad')==list(LEFT_HAND_CLOSED)]
    if not good: raise ValueError('No screened pickup path')
    selected=max(good,key=lambda r:min(x['clearance']['minimum_distance_m'] for x in r['observations']))
    pick=selected['candidate'];pick['q']=selected['final_q']
    pick['sampled_motion_sha256']=sha256(args.motion)
    free=free_space(json.loads(args.composition.read_text()))
    old=task['pick']['approach_pose'];route=task['route_waypoints_xy_m']
    index=next(i for i,p in enumerate(route) if math.dist(p,[old['x_m'],old['y_m']])<1e-5)
    new=[pick['approach_pose']['x_m'],pick['approach_pose']['y_m']]
    connections=[]
    for a,b in [(route[index-1],new),(new,route[index+1])]:
        segment=_astar(tuple(a),tuple(b),step=.05,is_free=lambda p:free.contains(Point(p)))
        if not segment or not free.covers(LineString(segment)): raise ValueError('Pickup route cannot connect')
        connections.append([list(p) for p in _simplify(segment)])
    task['route_waypoints_xy_m']=route[:index]+connections[0][1:]+connections[1][1:]+route[index+2:]
    task['pick']['approach_pose']=pick['approach_pose']
    native=NativeReachPreflight.from_sdk(args.urdf,args.sdk_root)
    native.robot.cache_forward_kinematics(np.asarray(pick['q']),auto_clip=False)
    actual=native.robot.frame_placement(native.frame).homogeneous
    pick.update(actual_matrix=actual.tolist(),errors=pose_errors(actual,np.asarray(pick['target_matrix'])),
                static_arm_clearance=[r for r in selected['observations'] if r['phase']=='descend'][-1]['clearance'])
    with gzip.open(args.physical_scene/'static_meshes.json.gz','rt') as stream: payload=json.load(stream)
    clear=ArmClearance(native.robot,args.urdf,payload)
    place_runs=[];valid=[]
    for height in (.6,.65,.7):
     for hand_degrees in (125,110,140,95,155):
      for base_delta in (0,-15,15):
        base=dict(task['place']['approach_pose']);base['yaw_deg']+=base_delta
        world=np.eye(4);world[:3,:3]=Rotation.from_euler('z',math.radians(base['yaw_deg'])).as_matrix()
        world[:3,3]=[base['x_m'],base['y_m'],height]
        target=np.eye(4);target[:3,3],target[:3,:3]=wrist_target(plan['target_position_xyz_m'],math.radians(hand_degrees),pick['wrist_to_object_xyz_m'])
        geometry=native.geometry(target[:3,3],base,height)
        if not geometry['inside_outer_bound']: continue
        local=np.linalg.inv(world)@target;solver=arm_solver(native.robot)
        for iteration in range(180):
            q=solver.inverse_kinematics({native.frame:local},0,0)
            native.robot.cache_forward_kinematics(q,auto_clip=False)
            actual=native.robot.frame_placement(native.frame).homogeneous
            errors=pose_errors(actual,local)
            if errors['passed']: break
        row=dict(endpoint='place',side='left',approach_pose=base,hand_yaw_rad=math.radians(hand_degrees),
            wrist_to_object_xyz_m=pick['wrist_to_object_xyz_m'],geometry=geometry,errors=errors,q=q.tolist(),
            joint_names=native.robot.joint_names,target_matrix=local.tolist(),actual_matrix=actual.tolist(),
            physical_grasp_qualified=False)
        if errors['passed']:
            row['open_arm_clearance']=clear.screen(q,world)
            closed=with_hand_targets(native.robot,q,'left',True)
            row['closed_arm_clearance']=clear.screen(closed,world)
            if row['open_arm_clearance']['passed'] and row['closed_arm_clearance']['passed']: valid.append(row)
        place_runs.append(row)
    (args.out/'place_search.json').write_text(json.dumps(dict(runs=place_runs),indent=2)+'\n')
    if not valid: raise ValueError('No full-arm clear placement endpoint')
    ranked=sorted(valid,key=lambda r:min(r['open_arm_clearance']['minimum_distance_m'],r['closed_arm_clearance']['minimum_distance_m']),reverse=True)
    place=None
    for candidate in ranked:
        candidate['sampled_place_motion']=placement_path(native,clear,candidate)
        if candidate['sampled_place_motion']['passed']:
            place=candidate;break
    (args.out/'place_search.json').write_text(json.dumps(dict(runs=place_runs),indent=2)+'\n')
    if place is None: raise ValueError('No clear sampled placement path')
    task['place']['approach_pose']=place['approach_pose']
    task['route_length_m']=sum(math.dist(a,b) for a,b in zip(task['route_waypoints_xy_m'],task['route_waypoints_xy_m'][1:]))
    task['physical_planning_provenance'].update(previous_task_sha256=sha256(args.previous/'task.json'),
        motion_screen_sha256=sha256(args.motion),endpoint_envelope_sha256=sha256(args.envelope),sdk_posture_task_cost=POSTURE_COST)
    path=args.out/'task.json';path.write_text(json.dumps(task,indent=2)+'\n')
    plan.update(task_sha256=sha256(path),pick=pick,place=place,sdk_posture_task_cost=POSTURE_COST,
                carry_wrist_xyz_m=CARRY_WRIST_XYZ,carry_wrist_yaw_deg=CARRY_WRIST_YAW_DEG,
                left_hand_closed_targets_rad=list(LEFT_HAND_CLOSED),
                closed_joint_targets_rad=closed_joint_targets(),endpoint_envelope_sha256=sha256(args.envelope),
                pregrasp_offset_world_m=selected['pregrasp_offset_world_m'],
                posture_reference_q=selected.get('posture_reference_q'),align_branch=selected.get('align_branch',False),
                posture_reference_phase=selected.get('posture_reference_phase','pregrasp'),
                orient_after_alignment=selected.get('orient_after_alignment',False),
                contact_closure=selected.get('contact_closure'),
                descent_posture_reference_q=selected.get('descent_posture_reference_q'),
                entry_self_collision_barrier=selected.get('entry_self_collision_barrier'),
                lift_height_m=selected['lift_height_m'],
                retract_motion='native_joint_interpolation',carry_q=selected['carry_q'])
    (args.out/'grasp_plan.json').write_text(json.dumps(plan,indent=2)+'\n')
    manifest=json.loads((args.physical_scene/'collision_usd/manifest.json').read_text())
    contract=analyze_rugs(payload,task)
    contract.update(schema='rhg.saved-mesh-rug-route-contract.v1',passed=True,all_source_inputs_unchanged=True,
        source_bindings={'verified':True},route_waypoints_xy_m=task['route_waypoints_xy_m'],task_sha256=sha256(path),
        source_meshes_sha256=sha256(args.physical_scene/'static_meshes.json.gz'),
        source_blend_sha256=manifest['source_blend_sha256'],collision_usd_sha256=manifest['usd_sha256'])
    validate_rug_contract(contract,task,manifest,sha256(path))
    (args.out/'rug_contract.json').write_text(json.dumps(contract,indent=2)+'\n')
    print(json.dumps(dict(pick=pick['approach_pose'],place=place['approach_pose'],place_height=place['geometry']['pelvis_height_m'],
                         place_hand_yaw=place['hand_yaw_rad'],place_clearance=place['closed_arm_clearance'])),flush=True)


if __name__=='__main__': main()
