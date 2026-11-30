"""Screen nominal carried cooked hulls against source scene and native robot geometry."""
import argparse
import gzip
import json
import math
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from .preflight import NativeReachPreflight,sha256
from .mesh_clearance import ArmClearance
from .revise_physical_plan import placement_path
from .solver_profile import arm_solver,with_hand_targets,CARRY_WRIST_XYZ,CARRY_WRIST_YAW_DEG,LEFT_HAND_CLOSED
from .grasp_geometry import pose_errors
from .hand_domain import hand_domain_samples


def root_pose(base,height=.75):
    root=np.eye(4);root[:3,:3]=Rotation.from_euler('z',base['yaw_deg'],degrees=True).as_matrix()
    root[:3,3]=[base['x_m'],base['y_m'],height]
    return root


class PayloadClearance:
    def __init__(self,arm,cooked):
        self.arm=arm;self.hulls=[];points=[]
        for mesh in cooked['meshes']:
            for hull in mesh['hulls']:
                vertices=arm.coal.StdVec_Vec3s()
                for value in hull['vertices']:
                    vertex=np.asarray(value,dtype=float);vertices.append(vertex);points.append(vertex)
                self.hulls.append(arm.coal.ConvexBase.convexHull(vertices,True,'Qt'))
        if not self.hulls: raise ValueError('Missing actual cooked hulls')
        self.vertices=np.asarray(points)

    def screen(self,q,root,object_pose,allowed_entities=()):
        arm=self.arm;coal=arm.coal
        world=self.vertices@object_pose[:3,:3].T+object_pose[:3,3]
        low,high=world.min(axis=0),world.max(axis=0)
        transform=coal.Transform3s(object_pose[:3,:3],object_pose[:3,3])
        minimum=.1;closest=None
        for mesh in arm.meshes:
            if mesh['source']['entity_id'] in allowed_entities: continue
            lower=float(np.linalg.norm(np.maximum(np.maximum(mesh['low']-high,low-mesh['high']),0)))
            if lower>minimum: continue
            if mesh['bvh'] is None:
                source=mesh['source'];vertices=coal.StdVec_Vec3s();triangles=coal.StdVec_Triangle()
                for value in source['vertices']: vertices.append(np.asarray(value,dtype=float))
                for tri in source['triangles']: triangles.append(coal.Triangle(*tri))
                bvh=coal.BVHModelOBBRSS();bvh.beginModel(len(triangles),len(vertices))
                bvh.addSubModel(vertices,triangles);bvh.endModel();mesh['bvh']=bvh
            gap=min(coal.distance(hull,transform,mesh['bvh'],coal.Transform3s(),coal.DistanceRequest(),coal.DistanceResult()) for hull in self.hulls)
            if not np.isfinite(gap): raise ValueError('Nonfinite payload scene distance')
            if gap<minimum: minimum=float(gap);closest=dict(entity=mesh['source']['entity_id'],mesh=mesh['source']['name'])
        arm.robot.cache_forward_kinematics(q,auto_clip=False)
        arm.pin.updateGeometryPlacements(arm.model,arm.robot.pinocchio_wrapper.data,arm.geometry,arm.data)
        body_minimum=.1;body=None
        for i,geometry in enumerate(arm.geometry.geometryObjects):
            if arm.model.frames[geometry.parentFrame].name.startswith('left_hand_'): continue
            pose=root@arm.data.oMg[i].homogeneous
            gap=min(coal.distance(hull,transform,geometry.geometry,coal.Transform3s(pose[:3,:3],pose[:3,3]),
                                 coal.DistanceRequest(),coal.DistanceResult()) for hull in self.hulls)
            if not np.isfinite(gap): raise ValueError('Nonfinite payload body distance')
            if gap<body_minimum: body_minimum=float(gap);body=geometry.name
        return dict(passed=minimum>=.008 and body_minimum>=.008,scene_distance_m=minimum,scene_partner=closest,
                    body_distance_m=body_minimum,body_partner=body)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('sdk-root','urdf','plan','motion','meshes','cooked','hand-self-domain','out'): parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    if args.out.exists(): raise ValueError('Output must be new')
    native=NativeReachPreflight.from_sdk(args.urdf,args.sdk_root)
    hand_self=json.loads(args.hand_self_domain.read_text())
    plan=json.loads((args.plan/'grasp_plan.json').read_text())
    if (not hand_self['passed'] or hand_self['hand_targets']!=list(LEFT_HAND_CLOSED)
            or hand_self['declared_domain']!=hand_domain_samples()
            or plan.get('hand_self_domain_sha256')!=sha256(args.hand_self_domain)):
        raise ValueError('Hand self domain is not bound to this plan/profile')
    task=json.loads((args.plan/'task.json').read_text())
    with gzip.open(args.meshes,'rt') as stream: arm=ArmClearance(native.robot,args.urdf,json.load(stream))
    payload=PayloadClearance(arm,json.loads(args.cooked.read_text()))
    if sha256(args.motion)!=plan['pick']['sampled_motion_sha256']:
        raise ValueError('Motion screen hash mismatch')
    matches=[r for r in json.loads(args.motion.read_text())['runs'] if r['sampled_motion_clear']
        and r['candidate']['approach_pose']==plan['pick']['approach_pose']
        and r['final_q']==plan['pick']['q'] and r['carry_q']==plan['carry_q']]
    if len(matches)!=1: raise ValueError('Motion candidate is not uniquely bound')
    selected=matches[0]
    held=np.eye(4);held[:3,:3]=Rotation.from_euler('z',-plan['pick']['hand_yaw_rad']).as_matrix()
    held[:3,3]=plan['pick']['wrist_to_object_xyz_m']
    checks=[];hand_paths=[];root=root_pose(plan['pick']['approach_pose'])
    for row in selected['observations']:
        if row['phase'] not in {'lift','retract'}: continue
        q=np.asarray(row['q']);native.robot.cache_forward_kinematics(q,auto_clip=False)
        obj=root@native.robot.frame_placement(native.frame).homogeneous@held
        allowed=[task['source_support_entity_id']] if row['phase']=='lift' else []
        checks.append(dict(phase=row['phase'],alpha=row['alpha'],**payload.screen(q,root,obj,allowed)))
        hand_paths.append((row['phase'],row['alpha'],q.copy(),root.copy()))
    native.robot.cache_forward_kinematics(np.asarray(plan['carry_q']),auto_clip=False)
    start=native.robot.frame_placement(native.frame).homogeneous.copy()
    goal=np.eye(4);goal[:3,3]=CARRY_WRIST_XYZ
    goal[:3,:3]=Rotation.from_euler('z',CARRY_WRIST_YAW_DEG,degrees=True).as_matrix()
    from scipy.spatial.transform import Slerp
    settle_solver=arm_solver(native.robot);transitions=[]
    for phase in ('carry_settle','lower_body'):
        for alpha in np.linspace(.05,1.,20):
            desired=goal.copy()
            if phase=='carry_settle':
                desired[:3,3]=(1-alpha)*start[:3,3]+alpha*goal[:3,3]
                desired[:3,:3]=Slerp([0,1],Rotation.from_matrix([start[:3,:3],goal[:3,:3]]))([alpha]).as_matrix()[0]
                root=root_pose(plan['pick']['approach_pose'])
            else:
                root=root_pose(plan['place']['approach_pose'],.75+alpha*(plan['place']['geometry']['pelvis_height_m']-.75))
            for step in range(100):
                q=with_hand_targets(native.robot,settle_solver.inverse_kinematics({native.frame:desired},1,0),'left',True)
                native.robot.cache_forward_kinematics(q,auto_clip=False)
                errors=pose_errors(native.robot.frame_placement(native.frame).homogeneous,desired)
                if errors['passed']: break
            scene=arm.screen(q,root)
            obj=root@native.robot.frame_placement(native.frame).homogeneous@held
            check=payload.screen(q,root,obj)
            check['passed']=check['passed'] and errors['passed'] and scene['passed']
            checks.append(dict(phase=phase,alpha=float(alpha),**check))
            transitions.append(dict(phase=phase,alpha=float(alpha),q=q.tolist(),errors=errors,arm_clearance=scene))
            hand_paths.append((phase,float(alpha),q.copy(),root.copy()))
    place=placement_path(native,arm,plan['place']);root=root_pose(plan['place']['approach_pose'],plan['place']['geometry']['pelvis_height_m'])
    for row in place['observations']:
        allowed=[task['target_support_entity_id']] if row['phase']=='place_lower' else []
        obj=np.asarray(row['wrist_world_matrix'])@held
        checks.append(dict(phase=row['phase'],alpha=row['alpha'],**payload.screen(np.asarray(row['q']),root,obj,allowed)))
        hand_paths.append((row['phase'],row['alpha'],np.asarray(row['q']),root.copy()))
    q=np.asarray(plan['carry_q']);native.robot.cache_forward_kinematics(q,auto_clip=False)
    carry_object=native.robot.frame_placement(native.frame).homogeneous@held
    vertices=payload.vertices@carry_object[:3,:3].T+carry_object[:3,3]
    radius=float(np.linalg.norm(vertices[:,:2],axis=1).max())
    # The all-yaw footprint must fit the already validated 0.30 m navigation disk.
    route=dict(maximum_payload_radius_m=radius,validated_navigation_disk_radius_m=.30,passed=radius<=.30)
    domain=hand_domain_samples();hand_checks=[]
    for phase,alpha,base_q,base_root in hand_paths:
        for sample_index,sample in enumerate(domain['samples']):
            hand_q=base_q.copy()
            for name,value in zip(native.robot.supplemental_info.left_hand_actuated_joints,sample['targets_rad']):
                hand_q[native.robot.joint_to_dof_index[name]]=value
            hand_checks.append(dict(phase=phase,alpha=alpha,sample_index=sample_index,
                                    clearance=arm.screen(hand_q,base_root)))
    hand_envelope=dict(scope=domain['scope'],domain=domain,
        joint_names=list(native.robot.supplemental_info.left_hand_actuated_joints),path_samples=len(hand_paths),
        checks=hand_checks,passed=all(r['clearance']['passed'] for r in hand_checks))
    required={'lift':20,'retract':20,'carry_settle':20,'lower_body':20,'carry':1,'place_above':20,'place_lower':20}
    complete=all(sum(r['phase']==phase for r in checks)==count for phase,count in required.items())
    saved_place=plan['place']['sampled_place_motion']
    regenerated_matches=place==saved_place
    result=dict(scope='sampled_nominal_cooked_payload_not_physical_custody',
                passed=all(r['passed'] for r in checks) and route['passed'] and place['passed'] and complete and regenerated_matches and hand_envelope['passed'],
                held_hand_envelope=hand_envelope,hand_self_domain=hand_self,
                hand_self_domain_sha256=sha256(args.hand_self_domain),
                required_phase_counts=required,phase_counts_complete=complete,regenerated_placement_matches_plan=regenerated_matches,
                regenerated_placement=place,nominal_transition_observations=transitions,
                measured_torso_effects_require_runtime_validation=True,
                plan_sha256=sha256(args.plan/'grasp_plan.json'),motion_sha256=sha256(args.motion),
                cooked_sha256=sha256(args.cooked),checks=checks,carry_route_envelope=route,physical_grasp_qualified=False)
    args.out.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(dict(passed=result['passed'],route=route,failures=[r for r in checks if not r['passed']])),flush=True)


if __name__=='__main__': main()
