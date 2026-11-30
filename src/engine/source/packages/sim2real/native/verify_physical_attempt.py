"""Recompute physical aggregates from partner-bound native vectors and raw poses."""
import argparse
import json
import math
import hashlib
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from .physical_evidence import evaluate_physical
from .protocol import contact_metrics
from ..reach.grasp_geometry import pose_errors


def matches(measured,reported,tolerance):
    return math.isfinite(float(reported)) and abs(measured-reported)<=tolerance


def recompute(rows,protocol,runtime,task,manifest,dynamic):
    # Derived float64 aggregates must not replace the controller's observed float32 stream.
    rows=[dict(row) for row in rows]
    hand_names=protocol['hand_body_names'];allowed=set(protocol['allowed_grasp_links'])
    if not allowed.issubset(runtime['robot_body_names']) or not allowed.issubset(hand_names):
        raise ValueError('Grasp links absent from actual robot')
    source=manifest['entity_prim_paths'][task['source_support_entity_id']]
    destination=manifest['entity_prim_paths'][task['target_support_entity_id']]
    expected=['{ENV_REGEX_NS}/Robot/'+name for name in hand_names]
    expected+=['{ENV_REGEX_NS}'+path for path in source+destination]
    if expected!=protocol['target_contact_partner_paths']:
        raise ValueError('Target contact inventory differs from frozen scene/task')
    source_count=protocol['source_support_partner_count']
    if source_count!=len(source) or protocol['target_support_partner_count']!=len(destination):
        raise ValueError('Support partner count differs from frozen scene/task')
    count=len(protocol['target_contact_partner_paths'])
    environment=set(protocol['hand_environment_partner_paths'])
    if environment!={p for paths in manifest['entity_prim_paths'].values() for p in paths}:
        raise ValueError('Environment inventory differs from frozen scene')
    payload_paths=protocol['target_environment_partner_paths']
    if set(payload_paths)!=environment or len(payload_paths)!=len(environment):
        raise ValueError('Incomplete payload/environment contact coverage')
    if set(protocol['nonhand_target_body_names'])!=set(runtime['robot_body_names'])-set(hand_names):
        raise ValueError('Incomplete payload/nonhand robot contact coverage')
    vertices=np.asarray(dynamic['local_collision_source_vertices'])
    for row in rows:
        payload=np.asarray(row['target_environment_contact_vectors_w_N'],dtype=float)
        if payload.shape!=(len(payload_paths),3) or not np.isfinite(payload).all():
            raise ValueError('Invalid payload/environment raw contact matrix')
        permitted=set()
        if row['phase'] in {'settle','route','prepare_pick','pick_approach','pick_hold','raise_hand','pregrasp','align_branch','orient_hand','descend','close','lift'}:
            permitted.update(source)
        if row['phase'] in {'place_lower','release','retreat','place_hold'}: permitted.update(destination)
        forbidden=max((float(np.linalg.norm(v)) for path,v in zip(payload_paths,payload) if path not in permitted),default=0.)
        if not matches(forbidden,row['forbidden_payload_environment_contact_N'],1e-6):
            raise ValueError('Payload/environment aggregate differs from raw vectors')
        if protocol.get('nonhand_target_body_names'):
            names=protocol['nonhand_target_body_names']
            if not set(names).issubset(runtime['robot_body_names']):
                raise ValueError('Unknown nonhand target-contact body')
            other=np.asarray(row['nonhand_target_contact_vectors_w_N'],dtype=float)
            if other.shape!=(len(names),3) or not np.isfinite(other).all():
                raise ValueError('Invalid raw nonhand target contacts')
            maximum=float(np.linalg.norm(other,axis=1).max(initial=0))
            if not matches(maximum,row['nonhand_target_contact_N'],1e-6):
                raise ValueError('Nonhand target aggregate differs from raw vectors')
        matrix=np.asarray(row['target_contact_vectors_w_N'],dtype=float)
        if matrix.shape!=(count,3) or not np.isfinite(matrix).all():
            raise ValueError('Invalid raw target contact matrix')
        measured={name:float(np.linalg.norm(matrix[i])) for i,name in enumerate(hand_names) if name in allowed}
        all_hand={name:float(np.linalg.norm(matrix[i])) for i,name in enumerate(hand_names)}
        if set(row['all_hand_target_contact_N'])!=set(hand_names) or any(
                not matches(all_hand[n],row['all_hand_target_contact_N'][n],1e-6) for n in hand_names):
            raise ValueError('Complete hand aggregate differs from raw vectors')
        if any(not matches(measured[n],row['hand_target_contact_N'][n],1e-6) for n in measured):
            raise ValueError('Named contact aggregate differs from raw vectors')
        support=float(np.linalg.norm(matrix[len(hand_names)+source_count:],axis=1).max(initial=0))
        if not matches(support,row['target_support_contact_N'],1e-6):
            raise ValueError('Target support aggregate differs from raw vectors')
        peak=0.
        for record in row['hand_environment_contacts']:
            if record['body'] not in protocol.get('environment_body_names',hand_names) or record['partner'] not in environment:
                raise ValueError('Unknown environment contact partner')
            v=np.asarray(record['force_w_N'])
            if v.shape!=(3,) or not np.isfinite(v).all(): raise ValueError('Invalid environment force')
            peak=max(peak,float(np.linalg.norm(v)))
        vectors=[v if n not in allowed else [0.,0.,0.] for n,v in
                 zip(runtime['body_names'],row['body_net_contact_forces_w_N'])]
        net=contact_metrics(runtime['body_names'],vectors)['nonfoot_scene_contact_N']
        if not matches(max(net,peak),row['nonfoot_environment_contact_N'],1e-5):
            raise ValueError('Environment contact aggregate differs from raw vectors')
        object_pose=np.eye(4);object_pose[:3,3]=row['object_xyz']
        object_pose[:3,:3]=Rotation.from_quat(row['object_quat_xyzw']).as_matrix()
        wrist=np.asarray(row['wrist_world_matrix'])
        if not pose_errors(wrist,wrist)['passed']: raise ValueError('Invalid raw wrist transform')
        relative=np.linalg.inv(wrist)@object_pose
        if not np.allclose(relative[:3,3],row['object_to_hand_xyz'],atol=1e-8,rtol=0):
            raise ValueError('Relative grasp transform differs from raw world poses')
        bottom=float((vertices@object_pose[:3,:3].T+object_pose[:3,3])[:,2].min())
        if not matches(bottom,row['object_bottom_z_m'],1e-7):
            raise ValueError('Object clearance differs from frozen mesh and raw pose')
        quaternion=np.asarray(row['root_quat_wxyz'])
        if quaternion.shape!=(4,) or not np.isfinite(quaternion).all() or abs(np.linalg.norm(quaternion)-1)>1e-4:
            raise ValueError('Invalid raw root quaternion')
        w,x,y,z=quaternion
        tilt=math.degrees(math.acos(max(-1.,min(1.,1-2*(x*x+y*y)))))
        if not matches(tilt,row['root_tilt_deg'],1e-6):
            raise ValueError('Root tilt differs from raw quaternion')
        row.update(hand_target_contact_N=measured,all_hand_target_contact_N=all_hand,target_support_contact_N=support,
                   forbidden_payload_environment_contact_N=forbidden,
                   object_bottom_z_m=bottom,root_tilt_deg=tilt,
                   object_to_hand_xyz=relative[:3,3].tolist(),
                   object_to_hand_quat_xyzw=Rotation.from_matrix(relative[:3,:3]).as_quat().tolist())
    result=evaluate_physical(rows,protocol)
    result['raw_partner_contacts_and_relative_pose_recomputed']=True
    return result


