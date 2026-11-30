"""Residential preferences must change native pose choices, never feasibility."""
import copy
import sys
from pathlib import Path

import pytest

CODE = (Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(CODE), str(CODE.parent)]
import joint_layout as joint
import functional_layout as functional


def piece(eid, role, xy, dims=(.4, .5, .8), yaw=0, **extra):
    return dict(entity_id=eid, asset_id=eid, role=role, room_id='r', center_xy_m=list(xy),
                dimensions_m=list(dims), yaw_deg=yaw, base_z_m=0., canonical_front_axis='+Y', **extra)


def plan(size=(5, 5)):
    return dict(rooms=[dict(room_id='r', bounds_m=[0, 0, *size])], wall_height_m=3.,
                wall_thickness_m=.2, doors=[], windows=[])


def positions(e, assigned=None, enabled=True, constraints=None, size=(5, 5)):
    p = plan(size)
    req = dict(search=dict(grid_step_m=.4), support_region_policy='legacy_vertex', floor_cover_policy='legacy')
    if enabled is not None:
        req['search']['residential_soft_layout'] = dict(enabled=enabled)
    return joint.positions(e, e, p['rooms'][0], p, assigned or {}, req, constraints)


def score(rows, p=None):
    import residential_soft_layout as soft
    p = p or plan()
    return soft.room_penalty({e['entity_id']:e for e in rows}, 'r', p, soft.validate_config({}),
                             joint.bounds, joint.front_vector)


def test_bedside_rotation_uses_bed_front_not_vector_to_bed_center():
    bed = piece('bed', 'bed', (2.5, 2.5), (1.6, 2, .8))
    side = piece('night', 'side_table', (1.4, 1.7), (.4, .4, .5),
                 front_target_entity_id='bed', layout_relation='nightstand')
    loss = functional.layout_loss(side, side, {'bed':bed}, [.1,.1,4.9,4.9], joint.bounds, joint.front_vector)
    assert loss['terms']['L_rot'] == 0
    backward = dict(side, yaw_deg=180)
    assert functional.layout_loss(backward, side, {'bed':bed}, [.1,.1,4.9,4.9], joint.bounds, joint.front_vector)['terms']['L_rot'] == 1


def test_soft_toilet_margin_changes_first_pose_without_deleting_domain():
    toilet = piece('toilet', 'toilet', (.305, .455), (.4,.7,.8), layout_relation='wall_flush_back')
    off = positions(toilet, enabled=None)
    on = positions(toilet)
    assert on[0]['center_xy_m'] != off[0]['center_xy_m']
    assert score([on[0]])['terms']['toilet_sides'] < score([off[0]])['terms']['toilet_sides']
    key = lambda p: (tuple(p['center_xy_m']),p['yaw_deg'],p['base_z_m'])
    assert {key(p) for p in on} == {key(p) for p in off}
    assert positions(toilet, enabled=False) == off


def test_four_chairs_prefer_balanced_table_sides_over_two_one_one_zero():
    table = piece('table','dining_table',(2.5,2.5),(1.2,1.2,.75))
    def chair(eid, xy, yaw):
        return piece(eid,'dining_chair',xy,yaw=yaw,_layout_parent_id='table',_layout_kind='chair')
    balanced = [chair('a',(1.64,2.5),270),chair('b',(3.36,2.5),90),
                chair('c',(2.5,1.61),0),chair('d',(2.5,3.39),180)]
    scattered = [chair('a',(1.64,2.5),270),chair('b',(3.36,2.5),90),
                 chair('c',(2.2,1.61),0),chair('d',(2.8,1.61),0)]
    assert score([table,*balanced])['terms']['seating_group'] < score([table,*scattered])['terms']['seating_group']


