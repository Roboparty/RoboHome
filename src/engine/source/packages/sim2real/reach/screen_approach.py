"""Sample the staged SDK arm motion against native URDF/scene collision meshes."""
import argparse
import gzip
import json
import math
from pathlib import Path
import sys
import numpy as np
from scipy.spatial.transform import Rotation,Slerp
from .preflight import NativeReachPreflight
from .mesh_clearance import ArmClearance
from .grasp_geometry import wrist_target,pose_errors
from ..native.approach_motion import raised_wrist
from ..native.joint_motion import joint_path
from .solver_profile import arm_solver,CARRY_WRIST_XYZ,CARRY_WRIST_YAW_DEG,with_hand_targets,LEFT_HAND_CLOSED
from ..native.contact_closure import closure_goal,CLOSURE_PROFILE


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('sdk-root','urdf','plan','meshes','search','out'): parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--envelope',type=Path)
    parser.add_argument('--posture-reference',type=Path)
    parser.add_argument('--align-branch',action='store_true')
    parser.add_argument('--delay-posture-reference',action='store_true')
    parser.add_argument('--entry-self-barrier',action='store_true')
    parser.add_argument('--lift-height',type=float,default=.12)
    parser.add_argument('--pregrasp-offset',type=float,nargs=3,default=[-.05,0,.10])
    args=parser.parse_args()
    if args.entry_self_barrier and not (args.align_branch and args.delay_posture_reference):
        raise ValueError('Collision-constrained entry requires explicit screened branch alignment')
    if args.out.exists(): raise ValueError('Output must be new')
    sys.path.insert(0,str(args.sdk_root))
    from isaaclab_arena_g1.g1_whole_body_controller.wbc_policy.g1_wbc_upperbody_ik.g1_wbc_upperbody_controller import G1WBCUpperbodyController
    native=NativeReachPreflight.from_sdk(args.urdf,args.sdk_root)
    with gzip.open(args.meshes,'rt') as stream: payload=json.load(stream)
    clearance=ArmClearance(native.robot,args.urdf,payload)
    plan=json.loads(args.plan.read_text())
    candidates=[r for r in json.loads(args.search.read_text())['runs'] if r.get('static_arm_clearance',{}).get('passed')]
    if args.envelope:
        robust=[r['candidate'] for r in json.loads(args.envelope.read_text())['runs'] if r['passed']]
        candidates=[r for r in candidates if r in robust]
    results=[]
    for candidate in candidates:
        posture_q=None
        if args.posture_reference:
            references=[r for r in json.loads(args.posture_reference.read_text())['runs'] if r['passed']
                and r['candidate']==candidate and r['pregrasp_offset_world_m']==args.pregrasp_offset]
            if not references: continue
            posture_q=np.asarray(references[0]['observations'][-1]['q'])
        base=candidate['approach_pose'];root=np.eye(4)
        root[:3,:3]=Rotation.from_euler('z',math.radians(base['yaw_deg'])).as_matrix()
        root[:3,3]=[base['x_m'],base['y_m'],.75]
        native.robot.cache_forward_kinematics(native.robot.q_default,auto_clip=False)
        initial=root@native.robot.frame_placement(native.frame).homogeneous
        target=np.eye(4)
        target[:3,3],target[:3,:3]=wrist_target(plan['pick_position_xyz_m'],candidate['hand_yaw_rad'],candidate['wrist_to_object_xyz_m'])
        raised=raised_wrist(initial,plan['source_support_z_m'])
        oriented=raised.copy();oriented[:3,:3]=target[:3,:3]
        pre=target.copy();pre[:3,3]+=args.pregrasp_offset
        lift=target.copy();lift[2,3]+=args.lift_height
        carry=np.eye(4);carry[:3,3]=CARRY_WRIST_XYZ
        carry[:3,:3]=Rotation.from_euler('z',math.radians(CARRY_WRIST_YAW_DEG)).as_matrix();carry=root@carry
        solver=arm_solver(native.robot)
        barrier_profile=None
        if args.entry_self_barrier:
            from .barrier_solver import add_self_barrier
            solver=add_self_barrier(solver,args.urdf.parent.parent/'g1_29dof_with_hand_rev_1_0.usd')
            barrier_profile=solver.body_ik_solver.profile
        previous=initial;observations=[];passed=True
        pick_q=None
        phases=[('raise_hand',raised),('pregrasp',pre)]
        if args.align_branch:
            if posture_q is None: raise ValueError('Branch alignment requires reference')
            phases.append(('align_branch',pre))
        phases.append(('orient_hand',pre))
        phases.extend([('descend',target),('close',target),('lift',lift),('retract',carry)])
        for phase,end in phases:
            if phase=='descend':
                from .solver_profile import posture_reference
                posture_reference(solver,np.asarray(plan['pick']['q']))
            if phase==('orient_hand' if args.delay_posture_reference else 'pregrasp') and posture_q is not None:
                from copy import deepcopy
                reference=deepcopy(solver.body_ik_solver.configuration)
                reference.q=solver.body.full_to_reduced_configuration(posture_q)
                reference.update()
                solver.body_ik_solver.tasks['posture'].set_target_from_configuration(reference)
            if phase=='align_branch':
                alignment_start=q.copy()
            if phase=='retract':
                retract_start=q.copy()
                carry_solver=arm_solver(native.robot)
                for step in range(100):
                    carry_q=with_hand_targets(native.robot,carry_solver.inverse_kinematics({native.frame:np.linalg.inv(root)@carry},1,0),'left',True)
                    native.robot.cache_forward_kinematics(carry_q,auto_clip=False)
                    error=pose_errors(native.robot.frame_placement(native.frame).homogeneous,np.linalg.inv(root)@carry)
                    if error['passed']: break
                if not error['passed']:
                    observations.append(dict(phase='carry_endpoint',errors=error));passed=False;break
            for alpha in np.linspace(.05,1.,20):
                desired=previous.copy();desired[:3,3]=(1-alpha)*previous[:3,3]+alpha*end[:3,3]
                desired[:3,:3]=Slerp([0,1],Rotation.from_matrix([previous[:3,:3],end[:3,:3]]))([alpha]).as_matrix()[0]
                local=np.linalg.inv(root)@desired
                if phase in {'retract','align_branch'}:
                    model=native.robot.pinocchio_wrapper.model
                    start,finish=(retract_start,carry_q) if phase=='retract' else (alignment_start,posture_q)
                    q=joint_path(start,finish,float(alpha),model.lowerPositionLimit,model.upperPositionLimit)
                    native.robot.cache_forward_kinematics(q,auto_clip=False)
                    local=native.robot.frame_placement(native.frame).homogeneous.copy()
                    error=pose_errors(local,local)
                else:
                    for step in range(60):
                        q=solver.inverse_kinematics({native.frame:local},int(phase in {'lift','retract'}),0)
                        native.robot.cache_forward_kinematics(q,auto_clip=False)
                        error=pose_errors(native.robot.frame_placement(native.frame).homogeneous,local)
                        if error['passed']: break
                q=with_hand_targets(native.robot,q,'left',phase in {'close','lift','retract'})
                if phase=='close':
                    for name,value in zip(native.robot.supplemental_info.left_hand_actuated_joints,closure_goal(float(alpha)*6.)):
                        q[native.robot.joint_to_dof_index[name]]=value
                clear=clearance.screen(q,root)
                observations.append(dict(phase=phase,alpha=float(alpha),errors=error,clearance=clear,
                                         q=q.tolist(),wrist_world_matrix=(root@local).tolist()))
                if not error['passed'] or not clear['passed']:
                    passed=False;break
            if not passed: break
            if phase=='align_branch':
                if args.entry_self_barrier: solver=arm_solver(native.robot)
                solver.body_ik_solver.configuration.q=solver.body.full_to_reduced_configuration(q)
                solver.body_ik_solver.configuration.update()
            if phase=='descend': pick_q=q.copy()
            previous=end
        results.append(dict(candidate=candidate,sampled_motion_clear=passed,observations=observations,
                            final_q=(pick_q if pick_q is not None else q).tolist(),carry_q=q.tolist(),
                            retraction='native_joint_interpolation',
                            left_hand_closed_targets_rad=list(LEFT_HAND_CLOSED),
                            pregrasp_offset_world_m=args.pregrasp_offset,
                            posture_reference_q=posture_q.tolist() if posture_q is not None else None,
                            align_branch=args.align_branch,
                            posture_reference_phase='orient_hand' if args.delay_posture_reference else 'pregrasp',
                            orient_after_alignment=True,contact_closure=CLOSURE_PROFILE,
                            descent_posture_reference_q=plan['pick']['q'],
                            entry_self_collision_barrier=barrier_profile,
                            lift_height_m=args.lift_height,
                            physical_grasp_qualified=False))
        print(json.dumps(dict(base=base,hand_yaw=candidate['hand_yaw_rad'],passed=passed,last=observations[-1])),flush=True)
        args.out.write_text(json.dumps(dict(scope='sampled_URDF_triangle_path_screen_not_native_execution',runs=results),indent=2)+'\n')


if __name__=='__main__': main()