def verify_self_geometry(rows,protocol,runtime,robot_usd):
    from .self_geometry import SelfGeometry,MANIPULATION_PHASES
    for row in rows:
        if row['phase'] in MANIPULATION_PHASES and row.get('measured_self_geometry') is None:
            raise ValueError('Missing measured self geometry during manipulation')
    sides={name.split('_')[0] for name in protocol['allowed_grasp_links']}
    if len(sides)!=1: raise ValueError('Ambiguous selected arm self geometry')
    policy=protocol['measured_self_geometry'].get('body_quaternion_policy')
    if policy not in (None,'normalize_valid_near_unit_xyzw'): raise ValueError('Unknown body quaternion policy')
    guard=SelfGeometry(robot_usd,runtime['robot_body_names'],sides.pop(),normalize_quaternions=policy is not None)
    if json.dumps(guard.protocol,sort_keys=True)!=json.dumps(protocol['measured_self_geometry'],sort_keys=True):
        raise ValueError('Self geometry source or pair inventory differs')
    minimum=.1;count=0
    for row in rows:
        record=row.get('measured_self_geometry')
        if record is None:
            if row.get('desired_wrist_world_matrix') is not None:
                raise ValueError('Missing measured self geometry during manipulation')
            continue
        recomputed=guard.screen(row['body_positions_w_m'],row['body_quaternions_xyzw'])
        if (recomputed['pair']!=record['pair'] or recomputed['passed']!=record['passed']
                or not matches(recomputed['minimum_distance_m'],record['minimum_distance_m'],1e-7)):
            raise ValueError('Self geometry differs from raw measured body poses')
        minimum=min(minimum,recomputed['minimum_distance_m']);count+=1
    return dict(sample_count=count,minimum_distance_m=minimum,passed=count>0 and minimum>=0.)


