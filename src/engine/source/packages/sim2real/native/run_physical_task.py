"""Native G1 physical grasp/carry/release with same-run rendered video."""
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
parser.add_argument('--physical-scene',required=True,type=Path)
parser.add_argument('--grasp-plan',required=True,type=Path)
parser.add_argument('--payload-screen',required=True,type=Path)
AppLauncher.add_app_launcher_args(parser)
args=parser.parse_args()
args.out.mkdir(parents=True,exist_ok=False)
faulthandler.dump_traceback_later(60,repeat=False)
launcher=AppLauncher(args);app=launcher.app;atexit.register(app.close)
faulthandler.cancel_dump_traceback_later()
print('Native CPU diagnostic app started',flush=True)

import torch
import isaaclab.sim as sim_utils
from isaaclab.assets import AssetBaseCfg,RigidObjectCfg
from isaaclab.envs import ManagerBasedEnv,ManagerBasedEnvCfg
from isaaclab.scene import InteractiveSceneCfg
from isaaclab.sensors import ContactSensorCfg,CameraCfg
from isaaclab.utils import configclass
from isaaclab_arena.embodiments.g1.g1 import G1_CFG,G1WBCJointActionCfg,G1WBCJointEventCfg,G1WBCJointObservationsCfg
from isaaclab_arena_g1.g1_whole_body_controller.wbc_policy.policy import g1_homie_policy
from isaaclab_arena_g1.g1_whole_body_controller.wbc_policy.utils import g1 as model_utils
from isaaclab_arena_g1.g1_whole_body_controller.wbc_policy.config.configs import HomieV2Config
from protocol import RouteTracker,approach_heading_plan,contact_metrics,filtered_contact_peak,obstacle_meshes,summarize_navigation,wrap_angle,yaw_wxyz
from rug_contract import validate_rug_contract
from manipulation import Manipulation
from physical_evidence import evaluate_physical,POLICY
import numpy as np
from scipy.spatial.transform import Rotation
import imageio_ffmpeg
import xml.etree.ElementTree as ET
from pxr import Usd,UsdPhysics,UsdShade
from packages.sim2real.reach.grasp_geometry import pose_errors
from packages.sim2real.reach.solver_profile import POSTURE_COST


root=Path(__file__).resolve().parent
for source in ('run_physical_task.py','protocol.py','manipulation.py','physical_evidence.py','rug_contract.py'):
    shutil.copy2(root/source,args.out/('source_'+source))
def tensor(value):return value if isinstance(value,torch.Tensor) else value.torch
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def dump(name,value):(args.out/name).write_text(json.dumps(value,indent=2,allow_nan=False))

def material_properties(view):
    value=view.get_material_properties()
    if isinstance(value,torch.Tensor): value=value.detach().cpu().numpy()
    elif hasattr(value,'numpy'): value=value.numpy()
    value=np.asarray(value)
    if value.ndim!=3 or value.shape[-1]!=3 or not np.isfinite(value).all():
        raise ValueError('Invalid effective physics material properties')
    return dict(api='root_physx_view.get_material_properties',shape=list(value.shape),
        columns=['static_friction','dynamic_friction','restitution'],values=value.tolist(),
        shape_index_to_collider_mapping_unavailable=True)

def bound_materials(stage,root_path):
    records=[]
    for prim in stage.Traverse():
        if not str(prim.GetPath()).startswith(root_path) or not prim.HasAPI(UsdPhysics.CollisionAPI): continue
        material,_=UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial(materialPurpose='physics')
        item=dict(collider_path=str(prim.GetPath()),bound_material_path=None)
        if material:
            source=material.GetPrim();item['bound_material_path']=str(source.GetPath())
            physics=UsdPhysics.MaterialAPI(source)
            item.update(static_friction=physics.GetStaticFrictionAttr().Get(),
                dynamic_friction=physics.GetDynamicFrictionAttr().Get(),restitution=physics.GetRestitutionAttr().Get())
            for name in ('frictionCombineMode','restitutionCombineMode'):
                attr=source.GetAttribute('physxMaterial:'+name)
                item[name]=attr.Get() if attr and attr.HasValue() else None
        records.append(item)
    return records

