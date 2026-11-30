import copy
from furnishing_fulfillment import project_available_furnishing


def test_missing_parent_cannot_be_placed_as_floor_furniture():
    entities=[dict(entity_id='safe',requirements={'best_effort_furnishing':True}),
              dict(entity_id='mounted',requirements={'best_effort_furnishing':True},
                   attachment_intent={'status':'parent_missing','layout_kind':'wall'})]
    original=dict(entities=entities,furniture=[{'entity_id':x['entity_id']} for x in entities],relations=[])
    request=copy.deepcopy(original)
    for rule in request['furniture']:rule['candidate_record_ids']=['qualified']
    result=project_available_furnishing(request,{},original=original)
    assert 'attachment_parent_missing' in str(result)
    assert 'mounted' not in [e['entity_id'] for e in result[0]['entities']]



def test_wall_lamp_without_anchor_is_not_projected_as_floor_furniture():
    entities=[dict(entity_id='seat',requirements={'best_effort_furnishing':True}),
              dict(entity_id='light',requirements={'best_effort_furnishing':True},
                   attachment_intent={'status':'wall_anchor_required','layout_kind':'wall'})]
    request=dict(entities=entities,furniture=[dict(entity_id=e['entity_id'],candidate_record_ids=['qualified']) for e in entities],relations=[])
    original=copy.deepcopy(request)
    for rule in original['furniture']: rule.pop('candidate_record_ids')
    result, _, ledger=project_available_furnishing(request,{},original=original)
    assert 'light' not in {e['entity_id'] for e in result['entities']}
    assert ledger['omissions']['light']['reason']=='attachment_wall_anchor_required'


def test_ambiguous_parent_cannot_silently_become_floor_placement():
    entities=[dict(entity_id='seat',requirements={'best_effort_furnishing':True}),
              dict(entity_id='mirror',requirements={'best_effort_furnishing':True},
                   attachment_intent={'status':'parent_ambiguous','layout_kind':'wall'})]
    request=dict(entities=entities,furniture=[dict(entity_id=e['entity_id'],candidate_record_ids=['qualified']) for e in entities],relations=[])
    original=copy.deepcopy(request)
    for rule in original['furniture']: rule.pop('candidate_record_ids')
    _, _, ledger=project_available_furnishing(request,{},original=original)
    assert ledger['omissions']['mirror']['reason']=='attachment_parent_ambiguous'


def test_native_bound_installation_can_resolve_ambiguous_intent():
    entities=[dict(entity_id='seat',requirements={'best_effort_furnishing':True}),
              dict(entity_id='mirror',requirements={'best_effort_furnishing':True},
                   attachment_intent={'status':'parent_ambiguous','layout_kind':'wall'},
                   furnishing_installation={'status':'source_mount_type_bound_pending_native_geometry'})]
    request=dict(entities=entities,furniture=[dict(entity_id=e['entity_id'],candidate_record_ids=['qualified']) for e in entities],relations=[])
    original=copy.deepcopy(request)
    for rule in original['furniture']: rule.pop('candidate_record_ids')
    result, _, ledger=project_available_furnishing(request,{},original=original)
    assert 'mirror' in {e['entity_id'] for e in result['entities']}
    assert not ledger['omissions']