def test_chair_rear_room_influences_actual_pose_order():
    table = piece('table','dining_table',(2.5,3.3),(1.2,1.2,.75))
    chair = piece('a','dining_chair',(2.5,4.19),yaw=180,_layout_parent_id='table',_layout_kind='chair')
    off = positions(chair, {'table':table}, enabled=None, size=(5,4.6))
    on = positions(chair, {'table':table}, size=(5,4.6))
    assert score([table,on[0]],plan((5,4.6)))['terms']['chair_rear'] < score([table,off[0]],plan((5,4.6)))['terms']['chair_rear']


def test_bedside_route_detects_foot_corner_even_when_side_strip_is_wide():
    p = plan((4,5))
    p['doors'] = [dict(room_ids=['r'],wall_orientation='H',wall_line_m=5,door_interval_m=[2.5,3.5])]
    bed = piece('bed','bed',(1.7,1.3),(1.6,2,.8))
    bedside = piece('night','side_table',(.6,.5),(.4,.4,.5),_layout_kind='bedside',_layout_parent_id='bed')
    desk = piece('desk','desk',(.55,3.1),(.7,1.5,.8))
    open_desk = dict(desk,center_xy_m=[3.3,3.0])
    assert score([bed,bedside,desk],p)['terms']['bedside_route'] > score([bed,bedside,open_desk],p)['terms']['bedside_route']


def test_preparation_gap_prefers_range_at_free_end_of_native_sink_counter():
    counter = piece('counter','cabinet',(1.5,1), (2,.6,.9))
    sink = piece('sink','kitchen_sink',(2.1,1),(.6,.4,.3),supported_by_entity_id='counter')
    near = piece('oven','oven',(2.85,1),(.6,.6,.9),floor_range_counter_id='counter')
    far = dict(near,center_xy_m=[.15,1])
    assert score([counter,sink,near])['terms']['kitchen_sequence'] > score([counter,sink,far])['terms']['kitchen_sequence']


def test_fixed_pose_and_support_fields_remain_exact():
    toilet = piece('toilet','toilet',(1.5,1.5),(.4,.7,.8),layout_relation='wall_flush_back')
    frozen = dict(toilet,base_z_m=.02,derived_support_relation={'source':'native','added_support_parent_entity_id':'rug'})
    class Constraints:
        fixed = {'toilet':frozen}
    assert positions(toilet,constraints=Constraints()) == positions(toilet,constraints=Constraints(),enabled=None)


def test_config_is_opt_in_strict_and_has_finite_caps():
    import residential_soft_layout as soft
    assert soft.validate_config(None) is None
    for key, invalid in [('max_complete_solutions',9),('max_extra_nodes',1501),('max_extra_seconds',3.1),
                         ('max_scored_poses_per_domain',257),('max_scored_poses_per_domain',True),
                         ('chair_rear_m',float('nan')),('enabled',1),('typo',1)]:
        with pytest.raises(ValueError): soft.validate_config({key:invalid})


def test_improvement_timeout_retains_complete_snapshot_and_better_choice():
    import residential_soft_layout as soft
    tracker = soft.RoomImprovement(soft.validate_config({}), 'r')
    first = {'toilet':piece('toilet','toilet',(.31,.5))}
    chosen = {'toilet':({'asset_id':'x'},first['toilet'],None)}
    tracker.consider(first,chosen,{'weighted':2.,'terms':{}},10.,50)
    first['toilet']['center_xy_m'][0] = 99
    assert tracker.stop_reason(13.,51) == 'max_extra_seconds'
    assert tracker.assignments['toilet']['center_xy_m'][0] == .31
    better = {'toilet':piece('toilet','toilet',(2,.5))}
    tracker.consider(better,{'toilet':({'asset_id':'x'},better['toilet'],None)}, {'weighted':.1,'terms':{}},11.,55)
    assert tracker.assignments['toilet']['center_xy_m'][0] == 2
    assert tracker.report()['baseline_penalty']['weighted'] == 2


