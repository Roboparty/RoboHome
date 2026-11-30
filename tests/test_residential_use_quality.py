"""Measured synthetic regressions; no names/counts are physical certificates."""
import copy
import importlib
import pytest
from residential_quality import evaluate


def e(i, role, x, y, dims=(.4,.4,.8), front=(0,1), **kw):
    return dict(entity_id=i, room_id='room', role=role, category=role,
                dimensions_m=list(dims), center_xy_m=[x,y], yaw_deg=0,
                world_front_vector_xy=list(front) if front else None, **kw)


def scene(es, requirements=(), bounds=(0,0,5,5)):
    return ({'entities':es, 'floor_plan':{'wall_thickness_m':0,'rooms':[
        {'room_id':'room','room_type':'bedroom','bounds_m':list(bounds)}]}},
        {'constraints':{'furnishing':{'quantity_program':{'requirements':list(requirements)}}}})


def group(es, requirements=(), config=None):
    m,s=scene(es,requirements)
    # Assert the missing public surface explicitly so RED is not an import error.
    assert importlib.util.find_spec('residential_use_quality'), 'group use quality API missing'
    return importlib.import_module('residential_use_quality').evaluate_group_use(m,s,config)


def row(report, metric, eid=None):
    return next(r for r in report['measurements'] if r['metric']==metric and (eid is None or eid in r['entity_ids']))


def test_four_chair_group_distinguishes_2110_and_balanced_slots():
    table=e('t','dining_table',2.5,2.5,(1.8,.8,.75))
    def seat(i,x,y): return e(i,'dining_chair',x,y,front=(1,0),front_target_entity_id='t')
    good=[seat('a',1.3,2.5),seat('b',3.7,2.5),seat('c',2.5,1.8),seat('d',2.5,3.2)]
    bad=copy.deepcopy(good);bad[-1]['center_xy_m']=[3.7,2.8]
    a=row(group([table]+good),'seating_distribution');b=row(group([table]+bad),'seating_distribution')
    assert sorted(a['value']['side_counts'].values())==[1,1,1,1]
    assert sorted(b['value']['side_counts'].values())==[0,1,1,2]
    assert a['loss'] < b['loss']


def test_saved_front_controls_rear_and_missing_front_is_unknown():
    chair=e('c','dining_chair',2,4.75,front=(0,-1))
    r=row(group([chair]),'chair_rear_clearance')
    assert r['value']==pytest.approx(.05)
    assert r['loss']>0
    chair['world_front_vector_xy']=None
    assert row(group([chair]),'chair_rear_clearance')['status']=='not_verified'


def test_toilet_side_strip_uses_both_walls_and_obstacles():
    toilet=e('t','toilet',.5,.3,(.6,.4,.7),front=(1,0))
    sink=e('s','sink',.5,.8,(.6,.4,.9))
    r=group([toilet,sink])
    assert row(r,'toilet_right_clearance')['value']==pytest.approx(.1)
    assert row(r,'toilet_left_clearance')['value']==pytest.approx(.1)


def test_worktop_distinguishes_other_side_prep_from_sink_stove_sequence():
    counter=e('counter','kitchen_counter',2.5,1,(3,.6,.9))
    sink=e('sink','kitchen_sink',2.7,1,(.6,.5,.2),support_entity_id='counter')
    stove=e('stove','stove',3.4,1,(.6,.6,.9))
    r=group([counter,sink,stove])
    assert row(r,'worktop_continuous_prep')['value']==pytest.approx(1.4)
    assert row(r,'worktop_sink_stove_prep')['value']==pytest.approx(.1)
    assert row(r,'worktop_sink_stove_prep')['loss']>0


def test_console_source_and_geometry_do_not_certify_a_desk():
    desk=e('desk','desk',2,2,(1.2192,.36144,.8128),
        source_semantic_evidence={'authored_source':{'wordnet_synset':'console_table.n.01'}})
    r=group([desk]); assert row(r,'desk_depth')['loss']>0
    assert row(r,'desk_height')['loss']>0
    assert row(r,'desk_source_semantics')['value']=='source_use_conflict'
    assert row(r,'desk_knee_space')['status']=='not_verified'
    assert row(r,'desk_seat_fit')['status']=='not_verified'


def test_missing_faucet_and_static_appliances_are_unknown_never_mesh_absence():
    r=group([e('sink','sink',1,1), e('fridge','refrigerator',3,1),e('shower','shower',3,3)])
    faucet=row(r,'faucet_component_evidence')
    assert faucet['status']=='not_verified' and faucet['value'] is None
    assert faucet['confirmed_missing'] is False
    assert row(r,'appliance_operation','fridge')['status']=='not_verified'
    assert row(r,'appliance_operation','shower')['status']=='not_verified'


