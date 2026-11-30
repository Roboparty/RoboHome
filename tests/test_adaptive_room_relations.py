import importlib.util
from pathlib import Path
P=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets/adaptive_relations.py'
def module():
    spec=importlib.util.spec_from_file_location('adaptive_relations',P)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def box(p):
    x,y=p['center_xy_m'];w,d=p['size'];return [x-w/2,y-d/2,x+w/2,y+d/2]
def front(p):return p['front']
def test_measured_wall_points_translate_and_keep_fallback_bounded():
    m=module();p=dict(role='bed',center_xy_m=[0,0],size=[2.2,1.8],front=[1,0])
    a=m.points(p,{},[0,0,4,3.6],box,front)
    b=m.points(p,{},[10,-4,14,-.4],box,front)
    assert len(a)<=8 and len(a)>0
    assert all(abs(y[i]-x[i]-[10,-4][i])<1e-8 for x,y in zip(a,b) for i in (0,1))
    assert m.points(p,{},[0,0,1,1],box,front)==[]
def test_signed_living_order():
    m=module();s=dict(entity_id='s',role='sofa',room_id='r',center_xy_m=[2,2],size=[2,1],front=[0,1])
    p=dict(role='coffee_table',room_id='r',center_xy_m=[2,3.3],size=[1,.6],front=[0,1])
    assert m.penalty(p,{'s':s},[0,0,6,6],box,front)<m.penalty(dict(p,center_xy_m=[2,.7]),{'s':s},[0,0,6,6],box,front)

def test_eye_screen_uses_source_front_face_and_width():
    m=module();s=dict(center_xy_m=[2,1],size=[2,1],front=[0,1])
    tv=dict(center_xy_m=[2,4],size=[1.6,.2],front=[0,-1])
    e=m.eye_screen_estimate(s,tv,box,front)
    assert abs(e['distance_m']-3.1)<1e-9
    assert abs(e['screen_width_m']-1.6)<1e-9

def test_retrieval_strip_blocked_and_clear():
    m=module();b=dict(entity_id='b',role='bookcase',center_xy_m=[2,.3],size=[1,.4],front=[0,1])
    assert m.retrieval_connected(b,[],[0,0,4,4],box,front,entries=[[.41,2.]])
    block=dict(entity_id='s',role='sofa',center_xy_m=[2,1.],size=[2,1],front=[0,1])
    assert not m.retrieval_connected(b,[block],[0,0,4,4],box,front,entries=[[.41,2.]])

def test_actual_native_bed_front_maps_to_head_opposite():
    import sys
    sys.path.insert(0,str(P.parent))
    from functional_layout import head_side
    assert head_side(dict(front=[1,0]),front)=='W'
    assert head_side(dict(front=[-1,0]),front)=='E'

def test_mirrored_bed_opposite_desk():
    m=module();bed=dict(role='bed',room_id='r',center_xy_m=[1.2,2],size=[2.2,1.8],front=[1,0])
    desk=dict(role='desk',room_id='r',center_xy_m=[3.7,2],size=[.6,1],front=[-1,0])
    assert m.penalty(desk,{'bed':bed},[0,0,4,4],box,front)<m.penalty(dict(desk,center_xy_m=[.3,2]),{'bed':bed},[0,0,4,4],box,front)
    mirrored=dict(bed,center_xy_m=[2.8,2],front=[-1,0])
    assert m.penalty(dict(desk,center_xy_m=[.3,2]),{'bed':mirrored},[0,0,4,4],box,front)<m.penalty(desk,{'bed':mirrored},[0,0,4,4],box,front)

def test_envelope_primary_path_prefers_ew_bed_without_losing_fallback():
    import sys
    sys.path.insert(0,str(P.parent))
    import envelope_layout as el
    entities=[dict(entity_id='bed',role='bed',category='bed',room_id='r',_adaptive_relations=True)]
    solver=el.Solver(dict(room_id='r',bounds_m=[0,0,4.2,4.2]),dict(wall_thickness_m=.2),entities)
    poses=[((2,3),(0,-1)),((1,2),(1,0)),((3,2),(-1,0))]
    ordered=solver.order({},poses,1.8,2.2,'bed')
    assert len(ordered)==3
    assert abs(ordered[0][1][0])==1
    entities[0].pop('_adaptive_relations')
    assert solver.order({},poses,1.8,2.2,'bed')==sorted(poses,key=lambda p:(min(abs(p[0][0]-.1),abs(p[0][0]-4.1),abs(p[0][1]-.1),abs(p[0][1]-4.1))*.1+(p[0][0]+2*p[0][1])*.001))

