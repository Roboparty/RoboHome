import copy
import layout_recovery as lr
import layout_recovery_evidence as ev

def fixture():
    ents=[dict(entity_id=e,room_id=r,role=role,category=role,furnishing_function=f,requirements={'best_effort_furnishing':True}) for e,r,role,f in [('desk','r','desk','work_surface'),('chair','r','dining_chair','desk_seating'),('shelf','r','cabinet','reading_storage'),('sofa','q','sofa','seating')]]
    ents[1]['front_target_entity_id']='desk'
    original=dict(entities=ents,furniture=[dict(entity_id=e['entity_id']) for e in ents],search={'residential_soft_layout':{'enabled':True,'adaptive_relations':True}})
    selected=copy.deepcopy(original)
    for r in selected['furniture']:r.update(candidate_asset_ids=[r['entity_id']+'_a'],candidate_record_ids=[r['entity_id']+'_ref'])
    report=dict(status='search_budget_exhausted',passed=False,rooms=[dict(room_id='q',passed=True),dict(room_id='r',passed=False,budget_exhausted=True,conflict_evidence=[dict(entity_ids=['desk','chair','shelf'],reason='furniture_collision',count=3)])],completed_room_assignments={'q':{'sofa':dict(asset_id='sofa_a',record_id='sofa_ref',pose=dict(entity_id='sofa',room_id='q',center_xy_m=[1,2],yaw_deg=0))}})
    domains={e['entity_id']:[e['entity_id']+'_a',e['entity_id']+'_b'] for e in ents}
    return original,selected,report,domains

def test_first_adaptive_timeout_projects_desk_group_and_keeps_passed_room():
    o,s,r,d=fixture();p=lr.plan_recovery(o,s,r,d,{})
    assert p['status']=='retry_with_recorded_layout_gap'
    assert p['omission_basis']=='adaptive_optional_layout_budget'
    assert p['layout_omitted_entity_ids']==['chair','desk']
    assert p['fixed_entities'][0]['entity_id']=='sofa'
    assert p['infeasibility_proven'] is False
    assert lr.plan_recovery(o,s,r,d,{},early_min_attempts=0)==p

def test_disabled_preparation_or_no_evidence_does_not_use_adaptive_omission():
    for mode in ('disabled','preparation','no_evidence'):
        o,s,r,d=fixture()
        if mode=='disabled':o['search']['residential_soft_layout']['enabled']=False
        if mode=='preparation':r['rooms'][1]['budget_phase']='candidate_preparation'
        if mode=='no_evidence':r['rooms'][1]['conflict_evidence']=[]
        assert lr.plan_recovery(o,s,r,d,{}) .get('omission_basis')!='adaptive_optional_layout_budget'

def test_adaptive_basis_requires_nonexhaustion_and_actual_timeout():
    assert ev._omission_basis_valid(dict(omission_basis='adaptive_optional_layout_budget',replacement_exhausted=False,native_failure_status='search_budget_exhausted',infeasibility_proven=False))
    assert not ev._omission_basis_valid(dict(omission_basis='adaptive_optional_layout_budget',replacement_exhausted=True,native_failure_status='search_budget_exhausted'))

def test_explicit_group_member_blocks_whole_group_then_reading_storage():
    o,s,r,d=fixture()
    o['entities'][1]['requirements']['required']=True
    p=lr.plan_recovery(o,s,r,d,{})
    assert p['layout_omitted_entity_ids']==['shelf']
    assert 'chair' not in p['layout_omitted_entity_ids']

def test_fixed_desk_blocks_group_and_reading_storage_remains_next():
    o,s,r,d=fixture();o['search_constraints']={'fixed_entities':[dict(entity_id='desk',room_id='r',center_xy_m=[1,1],yaw_deg=0)]}
    assert lr.plan_recovery(o,s,r,d,{})['layout_omitted_entity_ids']==['shelf']

def test_proven_omission_replays_actual_adaptive_branch_without_exhaustion_receipts(tmp_path):
    o,s,r,d=fixture()
    context=dict(original=o,selected=s,report=r,excluded={},pool={'report':{'needs':[dict(entity_id=eid,ranked_assets=[{'asset_id':asset} for asset in assets]) for eid,assets in d.items()]}})
    live=lr.plan_recovery(o,s,r,d,{})
    replay=ev.proven_omission(tmp_path,context,{},early_min_attempts=0,policy=live['layout_recovery_policy'])
    assert replay['omission_basis']=='adaptive_optional_layout_budget'
    assert replay['layout_omitted_entity_ids']==live['layout_omitted_entity_ids']
    o['search']['residential_soft_layout']['enabled']=False
    import pytest
    with pytest.raises(ValueError,match='replacement_exhaustion_incomplete'):
        ev.proven_omission(tmp_path,context,{},early_min_attempts=0,policy=live['layout_recovery_policy'])

def test_other_room_and_core_conflicts_never_admit_optional_unrelated_omission():
    o,s,r,d=fixture();r['rooms'][1]['conflict_evidence']=[dict(entity_ids=['chair'],reason='furniture_collision',count=1)]
    o['entities'][0]['requirements']['required']=True
    p=lr.plan_recovery(o,s,r,d,{})
    assert p.get('omission_basis')!='adaptive_optional_layout_budget'

def test_reading_then_decoration_then_duplicate_bedside_order():
    o,s,r,d=fixture()
    # Protect the desk group; a second bedside must not outrank reading storage
    # merely because its repeated function would incur no function-count loss.
    o['entities'][0]['requirements']['required']=True
    for eid in ('nightstand_a','nightstand_b','rug'):
        e=dict(entity_id=eid,room_id='r',role='side_table' if eid!='rug' else 'rug',category='nightstand' if eid!='rug' else 'rug',requirements={'best_effort_furnishing':True})
        o['entities'].append(copy.deepcopy(e));s['entities'].append(e)
        o['furniture'].append({'entity_id':eid});s['furniture'].append(dict(entity_id=eid,candidate_asset_ids=[eid+'_a'],candidate_record_ids=[eid+'_ref']))
        d[eid]=[eid+'_a',eid+'_b']
        r['rooms'][1]['conflict_evidence'][0]['entity_ids'].append(eid)
    assert lr.plan_recovery(o,s,r,d,{})['layout_omitted_entity_ids']==['shelf']
    o['entities'][2]['requirements']['required']=True
    assert lr.plan_recovery(o,s,r,d,{})['layout_omitted_entity_ids']==['rug']
