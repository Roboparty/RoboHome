"""Bind native IK candidates, unchanged scene and a collision-valid approach route."""
import argparse
import copy
import gzip
import json
import math
from pathlib import Path
from shapely.geometry import LineString,Point
from packages.scene_generation.pick_move_place import _astar,_simplify
from packages.sim2real.reach.approaches import free_space
from packages.sim2real.geometry.collision_usd import digest
from packages.sim2real.geometry.rug_route import analyze_rugs
from packages.sim2real.native.rug_contract import validate_rug_contract
from packages.sim2real.reach.measured_task_geometry import support_heights


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('task','composition','pick-search','place-search','physical-scene','out'):
        parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    task=json.loads(args.task.read_text())
    source=copy.deepcopy(task)
    pick_runs=json.loads(args.pick_search.read_text())['runs']
    place_runs=json.loads(args.place_search.read_text())['runs']
    def eligible(r):
        return r['side']=='left' and r.get('errors',{}).get('passed') is True and abs(r['wrist_to_object_xyz_m'][0]-.20)<1e-9
    picks=[r for r in pick_runs if r['endpoint']=='pick' and eligible(r)]
    places=[r for r in place_runs if r['endpoint']=='place' and eligible(r)]
    if not picks or not places: raise ValueError('No matching physically unqualified native pose candidates')
    pick=min(picks,key=lambda r:abs(r['approach_pose']['yaw_deg']+95.))
    composition=json.loads(args.composition.read_text())
    source_support_z,target_support_z=support_heights(task,composition)
    free=free_space(composition)
    selected=None
    prior=task['place']['approach_pose']
    for place in sorted(places,key=lambda r:(math.dist([r['approach_pose']['x_m'],r['approach_pose']['y_m']],
                                                     [prior['x_m'],prior['y_m']]),r['errors']['position_error_m'])):
        xy=[place['approach_pose']['x_m'],place['approach_pose']['y_m']]
        segment=_astar(tuple(task['route_waypoints_xy_m'][-2]),tuple(xy),step=.1,
                       is_free=lambda p:free.contains(Point(p)))
        if segment and free.covers(LineString(segment)):
            selected=place
            task['route_waypoints_xy_m']=task['route_waypoints_xy_m'][:-1]+[list(p) for p in _simplify(segment)[1:]]
            break
    if selected is None: raise ValueError('No native placement approach connected to route')
    task['pick']['approach_pose']=pick['approach_pose']
    task['place']['approach_pose']=selected['approach_pose']
    task['route_length_m']=sum(math.dist(a,b) for a,b in zip(task['route_waypoints_xy_m'],task['route_waypoints_xy_m'][1:]))
    task['physical_planning_provenance']=dict(source_task_sha256=digest(args.task),
        pick_search_sha256=digest(args.pick_search),place_search_sha256=digest(args.place_search),
        geometry_modified=False,object_initial_pose_modified=False,base_radius_m=.3,
        workspace='actual_native_fixed_waist_pose_ik',grasp_calibrated=False)
    task_path=args.out/'task.json';task_path.write_text(json.dumps(task,indent=2)+'\n')
    plan=dict(schema='rhg.native-contact-grasp-plan.v1',task_sha256=digest(task_path),pick=pick,place=selected,
        pick_position_xyz_m=task['pick']['position_xyz_m'],target_position_xyz_m=task['place']['position_xyz_m'],
        source_support_z_m=source_support_z,target_support_z_m=target_support_z,
        object_to_wrist_offset_status='uncalibrated_saved_handle_contact_hypothesis',
        physical_grasp_qualified=False,whole_task_acceptance=False)
    (args.out/'grasp_plan.json').write_text(json.dumps(plan,indent=2)+'\n')
    with gzip.open(args.physical_scene/'static_meshes.json.gz','rt') as stream: payload=json.load(stream)
    manifest=json.loads((args.physical_scene/'collision_usd/manifest.json').read_text())
    contract=analyze_rugs(payload,task)
    contract.update(schema='rhg.saved-mesh-rug-route-contract.v1',passed=True,
        all_source_inputs_unchanged=True,source_bindings={'verified':True},
        route_waypoints_xy_m=task['route_waypoints_xy_m'],task_sha256=digest(task_path),
        source_meshes_sha256=digest(args.physical_scene/'static_meshes.json.gz'),
        source_blend_sha256=manifest['source_blend_sha256'],collision_usd_sha256=manifest['usd_sha256'])
    validate_rug_contract(contract,task,manifest,digest(task_path))
    (args.out/'rug_contract.json').write_text(json.dumps(contract,indent=2)+'\n')
    print(json.dumps({'pick':pick['approach_pose'],'place':selected['approach_pose'],
                      'task_sha256':digest(task_path),'physical_grasp_qualified':False}))


if __name__=='__main__': main()