task_path=args.task
collision_dir=args.collision_dir
task=json.loads(task_path.read_text())
grasp_plan=json.loads(args.grasp_plan.read_text())
payload_screen=json.loads(args.payload_screen.read_text())
if not payload_screen['passed'] or payload_screen['plan_sha256']!=digest(args.grasp_plan):
    raise ValueError('Missing passing bound cooked-payload screen')
if not payload_screen.get('held_hand_envelope',{}).get('passed'):
    raise ValueError('Missing partially closed hand path envelope')
if (not payload_screen.get('hand_self_domain',{}).get('passed')
        or payload_screen.get('hand_self_domain_sha256')!=grasp_plan.get('hand_self_domain_sha256')):
    raise ValueError('Missing bound native hand self domain')
shutil.copy2(args.payload_screen,args.out/'source_payload_screen.json')
dynamic=json.loads((args.physical_scene/'dynamic_target.json').read_text())
shutil.copy2(task_path,args.out/'source_task.json')
shutil.copy2(args.grasp_plan,args.out/'source_grasp_plan.json')
shutil.copy2(args.physical_scene/'dynamic_target.json',args.out/'source_dynamic_target.json')
if grasp_plan['task_sha256']!=digest(task_path): raise ValueError('Grasp plan task binding differs')
if dynamic['target_sha256']!=digest(args.physical_scene/'target.usdc'): raise ValueError('Target mesh changed')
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
    target=RigidObjectCfg(prim_path='{ENV_REGEX_NS}/TaskObject',
        spawn=sim_utils.UsdFileCfg(usd_path=str(args.physical_scene/'target.usdc'),activate_contact_sensors=True),
        init_state=RigidObjectCfg.InitialStateCfg(pos=tuple(task['pick']['position_xyz_m'])))
    camera=CameraCfg(prim_path='/World/TaskCamera',update_period=.1,height=720,width=960,
        data_types=['rgb'],spawn=sim_utils.PinholeCameraCfg(focal_length=20.,horizontal_aperture=36.,
                                                        clipping_range=(.1,100.)))


scene_cfg=HouseSceneCfg(num_envs=1,env_spacing=30.)
hand_bodies=[e.attrib['name'] for e in ET.parse(args.assets/'wbc_robot_model/g1_29dof_with_hand.urdf').getroot().findall('link')
             if '_hand_' in e.attrib['name']]
arm_bodies=[side+'_'+joint+'_link' for side in ('left','right') for joint in
            ('shoulder_pitch','shoulder_roll','shoulder_yaw','elbow','wrist_roll','wrist_pitch','wrist_yaw')]
robot_stage=Usd.Stage.Open(str(robot_path))
native_body_names=[p.GetName() for p in robot_stage.Traverse() if p.HasAPI(UsdPhysics.RigidBodyAPI)]
nonhand_target_bodies=[n for n in native_body_names if n not in hand_bodies]
environment_bodies=hand_bodies+arm_bodies
for i,body in enumerate(environment_bodies):
    setattr(scene_cfg,f'hand_environment_{i}',ContactSensorCfg(
        prim_path='{ENV_REGEX_NS}/Robot/'+body,history_length=1,
        filter_prim_paths_expr=[expression(path) for path in all_paths]))
support_paths=manifest['entity_prim_paths'][task['source_support_entity_id']]+manifest['entity_prim_paths'][task['target_support_entity_id']]
target_partners=['{ENV_REGEX_NS}/Robot/'+body for body in hand_bodies]+[expression(path) for path in support_paths]
setattr(scene_cfg,'target_contacts',ContactSensorCfg(prim_path='{ENV_REGEX_NS}/TaskObject',history_length=1,
    filter_prim_paths_expr=target_partners))
setattr(scene_cfg,'target_arm_contacts',ContactSensorCfg(prim_path='{ENV_REGEX_NS}/TaskObject',history_length=1,
    filter_prim_paths_expr=['{ENV_REGEX_NS}/Robot/'+body for body in nonhand_target_bodies]))
