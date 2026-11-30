"""Native G1/Homie-v2 navigation in unchanged saved household collision meshes."""
import argparse
import atexit
import hashlib
import json
import math
from pathlib import Path
import shutil
import time
import faulthandler

from isaaclab.app import AppLauncher

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out',required=True,type=Path)
parser.add_argument('--duration',type=float,default=160.)
parser.add_argument('--assets',required=True,type=Path)
parser.add_argument('--calibration-speed',type=float)
parser.add_argument('--collision-dir',required=True,type=Path)
parser.add_argument('--task',required=True,type=Path)
parser.add_argument('--rug-contact-contract',required=True,type=Path)
parser.add_argument('--source-blend-sha256',required=True)
AppLauncher.add_app_launcher_args(parser)
args=parser.parse_args()
args.out.mkdir(parents=True,exist_ok=False)
faulthandler.dump_traceback_later(60,repeat=False)
launcher=AppLauncher(args);app=launcher.app;atexit.register(app.close)
faulthandler.cancel_dump_traceback_later()
print('Native CPU diagnostic app started',flush=True)

import torch
import isaaclab.sim as sim_utils
from isaaclab.assets import AssetBaseCfg
from isaaclab.envs import ManagerBasedEnv,ManagerBasedEnvCfg
from isaaclab.scene import InteractiveSceneCfg
from isaaclab.sensors import ContactSensorCfg
from isaaclab.utils import configclass
from isaaclab_arena.embodiments.g1.g1 import G1_CFG,G1WBCJointActionCfg,G1WBCJointEventCfg,G1WBCJointObservationsCfg
from isaaclab_arena_g1.g1_whole_body_controller.wbc_policy.policy import g1_homie_policy
from isaaclab_arena_g1.g1_whole_body_controller.wbc_policy.utils import g1 as model_utils
from isaaclab_arena_g1.g1_whole_body_controller.wbc_policy.config.configs import HomieV2Config
from protocol import RouteTracker,approach_heading_plan,contact_metrics,filtered_contact_peak,obstacle_meshes,summarize_navigation,wrap_angle,yaw_wxyz
from rug_contract import validate_rug_contract


root=Path(__file__).resolve().parent
for source in ('run_navigation.py','protocol.py','checked_runner.py','cpu_bootstrap.py','rug_contract.py'):
    shutil.copy2(root/source,args.out/('source_'+source))
def tensor(value):return value if isinstance(value,torch.Tensor) else value.torch
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def dump(name,value):(args.out/name).write_text(json.dumps(value,indent=2,allow_nan=False))

task_path=args.task
collision_dir=args.collision_dir
task=json.loads(task_path.read_text())
manifest=json.loads((collision_dir/'manifest.json').read_text())
robot_path=args.assets/'g1_29dof_with_hand_rev_1_0.usd'
if digest(robot_path)!='a7a2bab76981d19a1d76adecdfffec9b52afa34df9ba8e288ccedf410d3ce6bd':
    raise ValueError('Frozen native robot USD changed')
if digest(collision_dir/'house.usdc')!=manifest['usd_sha256']:
    raise ValueError('Frozen house collision USD changed')
if manifest['source_blend_sha256']!=args.source_blend_sha256:
    raise ValueError('House mesh source does not match explicitly frozen blend')
retrieved=[];native_retrieve=g1_homie_policy.retrieve_file_path
def retrieve_weights(path,force_download=False):
    if force_download:raise ValueError('Frozen policy cannot be refreshed')
    matches=list((args.assets/'policy').rglob(Path(path).name))
    if len(matches)!=1:raise ValueError('Missing or ambiguous frozen policy asset')
    local=matches[0]
    retrieved.append(dict(url=path,sha256=digest(local)))
    return local
g1_homie_policy.retrieve_file_path=retrieve_weights
def retrieve_model(path,force_download=False):
    if force_download:raise ValueError('Frozen model cannot be refreshed')
    local=args.assets/'wbc_robot_model'
    if path.endswith('.urdf'):local=local/Path(path).name
    if not local.exists():raise ValueError('Missing task-local native robot model')
    return str(local)
model_utils.retrieve_file_path=retrieve_model