def test_group_templates_add_only_a_finite_number_of_native_chair_slots():
    import residential_soft_layout as soft
    table = piece('table','dining_table',(2.5,2.5),(1.6,.8,.75))
    chair = piece('chair','dining_chair',(0,0))
    slots = soft.chair_slot_points(chair,table,joint.bounds,joint.front_vector)
    assert 1 <= len(slots) <= 3
    assert all(abs(p[1] - (joint.bounds(table)[1]-.25-.04)) < 1e-9 for p in slots)


def solve_small_room(monkeypatch, tmp_path, config):
    """Run the real recursion/checks; only external asset preparation is stubbed."""
    toilet = piece('toilet','toilet',(.31,.5),(.4,.7,.8))
    lamp = piece('lamp','lamp',(3,3),(.2,.2,.3))
    manifest = dict(entities=[toilet,lamp],floor_plan=plan())
    request = dict(mode='pool',_sha256='test',task_text='fixture',
        furniture=[dict(entity_id=e['entity_id'],candidate_asset_ids=[e['asset_id']]) for e in manifest['entities']],
        search=dict(max_nodes_per_room=500,max_seconds_per_room=30,residential_soft_layout=config),
        support_region_policy='legacy_vertex',floor_cover_policy='legacy')
    candidates = [dict(e,category=e['role'],asset_sha256='a'*64,runtime_sha256='b'*64) for e in manifest['entities']]
    monkeypatch.delenv('RHG_WINDOW_GEOMETRY',raising=False)
    monkeypatch.setattr('bind_fixed_layout.prepared_candidate',lambda c:True)
    monkeypatch.setattr('bind_fixed_layout.semantic_match',lambda *a:True)
    monkeypatch.setattr(joint,'candidate_suitability',lambda *a:None)
    monkeypatch.setattr(joint,'dimension_reason',lambda *a:None)
    monkeypatch.setattr(joint,'requires_qualified_front',lambda *a:False)
    def domains(entity,candidate,room,plan,assigned,request,**kwargs):
        # A hundred irrelevant lamp yaws must not consume the eight-room cap.
        centers = [[.31,.5],[2,.5]] if entity['role']=='toilet' else [[3,3]]*100
        return [dict(entity,center_xy_m=c,yaw_deg=i if entity['role']=='lamp' else 0,
                     _inner=[.105,.105,4.895,4.895],_access=None) for i,c in enumerate(centers)]
    monkeypatch.setattr(joint,'positions',domains)
    return joint.solve(manifest,candidates,request,tmp_path)


def test_full_search_improves_furniture_and_skips_irrelevant_lamp_leaves(monkeypatch,tmp_path):
    chosen,report = solve_small_room(monkeypatch,tmp_path,{})
    assert chosen['toilet'][1]['center_xy_m'] == [2,.5]
    evidence = report['rooms'][0]['residential_soft_layout']
    assert evidence['complete_solutions'] == 2
    assert evidence['chosen_penalty']['weighted'] < evidence['baseline_penalty']['weighted']
    assert report['rooms'][0]['entity_tries']['lamp'] == 2


def test_full_search_extra_node_stop_restores_first_valid_room(monkeypatch,tmp_path):
    chosen,report = solve_small_room(monkeypatch,tmp_path,{'max_extra_nodes':1})
    assert report['passed'] is True
    assert chosen['toilet'][1]['center_xy_m'] == [.31,.5]
    assert report['rooms'][0]['residential_soft_layout']['stop_reason'] == 'max_extra_nodes'
    assert set(report['completed_room_assignments']['r']) == {'toilet','lamp'}


def test_full_search_optout_returns_first_room_without_extra_work(monkeypatch,tmp_path):
    chosen,report = solve_small_room(monkeypatch,tmp_path,None)
    assert chosen['toilet'][1]['center_xy_m'] == [.31,.5]
    assert report['rooms'][0]['nodes'] == 2
    assert 'residential_soft_layout' not in report['rooms'][0]


