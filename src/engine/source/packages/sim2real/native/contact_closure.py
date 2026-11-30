"""Bounded Dex3 closure with measured contact stops and a fixed wrist target."""
import numpy as np
from ..reach.grasp_geometry import pose_errors
from ..reach.solver_profile import LEFT_HAND_CLOSED

CLOSURE_PROFILE=dict(thumb_preshape_rad=.7,preshape_s=1.,near_contact_s=2.,
    rate_reference_targets_rad=[0.,.9,.9,-.6,-1.2,-.6,-1.2],
    near_contact_left_targets_rad=[0.,.82,.82,-.186,-.372,-.192,-.384],
    full_target_s=6.,timeout_s=8.,contact_hold_N=.2,opposition_N=.1,
    preload_target_N=2.5,ready_branch_force_N=2.,maximum_opposition_cosine=-.5,
    preload_fraction_speed_s=.05,reacquisition_fraction_speed_s=.05,
    preload_values_are_controller_targets_not_capacity_proof=True,
    continuous_opposition_s=.3,relative_drift_m=.005,relative_rotation_rad=float(np.deg2rad(5.)),
    maximum_object_displacement_m=.02,command_step_s=.02,maximum_fraction_speed_s=.7,
    contact_policy='persistent_latch_bounded_reacquisition_opposed_preload_with_thumb_loss_finger_interlock',
    wrist_policy='fixed_world_pick_target_from_orient_hand_entry')


def closure_goal(elapsed):
    if not np.isfinite(elapsed) or elapsed<0: raise ValueError('Invalid closure time')
    preshape=np.array([0.,.7,.7,0.,0.,0.,0.])
    near=np.asarray(CLOSURE_PROFILE['near_contact_left_targets_rad'])
    if elapsed<1.: return elapsed*preshape
    if elapsed<2.: return preshape+(elapsed-1.)*(near-preshape)
    return near+min(1.,(elapsed-2.)/4.)*(np.asarray(LEFT_HAND_CLOSED)-near)


