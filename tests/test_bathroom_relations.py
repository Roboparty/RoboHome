"""Bathroom preferences must use measured directions and preserve feasibility."""
import copy
import importlib
import json
import sys
from pathlib import Path

import pytest

CODE=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(CODE),str(CODE.parent)]
import joint_layout as joint
import residential_soft_layout as soft

def module():
    assert (CODE/'bathroom_relations.py').is_file(), 'bathroom relation implementation missing'
    return importlib.import_module('bathroom_relations')

def plan(w=3,h=4,door=True):
    return dict(wall_thickness_m=0,wall_height_m=3,
        rooms=[dict(room_id='r',room_type='bathroom',bounds_m=[0,0,w,h])],
        windows=[],doors=[dict(room_ids=['r','hall'],wall_orientation='H',wall_line_m=0,
                              door_interval_m=[w-.9,w-.1])] if door else [])

def piece(eid,kind,rect,front):
    return dict(entity_id=eid,role=kind,category=kind,room_id='r',rect=rect,
                front=front,center_xy_m=[(rect[0]+rect[2])/2,(rect[1]+rect[3])/2],base_z_m=0)

def evaluate(rows,p=None,cfg=None):
    mod=module();p=p or plan();room=p['rooms'][0]
    return mod.evaluate(rows,'r',p,room['bounds_m'],lambda e:e['rect'],lambda e:e['front'],mod.validate_config(cfg or {}))

def metric(result,eid,name):
    return next(r for r in result['measurements'] if r['entity_id']==eid and r['metric']==name)

def test_centers_edges_front_and_translation_rotation_are_distinct():
    t=piece('t','toilet',[.1,1.,.8,1.4],[1,0]);s=piece('s','sink',[.1,.4,.6,.85],[1,0])
    a=evaluate([t,s]);assert metric(a,'t','side_center_fixture_negative_m')['value']==pytest.approx(.35)
    assert metric(a,'t','side_center_wall_negative_m')['value']==pytest.approx(1.2)
    assert metric(a,'s','side_fixture_negative_m')['status']=='not_applicable'
    assert metric(a,'s','front_clearance_m')['value']==pytest.approx(2.4)
    # Rotate the room, opening, measured boxes and fronts 90 degrees, then translate.
    p=plan();p['rooms'][0]['bounds_m']=[6,20,10,23]
    p['doors'][0].update(wall_orientation='V',wall_line_m=10,door_interval_m=[22.1,22.9])
    rotated=[]
    for e in (t,s):
        l,b,r,top=e['rect'];fx,fy=e['front'];rotated.append(piece(e['entity_id'],e['role'],[10-top,20+l,10-b,20+r],[-fy,fx]))
    b=evaluate(rotated,p)
    for name in ('front_clearance_m','side_center_fixture_negative_m','side_center_wall_negative_m'):
        assert metric(a,'t',name)['value']==pytest.approx(metric(b,'t',name)['value'])

def test_source_origin_is_not_treated_as_fixture_center():
    t=piece('t','toilet',[0,1,.7,1.4],[1,0]);t['center_xy_m']=[99,99]
    assert metric(evaluate([t]),'t','side_center_wall_negative_m')['value']==pytest.approx(1.2)

def test_near_sink_and_far_corner_shower_have_lower_entry_cost():
    sink=piece('s','sink',[2.4,.9,3,1.5],[-1,0]);far=piece('s','sink',[2.4,3.2,3,3.8],[-1,0])
    assert evaluate([sink])['terms']['bath_entrance']<evaluate([far])['terms']['bath_entrance']
    sh=piece('sh','shower',[0,3.15,.8,4],[0,-1]);near=piece('sh','shower',[2.2,.9,3,1.75],[-1,0])
    assert evaluate([sh])['terms']['bath_entrance']<evaluate([near])['terms']['bath_entrance']