setattr(scene_cfg,'target_environment_contacts',ContactSensorCfg(prim_path='{ENV_REGEX_NS}/TaskObject',history_length=1,
    filter_prim_paths_expr=[expression(path) for path in all_paths]))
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
    sim=sim_utils.SimulationCfg(dt=.005,render_interval=4,device=args.device,physics_material=material,
                               enable_scene_query_support=True))
started=time.monotonic()
dump('protocol.json',dict(task_sha256=digest(task_path),house_usd_sha256=manifest['usd_sha256'],
    source_blend_sha256=manifest['source_blend_sha256'],robot_usd_sha256=digest(robot_path),
    controller='native Arena G1/Homie-v2',physics_dt_s=.005,control_dt_s=.02,duration_limit_s=args.duration,
    maximum_command_speed_m_s=.22,maximum_command_yaw_rad_s=.5,waypoint_radius_m=.06,
    tracking='world_frame_bounded_PI_with_segment_heading',
    tracking_proportional_gain=.8,tracking_integral_gain=.35,integral_velocity_limit_m_s=.12,
    manipulation_heading_integral_gain=.35,heading_integral_rate_limit_rad_s=.2,
    approach_heading_plan=heading_plan,approach_turn_clearance_distance_m=.4,
    obstacle_filters=obstacles,
    observed_rug_contacts=observed_rugs,
    rug_contact_contract_sha256=digest(args.rug_contact_contract) if args.rug_contact_contract else None,
    collision_manifest_sha256=digest(collision_dir/'manifest.json'),
    required_rug_contacts=required_rugs,calibration_speed_m_s=args.calibration_speed,
    all_furniture_static=True,friction_calibrated=False,
    root_pose_writes_after_initialization=0,whole_task_acceptance=False))
env=ManagerBasedEnv(cfg=cfg);robot=env.scene['robot'];env.reset()
camera=env.scene['camera'];target_object=env.scene['target']
if set(native_body_names)!=set(robot.body_names): raise ValueError('Incomplete target/robot contact coverage')
from pxr import UsdGeom,UsdShade,Sdf,Gf
import omni.usd
from packages.sim2real.native.approach_motion import visible_ceiling_paths,turn_before_translation
hidden_ceiling_paths=visible_ceiling_paths(manifest['meshes'])
stage=omni.usd.get_context().get_stage()
from packages.sim2real.native.cooked_geometry import target_collision_representation
dump('target_cooked_collision.json',target_collision_representation(stage))
for ceiling_path in hidden_ceiling_paths:
    prim=stage.GetPrimAtPath('/World/envs/env_0'+ceiling_path)
    if not prim.IsValid(): raise ValueError('Missing ceiling visual prim '+ceiling_path)
    UsdGeom.Imageable(prim).MakeInvisible()
display_colors={'Robot':(.03,.25,.36),'TaskObject':(.8,.08,.035)}
for name,color in display_colors.items():
    material=UsdShade.Material.Define(stage,'/World/TaskDisplay/'+name)
    shader=UsdShade.Shader.Define(stage,material.GetPath().AppendChild('Surface'))
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
    shader.CreateInput('roughness',Sdf.ValueTypeNames.Float).Set(.7)
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(),'surface')
    prim=stage.GetPrimAtPath('/World/envs/env_0/'+name)
    UsdShade.MaterialBindingAPI.Apply(prim).Bind(material,materialPurpose='preview',
                                              bindingStrength=UsdShade.Tokens.strongerThanDescendants)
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
manipulator=Manipulation(robot,action_term.robot_model,grasp_plan,target_object,
    args.assets/'g1_29dof_with_hand_rev_1_0.usd')