def test_automatic_bedside_side_preference_yields_to_route_quality():
    p = plan((4,5))
    p['doors'] = [dict(room_ids=['r'],wall_orientation='H',wall_line_m=5,door_interval_m=[2.5,3.5])]
    bed = piece('bed','bed',(1.7,1.3),(1.6,2,.8),wall_anchor='S')
    night = piece('night','side_table',(.65,.55),(.4,.4,.5),_layout_kind='bedside',
        _layout_parent_id='bed',_bedside_sign=1,front_target_entity_id='bed',
        layout_relation='nightstand_back_flush_with_bed_head_wall',
        requirements=dict(automatic_front_target_entity_id='bed',best_effort_furnishing=True))
    desk = piece('desk','desk',(.55,3.1),(.7,1.5,.8))
    req = dict(search=dict(residential_soft_layout={}),support_region_policy='legacy_vertex',floor_cover_policy='legacy')
    poses = joint.positions(night,night,p['rooms'][0],p,{'bed':bed,'desk':desk},req)
    assert poses[0]['center_xy_m'][0] > bed['center_xy_m'][0]


def test_bed_anchor_side_routes_are_evaluated_before_nightstands_are_placed():
    p = plan((4,5))
    p['doors'] = [dict(room_ids=['r'],wall_orientation='H',wall_line_m=5,door_interval_m=[2.5,3.5])]
    bed = piece('bed','bed',(1.7,1.3),(1.6,2,.8),_residential_bedside_count=2)
    desk = piece('desk','desk',(.55,3.1),(.7,1.5,.8))
    assert score([bed,desk],p)['terms']['bedside_route'] > score([bed,dict(desk,center_xy_m=[3.45,3])],p)['terms']['bedside_route']


def test_real_four_chair_search_replaces_scattered_original_preferences(monkeypatch,tmp_path):
    table = piece('table','dining_table',(2.5,2.5),(1.6,.8,.75))
    chairs = [piece(eid,'dining_chair',xy,yaw=yaw,front_target_entity_id='table')
              for eid,xy,yaw in [('a',(1.46,2.5),270),('b',(3.54,2.5),90),
                                ('c',(2.2,1.81),0),('d',(2.8,1.81),0)]]
    entities = [table,*chairs]
    candidates = [dict(e,category=e['role'],asset_sha256='a'*64,runtime_sha256='b'*64) for e in entities]
    manifest = dict(entities=entities,floor_plan=plan())
    request = dict(mode='pool',_sha256='test',task_text='fixture',
        furniture=[dict(entity_id=e['entity_id'],candidate_asset_ids=[e['asset_id']]) for e in entities],
        search=dict(max_nodes_per_room=1000,max_seconds_per_room=5,
            chair_tangent_offsets_m=[0,-.3,.3],residential_soft_layout={}),
        support_region_policy='legacy_vertex',floor_cover_policy='legacy')
    monkeypatch.delenv('RHG_WINDOW_GEOMETRY',raising=False)
    monkeypatch.setattr('bind_fixed_layout.prepared_candidate',lambda c:True)
    monkeypatch.setattr('bind_fixed_layout.semantic_match',lambda *a:True)
    monkeypatch.setattr(joint,'candidate_suitability',lambda *a:None)
    monkeypatch.setattr(joint,'dimension_reason',lambda *a:None)
    monkeypatch.setattr(joint,'requires_qualified_front',lambda *a:False)
    off_request = copy.deepcopy(request)
    off_request['search'].pop('residential_soft_layout')
    off, _ = joint.solve(manifest,candidates,off_request,tmp_path)
    on, report = joint.solve(manifest,candidates,request,tmp_path)
    off_score = score([entry[1] for entry in off.values()])
    on_score = score([entry[1] for entry in on.values()])
    assert off_score['terms']['seating_group'] > 0
    assert on_score['terms']['seating_group'] == 0
    assert on_score['weighted'] < off_score['weighted']
    assert report['passed']