def test_unimplemented_functions_and_absent_desks_stay_in_denominator():
    reqs=[{'room_id':'room','function':'work_surface','category':'desk','target_count':1,'entity_ids':[]},
          {'room_id':'room','function':'extraction','category':'range_hood','target_count':1,'entity_ids':[]}]
    r=group([],reqs)
    assert r['coverage']['expected']>=7 and r['coverage']['measured']==0
    assert r['coverage']['ratio']==0 and r['score'] is None
    assert len([x for x in r['measurements'] if x['metric']=='functional_use_evidence'])==2


def test_legacy_score_scope_is_separate_and_inputs_unchanged():
    m,s=scene([e('desk','desk',2,2,(1.2,.36,.81))]); old=copy.deepcopy((m,s))
    r=evaluate(m,s)
    assert 'group_use' in r and r['legacy_soft_layout']['scope']
    assert r['group_use_coverage']['ratio']<1
    assert r['function_completion']['evidence_kind']=='inventory_presence'
    assert (m,s)==old


def test_configurable_defaults_and_nonfinite_rejection():
    chair=e('c','dining_chair',2,4.5,front=(0,-1))
    assert row(group([chair],config={'chair_rear_target_m':.2}),'chair_rear_clearance')['loss']==0
    with pytest.raises(ValueError):group([chair],config={'chair_rear_target_m':float('nan')})


def test_two_opposed_pairs_are_balanced_and_rotation_keeps_table_local_counts():
    table=e('t','dining_table',2.5,2.5,(1.8,.8,.75))
    chairs=[e(str(i),'dining_chair',x,y,front_target_entity_id='t') for i,(x,y) in enumerate([(2,1.8),(3,1.8),(2,3.2),(3,3.2)])]
    original=row(group([table]+chairs),'seating_distribution')
    assert original['loss']==0
    for ent in [table]+chairs:
        x,y=ent['center_xy_m'];ent['center_xy_m']=[5-y,x];ent['yaw_deg']=90
        fx,fy=ent['world_front_vector_xy'];ent['world_front_vector_xy']=[-fy,fx]
    rotated=row(group([table]+chairs),'seating_distribution')
    assert rotated['value']==original['value']


def test_absent_expected_seat_cannot_be_silently_ignored():
    table=e('t','dining_table',2.5,2.5,(1.8,.8,.75))
    chair=e('c','dining_chair',2.5,1.8,front_target_entity_id='t')
    req={'room_id':'room','function':'dining_seating','category':'dining_chair','target_count':4,'entity_ids':['c'],
         'functional_bindings':[{'entity_id':'c','front_target_entity_id':'t'}]}
    r=row(group([table,chair],[req]),'seating_distribution')
    assert r['status']=='not_verified'


def test_missing_obstacle_geometry_never_becomes_clearance_or_prep_pass():
    chair=e('c','dining_chair',2,2); obstacle=e('broken','cabinet',2,4)
    obstacle['dimensions_m']=None
    assert row(group([chair,obstacle]),'chair_rear_clearance')['status']=='not_verified'
    counter=e('counter','kitchen_counter',2.5,1,(3,.6,.9))
    sink=e('sink','sink',2,1,(.5,.5,.2));stove=e('stove','stove',3.5,1,(.5,.6,.9))
    r=group([counter,sink,stove,obstacle])
    assert row(r,'worktop_continuous_prep')['status']=='not_verified'


def test_profile_quality_override_reaches_extended_evaluator():
    from residential_profile import load_profile
    m,s=scene([e('c','dining_chair',2,4.5,front=(0,-1))])
    profile=load_profile();profile['use_quality']={'chair_rear_target_m':.2}
    assert row(evaluate(m,s,profile)['group_use'],'chair_rear_clearance')['loss']==0


def test_invalid_saved_front_is_unknown_even_with_yaw_and_wall_anchor():
    for front in ([0,0],[float('nan'),0],['bad',0],[True,0]):
        toilet=e('t','toilet',1,1,front=front,wall_anchor='W')
        assert row(group([toilet]),'toilet_left_clearance')['status']=='not_verified'


def test_config_exposes_kitchen_run_and_desk_height_loss_parameters():
    assert importlib.util.find_spec('residential_use_quality')
    module=importlib.import_module('residential_use_quality')
    assert module.DEFAULTS['kitchen_run_gap_m']==.12
    assert module.DEFAULTS['desk_height_penalty_span_m']==.1
    desk=e('d','desk',2,2,(1.2,.6,.82))
    r=group([desk],config={'desk_height_penalty_span_m':.2})
    assert row(r,'desk_height')['loss']==pytest.approx(.2)


