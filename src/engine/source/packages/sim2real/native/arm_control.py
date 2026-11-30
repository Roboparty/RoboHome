"""Measured torso-frame compensation and native additive arm gravity effort."""
import numpy as np
from ..reach.grasp_geometry import pose_errors

ARM_COMMAND_SPEED_RAD_S=2.5


def limited_arm_position(current,requested,dt,native_velocity_limit):
    values=np.asarray([current,requested,dt,native_velocity_limit],dtype=float)
    if not np.isfinite(values).all() or not 0<dt<=.03 or native_velocity_limit<=0:
        raise ValueError('Invalid arm position rate state')
    step=min(ARM_COMMAND_SPEED_RAD_S,native_velocity_limit)*dt
    return float(current+np.clip(requested-current,-step,step))


def nominal_torso_target(nominal_torso,actual_world_torso,desired_world_wrist):
    for value in (nominal_torso,actual_world_torso,desired_world_wrist):
        if not pose_errors(value,value)['passed']:
            raise ValueError('Invalid arm control transform')
    return nominal_torso@np.linalg.inv(actual_world_torso)@desired_world_wrist


def arm_gravity_efforts(generalized,base_dofs,joint_count,arm_indices):
    generalized=np.asarray(generalized,dtype=float)
    if generalized.shape!=(1,base_dofs+joint_count) or not np.all(np.isfinite(generalized)):
        raise ValueError('Invalid native gravity force layout or values')
    if base_dofs not in (0,6) or any(i<0 or i>=joint_count for i in arm_indices):
        raise ValueError('Invalid native base or arm inventory')
    efforts=np.zeros((1,joint_count))
    efforts[:,arm_indices]=generalized[:,base_dofs:][:,arm_indices]
    return efforts


def arm_velocity_targets(current,previous,dt,limits,arm_indices):
    current=np.asarray(current,dtype=float);limits=np.asarray(limits,dtype=float)
    if (current.ndim!=2 or current.shape[0]!=1 or limits.shape!=current.shape
            or not np.isfinite(current).all() or not np.isfinite(limits).all()
            or np.any(limits<0) or not np.isfinite(dt) or not 0<dt<=.03
            or any(i<0 or i>=current.shape[1] for i in arm_indices)):
        raise ValueError('Invalid arm command derivative inventory')
    result=np.zeros_like(current)
    if previous is None: return result
    previous=np.asarray(previous,dtype=float)
    if previous.shape!=current.shape or not np.isfinite(previous).all():
        raise ValueError('Invalid previous arm command')
    derivative=(current-previous)/dt
    result[:,arm_indices]=np.clip(derivative,-limits,limits)[:,arm_indices]
    return result