def verify_torso_frame(rows,protocol,runtime,robot_usd):
    from .torso_frame import source_torso_frame
    from .self_geometry import body_matrices,MANIPULATION_PHASES
    mapping,binding=source_torso_frame(robot_usd,robot_usd.parent/'wbc_robot_model/g1_29dof_with_hand.urdf')
    if binding!=protocol['torso_frame_binding']: raise ValueError('Torso source frame binding differs')
    torso_index=runtime['robot_body_names'].index('torso_link');count=0
    nominal=np.asarray(protocol['nominal_torso_matrix'])
    for index,row in enumerate(rows):
        if row['phase'] not in MANIPULATION_PHASES: continue
        if index==0: raise ValueError('Missing preceding measured torso state')
        previous=rows[index-1]
        actual=body_matrices([previous['body_positions_w_m'][torso_index]],
                            [previous['body_quaternions_xyzw'][torso_index]],1)[0]
        model=actual@mapping
        desired=np.asarray(row['desired_wrist_world_matrix'])
        expected=nominal@np.linalg.inv(model)@desired
        for key,value in [('pre_step_torso_body_world_matrix',actual),
                          ('pre_step_torso_world_matrix',model),('nominal_ik_target_matrix',expected)]:
            reported=np.asarray(row.get(key),dtype=float)
            if reported.shape!=(4,4) or not np.allclose(value,reported,atol=1e-7,rtol=0):
                raise ValueError('Torso frame control differs from raw pose: '+key)
        count+=1
    return dict(sample_count=count,passed=count>0,source_anchors_and_previous_raw_body_pose_recomputed=True)


def verify(output,robot_usd=None):
    def read(name): return json.loads((output/name).read_text())
    protocol=read('physical_protocol.json')
    for key,name in [('grasp_plan_sha256','source_grasp_plan.json'),('dynamic_target_sha256','source_dynamic_target.json')]:
        if hashlib.sha256((output/name).read_bytes()).hexdigest()!=protocol[key]:
            raise ValueError('Frozen input hash mismatch: '+name)
    if hashlib.sha256((output/'source_task.json').read_bytes()).hexdigest()!=read('source_grasp_plan.json')['task_sha256']:
        raise ValueError('Frozen task hash mismatch')
    rows=[json.loads(line) for line in (output/'trajectory.jsonl').read_text().splitlines()]
    runtime=read('runtime.json')
    result=recompute(rows,protocol,runtime,read('source_task.json'),
                     read('source_collision_manifest.json'),read('source_dynamic_target.json'))
    if protocol.get('measured_self_geometry'):
        if robot_usd is None: raise ValueError('Native robot USD is required for independent self geometry verification')
        result['independent_self_geometry']=verify_self_geometry(rows,protocol,runtime,robot_usd)
        result['physical_gates_passed'] &= result['independent_self_geometry']['passed']
    if protocol.get('torso_frame_binding'):
        if robot_usd is None: raise ValueError('Robot source is required for torso frame verification')
        result['independent_torso_frame']=verify_torso_frame(rows,protocol,runtime,robot_usd)
        result['physical_gates_passed'] &= result['independent_torso_frame']['passed']
    if protocol.get('contact_closure'):
        from .verify_closure import verify_closure
        result['independent_contact_closure']=verify_closure(rows,protocol,runtime,read('source_grasp_plan.json'))
        result['physical_gates_passed'] &= result['independent_contact_closure']['passed']
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('output',type=Path)
    parser.add_argument('--robot-usd',type=Path)
    args=parser.parse_args()
    result=verify(args.output,args.robot_usd)
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result['physical_gates_passed'] else 2)