@pytest.mark.parametrize('missing_role',['sink','stove'])
def test_missing_planned_kitchen_component_preserves_quality_and_coverage(missing_role):
    counter=e('counter','kitchen_counter',2.5,1,(3,.6,.9))
    sink=e('sink','sink',2.7,1,(.6,.5,.2),support_entity_id='counter')
    stove=e('stove','stove',3.4,1,(.6,.6,.9))
    requirements=[{'room_id':'room','function':function,'category':role,'target_count':1,'entity_ids':[eid]}
                  for function,role,eid in [('worktop','kitchen_counter','counter'),('washing','sink','sink'),('cooking','stove','stove')]]
    full_manifest,spec=scene([counter,sink,stove],requirements)
    full=evaluate(full_manifest,spec)
    partial_manifest=copy.deepcopy(full_manifest)
    partial_manifest['entities']=[entity for entity in partial_manifest['entities'] if entity['entity_id']!=missing_role]
    partial=evaluate(partial_manifest,spec)
    assert partial['function_completion']['fulfilled_count']==2
    assert partial['group_use_coverage']['expected']==full['group_use_coverage']['expected']
    for metric in ('worktop_continuous_prep','worktop_sink_stove_prep'):
        result=row(partial['group_use'],metric)
        assert result['status']=='not_verified' and result['value'] is None and result['loss'] is None


@pytest.mark.parametrize('with_declared_binding',[False,True])
def test_missing_saved_chair_binding_does_not_turn_uneven_four_into_lossless_three(with_declared_binding):
    table=e('t','dining_table',2.5,2.5,(1.8,.8,.75))
    chairs=[e(str(i),'dining_chair',x,y,front_target_entity_id='t') for i,(x,y) in enumerate([
        (1.3,2.5),(3.7,2.5),(2.5,1.8),(3.7,2.8)])]
    requirements=[]
    if with_declared_binding:
        requirements=[{'room_id':'room','function':'dining_seating','category':'dining_chair','target_count':4,
                       'entity_ids':[c['entity_id'] for c in chairs],
                       'functional_bindings':[{'entity_id':c['entity_id'],'front_target_entity_id':'t'} for c in chairs]}]
    full=group([table]+chairs,requirements)
    assert row(full,'seating_distribution')['loss']==pytest.approx(.5)
    chairs[-1].pop('front_target_entity_id')
    partial=group([table]+chairs,requirements)
    r=row(partial,'seating_distribution')
    assert r['status']=='not_verified' and r['loss'] is None and r['value'] is None
    assert partial['coverage']['expected']==full['coverage']['expected']
    assert partial['coverage']['measured']==full['coverage']['measured']-1


def test_declared_dining_chair_targeting_desk_does_not_shrink_dining_group():
    table=e('t','dining_table',2.5,2.5,(1.8,.8,.75))
    desk=e('desk','desk',.8,4.2,(1.2,.6,.75))
    chairs=[e(str(i),'dining_chair',x,y,front_target_entity_id='t') for i,(x,y) in enumerate([
        (1.3,2.5),(3.7,2.5),(2.5,1.8),(3.7,2.8)])]
    req={'room_id':'room','function':'dining_seating','category':'dining_chair','target_count':4,
         'entity_ids':[c['entity_id'] for c in chairs]}
    full=group([table,desk]+chairs,[req])
    assert row(full,'seating_distribution')['loss']==pytest.approx(.5)
    chairs[-1]['front_target_entity_id']='desk'
    partial=group([table,desk]+chairs,[req])
    r=row(partial,'seating_distribution')
    assert r['status']=='not_verified' and r['value'] is None and r['loss'] is None
    assert r['unresolved_binding_entity_ids']==['3']
    assert partial['coverage']['expected']==full['coverage']['expected']


def test_complete_three_chair_dining_group_and_separate_desk_seat_remain_measured():
    table=e('t','dining_table',2.5,2.5,(1.8,.8,.75))
    desk=e('desk','desk',.8,4.2,(1.2,.6,.75))
    chairs=[e(str(i),'dining_chair',x,y,front_target_entity_id='t') for i,(x,y) in enumerate([
        (1.3,2.5),(3.7,2.5),(2.5,1.8)])]
    desk_chair=e('desk_chair','dining_chair',.8,3.5,front_target_entity_id='desk')
    reqs=[{'room_id':'room','function':'dining_seating','category':'dining_chair','target_count':3,
           'entity_ids':[c['entity_id'] for c in chairs]},
          {'room_id':'room','function':'desk_seating','category':'dining_chair','target_count':1,
           'entity_ids':['desk_chair']}]
    r=row(group([table,desk,desk_chair]+chairs,reqs),'seating_distribution')
    assert r['status']=='measured' and r['value']['seat_count']==3