from packages.sim2real.native.self_geometry import SelfGeometry
self_geometry=SelfGeometry(args.assets/'g1_29dof_with_hand_rev_1_0.usd',robot.body_names,manipulator.side)
from packages.sim2real.native.arm_control import arm_gravity_efforts,arm_velocity_targets,ARM_COMMAND_SPEED_RAD_S
gravity_arm_indices=[robot.joint_names.index(name) for name in manipulator.arm_names]
native_velocity_limits=tensor(robot.data.joint_vel_limits).cpu().numpy()
previous_joint_commands=None
physical_protocol=dict(target_position_xyz_m=task['place']['position_xyz_m'],
    measured_self_geometry=self_geometry.protocol,
    source_support_z_m=grasp_plan['source_support_z_m'],target_support_z_m=grasp_plan['target_support_z_m'],
    object_pose_writes_after_initialization=0,robot_pose_writes_after_initialization=0,
    attachments_created=0,duplicate_static_target_count=0,policy=POLICY,
    render_only_hidden_ceiling_paths=hidden_ceiling_paths,ceiling_collision_unchanged=True,
    render_only_display_colors=display_colors,
    sdk_posture_task_cost=POSTURE_COST,
    entry_self_collision_barrier=grasp_plan.get('entry_self_collision_barrier'),
    arm_gravity_compensation=dict(api='robot.data.gravity_compensation_forces',
        num_base_dofs=robot.num_base_dofs,joint_names=manipulator.arm_names,
        native_pd_gains_unchanged=True,native_effort_limits_unchanged=True),
    reduced_ik_frame='nominal_model_torso_from_measured_USD_body_and_source_joint_frame_mapping',
    torso_frame_binding=manipulator.torso_frame_protocol,
    manipulation_base_control='simultaneous_bounded_xy_and_heading_PI',
    arm_velocity_feedforward='finite_difference_of_rate_limited_position_commands_selected_arm_only',
    arm_position_command_speed_limit_rad_s=ARM_COMMAND_SPEED_RAD_S,
    nominal_torso_matrix=manipulator.nominal_torso.tolist(),
    joint_stiffness_Nm_rad=tensor(robot.data.joint_stiffness)[0].cpu().tolist(),
    joint_damping_Nm_s_rad=tensor(robot.data.joint_damping)[0].cpu().tolist(),
    joint_effort_limits_Nm=tensor(robot.data.joint_effort_limits)[0].cpu().tolist(),
    joint_velocity_limits_rad_s=native_velocity_limits[0].tolist(),
    effective_arm_actuator=dict(joint_names=robot.actuators['arms'].joint_names,
        stiffness=tensor(robot.actuators['arms'].stiffness).cpu().tolist(),
        damping=tensor(robot.actuators['arms'].damping).cpu().tolist(),
        effort_limit=tensor(robot.actuators['arms'].effort_limit).cpu().tolist(),
        velocity_limit=tensor(robot.actuators['arms'].velocity_limit).cpu().tolist()),
    effective_hand_actuator=dict(joint_names=robot.actuators['hands'].joint_names,
        stiffness=tensor(robot.actuators['hands'].stiffness).cpu().tolist(),
        damping=tensor(robot.actuators['hands'].damping).cpu().tolist(),
        effort_limit=tensor(robot.actuators['hands'].effort_limit).cpu().tolist(),
        velocity_limit=tensor(robot.actuators['hands'].velocity_limit).cpu().tolist()),
    effective_physics_materials=dict(robot=material_properties(robot.root_physx_view),
        target=material_properties(target_object.root_physx_view),
        authored_colliders=bound_materials(stage,'/World/envs/env_0'),
        scene_default_material_configuration={name:getattr(env.cfg.sim.physics_material,name,None)
            for name in ('static_friction','dynamic_friction','restitution','friction_combine_mode','restitution_combine_mode')},
        measured_real_world_friction=False),
    target_cooked_collision_sha256=digest(args.out/'target_cooked_collision.json'),
    nominal_payload_screen_sha256=digest(args.payload_screen),
    grasp_plan_sha256=digest(args.grasp_plan),dynamic_target_sha256=digest(args.physical_scene/'dynamic_target.json'),
    left_hand_closed_targets_rad=grasp_plan['left_hand_closed_targets_rad'],
    closed_joint_targets_rad=grasp_plan['closed_joint_targets_rad'],
    contact_closure=grasp_plan['contact_closure'],
    orient_after_alignment=grasp_plan['orient_after_alignment'],
    hand_body_names=hand_bodies,target_contact_partner_paths=target_partners,
    environment_body_names=environment_bodies,nonhand_target_body_names=nonhand_target_bodies,
    target_environment_partner_paths=all_paths,
    source_support_paths=manifest['entity_prim_paths'][task['source_support_entity_id']],
    destination_support_paths=manifest['entity_prim_paths'][task['target_support_entity_id']],
    allowed_grasp_links=[n for n in hand_bodies if n.startswith(manipulator.side+'_')],
    source_support_partner_count=len(manifest['entity_prim_paths'][task['source_support_entity_id']]),
    target_support_partner_count=len(manifest['entity_prim_paths'][task['target_support_entity_id']]),
    hand_environment_partner_paths=all_paths,target_mass_kg=tensor(target_object.data.default_mass).cpu().tolist(),
    target_inertia=tensor(target_object.data.default_inertia).cpu().tolist(),whole_task_acceptance=False)