def test_shower_model_box_is_not_certified_usable_interior():
    sh=piece('sh','shower',[0,3.2,.2,4],[0,-1]);r=evaluate([sh])
    z=r['wet_zones'][0]['bounds_m'];assert z==pytest.approx([0,3.1,.9,4])
    assert r['wet_zones'][0]['interior_usable_space_status']=='not_verified'
    assert metric(r,'sh','wet_zone_free_ratio')['value']==pytest.approx(1)
    sink=piece('s','sink',[.4,3.2,1,3.8],[-1,0])
    assert metric(evaluate([sh,sink]),'sh','wet_zone_free_ratio')['value']<1

def test_wet_zone_not_clipped_to_fake_small_room_pass():
    p=plan(.7,1.8,False);sh=piece('sh','shower',[0,1,.3,1.8],[0,-1])
    r=evaluate([sh],p)
    assert r['terms']['bath_wet_zone']>0
    assert r['wet_zones'][0]['bounds_m'][2]-r['wet_zones'][0]['bounds_m'][0]==pytest.approx(.9)

def test_dry_route_detects_wet_barrier_and_reports_missing_entry_unknown():
    p=plan(1.8,3.2);sink=piece('s','sink',[0,2.4,.5,3],[1,0]);sh=piece('sh','shower',[0,1.1,1.8,2.1],[0,-1])
    assert metric(evaluate([sink,sh],p),'s','dry_route_available')['value'] is False
    p['doors']=[]
    assert metric(evaluate([sink],p),'s','dry_route_available')['status']=='unknown'

def test_shared_use_space_is_not_an_obstacle_and_other_rooms_are_excluded():
    sink=piece('s','sink',[0,.5,.5,1.1],[1,0]);t=piece('t','toilet',[2.3,.5,3,1],[ -1,0])
    a=evaluate([sink,t]);assert metric(a,'s','front_clearance_m')['value']==pytest.approx(1.8)
    foreign=piece('x','cabinet',[.5,0,2.3,4],[1,0]);foreign['room_id']='other'
    assert evaluate([sink,t,foreign])==a

def test_privacy_is_relative_to_door_not_absolute_compass():
    facing=piece('t','toilet',[2.2,1.2,2.8,1.9],[0,-1]);side=piece('t','toilet',[.1,1.2,.8,1.8],[1,0])
    assert evaluate([facing])['terms']['bath_privacy']>evaluate([side])['terms']['bath_privacy']

def test_missing_functions_reported_but_not_hard_rejected():
    r=evaluate([piece('s','sink',[0,1,.5,1.6],[1,0])])
    assert set(r['missing_functions'])=={'toilet','shower_or_bathtub'}
    assert r['physical_qualification_claimed'] is False

def test_config_rejects_typos_nonfinite_and_unbounded_candidates():
    mod=module()
    for change in ({'sink_front_target_m':float('nan')},{'enabled':1},{'max_seed_points_per_yaw':17},{'typo':1}):
        with pytest.raises(ValueError):mod.validate_config(change)
    assert mod.validate_config(None) is None

def native_piece():
    return dict(entity_id='s',role='sink',category='bath_sink',asset_id='s',room_id='r',
        center_xy_m=[.255,3.1],dimensions_m=[.6,.5,.9],canonical_front_axis='+Y',yaw_deg=270,
        base_z_m=0,layout_relation='wall_flush_back front_clearance_m=0.50')

def test_native_candidate_order_changes_without_removing_fallback_or_scaling():
    mod=module();p=plan();e=native_piece();req=dict(search={'grid_step_m':.4,'residential_soft_layout':{'bathroom':{}}},
        support_region_policy='legacy_vertex',floor_cover_policy='legacy')
    before=copy.deepcopy(e)
    off=joint.positions(e,e,p['rooms'][0],p,{},dict(req,search={'grid_step_m':.4,'residential_soft_layout':{}}))
    on=joint.positions(e,e,p['rooms'][0],p,{},req)
    key=lambda r:(tuple(round(v,7) for v in r['center_xy_m']),r['yaw_deg'])
    assert {key(r) for r in off}<={key(r) for r in on}
    assert all(r['uniform_scale']==1 and r['dimensions_m']==e['dimensions_m'] for r in on)
    assert e==before
    cfg=mod.validate_config({});inner=[.005,.005,2.995,3.995]
    score=lambda r:mod.evaluate([r],'r',p,inner,joint.bounds,joint.front_vector,cfg)['terms']['bath_entrance']
    assert score(on[0])<score(off[0])

