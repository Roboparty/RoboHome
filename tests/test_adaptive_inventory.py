import copy
from full_furnishing import enrich_furnishing
from furnishing_fulfillment import project_available_furnishing


def inventory(room):
    return enrich_furnishing({'rooms':[room]},residential_profile='balanced_visual_v1')


def test_small_bedroom_requests_optional_group_and_two_bedsides_for_real_fit():
    spec=inventory({'room_id':'small','room_type':'bedroom','dimensions_m':[3.1,3.2]})
    by={r['function']:r for r in spec['constraints']['furnishing']['quantity_program']['requirements']}
    assert by['bedside_surface']['requested_count']==2
    assert by['work_surface']['requested_count']==1
    assert by['desk_seating']['requested_count']==1
    assert by['work_surface']['room_size_screen']['status']=='deferred_to_measured_group_fit'
    assert spec==enrich_furnishing(spec,residential_profile='balanced_visual_v1')


def test_study_does_not_prove_bedroom_desk_cannot_fit():
    spec=enrich_furnishing({'rooms':[{'room_id':'bed','room_type':'bedroom','dimensions_m':[4,4]},
                                    {'room_id':'study','room_type':'study','dimensions_m':[3,3]}]},
                          residential_profile='balanced_visual_v1')
    assert any(e['room_id']=='bed' and e.get('furnishing_function')=='work_surface' for e in spec['entities'])


def test_small_living_storage_is_optional_fit_request_not_area_certificate():
    spec=inventory({'room_id':'l','room_type':'living_room','dimensions_m':[3.2,3.5]})
    row=next(r for r in spec['constraints']['furnishing']['quantity_program']['requirements'] if r['function']=='reading_storage')
    assert row['requested_count']==1
    assert row['room_size_screen']['status']=='deferred_to_measured_group_fit'


def desk_request(missing):
    entities=[dict(entity_id='bed',role='bed',room_id='r'),
              dict(entity_id='desk',role='desk',room_id='r',furnishing_function='work_surface',requirements={'best_effort_furnishing':True}),
              dict(entity_id='chair',role='dining_chair',room_id='r',furnishing_function='desk_seating',
                   front_target_entity_id='desk',requirements={'best_effort_furnishing':True,'automatic_front_target_entity_id':'desk'})]
    return dict(entities=entities,furniture=[dict(entity_id=e['entity_id'],candidate_record_ids=[] if e['entity_id']==missing else ['asset']) for e in entities],
                search={'residential_soft_layout':{'adaptive_relations':True}})


def test_missing_desk_or_chair_omits_whole_automatic_workstation():
    for missing in ('desk','chair'):
        req=desk_request(missing)
        original=copy.deepcopy(req);original['furniture']=[{'entity_id':e['entity_id']} for e in req['entities']]
        out,_,ledger=project_available_furnishing(req,{'entities':req['entities']},original=original)
        assert {e['entity_id'] for e in out['entities']}=={'bed'}
        assert ledger['omissions']['chair' if missing=='desk' else 'desk']['reason']=='optional_workstation_partner_unavailable'


def test_explicit_desk_is_kept_when_optional_chair_unavailable():
    req=desk_request('chair');req['entities'][1]['requirements']={}
    original=copy.deepcopy(req);original['furniture']=[{'entity_id':e['entity_id']} for e in req['entities']]
    out,_,_=project_available_furnishing(req,{'entities':req['entities']},original=original)
    assert {e['entity_id'] for e in out['entities']}=={'bed','desk'}


def test_adaptive_request_does_not_keep_old_fixed_living_template():
    from task_scene_setup import preferred_task_anchors
    req=dict(entities=[dict(entity_id=e,role=e,room_id='living') for e in ('sofa','coffee_table','media_console','television')],
             search={'residential_soft_layout':{'adaptive_relations':True}})
    out=preferred_task_anchors(req,{'rooms':[dict(room_id='living',bounds_m=[10,0,14,4])]})
    assert all('wall_anchor' not in e and 'preferred_center_xy_m' not in e for e in out['entities'])
    assert not any(r.get('kind')=='distance' for r in out.get('relations',[]))


def test_desk_capability_zero_cannot_leave_orphan_workstation_chair():
    req=desk_request('none')
    req['entities']=[e for e in req['entities'] if e['entity_id']!='desk']
    req['entities'][1].pop('front_target_entity_id')
    req['furniture']=[r for r in req['furniture'] if r['entity_id']!='desk']
    original=copy.deepcopy(req);original['furniture']=[{'entity_id':e['entity_id']} for e in req['entities']]
    out,_,ledger=project_available_furnishing(req,{'entities':req['entities']},original=original)
    assert {e['entity_id'] for e in out['entities']}=={'bed'}
    assert ledger['omissions']['chair']['reason']=='optional_workstation_partner_unavailable'


def test_absent_chair_inventory_omits_automatic_desk_but_keeps_explicit_seat():
    req=desk_request('none');req['entities']=req['entities'][:2];req['furniture']=req['furniture'][:2]
    original=copy.deepcopy(req);original['furniture']=[{'entity_id':e['entity_id']} for e in req['entities']]
    out,_,_=project_available_furnishing(req,{'entities':req['entities']},original=original)
    assert {e['entity_id'] for e in out['entities']}=={'bed'}
    req=desk_request('none');req['entities']=[req['entities'][0],req['entities'][2]]
    req['furniture']=[req['furniture'][0],req['furniture'][2]]
    req['entities'][1].pop('front_target_entity_id');req['entities'][1]['requirements']={}
    original=copy.deepcopy(req);original['furniture']=[{'entity_id':e['entity_id']} for e in req['entities']]
    out,_,_=project_available_furnishing(req,{'entities':req['entities']},original=original)
    assert {e['entity_id'] for e in out['entities']}=={'bed','chair'}


def test_disabled_adaptive_policy_keeps_legacy_living_anchor():
    from task_scene_setup import preferred_task_anchors
    req=dict(entities=[dict(entity_id='sofa',role='sofa',room_id='living')],
             search={'residential_soft_layout':{'adaptive_relations':True,'enabled':False}})
    assert preferred_task_anchors(req)['entities'][0]['wall_anchor']=='N'
