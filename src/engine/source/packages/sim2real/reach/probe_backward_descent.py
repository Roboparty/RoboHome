"""Diagnostic backward native IK continuation from screened pickup endpoints."""
import argparse
import gzip
import json
from pathlib import Path
import numpy as np
from .preflight import NativeReachPreflight,sha256
from .screen_endpoint_envelope import root_pose
from .solver_profile import arm_solver
from .grasp_geometry import wrist_target,pose_errors
from .mesh_clearance import ArmClearance


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('sdk-root','urdf','plan','envelope','meshes','out'): p.add_argument('--'+key,type=Path,required=True)
    args=p.parse_args()
    if args.out.exists(): raise ValueError('Output must be new')
    native=NativeReachPreflight.from_sdk(args.urdf,args.sdk_root)
    with gzip.open(args.meshes,'rt') as stream: clear=ArmClearance(native.robot,args.urdf,json.load(stream))
    plan=json.loads(args.plan.read_text());results=[]
    for row in json.loads(args.envelope.read_text())['runs']:
        if not row['passed']: continue
        c=row['candidate'];root=root_pose(c['approach_pose'])
        end=np.eye(4);end[:3,3],end[:3,:3]=wrist_target(plan['pick_position_xyz_m'],c['hand_yaw_rad'],c['wrist_to_object_xyz_m'])
        for offset in ([0,0,.1],[-.05,0,.1],[-.05,-.05,.1]):
            solver=arm_solver(native.robot)
            solver.body_ik_solver.configuration.q=solver.body.full_to_reduced_configuration(np.asarray(c['q']))
            solver.body_ik_solver.configuration.update()
            solver.body_ik_solver.tasks['posture'].set_target_from_configuration(solver.body_ik_solver.configuration)
            observations=[]
            for alpha in np.linspace(0,1,21):
                desired=end.copy();desired[:3,3]+=alpha*np.asarray(offset)
                local=np.linalg.inv(root)@desired
                for iteration in range(100):
                    q=solver.inverse_kinematics({native.frame:local},0,0)
                    native.robot.cache_forward_kinematics(q,auto_clip=False)
                    errors=pose_errors(native.robot.frame_placement(native.frame).homogeneous,local)
                    if errors['position_error_m']<.002 and errors['rotation_error_rad']<.04: break
                collision=clear.screen(q,root)
                observations.append(dict(alpha=float(alpha),q=q.tolist(),errors=errors,clearance=collision))
                if not errors['passed'] or not collision['passed']: break
            passed=len(observations)==21 and all(r['errors']['passed'] and r['clearance']['passed'] for r in observations)
            results.append(dict(candidate=c,pregrasp_offset_world_m=offset,passed=passed,observations=observations))
            args.out.write_text(json.dumps(dict(scope='backward_ik_branch_diagnostic_not_execution',
                envelope_sha256=sha256(args.envelope),runs=results),indent=2)+'\n')
            print(json.dumps(dict(base=c['approach_pose'],offset=offset,passed=passed,last=observations[-1])),flush=True)


if __name__=='__main__': main()
