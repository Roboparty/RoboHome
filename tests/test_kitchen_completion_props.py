import copy

from kitchen_completion_props import append_counter_props


def fixture():
    counter=dict(entity_id='new_counter',category='kitchen_counter',room_id='k',
                 world_bbox_m=[[0,0,0],[.45,.61,.9]],yaw_deg=0,world_front_vector_xy=[0,-1])
    layout=dict(existing_entities=[],added_entities=[counter],omissions=[],metrics={})
    asset=dict(asset_id='kettle',category='kettle',reviewed_installation='surface',
               canonical_front_axis='-Y',dimensions_m=[.24,.20,.30])
    return layout,asset


def test_prop_is_supported_on_new_counter_at_native_size():
    layout,asset=fixture(); result=append_counter_props(layout,[asset])
    prop=result['added_entities'][-1]
    assert prop['category']=='kettle' and prop['support_entity_id']=='new_counter'
    assert prop['world_bbox_m'][0][2]==.901
    assert prop['dimensions_m']==asset['dimensions_m'] and prop['uniform_scale']==1
    assert result['metrics']['counter_props_added']==1


def test_original_prep_and_fridge_landing_remain_clear():
    layout,asset=fixture()
    counter=layout['added_entities'].pop();layout['existing_entities']=[counter]
    assert not append_counter_props(layout,[asset])['added_entities']
    layout,asset=fixture()
    layout['existing_entities']=[dict(entity_id='fridge',category='refrigerator',world_bbox_m=[[.453,0,0],[1,.65,1.8]])]
    assert len(append_counter_props(layout,[asset])['added_entities'])==1


def test_low_upper_or_small_counter_omits_prop():
    layout,asset=fixture()
    upper=dict(entity_id='upper',category='upper_cabinet',world_bbox_m=[[0,.20,1.0],[.45,.61,1.8]])
    layout['added_entities'].append(upper)
    assert len(append_counter_props(layout,[asset])['added_entities'])==2
    layout,asset=fixture();layout['added_entities'][0]['world_bbox_m'][1][0]=.25
    assert len(append_counter_props(layout,[asset])['added_entities'])==1


def test_rotation_and_budget_are_bounded():
    layout,asset=fixture()
    counter=layout['added_entities'][0]
    counter.update(world_bbox_m=[[0,0,0],[.61,.45,.9]],yaw_deg=270,world_front_vector_xy=[-1,0])
    result=append_counter_props(layout,[asset]*1000)
    assert result['metrics']['prop_candidates_evaluated']<=32
    prop=result['added_entities'][-1];b=prop['world_bbox_m']
    assert abs(b[1][0]-b[0][0]-.2)<1e-8
    assert abs(b[1][1]-b[0][1]-.24)<1e-8
    assert result['metrics']['counter_props_added']==1