route=task['route_waypoints_xy_m']
pick=task['pick']['approach_pose'];place=task['place']['approach_pose']
pick_xy=[pick['x_m'],pick['y_m']]
pick_index=next(i for i,p in enumerate(route) if math.dist(p,pick_xy)<1.e-5)
pick_yaw=math.radians(pick['yaw_deg']);place_yaw=math.radians(place['yaw_deg'])
heading_plan=approach_heading_plan(route,pick_index,pick_yaw,place_yaw)
calibration=args.calibration_speed is not None
if calibration and not 0<args.calibration_speed<=.3:raise ValueError('Invalid calibration speed')
start=dict(x_m=0.,y_m=0.,yaw_deg=0.) if calibration else task['robot_start_pose']
initial_yaw=math.radians(start['yaw_deg'])
required_rugs=[]
observed_rugs=required_rugs[:]
if args.rug_contact_contract:
    if calibration:raise ValueError('Calibration cannot accept a household rug contract')
    contract=json.loads(args.rug_contact_contract.read_text())
    observed_rugs,required_rugs=validate_rug_contract(contract,task,manifest,digest(task_path))
    shutil.copy2(args.rug_contact_contract,args.out/'rug_route_contract.json')
    shutil.copy2(collision_dir/'manifest.json',args.out/'source_collision_manifest.json')
all_paths=[path for paths in manifest['entity_prim_paths'].values() for path in paths]
def expression(path):return '{ENV_REGEX_NS}/House'+path[len('/House'):]
robot_cfg=G1_CFG.copy();robot_cfg.prim_path='{ENV_REGEX_NS}/Robot'
robot_cfg.spawn.usd_path=str(robot_path)
robot_cfg.init_state.pos=(start['x_m'],start['y_m'],.78)
robot_cfg.init_state.rot=(0.,0.,math.sin(initial_yaw/2),math.cos(initial_yaw/2))
material=sim_utils.RigidBodyMaterialCfg(static_friction=.8,dynamic_friction=.6,
    friction_combine_mode='multiply',restitution_combine_mode='multiply',restitution=0.)


@configclass
class HouseSceneCfg(InteractiveSceneCfg):
    robot=robot_cfg
    house=AssetBaseCfg(prim_path='{ENV_REGEX_NS}/House',spawn=sim_utils.UsdFileCfg(
        usd_path=str(collision_dir/'house.usdc')))
    body_contact=ContactSensorCfg(prim_path='{ENV_REGEX_NS}/Robot/.*',history_length=3)
    light=AssetBaseCfg(prim_path='/World/Light',spawn=sim_utils.DomeLightCfg(intensity=1000.))


scene_cfg=HouseSceneCfg(num_envs=1,env_spacing=30.)
obstacles=[] if calibration else obstacle_meshes(manifest['meshes'])
ankles=[side+'_ankle_'+axis+'_link' for side in ('left','right') for axis in ('pitch','roll')]
for body_index,body in enumerate(ankles if not calibration else []):
    setattr(scene_cfg,f'obstacle_{body_index}',ContactSensorCfg(
        prim_path='{ENV_REGEX_NS}/Robot/'+body,history_length=3,
        filter_prim_paths_expr=[expression(row['prim_path']) for row in obstacles]))
for index,identifier in enumerate(observed_rugs):
    for side in ('left','right'):
        setattr(scene_cfg,f'rug_{index}_{side}',ContactSensorCfg(
            prim_path='{ENV_REGEX_NS}/Robot/'+side+'_ankle_roll_link',history_length=3,
            filter_prim_paths_expr=[expression(p) for p in manifest['entity_prim_paths'][identifier]]))

cfg=ManagerBasedEnvCfg(scene=scene_cfg,
    observations=G1WBCJointObservationsCfg(),actions=G1WBCJointActionCfg(),events=G1WBCJointEventCfg(),
    decimation=4,seed=20261020,ui_window_class_type=None,
    sim=sim_utils.SimulationCfg(dt=.005,render_interval=4,device=args.device,physics_material=material))
started=time.monotonic()
dump('protocol.json',dict(task_sha256=digest(task_path),house_usd_sha256=manifest['usd_sha256'],
    source_blend_sha256=manifest['source_blend_sha256'],robot_usd_sha256=digest(robot_path),
    controller='native Arena G1/Homie-v2',physics_dt_s=.005,control_dt_s=.02,duration_limit_s=args.duration,
    maximum_command_speed_m_s=.22,maximum_command_yaw_rad_s=.5,waypoint_radius_m=.06,
    tracking='world_frame_bounded_PI_with_segment_heading',
    tracking_proportional_gain=.8,tracking_integral_gain=.35,integral_velocity_limit_m_s=.12,
    approach_heading_plan=heading_plan,approach_turn_clearance_distance_m=.4,
    obstacle_filters=obstacles,
    observed_rug_contacts=observed_rugs,
    rug_contact_contract_sha256=digest(args.rug_contact_contract) if args.rug_contact_contract else None,
    collision_manifest_sha256=digest(collision_dir/'manifest.json'),
    required_rug_contacts=required_rugs,calibration_speed_m_s=args.calibration_speed,
    all_furniture_static=True,friction_calibrated=False,
    root_pose_writes_after_initialization=0,whole_task_acceptance=False))