dump('physical_protocol.json',physical_protocol)
navigation_protocol=json.loads((args.out/'protocol.json').read_text())
navigation_protocol.update(navigation_nonfoot_contact_contract='partner_classified_environment_v1',
    physical_contact_protocol_sha256=digest(args.out/'physical_protocol.json'))
dump('protocol.json',navigation_protocol)
video=imageio_ffmpeg.write_frames(str(args.out/'robot_task.mp4'),(960,720),fps=10,codec='libx264',quality=7,
    output_params=['-movflags','+faststart'])
video.send(None)
frame_log=(args.out/'video_frames.jsonl').open('x')
from packages.sim2real.native.visible_camera import choose_target_view,validate_query_control
from omni.physx import get_physx_scene_query_interface
import carb
camera_candidate=None
saved_camera_phases=set()
def camera_ray(origin,direction,distance,both_sides):
    return get_physx_scene_query_interface().raycast_closest(
        carb.Float3(*origin),carb.Float3(*direction),distance,both_sides)
query_attributes={str(prim.GetPath()):prim.GetAttribute('physxScene:enableSceneQuerySupport').Get()
                  for prim in stage.Traverse() if prim.HasAttribute('physxScene:enableSceneQuerySupport')}
if not any(value is True for value in query_attributes.values()):
    raise ValueError('Native scene query support is not effectively enabled')
control_origin=tensor(target_object.data.root_pos_w)[0].cpu().numpy()+[0.,0.,.3]
query_control=validate_query_control(camera_ray(control_origin.tolist(),[0.,0.,-1.],.6,True),
    ['/World/envs/env_0/TaskObject']+
    ['/World/envs/env_0'+p for p in manifest['entity_prim_paths'][task['source_support_entity_id']]])
dump('scene_query_control.json',dict(effective_attributes=query_attributes,positive_control=query_control,
                                   origin_xyz=control_origin.tolist(),direction_xyz=[0.,0.,-1.],distance_m=.6))