def test_table_anchor_lookahead_moves_group_away_from_edge():
    table = piece('table','dining_table',(2.5,.62),(1.6,.8,.75),_residential_chair_count=4,
        _residential_chair_shape=dict(dimensions_m=[.4,.5,.8],canonical_front_axis='+Y'))
    off = positions(table,enabled=None)
    on = positions(table)
    assert on[0]['center_xy_m'][1] > off[0]['center_xy_m'][1]+.4


def test_complete_solution_count_and_node_caps_are_inclusive():
    import residential_soft_layout as soft
    tracker = soft.RoomImprovement(soft.validate_config({}), 'r')
    rows = {'x':piece('x','toilet',(1,1))}
    chosen = {'x':({},rows['x'],None)}
    for i in range(8): tracker.consider(rows,chosen,{'weighted':1.,'terms':{}},0.,0)
    assert tracker.stop_reason(.01,0) == 'max_complete_solutions'
    tracker = soft.RoomImprovement(soft.validate_config({}), 'r')
    tracker.consider(rows,chosen,{'weighted':1.,'terms':{}},0.,50)
    assert tracker.stop_reason(.01,1549) is None
    assert tracker.stop_reason(.01,1550) == 'max_extra_nodes'


def test_hard_deadline_after_first_solution_keeps_snapshot(monkeypatch,tmp_path):
    import residential_soft_layout as soft
    original = soft.RoomImprovement.consider
    clock = [0.]
    monkeypatch.setattr(joint.time,'monotonic',lambda:clock[0])
    def consider(self,*args):
        original(self,*args)
        clock[0] = 100.  # Room's existing 30s hard deadline expired.
    monkeypatch.setattr(soft.RoomImprovement,'consider',consider)
    chosen,report = solve_small_room(monkeypatch,tmp_path,{})
    assert report['passed']
    assert chosen['toilet'][1]['center_xy_m'] == [.31,.5]
    assert report['rooms'][0]['residential_soft_layout']['stop_reason'] == 'max_extra_seconds'


def test_irrelevant_lamp_domains_do_not_repeat_group_geometry(monkeypatch):
    import residential_soft_layout as soft
    def fail(*args,**kw): raise AssertionError('unrelated lamp reran room geometry')
    monkeypatch.setattr(soft,'room_penalty',fail)
    assert positions(piece('lamp','lamp',(2,2),(.2,.2,.3)))


def test_long_table_prefers_long_edge_two_plus_two_over_four_edges():
    table = piece('table','dining_table',(2.5,2.5),(1.6,.8,.75))
    def chair(eid,xy,yaw): return piece(eid,'dining_chair',xy,yaw=yaw,_layout_parent_id='table')
    split = [chair('a',(2.1,1.81),0),chair('b',(2.9,1.81),0),
             chair('c',(2.1,3.19),180),chair('d',(2.9,3.19),180)]
    edges = [chair('a',(1.41,2.5),270),chair('b',(3.59,2.5),90),
             chair('c',(2.5,1.81),0),chair('d',(2.5,3.19),180)]
    assert score([table,*split])['terms']['seating_group'] < score([table,*edges])['terms']['seating_group']


def test_dense_pose_domain_has_bounded_soft_scoring_and_retains_all_poses(monkeypatch):
    import residential_soft_layout as soft
    calls=[]
    original=soft.room_penalty
    def counted(*a,**kw):
        calls.append(1)
        return original(*a,**kw)
    monkeypatch.setattr(soft,'room_penalty',counted)
    desk=piece('desk','desk',(4,4),(1.2,.5,.8))
    on=positions(desk,size=(8,8))
    off=positions(desk,size=(8,8),enabled=None)
    assert len(off)>1000
    assert len(calls)<=256
    assert len(on)==len(off)


def test_saved_score_metadata_cannot_remove_unscored_fallback_poses():
    desk=piece('desk','desk',(4,4),(1.2,.5,.8),_residential_soft_penalty={'weighted':99})
    poses=positions(desk,size=(8,8))
    assert len(poses)==len(positions(desk,size=(8,8),enabled=None))
    assert sum('_residential_soft_penalty' in p for p in poses)==256