def test_real_door_approach_and_missing_entry_unknown():
    m=module();plan={'doors':[dict(room_ids=['r'],door_interval_m=[1.6,2.4],wall_orientation='V',wall_line_m=0.)]}
    starts=m.entry_points(plan,'r',[0,0,4,4])
    assert starts==[[.41000000000000003,2.]]
    b=dict(entity_id='b',role='bookcase',room_id='r',center_xy_m=[2,.3],size=[1,.4],front=[0,1])
    assert m.retrieval_connected(b,[],[0,0,4,4],box,front) is None
    assert m.retrieval_connected(b,[],[0,0,4,4],box,front,entries=starts)
    # An actual wall of furniture separates the portal component from retrieval.
    barrier=dict(entity_id='block',role='cabinet',center_xy_m=[.9,2],size=[.3,4],front=[1,0])
    assert not m.retrieval_connected(b,[barrier],[0,0,4,4],box,front,entries=starts)

def test_adaptive_anchor_preserves_explicit_preferences_and_pose():
    from full_furnishing_layout import furnished_anchors
    e=dict(entity_id='bed',role='bed',category='bed',room_id='master',center_xy_m=[2,3],yaw_deg=37.,preferred_center_xy_m=[2.1,3.1],preferred_yaw_deg=41.)
    request=dict(entities=[e],search={'residential_soft_layout':{'adaptive_relations':True}})
    result=furnished_anchors(request)['entities'][0]
    for key in ('center_xy_m','yaw_deg','preferred_center_xy_m','preferred_yaw_deg'):assert result[key]==e[key]
    assert '_adaptive_relations' not in e

def test_armchair_candidates_offer_both_group_sides():
    m=module();s=dict(role='sofa',room_id='r',center_xy_m=[3,2],size=[2,1],front=[0,1])
    p=dict(role='armchair',room_id='r',center_xy_m=[0,0],size=[.6,.6],front=[0,-1])
    candidates=m.points(p,{'s':s},[0,0,6,6],box,front)
    assert len(candidates)==2 and min(q[0] for q in candidates)<3<max(q[0] for q in candidates)

def test_serialized_native_cabinets_keep_media_and_reading_distinct():
    import json
    m=module();request=json.loads((Path(__file__).resolve().parents[1] / 'fixtures/adaptive_serialized_entities.json').read_text())
    media=next(e for e in request['entities'] if e['entity_id']=='media_console')
    reading=next(e for e in request['entities'] if e['entity_id']=='living__reading_storage__01')
    assert media['role']==reading['role']=='cabinet'
    assert m.semantic(media)=='media_console'
    assert m.semantic(reading)=='bookcase'
    assert m.semantic(dict(role='tv_console'))=='media_console'
    assert m.semantic(dict(role='cabinet',category='wardrobe'))=='wardrobe'
    sofa=dict(entity_id='s',role='sofa',room_id=media['room_id'],center_xy_m=[2,1],size=[2,1],front=[0,1])
    forward=dict(media,center_xy_m=[2,3],size=[1.6,.4],front=[0,-1])
    behind=dict(forward,center_xy_m=[2,.2])
    assert m.penalty(forward,{'s':sofa},[0,0,5,5],box,front)<m.penalty(behind,{'s':sofa},[0,0,5,5],box,front)
    # Unqualified cabinet is not automatically treated as rear reading storage.
    unknown=dict(role='cabinet',room_id=media['room_id'],center_xy_m=[2,3],size=[1,.4],front=[0,-1])
    assert m.penalty(unknown,{'s':sofa},[0,0,5,5],box,front)==0.

