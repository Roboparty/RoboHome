import copy
import pytest
from furnishing_fulfillment import project_available_furnishing, audit_saved_coverage, fingerprint
from test_dynamic_selection import fixture


def case():
    original,spec,_=fixture()
    original['tasks']=[];original['relations']=[]
    original['constraints']={'furnishing':{'quantity_program':{'residential_profile':{'name':'balanced_visual_v1'}}}}
    original['entities'].append(dict(entity_id='rug',room_id='living',role='rug',category='rug',requirements={'best_effort_furnishing':True}))
    original['furniture'].append(dict(entity_id='rug'))
    qualified=copy.deepcopy(original)
    qualified['furniture'][0]['candidate_record_ids']=['new']
    return original,qualified,spec


def project(original,qualified,spec):
    evidence=dict(policy='balanced_optional_budget_v1',original_request_sha256=fingerprint(original),declared_max_rounds=3,completed_rounds=3,status='retrieval_round_budget_reached',qualified_request=qualified,qualified_request_sha256=fingerprint(qualified))
    return project_available_furnishing(qualified,spec,original=original,stop_reason='retrieval_round_budget_reached',budget_evidence=evidence)


def test_optional_budget_gap_and_tamper():
    original,qualified,spec=case();request,_,ledger=project(original,qualified,spec)
    assert ledger['omissions']['rug']['reason']=='automatic_optional_unresolved_at_budget'
    assert ledger['candidate_exhaustion_proven'] is False
    audit=audit_saved_coverage(original,request,['sofa'],ledger)
    assert audit['passed'] and not audit['all_targets_fulfilled']
    ledger['budget_evidence']['completed_rounds']=2
    assert not audit_saved_coverage(original,request,['sofa'],ledger)['passed']


@pytest.mark.parametrize('kind',['core','pin','profile','support'])
def test_protected_budget_failures(kind):
    original,qualified,spec=case()
    if kind=='core':qualified['furniture'][0]['candidate_record_ids']=[]
    if kind=='pin':original['furniture'][1]['asset_id']='pinned'
    if kind=='profile':original.pop('constraints')
    if kind=='support':original['entities'][0]['supported_by_entity_id']='rug'
    with pytest.raises(ValueError):project(original,qualified,spec)


def test_controller_budget_projection(tmp_path):
    from dynamic_selection import prepare_dynamic_domains
    from test_dynamic_selection import discovery
    import json
    original,_,spec=case();_,_,catalog=fixture()
    def retrieve(*args,**kwargs):
        result=discovery()
        extra=copy.deepcopy(result['needs'][0]);extra['entity_id']='rug'
        extra['ranked_assets']=[dict(asset_id='missing',score=1,style_status='style_not_requested',raw_record_sha256='raw')]
        extra['hits']=[dict(asset_id='missing',raw_record_json='{}')]
        result['needs'].append(extra)
        return result
    def bind(runtime,request):
        result=copy.deepcopy(request)
        result['furniture'][0].update(candidate_record_ids=['new'],candidate_asset_ids=['new'])
        result['furniture'][1].update(candidate_record_ids=[],candidate_asset_ids=[])
        return result,{'passed':False}
    _,request,report=prepare_dynamic_domains({'annotation_index':'x'},original,spec,tmp_path,seed=0,
        max_rounds=1,retrieve=retrieve,bind=bind,load_catalog=lambda rt:catalog,
        activate=lambda *args:dict(assets=[dict(asset_id='missing',status='failed')]),qualify=lambda *args:None)
    assert report['status']=='ready_with_budget_gaps',report
    ledger=json.loads((tmp_path/'furnishing_fulfillment.json').read_text())
    assert audit_saved_coverage(original,request,['sofa'],ledger)['passed']


def test_optional_layout_replay_preserves_budget_gap(tmp_path):
    import json
    from layout_recovery import project_optional_layout
    original,qualified,spec=case()
    request,_,ledger=project(original,qualified,spec)
    for name,doc in {'source_request.json':original,'qualified_goal_request.json':qualified,'furnishing_fulfillment.json':ledger,'dynamic_selection.json':dict(passed=True,fulfillment=ledger),'candidate_pool.json':{}}.items():
        (tmp_path/name).write_text(json.dumps(doc))
    next_case=tmp_path/'next'
    result,selection=project_optional_layout(tmp_path,tmp_path,next_case,{'layout_omissions':{}},spec)
    assert selection['fulfillment']['stop_reason']=='retrieval_round_budget_reached'
    assert selection['fulfillment']['omissions']['rug']['reason']=='automatic_optional_unresolved_at_budget'
    assert audit_saved_coverage(original,result,['sofa'],selection['fulfillment'])['passed']


def test_budget_audit_accepts_downstream_generated_ranking_only():
    original,qualified,spec=case();request,_,ledger=project(original,qualified,spec)
    from selection_pipeline import optimize_selection
    from unittest.mock import patch
    _,_,catalog=fixture()
    with patch('asset_retrieval_audit.audit_retrieval',return_value={'errors':[]}):
        ranked,_=optimize_selection(request,spec,catalog,index_path='unused',seed=0)
    assert audit_saved_coverage(original,ranked,['sofa'],ledger)['passed']
    for field,value in [('candidate_record_ids',['other']),('asset_id','other'),('source_sha256','other')]:
        changed=copy.deepcopy(ranked);changed['furniture'][0][field]=value
        assert not audit_saved_coverage(original,changed,['sofa'],ledger)['passed']
    changed=copy.deepcopy(ranked);changed['relations']=[dict(kind='near',subject='sofa',object='rug')]
    assert not audit_saved_coverage(original,changed,['sofa'],ledger)['passed']
    changed=copy.deepcopy(ranked);changed['furniture'][0]['preferred_candidate_record_ids']=['outside']
    assert not audit_saved_coverage(original,changed,['sofa'],ledger)['passed']


def test_ranking_comparison_preserves_authored_preference_and_entities():
    from furnishing_fulfillment import _same_execution_after_ranking
    original,qualified,spec=case();request,_,_=project(original,qualified,spec)
    request['furniture'][0]['preferred_candidate_record_ids']=['new']
    changed=copy.deepcopy(request)
    changed['furniture'][0].update(preferred_candidate_record_ids=[],grouped_preference_generated=True)
    assert not _same_execution_after_ranking(request,changed)
    changed=copy.deepcopy(request);changed['entities'][0]['category']='other'
    assert not _same_execution_after_ranking(request,changed)