def test_unscored_fallback_remains_usable_when_first_ranked_pose_fails_native_check():
    toilet=piece('toilet','toilet',(.31,.5),(.4,.7,.8))
    obstacle=piece('cab','cabinet',(.31,.5),(.4,.7,.8))
    p=plan()
    req=dict(search=dict(residential_soft_layout=dict(max_scored_poses_per_domain=1)),
             support_region_policy='legacy_vertex',floor_cover_policy='legacy')
    poses=joint.positions(toilet,toilet,p['rooms'][0],p,{'cab':obstacle},req)
    assert joint.placement_errors(poses[0],{'cab':obstacle},p,[])
    fallback=next(pose for pose in poses[1:] if not joint.placement_errors(pose,{'cab':obstacle},p,[]))
    assert '_residential_soft_penalty' not in fallback


def test_native_sink_transform_is_identical_with_soft_policy_and_fixed_conflict_stays_empty(monkeypatch):
    parent=piece('counter','cabinet',(2,2),(2,.6,.9),native_kitchen_pair={'role':'parent'},
        _original_center=[2,2],contract_yaw_deg=0,_original_contract_yaw=0)
    sink=piece('sink','sink',(2.6,2),(.5,.4,.3),layout_slot_id='kitchen_sink',
        supported_by_entity_id='counter',native_kitchen_pair={'role':'child'})
    expected=dict(center_xy_m=[2.6,2],yaw_deg=0,base_z_m=.7)
    monkeypatch.setattr('native_kitchen_contract.native_child_pose',lambda *a:expected)
    on=positions(sink,{'counter':parent})
    off=positions(sink,{'counter':parent},enabled=None)
    assert len(on)==len(off)==1
    for key in expected:
        assert on[0][key]==off[0][key]==expected[key]
    class Constraints:
        fixed={'sink':dict(expected,center_xy_m=[2.5,2])}
    assert positions(sink,{'counter':parent},constraints=Constraints())==[]


def r7_fixture():
    import gzip
    import json
    source = Path(__file__).resolve().parents[1] / 'fixtures/r7_residential_search.json.gz'
    if not source.is_file():
        pytest.skip('RPLAN-derived fixture is not distributed: ' + source.name)
    return json.loads(gzip.decompress(source.read_bytes()))


def r7_dining_replay(monkeypatch,tmp_path):
    """Exact post-envelope r7 sizes, source polygons, fronts, IDs and preferences.

    Only external source-file qualification is stubbed; all pose generation,
    collision/relation checks, symmetry and the real DFS execute unchanged.
    """
    report=r7_fixture()
    entities=[]; candidates={}
    for eid,entry in report['completed_room_assignments']['dining'].items():
        pose=copy.deepcopy(entry['pose'])
        candidate=dict(pose,**{k:v for k,v in entry.items() if k!='pose'})
        candidates[candidate['asset_id']]=candidate
        pose['center_xy_m']=pose['_original_center']
        pose['contract_yaw_deg']=pose['_original_contract_yaw']
        pose['yaw_deg']=pose['_original_contract_yaw']
        for key in ('_cost','_loss','_residential_soft_penalty','_residential_chair_count','_residential_chair_shape'):
            pose.pop(key,None)
        entities.append(pose)
    request=dict(mode='pool',_sha256='r7_replay',task_text='Replay real r7 dining group',
        search=copy.deepcopy(report['effective_policies']['search']),
        support_region_policy=report['effective_policies']['support_region_policy'],
        floor_cover_policy=report['effective_policies']['floor_cover_policy'],
        furniture=[dict(entity_id=e['entity_id'],candidate_asset_ids=[e['asset_id']]) for e in entities])
    request['search']['envelope_layout']=False  # Existing post-envelope poses are replayed above.
    for name in ('RHG_WINDOW_GEOMETRY','RHG_COLLISION_ADMISSION_POLICY'):
        monkeypatch.delenv(name,raising=False)
    monkeypatch.setattr('bind_fixed_layout.prepared_candidate',lambda c:True)
    monkeypatch.setattr('bind_fixed_layout.semantic_match',lambda *a:True)
    monkeypatch.setattr(joint,'candidate_suitability',lambda *a:None)
    monkeypatch.setattr(joint,'dimension_reason',lambda *a:None)
    monkeypatch.setattr(joint,'requires_qualified_front',lambda *a:False)
    return joint.solve(dict(entities=entities,floor_plan=report['floor_plan']),list(candidates.values()),request,tmp_path)


