"""Search native fixed-waist pose IK without changing scene/object geometry."""
import argparse
import json
import math
from pathlib import Path
import sys
import numpy as np

from .preflight import NativeReachPreflight, to_pelvis, sha256
from .grasp_geometry import wrist_target, pose_errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('sdk-root', 'urdf', 'task', 'out'):
        parser.add_argument('--'+key,required=True,type=Path)
    parser.add_argument('--place-height',type=float,default=.75)
    parser.add_argument('--composition',type=Path)
    parser.add_argument('--endpoint',choices=['pick','place'])
    args = parser.parse_args()
    if args.out.exists(): raise ValueError('Output must be new')
    sys.path.insert(0,str(args.sdk_root))
    from isaaclab_arena_g1.g1_whole_body_controller.wbc_policy.g1_wbc_upperbody_ik.g1_wbc_upperbody_controller import G1WBCUpperbodyController
    task = json.loads(args.task.read_text())
    runs=[]
    for endpoint in ('pick','place'):
        if args.endpoint and endpoint!=args.endpoint: continue
        item=task[endpoint]
        height=.75 if endpoint=='pick' else args.place_height
        hand_yaw=0. if endpoint=='pick' else math.pi/2
        approach_points=[(item['approach_pose']['x_m'],item['approach_pose']['y_m'])]
        if args.composition:
            from .approaches import candidates
            approach_points=candidates(json.loads(args.composition.read_text()),item)[:12]
        for approach_xy in approach_points:
          if args.composition:
            item=dict(item,approach_pose=dict(x_m=approach_xy[0],y_m=approach_xy[1],yaw_deg=0.))
            hand_yaw=math.atan2(item['position_xyz_m'][1]-approach_xy[1],item['position_xyz_m'][0]-approach_xy[0])
          for side in ('left','right'):
            native=NativeReachPreflight.from_sdk(args.urdf,args.sdk_root,side)
            for offset in ((.20,) if args.composition else (.18,.20,.22)):
                hand_offset=[offset,-.025 if side=='left' else .025,0.]
                wrist_world, world_rotation=wrist_target(item['position_xyz_m'],hand_yaw,hand_offset)
                for yaw_offset in range(-90,91,15):
                    approach=dict(item['approach_pose'])
                    direction=math.atan2(wrist_world[1]-approach['y_m'],wrist_world[0]-approach['x_m'])
                    yaw=direction+math.radians(yaw_offset)
                    approach['yaw_deg']=math.degrees(yaw)
                    geometry=native.geometry(wrist_world,approach,height)
                    row=dict(endpoint=endpoint,side=side,approach_pose=approach,
                        wrist_to_object_xyz_m=hand_offset,hand_yaw_rad=hand_yaw,
                        wrist_world_xyz_m=wrist_world,geometry=geometry,
                        physical_grasp_qualified=False)
                    if geometry['inside_outer_bound']:
                        controller=G1WBCUpperbodyController(native.robot,body_active_joint_groups=['arms'])
                        target=np.eye(4)
                        c,s=math.cos(yaw),math.sin(yaw)
                        target[:3,:3]=np.array([[c,s,0],[-s,c,0],[0,0,1]])@world_rotation
                        target[:3,3]=to_pelvis(wrist_world,approach,height)
                        for step in range(250):
                            q=controller.inverse_kinematics({native.frame:target},0,0)
                            native.robot.cache_forward_kinematics(q,auto_clip=False)
                            actual=native.robot.frame_placement(native.frame).homogeneous
                            errors=pose_errors(actual,target)
                            if errors['passed']: break
                        row.update(errors=errors,q=q.tolist(),joint_names=native.robot.joint_names,
                                   target_matrix=target.tolist(),actual_matrix=actual.tolist(),iterations=step+1)
                        print(json.dumps({k:row[k] for k in ('endpoint','side','approach_pose','wrist_to_object_xyz_m','errors')}),flush=True)
                    runs.append(row)
        args.out.write_text(json.dumps(dict(task_sha256=sha256(args.task),urdf_sha256=sha256(args.urdf),
            schema='rhg.native-grasp-candidate-search.v1',runs=runs,whole_task_acceptance=False),indent=2))


if __name__=='__main__': main()
