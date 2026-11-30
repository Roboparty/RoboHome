"""Replay measured torso perturbations around native pickup candidates."""
import argparse
import gzip
import json
import math
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from .preflight import NativeReachPreflight,sha256
from .solver_profile import arm_solver
from .grasp_geometry import pose_errors,wrist_target
from .mesh_clearance import ArmClearance
from ..native.arm_control import nominal_torso_target


def root_pose(base):
    value=np.eye(4)
    value[:3,:3]=Rotation.from_euler('z',base['yaw_deg'],degrees=True).as_matrix()
    value[:3,3]=[base['x_m'],base['y_m'],.75]
    return value


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('sdk-root','urdf','search','attempt','meshes','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    if args.out.exists(): raise ValueError('Output must be new')
    old=json.loads((args.attempt/'source_grasp_plan.json').read_text())
    protocol=json.loads((args.attempt/'physical_protocol.json').read_text())
    rows=[json.loads(line) for line in (args.attempt/'trajectory.jsonl').read_text().splitlines()]
    rows=[r for r in rows if r['phase']=='descend'][-200::10]
    if len(rows)!=20: raise ValueError('Expected measured four-second descent envelope')
    native=NativeReachPreflight.from_sdk(args.urdf,args.sdk_root)
    with gzip.open(args.meshes,'rt') as stream: clear=ArmClearance(native.robot,args.urdf,json.load(stream))
    candidates=[old['pick']]+[r for r in json.loads(args.search.read_text())['runs']
                             if r.get('static_arm_clearance',{}).get('passed')]
    nominal_torso=np.asarray(protocol['nominal_torso_matrix'])
    previous=root_pose(old['pick']['approach_pose'])
    results=[]
    report=dict(scope='measured_torso_replay_endpoint_envelope_not_physical_execution',
                position_margin_threshold_m=.002,rotation_margin_threshold_rad=.04,
                source_trace_sha256=sha256(args.attempt/'trajectory.jsonl'),search_sha256=sha256(args.search),
                source_sha256=sha256(Path(__file__)),runs=results,whole_task_acceptance=False)
    for candidate in candidates:
        base=root_pose(candidate['approach_pose'])
        desired=np.eye(4)
        desired[:3,3],desired[:3,:3]=wrist_target(old['pick_position_xyz_m'],candidate['hand_yaw_rad'],candidate['wrist_to_object_xyz_m'])
        observations=[]
        for row in rows:
            actual_torso=base@np.linalg.inv(previous)@np.asarray(row['pre_step_torso_world_matrix'])
            target=nominal_torso_target(nominal_torso,actual_torso,desired)
            solver=arm_solver(native.robot)
            solver.body_ik_solver.configuration.q=solver.body.full_to_reduced_configuration(np.asarray(candidate['q']))
            solver.body_ik_solver.configuration.update()
            for iteration in range(60):
                q=solver.inverse_kinematics({native.frame:target},0,0)
                native.robot.cache_forward_kinematics(q,auto_clip=False)
                errors=pose_errors(native.robot.frame_placement(native.frame).homogeneous,target)
                if errors['position_error_m']<=.002 and errors['rotation_error_rad']<=.04: break
            collision=clear.screen(q,actual_torso@np.linalg.inv(nominal_torso))
            observations.append(dict(time_s=row['time_s'],errors=errors,clearance=collision,
                                     q=q.tolist(),torso_world_matrix=actual_torso.tolist()))
        passed=all(r['errors']['position_error_m']<=.002 and r['errors']['rotation_error_rad']<=.04
                   and r['clearance']['passed'] for r in observations)
        results.append(dict(candidate=candidate,passed=passed,observations=observations))
        args.out.write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(dict(base=candidate['approach_pose'],passed=passed,
            max_position_error_m=max(r['errors']['position_error_m'] for r in observations),
            minimum_clearance_m=min(r['clearance']['minimum_distance_m'] for r in observations))),flush=True)


if __name__=='__main__': main()