def test_disabled_and_nonbath_rooms_keep_identical_pose_order():
    module();p=plan();e=native_piece();req=dict(search={'residential_soft_layout':{}},support_region_policy='legacy_vertex',floor_cover_policy='legacy')
    a=joint.positions(e,e,p['rooms'][0],p,{},req)
    req['search']['residential_soft_layout']['bathroom']={'enabled':False}
    assert joint.positions(e,e,p['rooms'][0],p,{},req)==a
    p['rooms'][0]['room_type']='kitchen';req['search']['residential_soft_layout'].pop('bathroom')
    a=joint.positions(e,e,p['rooms'][0],p,{},req)
    req['search']['residential_soft_layout']['bathroom']={}
    assert joint.positions(e,e,p['rooms'][0],p,{},req)==a

def test_profile_propagates_to_envelope_and_fixed_pose_is_preserved():
    module();from residential_profile import load_profile,apply_policy
    from full_furnishing_layout import furnished_anchors
    p=plan();e=native_piece();request={};apply_policy(request,{},load_profile(),{})
    result=furnished_anchors(dict(request,entities=[e]),p)
    assert result['entities'][0]['_bathroom_layout']['sink_front_target_m']==.6
    class Constraints:fixed={'s':e}
    args=(e,e,p['rooms'][0],p,{})
    req=dict(support_region_policy='legacy_vertex',floor_cover_policy='legacy',search={'residential_soft_layout':{}})
    before=joint.positions(*args,req,Constraints())
    req['search']['residential_soft_layout']['bathroom']={}
    assert joint.positions(*args,req,Constraints())==before

def test_envelope_order_uses_same_entry_preference_without_pruning():
    module();import envelope_layout as env
    p=plan();e=dict(entity_id='s',role='sink',category='bath_sink',room_id='r',_bathroom_layout={})
    solver=env.Solver(p['rooms'][0],p,[e]);poses=[((.25,3.5),(1,0)),((.25,.8),(1,0))]
    assert solver.order({},poses,.6,.5,'bathroom_sink')==list(reversed(poses))

def test_real_open_interval_used_not_whole_adjacency():
    mod=module();p=plan(3,4,False);p['topology_adjacencies']=[dict(room_ids=['r','hall'],
        open_connection=True,wall_orientation='H',wall_line_m=0,overlap_interval_m=[0,3],open_interval_m=[2,3])]
    entry=mod.entries(p,'r',[0,0,3,4],mod.validate_config({}))[0]
    assert entry['center_xy_m']==[2.5,0]
    assert entry['width_m']==1

def test_profile_loads_in_clean_process_without_native_path_side_effect():
    import subprocess
    r=subprocess.run([sys.executable,'-c','from residential_profile import load_profile; load_profile()'],
                     cwd=CODE.parents[5],capture_output=True,text=True)
    assert r.returncode==0,r.stderr

def test_saved_audit_uses_saved_extent_and_reports_missing_geometry():
    path=CODE.parents[5]/'bathroom_layout_audit.py'
    assert path.exists(),'saved-scene bathroom audit missing'
    from bathroom_layout_audit import evaluate_manifest
    e=native_piece();e.update(world_bbox_m=[[0,1,0],[.5,1.6,.9]],world_front_vector_xy=[1,0])
    manifest={'floor_plan':plan(),'entities':[e]}
    result=evaluate_manifest(manifest)
    assert metric(result['rooms'][0],'s','front_clearance_m')['value']==pytest.approx(2.5)
    e['world_front_vector_xy']=None
    assert metric(evaluate_manifest(manifest)['rooms'][0],'s','cardinal_front_and_bounds')['status']=='unknown'