def test_none_and_disabled_adaptive_config_are_legacy_optout():
    from full_furnishing_layout import furnished_anchors
    e=dict(entity_id='bed',role='bed',category='bed',room_id='master',center_xy_m=[2,3],yaw_deg=0.)
    for config in (None,dict(enabled=False,adaptive_relations=True)):
        result=furnished_anchors(dict(entities=[e],search={'residential_soft_layout':config}))
        assert '_adaptive_relations' not in result['entities'][0]
        assert result['entities'][0]['wall_anchor']=='N'

def test_cheap_pose_penalty_never_calls_shapely_retrieval():
    m=module()
    def forbidden(*args,**kwargs):raise AssertionError('expensive retrieval in unbounded pose loop')
    m.retrieval_connected=forbidden
    sofa=dict(entity_id='s',role='sofa',room_id='r',center_xy_m=[2,2],size=[2,1],front=[0,1])
    reading=dict(entity_id='b',role='cabinet',category='bookcase',room_id='r',center_xy_m=[2,.3],size=[1,.4],front=[0,1])
    assert m.penalty(reading,{'s':sofa},[0,0,4,4],box,front)>=0.

def test_unanchored_bed_compiles_two_relative_bedsides_without_old_room_pose():
    import sys
    sys.path.insert(0,str(P.parent))
    from functional_layout import augment
    bed=dict(entity_id='bed',role='bed',room_id='r',_adaptive_relations=True)
    nights=[dict(entity_id='night'+str(i),role='side_table',room_id='r',
                 front_target_entity_id='bed',layout_relation='nightstand_back_flush_with_bed_head_wall',
                 requirements={'best_effort_furnishing':True,'automatic_front_target_entity_id':'bed'})
            for i in range(2)]
    relations=[]
    augment([bed,*nights],relations)
    assert [n['_bedside_sign'] for n in nights]==[1,-1]
    assert all(n['_layout_parent_id']=='bed' for n in nights)
    assert len([r for r in relations if r['kind']=='bedside'])==2
    assert 'wall_anchor' not in bed

def test_opposite_media_wall_continuity_prefers_unwindowed_wall():
    m=module();plan={'windows':[dict(room_id='r',side='E',wall_orientation='V',wall_line_m=6.,window_interval_m=[1.,5.])],'doors':[]}
    sofa=dict(role='sofa',room_id='r',center_xy_m=[1,3],size=[1,2.6],front=[1,0])
    west_tv=m.penalty(dict(sofa,center_xy_m=[5,3],front=[-1,0]),{},[0,0,6,6],box,front,plan)
    east_tv=m.penalty(sofa,{},[0,0,6,6],box,front,plan)
    assert west_tv<east_tv
    cabinet=dict(role='cabinet',category='media_console',room_id='r',center_xy_m=[5.8,3],size=[.4,1.6],front=[-1,0])
    assert m.penalty(cabinet,{},[0,0,6,6],box,front,plan)>m.penalty(dict(cabinet,center_xy_m=[.2,3],front=[1,0]),{},[0,0,6,6],box,front,plan)

def test_armchair_facing_coffee_beats_same_position_facing_away():
    m=module();s=dict(role='sofa',room_id='r',center_xy_m=[1,3],size=[1,2],front=[1,0])
    c=dict(role='coffee_table',room_id='r',center_xy_m=[3,3],size=[1,.6],front=[1,0])
    a=dict(role='armchair',room_id='r',center_xy_m=[3,1.8],size=[.7,.7],front=[0,1])
    assert m.penalty(a,{'s':s,'c':c},[0,0,6,6],box,front)<m.penalty(dict(a,front=[0,-1]),{'s':s,'c':c},[0,0,6,6],box,front)


def test_open_topology_portals_are_not_continuous_tv_wall():
    m=module();p={'topology_adjacencies':[dict(room_ids=['r','balcony'],wall_orientation='H',wall_line_m=6.,open_connection=True,open_interval_m=[.5,5.5])]}
    assert m.wall_openings(p,'r',[0,0,6,6],'N')==[(.5,5.5)]
    assert m.longest_free(0,6,m.wall_openings(p,'r',[0,0,6,6],'N'))==.5
