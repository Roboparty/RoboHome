"""Shared SDK arm solver settings for offline paths and native motor commands."""
POSTURE_COST=.001
CARRY_WRIST_XYZ=(.19,.20,.35)
CARRY_WRIST_YAW_DEG=-60.
LEFT_HAND_CLOSED=(0.,.97,.82,-.6,-1.2,-.6,-1.2)
HAND_JOINT_SUFFIXES=('thumb_0','thumb_1','thumb_2','index_0','index_1','middle_0','middle_1')


def closed_joint_targets():
    return {'left_hand_'+suffix+'_joint':value for suffix,value in zip(HAND_JOINT_SUFFIXES,LEFT_HAND_CLOSED)}


def hand_targets(side,closed):
    import numpy as np
    if side not in {'left','right'}: raise ValueError('Unknown hand side')
    return np.asarray(LEFT_HAND_CLOSED)*(1 if side=='left' else -1) if closed else np.zeros(7)


def with_hand_targets(model,q,side,closed):
    result=q.copy()
    for hand in ('left','right'):
        names=getattr(model.supplemental_info,hand+'_hand_actuated_joints')
        for name,value in zip(names,hand_targets(hand,closed and hand==side)):
            result[model.joint_to_dof_index[name]]=value
    return result


def validate_plan_profile(plan):
    if (plan.get('left_hand_closed_targets_rad')!=list(LEFT_HAND_CLOSED)
            or plan.get('closed_joint_targets_rad')!=closed_joint_targets()
            or plan.get('carry_wrist_xyz_m')!=list(CARRY_WRIST_XYZ)
            or plan.get('carry_wrist_yaw_deg')!=CARRY_WRIST_YAW_DEG):
        raise ValueError('Plan does not match current hand/carry profile')


def posture_reference(solver,q):
    from copy import deepcopy
    reference=deepcopy(solver.body_ik_solver.configuration)
    reference.q=solver.body.full_to_reduced_configuration(q)
    reference.update()
    solver.body_ik_solver.tasks['posture'].set_target_from_configuration(reference)


def seed_configuration(solver,q):
    solver.body_ik_solver.configuration.q=solver.body.full_to_reduced_configuration(q)
    solver.body_ik_solver.configuration.update()


def arm_solver(model):
    from isaaclab_arena_g1.g1_whole_body_controller.wbc_policy.g1_wbc_upperbody_ik.g1_wbc_upperbody_controller import G1WBCUpperbodyController
    solver=G1WBCUpperbodyController(model,body_active_joint_groups=['arms'])
    solver.body_ik_solver.tasks['posture'].cost=POSTURE_COST
    return solver