def test_bathroom_native_domains_have_no_duplicate_physical_poses():
    p=plan();e=native_piece()
    req=dict(search={'grid_step_m':.4,'residential_soft_layout':{'bathroom':{}}},
        support_region_policy='legacy_vertex',floor_cover_policy='legacy')
    rows=joint.positions(e,e,p['rooms'][0],p,{},req)
    keys=[(tuple(round(v,7) for v in r['center_xy_m']),round(r['yaw_deg']%360,7),round(r['base_z_m'],7)) for r in rows]
    assert len(keys)==len(set(keys))

def test_unmeasurable_front_is_fallback_not_zero_cost_optimum():
    p=plan();e=native_piece();e['yaw_deg']=225
    req=dict(search={'grid_step_m':.4,'residential_soft_layout':{'bathroom':{}}},
        support_region_policy='legacy_vertex',floor_cover_policy='legacy')
    poses=joint.positions(e,e,p['rooms'][0],p,{},req)
    assert poses[0]['yaw_deg']%90==0
    unknown=piece('s','sink',[0,1,.5,1.6],[.707,.707])
    result=evaluate([unknown]);assert sum(result['terms'].values())>0
    assert metric(result,'s','cardinal_front_and_bounds')['status']=='unknown'
    assert any(row['yaw_deg']==225 for row in poses),'keep unmeasurable fallback domain'

def test_audit_unknown_obstacles_cannot_yield_clearance_or_route_pass():
    from bathroom_layout_audit import evaluate_manifest
    e=native_piece();e.update(world_bbox_m=[[0,1,0],[.5,1.6,.9]],world_front_vector_xy=[1,0])
    manifest={'floor_plan':plan(),'entities':[e,dict(entity_id='cab',role='cabinet',room_id='r')]}
    result=evaluate_manifest(manifest)['rooms'][0]
    for key in ('front_clearance_m','dry_route_available','side_fixture_negative_m'):
        assert metric(result,'s',key)['status']=='unknown'
    assert metric(result,'s','side_center_wall_negative_m')['status']=='meets_target'
    assert result['terms']['bath_front'] is None

def test_no_target_measurements_do_not_claim_pass():
    row=piece('t','toilet',[2.2,1.2,2.8,1.9],[0,-1])
    assert metric(evaluate([row]),'t','door_exposure_proxy')['status']=='measured'

def test_unknown_shower_front_propagates_to_dry_route():
    from bathroom_layout_audit import evaluate_manifest
    p=plan(1.8,3.2)
    rows=[dict(entity_id='s',role='sink',room_id='r',world_bbox_m=[[0,2.4,0],[.5,3,1]],world_front_vector_xy=[1,0]),
          dict(entity_id='sh',role='shower',room_id='r',world_bbox_m=[[.2,1.2,0],[.4,2,2.1]])]
    result=evaluate_manifest(dict(floor_plan=p,entities=rows))['rooms'][0]
    assert metric(result,'s','dry_route_available')['status']=='unknown'
    assert metric(result,'sh','wet_zone_free_ratio')['status']=='unknown'
    assert result['terms']['bath_wet_zone'] is None
    assert result['terms']['bath_dry_route'] is None

def test_disabled_profile_clears_stale_envelope_bathroom_metadata():
    from full_furnishing_layout import furnished_anchors
    e=native_piece();e['_bathroom_layout']={}
    req=dict(entities=[e],search={'residential_soft_layout':{'bathroom':{'enabled':False}}})
    assert '_bathroom_layout' not in furnished_anchors(req,plan())['entities'][0]

def paired_room_rows():
    p=plan(1.8,3.2);p['doors']=[dict(room_ids=['r','hall'],wall_orientation='V',wall_line_m=1.8,door_interval_m=[.795,1.795])]
    rows=[piece('s','sink',[.005,.99225476,.47878339,1.59774524],[1,0]),
          piece('sh','shower',[1.02012898,2.35631025,1.795,3.195],[0,-1]),
          piece('t','toilet',[.192764365,2.48858009,.607235635,3.195],[0,-1])]
    return p,rows