env=ManagerBasedEnv(cfg=cfg);robot=env.scene['robot'];env.reset()
state=tensor(robot.data.default_root_state).clone();origins=tensor(env.scene.env_origins)
state[0,:3]=origins[0]+torch.tensor([start['x_m'],start['y_m'],.78],device=env.device)
state[0,3:7]=torch.tensor([0.,0.,math.sin(initial_yaw/2),math.cos(initial_yaw/2)],device=env.device)
state[0,7:]=0.
robot.write_root_pose_to_sim(state[:,:7]);robot.write_root_velocity_to_sim(state[:,7:])
env.sim.forward();env.scene.update(.005)
actions=torch.zeros((1,env.action_manager.total_action_dim),device=env.device)
if actions.shape[1]!=50:raise ValueError('Unexpected native G1 action dimensions')
actions[:,:43]=tensor(robot.data.default_joint_pos);actions[:,-4]=.75
body_names=env.scene['body_contact'].body_names
action_term=env.action_manager.get_term('g1_action')
if set(body_names)!=set(robot.body_names):raise ValueError('Incomplete whole-body contact sensor')
for rug_index in range(len(observed_rugs)):
    for side in ('left','right'):
        if env.scene[f'rug_{rug_index}_{side}'].body_names!=[side+'_ankle_roll_link']:
            raise ValueError('Rug filtered sensor must cover exactly one foot')
for body_index,body in enumerate(ankles if not calibration else []):
    if env.scene[f'obstacle_{body_index}'].body_names!=[body]:
        raise ValueError('Obstacle sensor must cover exactly one ankle body')
dump('runtime.json',dict(weights=retrieved,body_names=body_names,robot_body_names=robot.body_names,joint_names=robot.joint_names,
    controller_file=g1_homie_policy.__file__,controller_sha256=digest(g1_homie_policy.__file__),
    wbc_urdf_sha256=digest(args.assets/'wbc_robot_model/g1_29dof_with_hand.urdf'),
    compute_device=str(env.device),gpu=torch.cuda.get_device_name(0) if str(env.device).startswith('cuda') else None,
    torch_version=torch.__version__,
    sdk_quaternion_order='xyzw',trajectory_quaternion_order='wxyz',harness_sha256=digest(__file__),
    native_default_enable_waist=HomieV2Config().enable_waist,
    runtime_supplemental_info_class=type(action_term.robot_model.supplemental_info).__name__,
    body_contact_measurement='unfiltered_net_forces_w',self_collisions_enabled=robot_cfg.spawn.articulation_props.enabled_self_collisions,
    waypoint_count=len(route),pick_waypoint_index=pick_index))
