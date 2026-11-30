import copy
from full_furnishing_layout import furnished_anchors
from furnishing_suitability import DEFAULT_POLICY, _requirements


def fixture(window_side='N'):
    room=dict(room_id='master',room_type='master_bedroom',bounds_m=[0,0,4,5])
    wall=0 if window_side=='N' else 5
    plan=dict(rooms=[room],wall_thickness_m=.2,windows=[dict(room_id='master',window_id='w',wall_orientation='H',wall_line_m=5-wall,window_interval_m=[1,3])],
        doors=[dict(room_ids=['master','hall'],wall_orientation='H',wall_line_m=wall,door_interval_m=[2.5,3.5])])
    req=dict(entities=[dict(entity_id='wardrobe',role='cabinet',category='wardrobe',room_id='master')],search=dict(residential_soft_layout=dict(adaptive_relations=True)))
    return req,plan,room


def test_mirrored_storage_wall_uses_real_corner_run_and_keeps_inputs():
    for side in ('N','S'):
        req,plan,room=fixture(side);before=copy.deepcopy((req,plan))
        result=furnished_anchors(req,plan)
        context=result['entities'][0]['wardrobe_wall_run_context']
        assert context['wall_side']==('S' if side=='N' else 'N')
        assert abs(context['available_width_m']-2.35)<1e-8
        assert context['preferred_corner']=='W'
        assert (req,plan)==before


def test_wall_run_caps_only_default_soft_preferences():
    req,plan,room=fixture();result=furnished_anchors(req,plan);entity=result['entities'][0]
    policy=dict(DEFAULT_POLICY,adaptive_wardrobe_preference=True,explicit_policy_keys=[],entities={})
    sizes=_requirements(entity,room,{},policy)
    assert sizes['target_width_m']==2.35
    assert sizes['max_width_m']==2.35
    policy['explicit_policy_keys']=['storage_target_width_m','wardrobe_max_room_long_ratio']
    policy['storage_target_width_m']=3.1
    sizes=_requirements(entity,room,{},policy)
    baseline=_requirements(dict(entity,wardrobe_wall_run_context={}),room,{},policy)
    sizes.pop('wall_run_context',None)
    assert sizes==baseline


def test_without_real_plan_keeps_existing_preferences():
    req,_,_=fixture();result=furnished_anchors(req)
    assert 'wardrobe_wall_run_context' not in result['entities'][0]


def test_open_connection_and_same_wall_window_select_longer_east_run():
    req,plan,room=fixture('N')
    plan['doors']=[]
    plan['topology_adjacencies']=[dict(room_ids=['master','hall'],open_connection=True,wall_orientation='H',wall_line_m=0,open_interval_m=[.3,1])]
    plan['windows'].append(dict(room_id='master',window_id='short',wall_orientation='H',wall_line_m=0,window_interval_m=[1.2,1.5]))
    context=furnished_anchors(req,plan)['entities'][0]['wardrobe_wall_run_context']
    assert context['preferred_corner']=='E'
    assert abs(context['available_width_m']-2.35)<1e-8


def test_entity_explicit_sizes_override_soft_context():
    req,plan,room=fixture();entity=furnished_anchors(req,plan)['entities'][0]
    entity['requirements']={'suitability':{'target_width_m':3.,'max_width_m':3.2}}
    policy=dict(DEFAULT_POLICY,adaptive_wardrobe_preference=True,explicit_policy_keys=[],entities={})
    sizes=_requirements(entity,room,{},policy)
    assert sizes['target_width_m']==3.
    assert sizes['max_width_m']==3.2