class ContactClosure:
    def __init__(self,side,started,object_pose,wrist_pose):
        if side not in {'left','right'}: raise ValueError('Invalid hand side')
        self.side=side;self.started=float(started);self.ready_since=None;self.relative_reference=None
        self.object_initial=np.asarray(object_pose,dtype=float).copy()
        self.last_status='waiting'
        self.force_diagnostics=None
        self.contact_latched_at={part:None for part in ('thumb','index','middle')}
        self._validate_pose(self.object_initial);self._validate_pose(wrist_pose)

    @staticmethod
    def _validate_pose(value):
        if not pose_errors(value,value)['passed']: raise ValueError('Invalid closure pose')

    def step(self,now,current,forces,object_pose,wrist_pose,wrist_converged,force_vectors=None):
        elapsed=now-self.started
        target=closure_goal(elapsed)*(1. if self.side=='left' else -1.)
        current=np.asarray(current,dtype=float)
        if current.shape!=(7,) or not np.isfinite(current).all(): raise ValueError('Invalid hand motor targets')
        self._validate_pose(object_pose);self._validate_pose(wrist_pose)
        allowed={self.side+'_hand_'+part+'_link' for part in
            ('palm','thumb_0','thumb_1','thumb_2','index_0','index_1','middle_0','middle_1')}
        if any(name not in allowed or not np.isfinite(force) or force<0 for name,force in forces.items()):
            raise ValueError('Invalid selected hand contact inventory')
        branch={part:max([force for name,force in forces.items() if '_'+part+'_' in name]+[0.])
                for part in ('thumb','index','middle')}
        force_vectors={} if force_vectors is None else force_vectors
        if set(force_vectors)!=set(forces): raise ValueError('Missing raw finger force vectors')
        for name,vector in force_vectors.items():
            value=np.asarray(vector,dtype=float)
            if value.shape!=(3,) or not np.isfinite(value).all() or abs(np.linalg.norm(value)-forces[name])>max(1e-6,2e-7*forces[name]):
                raise ValueError('Finger force vector differs from magnitude')
        branch_vectors={part:sum((np.asarray(v,dtype=float) for name,v in force_vectors.items() if '_'+part+'_' in name),np.zeros(3))
            for part in branch}
        thumb=branch_vectors['thumb'];opposing=branch_vectors['index']+branch_vectors['middle']
        norms=float(np.linalg.norm(thumb)*np.linalg.norm(opposing))
        cosine=float(np.dot(thumb,opposing)/norms) if norms>1e-12 else None
        total=sum(float(np.linalg.norm(v)) for v in branch_vectors.values())
        self.force_diagnostics=dict(branch_peak_N=branch,branch_vectors_w_N={k:v.tolist() for k,v in branch_vectors.items()},
            opposition_cosine=cosine,resultant_fraction=float(np.linalg.norm(thumb+opposing)/total) if total>1e-12 else None)
        opposed=branch['thumb']>CLOSURE_PROFILE['opposition_N'] and max(branch['index'],branch['middle'])>CLOSURE_PROFILE['opposition_N']
        limit=np.maximum(np.abs(CLOSURE_PROFILE['rate_reference_targets_rad']),.1)*CLOSURE_PROFILE['maximum_fraction_speed_s']*.02
        command=current+np.clip(target-current,-limit,limit)
        modes={part:'uncontacted_schedule' for part in branch}
        for part,indices in [('thumb',[0,1,2]),('index',[3,4]),('middle',[5,6])]:
            if branch[part]>=CLOSURE_PROFILE['contact_hold_N'] and self.contact_latched_at[part] is None:
                self.contact_latched_at[part]=now
            if self.contact_latched_at[part] is not None:
                command[indices]=current[indices]
                modes[part]='waiting_for_opposition_hold'
                speed=0.
                if branch[part]<CLOSURE_PROFILE['contact_hold_N']:
                    speed=CLOSURE_PROFILE['reacquisition_fraction_speed_s']
                    modes[part]='bounded_reacquisition'
                if elapsed>=2. and opposed and cosine is not None and cosine<=CLOSURE_PROFILE['maximum_opposition_cosine'] and branch[part]<CLOSURE_PROFILE['preload_target_N']:
                    speed=CLOSURE_PROFILE['preload_fraction_speed_s']
                    modes[part]='bounded_opposed_preload'
                if part in {'index','middle'} and branch['thumb']<CLOSURE_PROFILE['contact_hold_N']:
                    speed=0.
                    modes[part]='thumb_support_lost_hold'
                if speed:
                    full=np.asarray(LEFT_HAND_CLOSED)*(1. if self.side=='left' else -1.)
                    pressure=np.abs(CLOSURE_PROFILE['rate_reference_targets_rad'])*speed*CLOSURE_PROFILE['command_step_s']
                    command[indices]+=np.clip(full[indices]-current[indices],-pressure[indices],pressure[indices])
        self.force_diagnostics.update(branch_contact_latched_at_s=dict(self.contact_latched_at),branch_control_mode=modes)
        relative=np.linalg.inv(wrist_pose)@object_pose
        loaded=branch['thumb']>=CLOSURE_PROFILE['ready_branch_force_N'] and max(branch['index'],branch['middle'])>=CLOSURE_PROFILE['ready_branch_force_N']
        stable=False
        if self.relative_reference is not None:
            errors=pose_errors(relative,self.relative_reference)
            stable=errors['position_error_m']<=CLOSURE_PROFILE['relative_drift_m'] and errors['rotation_error_rad']<=CLOSURE_PROFILE['relative_rotation_rad']
        if elapsed>=2. and loaded and cosine is not None and cosine<=CLOSURE_PROFILE['maximum_opposition_cosine'] and wrist_converged:
            if self.ready_since is None or not stable:
                self.ready_since=now;self.relative_reference=relative.copy()
        else:
            self.ready_since=None;self.relative_reference=None
        displacement=float(np.linalg.norm(np.asarray(object_pose)[:3,3]-self.object_initial[:3,3]))
        if displacement>CLOSURE_PROFILE['maximum_object_displacement_m']: status='object_displacement'
        elif self.ready_since is not None and now-self.ready_since>=CLOSURE_PROFILE['continuous_opposition_s']-1e-9: status='ready'
        elif elapsed>CLOSURE_PROFILE['timeout_s']: status='timeout'
        else: status='waiting'
        self.last_status=status
        return command,status