index=1;phase='settle';pick_done=False;hold_started=None;rows=[];done=False;stop_reason=None
tracker=RouteTracker()
with (args.out/'trajectory.jsonl').open('x') as stream,torch.inference_mode():
    for step in range(math.ceil(args.duration/.02)):
        now=step*.02
        xyz=(tensor(robot.data.root_pos_w)-origins)[0].cpu().tolist()
        q=tensor(robot.data.root_quat_w)[0].cpu().tolist();quat=[q[3],q[0],q[1],q[2]]
        yaw=yaw_wxyz(quat);goal=route[index];goal_yaw=None
        if now>=2. and calibration:
            phase='calibration';actions[0,-7:-4]=torch.tensor([args.calibration_speed,0.,0.],device=env.device)
        elif now>=2.:
            phase='route'
            approach=heading_plan.get(index)
            if approach:
                goal_yaw=approach['heading'];phase=approach['phase']
            reached=math.dist(xyz[:2],goal)<=.06
            faced=goal_yaw is None or abs(wrap_angle(goal_yaw-yaw))<.10
            if reached and faced:
                if index==pick_index and not pick_done:
                    phase='pick_hold';hold_started=now if hold_started is None else hold_started
                    if now-hold_started>=1.:
                        pick_done=True;index+=1;hold_started=None
                elif index==len(route)-1:
                    phase='place_hold';hold_started=now if hold_started is None else hold_started
                    if now-hold_started>=2.:done=True
                else:index+=1
            elif hold_started is not None:hold_started=None
            vx,vy,wz=tracker.command(xyz[:2],yaw,goal,route[max(0,index-1)],.02,goal_yaw,
                turn_first=bool(approach))
            actions[0,-7:-4]=torch.tensor([vx,vy,wz],device=env.device)
        env.step(actions)
        xyz=(tensor(robot.data.root_pos_w)-origins)[0].cpu().tolist()
        q=tensor(robot.data.root_quat_w)[0].cpu().tolist();quat=[q[3],q[0],q[1],q[2]]
        forces=env.scene['body_contact'].data.net_forces_w
        if forces is None:raise ValueError('No measured whole-body net contact forces')
        force_vectors=tensor(forces)[0].cpu().tolist()
        contacts=contact_metrics(body_names,force_vectors)
        contact=contacts['nonfoot_scene_contact_N']
        obstacle_contacts=[];obstacle_peak=0.
        for body_index,body in enumerate(ankles if not calibration else []):
            values=env.scene[f'obstacle_{body_index}'].data.force_matrix_w
            if values is None:raise ValueError('Missing exact ankle-obstacle contact matrix')
            matrix=tensor(values).reshape(-1,3).cpu().tolist()
            if len(matrix)!=len(obstacles):raise ValueError('Unexpected obstacle contact matrix shape')
            for obstacle,vector in zip(obstacles,matrix):
                measured=filtered_contact_peak([vector]);obstacle_peak=max(obstacle_peak,measured)
                if measured>.01:
                    obstacle_contacts.append(dict(body=body,obstacle=obstacle['name'],
                        entity_id=obstacle['entity_id'],prim_path=obstacle['prim_path'],force_w_N=vector))
        rug_contacts={};rug_foot_contacts={};rug_raw_contacts={}
        for rug_index,identifier in enumerate(observed_rugs):
            peak=0.
            for side in ('left','right'):
                values=env.scene[f'rug_{rug_index}_{side}'].data.force_matrix_w
                if values is None:raise ValueError('No exact rug contact matrix')
                vectors=tensor(values).reshape(-1,3).cpu().tolist()
                if len(vectors)!=len(manifest['entity_prim_paths'][identifier]):
                    raise ValueError('Incomplete rug mesh partner coverage')
                measured=filtered_contact_peak(vectors)
                rug_raw_contacts[identifier+':'+side]=vectors
                rug_foot_contacts[identifier+':'+side]=measured
                peak=max(peak,measured)
            rug_contacts[identifier]=peak
        row=dict(time_s=(step+1)*.02,root_xyz=xyz,root_quat_wxyz=quat,phase=phase,
                 root_velocity_w=tensor(robot.data.root_vel_w)[0].cpu().tolist(),
                 body_positions_w_m=tensor(robot.data.body_pos_w)[0].cpu().tolist(),
                 joint_positions_rad=tensor(robot.data.joint_pos)[0].cpu().tolist(),
                 target_waypoint_index=index,command_body_velocity=actions[0,-7:-4].cpu().tolist(),
                 body_net_contact_forces_w_N=force_vectors,**contacts,rug_contact_N=rug_contacts,
                 rug_foot_contact_N=rug_foot_contacts,ankle_obstacle_contacts=obstacle_contacts,
                 rug_foot_contact_vectors_w_N=rug_raw_contacts,
                 maximum_ankle_obstacle_contact_N=obstacle_peak,tracking_integral_velocity=tracker.integral[:])
        rows.append(row);stream.write(json.dumps(row,allow_nan=False)+'\n')
        w,x,y,z=quat;tilt=math.degrees(math.acos(max(-1.,min(1.,1-2*(x*x+y*y)))))
        if xyz[2]<.5 or tilt>40.:stop_reason='fall_or_excessive_tilt'
        elif contact>20.:stop_reason='nonfoot_scene_collision'
        elif obstacle_peak>20.:stop_reason='ankle_obstacle_collision'
        if step%100==0:
            stream.flush();print(json.dumps(dict(step=step,position=xyz,waypoint=index,phase=phase,contact_N=contact)),flush=True)
        if done or stop_reason:break
if calibration:
    steady=[row for row in rows if row['time_s']>=5.]
    interval=steady[-1]['time_s']-steady[0]['time_s']
    result=dict(scope='native_homie_constant_speed_flat_ground_calibration',whole_task_acceptance=False,
        command_speed_m_s=args.calibration_speed,steady_duration_s=interval,
        mean_world_velocity_m_s=[(steady[-1]['root_xyz'][i]-steady[0]['root_xyz'][i])/interval for i in range(2)],
        maximum_nonfoot_contact_N=max(row['nonfoot_scene_contact_N'] for row in rows),passed=False,
        note='Calibration only; passed remains false because this is not a task route.')
else:
    result=summarize_navigation(rows,route,pick_index=pick_index,pick_yaw=pick_yaw,place_yaw=place_yaw,
        required_rugs=required_rugs,reset_count=1,root_pose_write_count=1)
result.update(wall_elapsed_s=time.monotonic()-started,stop_reason=stop_reason,
              maximum_observed_rug_contact_N={identifier:max(row['rug_contact_N'][identifier] for row in rows) for identifier in observed_rugs},
              trajectory_sha256=digest(args.out/'trajectory.jsonl'),protocol_sha256=digest(args.out/'protocol.json'))
dump('summary.json',result);print(json.dumps(result),flush=True)
env.close()
if not result['passed']:raise SystemExit(2)
