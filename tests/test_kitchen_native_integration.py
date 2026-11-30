"""Production native kitchen opt-in ordering and domain preservation."""
import copy
import sys
from pathlib import Path
CODE=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(CODE),str(CODE.parent)]
import joint_layout as joint
import kitchen_relations as kitchen

def test_counter_assembly_reserve_and_dedup_are_production_preferences():
 plan=dict(wall_thickness_m=0,wall_height_m=3,rooms=[dict(room_id='r',room_type='kitchen',bounds_m=[0,0,4,4])],windows=[],doors=[])
 entity=dict(entity_id='c',role='cabinet',category='kitchen_counter',asset_id='c',room_id='r',center_xy_m=[.8,.31],dimensions_m=[1.5,.6,.9],canonical_front_axis='+Y',yaw_deg=0,base_z_m=0,layout_relation='wall_flush_back')
 request=dict(search={'grid_step_m':.4,'residential_soft_layout':{'kitchen':{}}},support_region_policy='legacy_vertex',floor_cover_policy='legacy')
 original=copy.deepcopy(entity)
 on=joint.positions(entity,entity,plan['rooms'][0],plan,{},request)
 assert entity==original
 assert on
 keys=[(tuple(round(v,7) for v in p['center_xy_m']),round(p['yaw_deg']%360,7),round(p['base_z_m'],7)) for p in on]
 assert len(keys)==len(set(keys))
 inner=[.005,.005,3.995,3.995]
 assert kitchen.parent_assembly_loss(on[0],inner,joint.bounds,joint.front_vector,plan,{})==0
 # Edge anchors stay in the domain as first-feasible fallbacks.
 assert any(kitchen.parent_assembly_loss(p,inner,joint.bounds,joint.front_vector,plan,{})>0 for p in on)
