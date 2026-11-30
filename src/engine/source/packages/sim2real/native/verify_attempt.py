"""Independently recompute native route evidence; a masked exit zero is insufficient."""
import argparse
import hashlib
import json
import math
from pathlib import Path

if __package__:
    from .protocol import contact_metrics,filtered_contact_peak,summarize_navigation
    from .rug_contract import checked_rugs,validate_rug_contract
else:
    from protocol import contact_metrics,filtered_contact_peak,summarize_navigation
    from rug_contract import checked_rugs,validate_rug_contract


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def checked_contacts(row,names,obstacle_paths,physical_contract=None):
    try:
        result=contact_metrics(names,row['body_net_contact_forces_w_N'])
        if physical_contract is not None:
            unfiltered=result['nonfoot_scene_contact_N']
            if not math.isfinite(row['unfiltered_nonfoot_net_contact_N']) or abs(
                    row['unfiltered_nonfoot_net_contact_N']-unfiltered)>1e-5:
                raise ValueError('Unfiltered physical contact differs from raw vectors')
            allowed=set(physical_contract['allowed_grasp_links'])
            if not allowed.issubset(names): raise ValueError('Unknown permitted hand identity')
            vectors=[v if n not in allowed else [0.,0.,0.] for n,v in zip(names,row['body_net_contact_forces_w_N'])]
            environment_peak=contact_metrics(names,vectors)['nonfoot_scene_contact_N']
            for record in row['hand_environment_contacts']:
                if (record['body'] not in physical_contract['environment_body_names']
                        or record['partner'] not in physical_contract['hand_environment_partner_paths']):
                    raise ValueError('Unknown physical environment contact identity')
                environment_peak=max(environment_peak,filtered_contact_peak([record['force_w_N']]))
            result['nonfoot_scene_contact_N']=environment_peak
        ankles={side+'_ankle_'+axis+'_link' for side in ('left','right') for axis in ('pitch','roll')}
        peak=0.;seen=set()
        for contact in row['ankle_obstacle_contacts']:
            key=(contact['body'],contact['prim_path'])
            if key in seen or key[0] not in ankles or key[1] not in obstacle_paths:
                raise ValueError('Invalid filtered obstacle identity')
            seen.add(key);peak=max(peak,filtered_contact_peak([contact['force_w_N']]))
        result['maximum_ankle_obstacle_contact_N']=peak
        for key,value in result.items():
            if not math.isfinite(row[key]) or abs(row[key]-value)>max(.010001,1e-5*value):
                raise ValueError('Contact summary differs from raw force vectors: '+key)
        return result
    except (KeyError,TypeError,IndexError) as error:
        raise ValueError('Missing or invalid raw contact evidence') from error