def test_r7_real_dining_sources_and_symmetry_find_long_edge_two_plus_two(monkeypatch,tmp_path):
    chosen,report=r7_dining_replay(monkeypatch,tmp_path)
    rows={eid:entry[1] for eid,entry in chosen.items()}
    table=rows['dining_table'];tb=joint.bounds(table)
    normal=0 if tb[3]-tb[1]>tb[2]-tb[0] else 1
    counts=[0,0]
    for eid,chair in rows.items():
        if chair['role']!='dining_chair':continue
        assert abs(joint.front_vector(chair)[normal])>.99
        counts[chair['center_xy_m'][normal]>table['center_xy_m'][normal]]+=1
        assert not functional.chair_symmetry_errors(chair,{k:v for k,v in rows.items() if k!=eid})
    assert counts==[2,2]
    stats=report['rooms'][0]['residential_soft_layout']
    assert stats['chosen_penalty']['terms']['seating_group']==0
    assert stats['complete_solutions']<=8
    assert stats['extra_nodes']<=1500


def test_r7_real_armchair_first_feasible_pose_preserves_front_passage():
    import residential_soft_layout as soft
    from shapely.affinity import translate
    from shapely.geometry import Polygon
    import passability
    from layout_conventions_audit import footprint
    fixture=r7_fixture();p=fixture['floor_plan']
    assigned={eid:entry['pose'] for eid,entry in fixture['completed_room_assignments']['living'].items()}
    eid='living__additional_seating__01';old=assigned.pop(eid)
    entity=dict(old,center_xy_m=old['_original_center'],contract_yaw_deg=old['_original_contract_yaw'])
    req=copy.deepcopy(fixture['effective_policies'])
    rows=joint.positions(entity,old,next(r for r in p['rooms'] if r['room_id']=='living'),p,assigned,req)
    chosen=next(pose for pose in rows if not joint.placement_errors(pose,assigned,p,[]))
    assert chosen['yaw_deg']==old['yaw_deg']
    dx,dy=[a-b for a,b in zip(chosen['center_xy_m'],old['center_xy_m'])]
    assert dx>=.329
    inner=soft._inner(p,'living')
    front=soft._gap(chosen,[chosen,*assigned.values()],inner,joint.front_vector(chosen),joint.bounds)
    assert front>=.55-1e-6
    penalty=soft.room_penalty({eid:chosen,**assigned},'living',p,soft.validate_config({}),joint.bounds,joint.front_vector)
    assert penalty['terms']['chair_rear']==0
    assert penalty['terms']['armchair_front']==0
    for shape in (footprint,lambda e:Polygon(e['visual_footprint_polygon_xy_m']) if e.get('visual_footprint_polygon_xy_m') else footprint(e)):
        before=passability.analyse(p,fixture['readback_entities'],shape,fixture['shell'],radius=.275)
        after=passability.analyse(p,fixture['readback_entities'],lambda e:translate(shape(e),xoff=dx,yoff=dy) if e['entity_id']==eid else shape(e),fixture['shell'],radius=.275)
        assert 'balcony' in before['unreachable_rooms']
        assert 'balcony' not in after['unreachable_rooms']