hand_contact={};hand_vectors={};physical_rows=[]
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
            if manipulator.phase and manipulator.phase!='carry':
                phase=manipulator.phase
            elif reached and faced:
                if index==pick_index and not pick_done:
                    phase='pick_hold';hold_started=now if hold_started is None else hold_started
                    if now-hold_started>=1.04:
                        manipulator.enter('pregrasp',now);hold_started=None
                elif index==len(route)-1:
                    phase='place_approach';hold_started=now if hold_started is None else hold_started
                    if now-hold_started>=1.:
                        manipulator.enter('lower_body',now);hold_started=None
                else:index+=1
            elif hold_started is not None:hold_started=None
            vx,vy,wz=tracker.command(xyz[:2],yaw,goal,route[max(0,index-1)],.02,goal_yaw,
                turn_first=turn_before_translation(approach,manipulator.phase),
                heading_hold=manipulator.phase not in (None,'carry'))
            actions[0,-7:-4]=torch.tensor([vx,vy,wz],device=env.device)
        if manipulator.phase:
            action_phase=manipulator.phase
            outcome=manipulator.command(now,actions,{n:v for n,v in hand_contact.items() if n.startswith(manipulator.side+'_')},
                {n:v for n,v in hand_vectors.items() if n.startswith(manipulator.side+'_')})
            phase=action_phase
            if outcome=='carry_ready':
                pick_done=True;index+=1;hold_started=None
            elif outcome=='placed': done=True
            elif outcome=='failed': stop_reason=manipulator.failed
        gravity_generalized=tensor(robot.data.gravity_compensation_forces).cpu().numpy()
        gravity_efforts=arm_gravity_efforts(gravity_generalized,robot.num_base_dofs,len(robot.joint_names),
                                           gravity_arm_indices if manipulator.phase else [])
        robot.set_joint_effort_target(torch.tensor(gravity_efforts,dtype=torch.float32,device=env.device))
        joint_commands=actions[:,:43].cpu().numpy().copy()
        velocity_targets=arm_velocity_targets(joint_commands,previous_joint_commands,.02,native_velocity_limits,
                                             gravity_arm_indices if manipulator.phase else [])
        robot.set_joint_velocity_target(torch.tensor(velocity_targets,dtype=torch.float32,device=env.device))
        previous_joint_commands=joint_commands
        env.step(actions)
        measured_self=self_geometry.screen(tensor(robot.data.body_pos_w)[0].cpu().numpy(),
            tensor(robot.data.body_quat_w)[0].cpu().numpy()) if manipulator.phase else None
        xyz=(tensor(robot.data.root_pos_w)-origins)[0].cpu().tolist()
        q=tensor(robot.data.root_quat_w)[0].cpu().tolist();quat=[q[3],q[0],q[1],q[2]]
        forces=env.scene['body_contact'].data.net_forces_w
        if forces is None:raise ValueError('No measured whole-body net contact forces')
        force_vectors=tensor(forces)[0].cpu().tolist()
        contacts=contact_metrics(body_names,force_vectors)
        contact=contacts['nonfoot_scene_contact_N']
        target_matrix=tensor(env.scene['target_contacts'].data.force_matrix_w).reshape(-1,3).cpu().numpy()
        if len(target_matrix)!=len(target_partners): raise ValueError('Incomplete target partner contact matrix')
        hand_contact={body:float(np.linalg.norm(target_matrix[i])) for i,body in enumerate(hand_bodies)}
        hand_vectors={body:target_matrix[i].tolist() for i,body in enumerate(hand_bodies)}
        allowed_hand={name for name in hand_bodies if name.startswith(manipulator.side+'_')}
        exact_hand_environment=[];hand_environment_peak=0.
        for i,body in enumerate(environment_bodies):
            matrix=tensor(env.scene[f'hand_environment_{i}'].data.force_matrix_w).reshape(-1,3).cpu().numpy()
            norms=np.linalg.norm(matrix,axis=1)
            hand_environment_peak=max(hand_environment_peak,float(norms.max(initial=0)))
            for j in np.flatnonzero(norms>.01):
                exact_hand_environment.append(dict(body=body,partner=all_paths[j],force_w_N=matrix[j].tolist()))
        nonhand_vectors=[v if name not in allowed_hand else [0.,0.,0.] for name,v in zip(body_names,force_vectors)]
        nonhand=contact_metrics(body_names,nonhand_vectors)['nonfoot_scene_contact_N']
        contact=max(nonhand,hand_environment_peak)
        arm_target_matrix=tensor(env.scene['target_arm_contacts'].data.force_matrix_w).reshape(-1,3).cpu().numpy()
        arm_target_peak=float(np.linalg.norm(arm_target_matrix,axis=1).max(initial=0))
        payload_matrix=tensor(env.scene['target_environment_contacts'].data.force_matrix_w).reshape(-1,3).cpu().numpy()
        allowed_support=set()
        if phase in {'settle','route','prepare_pick','pick_approach','pick_hold','raise_hand','pregrasp','align_branch','orient_hand','descend','close','lift'}:
            allowed_support.update(physical_protocol['source_support_paths'])
        if phase in {'place_lower','release','retreat','place_hold'}:
            allowed_support.update(physical_protocol['destination_support_paths'])
        payload_forbidden=max((float(np.linalg.norm(v)) for path,v in zip(all_paths,payload_matrix)
                               if path not in allowed_support),default=0.)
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
                 measured_self_geometry=measured_self,
                 body_quaternions_xyzw=tensor(robot.data.body_quat_w)[0].cpu().tolist(),
                 root_velocity_w=tensor(robot.data.root_vel_w)[0].cpu().tolist(),
                 body_positions_w_m=tensor(robot.data.body_pos_w)[0].cpu().tolist(),
                 joint_positions_rad=tensor(robot.data.joint_pos)[0].cpu().tolist(),
                 target_waypoint_index=index,command_body_velocity=actions[0,-7:-4].cpu().tolist(),
                 body_net_contact_forces_w_N=force_vectors,**contacts,rug_contact_N=rug_contacts,
                 rug_foot_contact_N=rug_foot_contacts,ankle_obstacle_contacts=obstacle_contacts,
                 rug_foot_contact_vectors_w_N=rug_raw_contacts,
                 maximum_ankle_obstacle_contact_N=obstacle_peak,tracking_integral_velocity=tracker.integral[:],
                 tracking_heading_integral_velocity=tracker.heading_integral)
        object_xyz=tensor(target_object.data.root_pos_w)[0].cpu().numpy()
        object_q=tensor(target_object.data.root_quat_w)[0].cpu().numpy()
        world_vertices=Rotation.from_quat(object_q).apply(dynamic['local_collision_source_vertices'])+object_xyz
        relative=np.linalg.inv(manipulator.wrist_world())@manipulator.object_world()
        w,x,y,z=quat;tilt=math.degrees(math.acos(max(-1.,min(1.,1-2*(x*x+y*y)))))
        source_count=len(manifest['entity_prim_paths'][task['source_support_entity_id']])
        physical=dict(time_s=(step+1)*.02,interval_start_s=step*.02,phase=phase,object_xyz=object_xyz.tolist(),object_quat_xyzw=object_q.tolist(),
            measured_self_geometry=measured_self,
            object_velocity=tensor(target_object.data.root_vel_w)[0].cpu().tolist(),object_bottom_z_m=float(world_vertices[:,2].min()),
            wrist_world_matrix=manipulator.wrist_world().tolist(),
            object_to_hand_xyz=relative[:3,3].tolist(),object_to_hand_quat_xyzw=Rotation.from_matrix(relative[:3,:3]).as_quat().tolist(),
            hand_target_contact_N={n:v for n,v in hand_contact.items() if n in allowed_hand},
            all_hand_target_contact_N=hand_contact,target_contact_vectors_w_N=target_matrix.tolist(),
            nonhand_target_contact_vectors_w_N=arm_target_matrix.tolist(),nonhand_target_contact_N=arm_target_peak,
            target_environment_contact_vectors_w_N=payload_matrix.tolist(),
            forbidden_payload_environment_contact_N=payload_forbidden,
            target_support_contact_N=float(np.linalg.norm(target_matrix[len(hand_bodies)+source_count:],axis=1).max(initial=0)),
            nonfoot_environment_contact_N=contact,hand_environment_contacts=exact_hand_environment,
            root_xyz=xyz,root_tilt_deg=tilt,arm_ik_position_error_m=manipulator.last_error,
            desired_wrist_world_matrix=None if manipulator.desired_world is None else manipulator.desired_world.tolist(),
            pre_step_torso_world_matrix=None if manipulator.pre_step_torso is None else manipulator.pre_step_torso.tolist(),
            pre_step_torso_body_world_matrix=None if manipulator.pre_step_torso_body is None else manipulator.pre_step_torso_body.tolist(),
            nominal_ik_target_matrix=None if manipulator.nominal_ik_target is None else manipulator.nominal_ik_target.tolist(),
            joint_path_control=manipulator.joint_path_control,
            grasp_control=manipulator.grasp_control_record(),
            ik_entry_seed_q=manipulator.entry_seed_q,
            measured_wrist_tracking=None if manipulator.desired_world is None else
                pose_errors(manipulator.wrist_world(),manipulator.desired_world),
            commanded_joints=actions[0,:43].cpu().tolist(),
            commanded_joint_velocities_rad_s=velocity_targets[0].tolist(),
            measured_joint_velocities_rad_s=tensor(robot.data.joint_vel)[0].cpu().tolist(),
            gravity_feedforward_efforts_Nm=gravity_efforts[0].tolist(),
            pre_step_generalized_gravity_forces=gravity_generalized[0].tolist(),
            applied_joint_torques_Nm=tensor(robot.data.applied_torque)[0].cpu().tolist())
        physical_rows.append(physical)
        row.update(physical)
        row['unfiltered_nonfoot_net_contact_N']=row['nonfoot_scene_contact_N']
        row['nonfoot_scene_contact_N']=contact
        if step%5==0:
            camera_visibility=None
            if manipulator.phase:
                view_eye,view_look,camera_visibility=choose_target_view(object_xyz,
                    camera_ray,camera_candidate)
                camera_candidate=camera_visibility['candidate_index']
                eye=torch.tensor([view_eye],device=env.device);look=torch.tensor([view_look],device=env.device)
            else:
                eye=torch.tensor([[xyz[0]-1.2,xyz[1]+1.,xyz[2]+2.5]],device=env.device)
                look=torch.tensor([[xyz[0]+.2,xyz[1],xyz[2]-.15]],device=env.device)
            camera.set_world_poses_from_view(eye,look)
            env.sim.render();camera.update(.1,force_recompute=True)
            rgb=tensor(camera.data.output['rgb'])[0,:,:,:3].cpu().numpy().astype(np.uint8)
            video.send(np.ascontiguousarray(rgb))
            if step==0:
                from PIL import Image
                Image.fromarray(rgb).save(args.out/'first_frame.png')
            if manipulator.phase and phase not in saved_camera_phases:
                from PIL import Image
                Image.fromarray(rgb).save(args.out/f'frame_{phase}_{step:06d}.png')
                saved_camera_phases.add(phase)
            frame_log.write(json.dumps(dict(frame_index=step//5,time_s=(step+1)*.02,
                phase=phase,camera_eye_xyz=eye[0].cpu().tolist(),camera_look_xyz=look[0].cpu().tolist(),
                target_visibility_query=camera_visibility,
                pixel_sha256=hashlib.sha256(rgb.tobytes()).hexdigest()))+'\n');frame_log.flush()
        rows.append(row);stream.write(json.dumps(row,allow_nan=False)+'\n')
        w,x,y,z=quat;tilt=math.degrees(math.acos(max(-1.,min(1.,1-2*(x*x+y*y)))))
        if xyz[2]<.5 or tilt>40.:stop_reason='fall_or_excessive_tilt'
        elif contact>20.:stop_reason='nonfoot_scene_collision'
        elif arm_target_peak>.1:stop_reason='forbidden_nonhand_target_contact'
        elif payload_forbidden>.1:stop_reason='forbidden_payload_environment_contact'
        elif obstacle_peak>20.:stop_reason='ankle_obstacle_collision'
        elif measured_self is not None and not measured_self['passed']:stop_reason='measured_authored_self_geometry_overlap'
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
video.close();frame_log.close()
physical_result=evaluate_physical(physical_rows,physical_protocol)
dump('physical_verification.json',physical_result)
result.update(physical_verification=physical_result,whole_task_acceptance=False,
              wall_elapsed_s=time.monotonic()-started,stop_reason=stop_reason,
              maximum_observed_rug_contact_N={identifier:max(row['rug_contact_N'][identifier] for row in rows) for identifier in observed_rugs},
              trajectory_sha256=digest(args.out/'trajectory.jsonl'),protocol_sha256=digest(args.out/'protocol.json'))
dump('summary.json',result);print(json.dumps(result),flush=True)
env.close()
if not result['passed']:raise SystemExit(2)
