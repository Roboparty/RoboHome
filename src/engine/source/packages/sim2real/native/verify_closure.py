"""Recompute fixed pickup frames and contact-driven motor commands from raw rows."""
import numpy as np
from scipy.spatial.transform import Rotation
from .contact_closure import ContactClosure,CLOSURE_PROFILE
from ..reach.grasp_geometry import pose_errors
from ..reach.solver_profile import HAND_JOINT_SUFFIXES


def object_matrix(row):
    result=np.eye(4);result[:3,3]=row['object_xyz']
    result[:3,:3]=Rotation.from_quat(row['object_quat_xyzw']).as_matrix()
    return result


def verify_closure(rows,protocol,runtime,plan):
    if protocol['contact_closure']!=CLOSURE_PROFILE or plan['contact_closure']!=CLOSURE_PROFILE:
        raise ValueError('Closure profile differs from frozen plan')
    side=plan['pick']['side'];names=[side+'_hand_'+suffix+'_joint' for suffix in HAND_JOINT_SUFFIXES]
    indices=[runtime['joint_names'].index(name) for name in names]
    by_time={round(r['time_s'],8):r for r in rows}
    frozen=None;capture_time=None;closure=None;held=None;count=0;ready_count=0;fixed_count=0
    retained={'lift','lift_hold','retract','carry_settle','carry','lower_body','place_above','place_lower'}
    def same(a,b,message,tolerance=1e-7):
        a,b=np.asarray(a,dtype=float),np.asarray(b,dtype=float)
        if a.shape!=b.shape or not np.isfinite(b).all() or not np.allclose(a,b,atol=tolerance,rtol=0):
            raise ValueError(message)
    for index,row in enumerate(rows):
        record=row.get('grasp_control')
        if record is None: raise ValueError('Missing raw grasp control record')
        previous=rows[index-1] if index else None
        reported=record['pick_target_world_matrix']
        if reported is not None:
            if frozen is None:
                if row['phase']!=('align_branch' if plan.get('align_branch') else 'pregrasp') or abs(record['pick_target_started_s']-row['interval_start_s'])>1e-9:
                    raise ValueError('Pickup capture time or entry boundary differs')
                capture_time=record['pick_target_started_s']
                source=by_time.get(round(record['pick_target_started_s'],8))
                if source is None: raise ValueError('Missing pickup capture raw state')
                frozen=np.eye(4);frozen[:3,:3]=Rotation.from_euler('z',plan['pick']['hand_yaw_rad']).as_matrix()
                frozen[:3,3]=np.asarray(source['object_xyz'])-frozen[:3,:3]@plan['pick']['wrist_to_object_xyz_m']
            same(frozen,reported,'Pickup target moved after capture');fixed_count+=1
            if record['pick_target_started_s']!=capture_time: raise ValueError('Pickup capture timestamp changed')
        elif frozen is not None: raise ValueError('Lost fixed pickup target')
        if record['closure_started_s'] is not None and closure is None:
            if row['phase']!='descend' or abs(record['closure_started_s']-row['interval_start_s'])>1e-9:
                raise ValueError('Closure capture time or entry boundary differs')
            source=by_time.get(round(record['closure_started_s'],8))
            if source is None: raise ValueError('Missing closure capture raw state')
            initial=object_matrix(source)
            same(initial,record['closure_initial_object_matrix'],'Closure initial object differs from raw state')
            closure=ContactClosure(side,record['closure_started_s'],initial,np.asarray(source['wrist_world_matrix']))
        if closure is not None:
            if record['closure_started_s']!=closure.started: raise ValueError('Closure timestamp changed')
            same(closure.object_initial,record['closure_initial_object_matrix'],'Closure initial pose changed')
        if row['phase']=='close':
            if closure is None or previous is None or frozen is None: raise ValueError('Missing closure initialization')
            same(frozen,row['desired_wrist_world_matrix'],'Closure wrist chases object')
            forces={name:value for name,value in previous['hand_target_contact_N'].items() if name.startswith(side+'_')}
            vectors={name:previous['target_contact_vectors_w_N'][i] for i,name in enumerate(protocol['hand_body_names']) if name.startswith(side+'_')}
            current=np.asarray(previous['commanded_joints'])[indices]
            values,status=closure.step(row['interval_start_s'],current,forces,object_matrix(previous),
                np.asarray(previous['wrist_world_matrix']),pose_errors(previous['wrist_world_matrix'],frozen)['passed'],vectors)
            same(values,np.asarray(row['commanded_joints'])[indices],'Contact-held motor commands differ',3e-7)
            if status!=record['closure_status']: raise ValueError('Closure readiness differs from raw contacts')
            if closure.ready_since!=record['closure_ready_since_s']: raise ValueError('Closure opposition span differs')
            expected=closure.force_diagnostics;reported=record['closure_force_diagnostics']
            if not isinstance(reported,dict) or set(reported)!=set(expected): raise ValueError('Closure force inventory differs')
            for key in ('branch_peak_N','branch_vectors_w_N'):
                if set(reported[key])!=set(expected[key]): raise ValueError('Closure branch inventory differs')
                for name in expected[key]: same(expected[key][name],reported[key][name],'Closure force directions differ',1e-7)
            for key in ('opposition_cosine','resultant_fraction'):
                if expected[key] is None:
                    if reported[key] is not None: raise ValueError('Undefined force direction differs')
                else: same(expected[key],reported[key],'Closure force direction ratio differs',1e-9)
            for key in ('branch_contact_latched_at_s','branch_control_mode'):
                if expected[key]!=reported[key]:raise ValueError('Closure contact latch or mode differs')
            if status=='ready': held=values.copy();ready_count+=1
            count+=1
        if row['phase'] in retained:
            if held is None: raise ValueError('Lift/carry started without measured closure readiness')
            same(held,np.asarray(row['commanded_joints'])[indices],'Held finger motor targets changed',3e-7)
        if held is not None:
            same(held,record['held_hand_targets_rad'],'Retained grasp targets differ',3e-7)
    return dict(passed=ready_count==1,close_sample_count=count,ready_transitions=ready_count,
                fixed_pick_target_samples=fixed_count,raw_contacts_and_commands_recomputed=True)