def verify(output,task_path,expected_contract_sha=None):
    task=json.loads(task_path.read_text())
    config=json.loads((output/'protocol.json').read_text());runtime=json.loads((output/'runtime.json').read_text())
    saved=json.loads((output/'summary.json').read_text())
    if expected_contract_sha is not None and (not expected_contract_sha
            or config.get('rug_contact_contract_sha256')!=expected_contract_sha):
        raise ValueError('Requested rug contract was not used by this attempt')
    if config['task_sha256']!=sha(task_path):raise ValueError('Task hash mismatch')
    if saved['trajectory_sha256']!=sha(output/'trajectory.jsonl') or saved['protocol_sha256']!=sha(output/'protocol.json'):
        raise ValueError('Recorded artifact hash mismatch')
    if (runtime['body_contact_measurement']!='unfiltered_net_forces_w'
            or runtime['self_collisions_enabled'] is not False):raise ValueError('Unsupported sensor contract')
    names=runtime.get('body_names');robot_names=runtime.get('robot_body_names')
    for coverage in (names,robot_names):
        if (not isinstance(coverage,list) or not coverage
                or any(not isinstance(name,str) or not name for name in coverage)
                or len(coverage)!=len(set(coverage))):
            raise ValueError('Invalid body contact coverage')
    if set(names)!=set(robot_names):raise ValueError('Incomplete body contact coverage')
    paths={row['prim_path'] for row in config['obstacle_filters']}
    if not paths:raise ValueError('No saved obstacle filters')
    observed=None
    if config.get('rug_contact_contract_sha256'):
        contract_path=output/'rug_route_contract.json';manifest_path=output/'source_collision_manifest.json'
        if sha(contract_path)!=config['rug_contact_contract_sha256'] or sha(manifest_path)!=config['collision_manifest_sha256']:
            raise ValueError('Rug contract artifact hash mismatch')
        manifest=json.loads(manifest_path.read_text());contract=json.loads(contract_path.read_text())
        if manifest['usd_sha256']!=config['house_usd_sha256'] or manifest['source_blend_sha256']!=config['source_blend_sha256']:
            raise ValueError('Rug contract belongs to a different scene')
        observed,required=validate_rug_contract(contract,task,manifest,sha(task_path))
        if required!=config['required_rug_contacts'] or observed!=config['observed_rug_contacts']:
            raise ValueError('Rug contact obligations changed')
    physical_contract=None
    if config.get('navigation_nonfoot_contact_contract') is not None:
        if config['navigation_nonfoot_contact_contract']!='partner_classified_environment_v1':
            raise ValueError('Unknown physical navigation contact contract')
        physical_path=output/'physical_protocol.json'
        if sha(physical_path)!=config.get('physical_contact_protocol_sha256'):
            raise ValueError('Physical navigation contact contract hash mismatch')
        physical_contract=json.loads(physical_path.read_text())
    rows=[]
    with (output/'trajectory.jsonl').open() as stream:
        for line in stream:
            row=json.loads(line);row.update(checked_contacts(row,names,paths,physical_contract))
            if observed is not None:
                counts={identifier:len(manifest['entity_prim_paths'][identifier]) for identifier in observed}
                row['rug_contact_N']=checked_rugs(row,observed,counts)
            rows.append(row)
    if physical_contract is not None:
        from packages.sim2real.native.verify_physical_attempt import recompute
        if observed is None: raise ValueError('Physical navigation requires bound scene and rug inventory')
        plan_path=output/'source_grasp_plan.json'
        if sha(plan_path)!=physical_contract['grasp_plan_sha256']:
            raise ValueError('Physical navigation grasp plan binding differs')
        side=json.loads(plan_path.read_text())['pick']['side']
        if set(physical_contract['allowed_grasp_links'])!={n for n in physical_contract['hand_body_names'] if n.startswith(side+'_')}:
            raise ValueError('Permitted hand differs from frozen physical plan')
        dynamic_path=output/'source_dynamic_target.json'
        if sha(dynamic_path)!=physical_contract['dynamic_target_sha256']:
            raise ValueError('Physical navigation dynamic target binding differs')
        recompute(rows,physical_contract,runtime,task,manifest,json.loads(dynamic_path.read_text()))
    route=task['route_waypoints_xy_m'];pick=task['pick']['approach_pose'];place=task['place']['approach_pose']
    index=next(i for i,p in enumerate(route) if math.dist(p,[pick['x_m'],pick['y_m']])<1e-5)
    recomputed=summarize_navigation(rows,route,pick_index=index,pick_yaw=math.radians(pick['yaw_deg']),
        place_yaw=math.radians(place['yaw_deg']),required_rugs=config['required_rug_contacts'],
        reset_count=1,root_pose_write_count=1)
    if saved['stop_reason'] is not None:
        recomputed['passed']=False
        recomputed['reasons']=sorted(set(recomputed['reasons'])|{saved['stop_reason']})
    if observed is not None:
        recomputed['maximum_observed_rug_contact_N']={identifier:max(row['rug_contact_N'][identifier] for row in rows) for identifier in observed}
    return dict(saved_passed=saved['passed'],recomputed=recomputed,raw_contacts_recomputed=True,
        verifier_sha256=sha(__file__),rug_validator_sha256=sha(Path(__file__).with_name('rug_contract.py')),
        expected_contract_sha256=expected_contract_sha,task_sha256=sha(task_path),
        artifact_hashes_match=True,passed=recomputed['passed'],whole_task_acceptance=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--attempt',required=True,type=Path);parser.add_argument('--task',required=True,type=Path)
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--expected-contract',type=Path)
    args=parser.parse_args()
    try:result=verify(args.attempt,args.task,sha(args.expected_contract) if args.expected_contract else None)
    except (ValueError,KeyError,TypeError,OSError,StopIteration) as error:
        result=dict(passed=False,whole_task_acceptance=False,error=str(error),raw_contacts_recomputed=False)
    args.out.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print(json.dumps(result),flush=True)
    raise SystemExit(0 if result['passed'] else 2)
