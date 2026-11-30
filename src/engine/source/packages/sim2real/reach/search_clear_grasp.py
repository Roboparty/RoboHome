"""Find native pose-IK candidates with full-arm static mesh clearance."""
import argparse
import gzip
import json
import math
from itertools import product
from pathlib import Path
import sys
import numpy as np
from scipy.spatial.transform import Rotation
from .preflight import NativeReachPreflight
from .grasp_geometry import pose_errors,wrist_target
from .mesh_clearance import ArmClearance


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('sdk-root','urdf','plan','meshes','out'): parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--composition',type=Path)
    parser.add_argument('--offset-y',type=float,default=-.025)
    parser.add_argument('--offset-z',type=float,default=0.)
    parser.add_argument('--offset-xs',type=float,nargs='+',default=[.20,.18,.16])
    parser.add_argument('--base-x-shifts',type=float,nargs='+',default=[0.])
    parser.add_argument('--base-y-shifts',type=float,nargs='+')
    parser.add_argument('--base-yaws',type=float,nargs='+',default=[-95,-80,-65,-110,-125])
    parser.add_argument('--hand-yaws',type=float,nargs='+',default=[30,45,60,-30,-45,-60,0])
    args=parser.parse_args()
    if args.out.exists(): raise ValueError('Output must be new')
    sys.path.insert(0,str(args.sdk_root))
    from isaaclab_arena_g1.g1_whole_body_controller.wbc_policy.g1_wbc_upperbody_ik.g1_wbc_upperbody_controller import G1WBCUpperbodyController
    plan=json.loads(args.plan.read_text());native=NativeReachPreflight.from_sdk(args.urdf,args.sdk_root)
    with gzip.open(args.meshes,'rt') as stream: payload=json.load(stream)
    clearance=ArmClearance(native.robot,args.urdf,payload)
    runs=[];skipped_free=0;skipped_bound=0
    def save():
        args.out.write_text(json.dumps(dict(runs=runs,whole_task_acceptance=False,
            skipped_not_free=skipped_free,skipped_native_bound=skipped_bound,
            search_parameters={k:v for k,v in vars(args).items() if not isinstance(v,Path)}),indent=2)+'\n')
    save()
    if args.composition:
        from .approaches import free_space
        from shapely.geometry import Point
        free=free_space(json.loads(args.composition.read_text()))
    shifts=args.base_y_shifts if args.base_y_shifts is not None else ((-.25,-.15,-.35,0.) if args.composition else (0.,))
    for base_x_shift,base_y_shift,hand_degrees,offset,base_degrees in product(
            args.base_x_shifts,shifts,args.hand_yaws,args.offset_xs,args.base_yaws):
        approach=dict(plan['pick']['approach_pose'],yaw_deg=base_degrees)
        approach['x_m']+=base_x_shift
        approach['y_m']+=base_y_shift
        if args.composition and not free.contains(Point(approach['x_m'],approach['y_m'])):
            skipped_free+=1;continue
        world=np.eye(4);world[:3,:3]=Rotation.from_euler('z',math.radians(base_degrees)).as_matrix()
        world[:3,3]=[approach['x_m'],approach['y_m'],.75]
        hand_offset=[offset,args.offset_y,args.offset_z]
        wrist,rotation=wrist_target(plan['pick_position_xyz_m'],math.radians(hand_degrees),hand_offset)
        geometry=native.geometry(wrist,approach,.75)
        if not geometry['inside_outer_bound']:
            skipped_bound+=1;continue
        target=np.eye(4);target[:3,3]=wrist;target[:3,:3]=rotation;target=np.linalg.inv(world)@target
        from .solver_profile import arm_solver
        solver=arm_solver(native.robot)
        for iteration in range(180):
            q=solver.inverse_kinematics({native.frame:target},0,0)
            native.robot.cache_forward_kinematics(q,auto_clip=False)
            actual=native.robot.frame_placement(native.frame).homogeneous
            errors=pose_errors(actual,target)
            if errors['passed']: break
        row=dict(endpoint='pick',side='left',approach_pose=approach,hand_yaw_rad=math.radians(hand_degrees),
                 wrist_to_object_xyz_m=hand_offset,geometry=geometry,errors=errors,
                 q=q.tolist(),joint_names=native.robot.joint_names,target_matrix=target.tolist(),
                 actual_matrix=actual.tolist(),physical_grasp_qualified=False)
        if errors['passed']: row['static_arm_clearance']=clearance.screen(q,world)
        runs.append(row)
        print(json.dumps({k:row.get(k) for k in ('hand_yaw_rad','wrist_to_object_xyz_m','approach_pose','errors','static_arm_clearance')}),flush=True)
        save()
    save()


if __name__=='__main__': main()