def test_two_turn_route_reaches_northwest_toilet_without_crossing_wet_zone():
    p,rows=paired_room_rows();r=evaluate(rows,p)
    assert metric(r,'t','dry_route_available')['value'] is True
    route=next(v for v in r['dry_routes'] if v['entity_id']=='t')
    assert len(route['centerline_xy_m'])==4
    assert route['width_m']==.6

def test_same_wall_pair_scores_better_than_split_layout_and_is_soft():
    p,rows=paired_room_rows();paired=evaluate(rows,p)
    separated=copy.deepcopy(rows);separated[-1]=piece('t','toilet',[.005,.197764365,.71141991,.612235635],[1,0])
    split=evaluate(separated,p)
    assert paired['terms']['bath_pair_group']==0
    assert split['terms']['bath_pair_group']>0
    assert sum(paired['terms'].values())<sum(split['terms'].values())

def test_shower_opening_prefers_facing_entry_dry_area():
    p,rows=paired_room_rows();south=evaluate([rows[1]],p)
    west=evaluate([piece('sh','shower',[.95631025,2.42012898,1.795,3.195],[-1,0])],p)
    assert south['terms']['bath_entry_facing']<west['terms']['bath_entry_facing']

def test_pair_and_multiturn_route_rotate_with_room():
    p,rows=paired_room_rows();a=evaluate(rows,p)
    q=plan(3.2,1.8);q['doors']=[dict(room_ids=['r','hall'],wall_orientation='H',wall_line_m=1.8,door_interval_m=[3.2-1.795,3.2-.795])]
    rotated=[]
    for e in rows:
        l,b,r,t=e['rect'];fx,fy=e['front'];rotated.append(piece(e['entity_id'],e['role'],[3.2-t,l,3.2-b,r],[-fy,fx]))
    z=evaluate(rotated,q)
    assert z['terms']==pytest.approx(a['terms'])
    assert metric(z,'t','dry_route_available')['value'] is True

def test_unknown_saved_obstacle_does_not_publish_unverified_route_geometry():
    from bathroom_layout_audit import evaluate_manifest
    p,rows=paired_room_rows()
    entities=[dict(entity_id=e['entity_id'],role=e['role'],room_id='r',world_bbox_m=[[e['rect'][0],e['rect'][1],0],[e['rect'][2],e['rect'][3],1]],world_front_vector_xy=e['front']) for e in rows]
    entities.append(dict(entity_id='unknown',role='cabinet',room_id='r'))
    result=evaluate_manifest(dict(floor_plan=p,entities=entities))['rooms'][0]
    assert result['dry_routes']==[]

def test_unknown_entry_or_shower_front_does_not_report_known_entry_cost():
    p,rows=paired_room_rows();p['doors']=[]
    assert 'bath_entry_facing' in evaluate(rows,p)['unknown_terms']
    p,rows=paired_room_rows();rows[1]['front']=None
    assert 'bath_entry_facing' in evaluate(rows,p)['unknown_terms']

def test_audit_missing_shower_geometry_marks_pair_and_entry_unknown():
    from bathroom_layout_audit import evaluate_manifest
    p,rows=paired_room_rows()
    entities=[dict(entity_id=e['entity_id'],role=e['role'],room_id='r',world_bbox_m=[[e['rect'][0],e['rect'][1],0],[e['rect'][2],e['rect'][3],1]],world_front_vector_xy=e['front']) for e in rows if e['role']!='shower']
    entities.append(dict(entity_id='sh',role='shower',room_id='r'))
    result=evaluate_manifest(dict(floor_plan=p,entities=entities))['rooms'][0]
    assert result['terms']['bath_pair_group'] is None
    assert result['terms']['bath_entry_facing'] is None
