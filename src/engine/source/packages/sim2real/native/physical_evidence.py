"""Fail-closed physical predicates over actual native telemetry, independent of control."""
import math
import numpy as np

POLICY=dict(control_dt_s=.02,lift_hold_s=2.,minimum_clearance_m=.05,
    minimum_finger_contact_N=.1,minimum_contact_fraction=.9,minimum_contact_links=2,
    maximum_translation_drift_m=.02,maximum_rotation_drift_rad=math.radians(15),
    minimum_carry_distance_m=.5,placement_hold_s=2.,maximum_placement_error_m=.05,
    maximum_support_height_error_m=.01,maximum_linear_speed_m_s=.03,
    maximum_angular_speed_rad_s=.1,maximum_nonfoot_environment_contact_N=20.,
    minimum_root_height_m=.5,maximum_root_tilt_deg=40.,maximum_nonhand_target_contact_N=.1,
    maximum_forbidden_payload_environment_contact_N=.1)


def evaluate_physical(rows, protocol):
    failures=[];metrics={}
    def require(ok,name):
        if not ok: failures.append(name)
    try:
        for key in ('object_pose_writes_after_initialization','robot_pose_writes_after_initialization',
                    'attachments_created','duplicate_static_target_count'):
            require(protocol.get(key)==0,key)
        require(bool(rows),'missing_telemetry')
        if not rows: raise ValueError('No telemetry')
        allowed=set(protocol['allowed_grasp_links'])
        if len(allowed)<2 or any(not name.startswith(('left_hand_','right_hand_')) for name in allowed):
            raise ValueError('Missing actual grasp-link inventory')
        for row in rows:
            if protocol.get('measured_self_geometry') and row['phase'] not in {
                    'settle','route','prepare_pick','pick_approach','pick_hold','place_approach'}:
                geometry=row.get('measured_self_geometry')
                require(isinstance(geometry,dict) and geometry.get('passed') is True
                    and math.isfinite(geometry.get('minimum_distance_m',float('nan')))
                    and geometry['minimum_distance_m']>=0.,'measured_self_geometry_overlap_or_missing')
            for key,count in [('object_xyz',3),('object_velocity',6),('object_quat_xyzw',4),
                              ('object_to_hand_xyz',3),('object_to_hand_quat_xyzw',4),('root_xyz',3)]:
                vector=np.asarray(row[key],dtype=float)
                if vector.shape!=(count,) or not np.isfinite(vector).all():
                    raise ValueError('Malformed measured vector: '+key)
                if 'quat' in key and abs(np.linalg.norm(vector)-1)>1e-4:
                    raise ValueError('Nonunit quaternion: '+key)
            for key in ('object_bottom_z_m','target_support_contact_N','nonfoot_environment_contact_N','root_tilt_deg'):
                if not math.isfinite(row[key]): raise ValueError('Nonfinite measured scalar: '+key)
            measured=row['hand_target_contact_N']
            if set(measured)!=allowed or any(not math.isfinite(v) or v<0 for v in measured.values()):
                raise ValueError('Invalid named hand contact measurements')
            all_hand=row.get('all_hand_target_contact_N',measured)
            inventory=set(protocol.get('hand_body_names',allowed))
            if set(all_hand)!=inventory or any(not math.isfinite(v) or v<0 for v in all_hand.values()):
                raise ValueError('Invalid complete hand contact measurements')
            if any(abs(measured[n]-all_hand[n])>1e-6 for n in allowed):
                raise ValueError('Selected hand contact inventory differs')
        positions=np.asarray([r['object_xyz'] for r in rows])
        velocities=np.asarray([r['object_velocity'][:3] for r in rows])
        residual=np.linalg.norm(np.diff(positions,axis=0)-.01*(velocities[:-1]+velocities[1:]),axis=1)
        require(bool(np.all(residual<=.02)),'object_pose_velocity_discontinuity')
        times=np.asarray([r['time_s'] for r in rows])
        starts=np.asarray([r['interval_start_s'] for r in rows])
        require(bool(np.isfinite(times).all() and abs(times[0]-.02)<1e-8
                     and np.isfinite(starts).all() and np.allclose(times-starts,.02,atol=1e-8,rtol=0)
                     and np.allclose(starts[1:],times[:-1],atol=1e-8,rtol=0)),'clock_gap_or_nonfinite')
        require(all(r['root_xyz'][2]>=POLICY['minimum_root_height_m']
            and r['root_tilt_deg']<=POLICY['maximum_root_tilt_deg']
            and r['nonfoot_environment_contact_N']<=POLICY['maximum_nonfoot_environment_contact_N']
            for r in rows),'robot_safety')
        require(all(math.isfinite(r.get('nonhand_target_contact_N',0.)) and
                    0.<=r.get('nonhand_target_contact_N',0.)<=POLICY['maximum_nonhand_target_contact_N']
                    for r in rows),'forbidden_nonhand_target_contact')
        require(all(math.isfinite(r.get('forbidden_payload_environment_contact_N',0.)) and
                    0.<=r.get('forbidden_payload_environment_contact_N',0.)<=.1
                    for r in rows),'forbidden_payload_environment_contact')
        indices={phase:[i for i,r in enumerate(rows) if r['phase']==phase]
                 for phase in ('lift_hold','carry','release','place_hold')}
        require(all(indices.values()),'missing_physical_stage')
        if not all(indices.values()): raise ValueError('Incomplete measured stages')
        require(max(indices['lift_hold'])<min(indices['carry'])
                and max(indices['carry'])<min(indices['release'])
                and max(indices['release'])<min(indices['place_hold']),'physical_stage_order')
        for phase,duration in [('lift_hold',2.),('place_hold',2.)]:
            ids=indices[phase]
            require(times[ids[-1]]-times[ids[0]]>=duration-1e-8 and ids==list(range(ids[0],ids[-1]+1)),
                    phase+'_continuous_dwell')
        require(indices['place_hold'][-1]==len(rows)-1,'placement_not_terminal')
        held=rows[indices['lift_hold'][0]:indices['release'][0]]
        contacts=[sum(v>POLICY['minimum_finger_contact_N'] for n,v in r['hand_target_contact_N'].items()
                      if any(part in n for part in ('_thumb_','_index_','_middle_')))
                  >=POLICY['minimum_contact_links'] for r in held]
        metrics['held_contact_fraction']=sum(contacts)/len(contacts)
        require(metrics['held_contact_fraction']>=.9,'insufficient_measured_finger_contacts')
        rel=np.asarray([r['object_to_hand_xyz'] for r in held])
        drift=float(np.linalg.norm(rel-rel[0],axis=1).max())
        metrics['maximum_relative_translation_drift_m']=drift
        require(math.isfinite(drift) and drift<=.02,'object_slip')
        quat=np.asarray([r['object_to_hand_quat_xyzw'] for r in held])
        require(bool(np.isfinite(quat).all() and np.allclose(np.linalg.norm(quat,axis=1),1.,atol=1e-4)),
                'invalid_relative_orientation')
        angle=2*np.arccos(np.clip(np.abs(quat@quat[0]),0,1))
        require(bool(np.isfinite(angle).all() and angle.max()<=math.radians(15)),'object_rotation_slip')
        lifted=[rows[i] for i in indices['lift_hold']]
        require(all(r['object_bottom_z_m']-protocol['source_support_z_m']>=.05 for r in lifted),
                'insufficient_measured_lift_clearance')
        carry=[rows[i] for i in indices['carry']]
        distance=math.dist(lifted[0]['object_xyz'][:2],carry[-1]['object_xyz'][:2])
        metrics['carry_distance_m']=distance
        require(distance>=.5,'object_not_carried')
        final=[rows[i] for i in indices['place_hold']]
        for r in final:
            require(math.dist(r['object_xyz'],protocol['target_position_xyz_m'])<=.05,'placement_position')
            require(abs(r['object_bottom_z_m']-protocol['target_support_z_m'])<=.01,'placement_support_height')
            require(r['target_support_contact_N']>.1,'missing_target_support_contact')
            require(max(r.get('all_hand_target_contact_N',r['hand_target_contact_N']).values(),default=0.)<=.1,'hand_not_released')
            velocity=np.asarray(r['object_velocity'])
            require(bool(np.isfinite(velocity).all() and np.linalg.norm(velocity[:3])<=.03
                         and np.linalg.norm(velocity[3:])<=.1),'unstable_placement')
    except (KeyError,ValueError,TypeError,IndexError) as error:
        failures.append('invalid_or_missing_evidence:'+str(error))
    return dict(schema='rhg.native-physical-predicates.v1',physical_gates_passed=not failures,
        failures=sorted(set(failures)),metrics=metrics,policy=POLICY,
        whole_task_acceptance=False,scope='physical_predicates_require_separate_input_navigation_video_review')
