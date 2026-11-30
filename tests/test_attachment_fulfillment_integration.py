import copy
import pytest
from furnishing_adapter import restore_furnishing_fields
from furnishing_fulfillment import project_available_furnishing, protected_entities


def request_with_attachment(*, authored_relation=False, required_child=False):
    entities = [dict(entity_id='vent', category='range_hood', room_id='space',
                     requirements=dict(best_effort_furnishing=True, required=required_child)),
                dict(entity_id='hob', category='stove', room_id='space',
                     requirements=dict(best_effort_furnishing=True)),
                dict(entity_id='seat', category='chair', room_id='space',
                     requirements=dict(best_effort_furnishing=True))]
    relations = [dict(kind='above', subject='vent', object='hob')] if authored_relation else []
    original = restore_furnishing_fields(dict(entities=entities, relations=relations,
        furniture=[dict(entity_id=e['entity_id']) for e in entities]), dict(entities=entities))
    available = copy.deepcopy(original)
    for rule in available['furniture']:
        rule['candidate_record_ids'] = [] if rule['entity_id']=='vent' else ['qualified']
    return original, available


def test_generated_attachment_relations_allow_recorded_automatic_gap():
    original, available = request_with_attachment()
    result, _, ledger = project_available_furnishing(available, {}, original=original)
    assert ledger['omissions']['vent']['reason']=='no_qualified_source_after_candidate_exhaustion'
    assert {e['entity_id'] for e in result['entities']} == {'hob','seat'}
    assert not any(r['subject']=='vent' for r in result['relations'])


def test_generated_alignment_is_registered_as_automatic():
    original, _ = request_with_attachment()
    assert {r['kind'] for r in original['automatic_furnishing_relations']} == {'above','aligned_front'}
    assert not protected_entities(original)


def test_authored_relation_stays_protected():
    original, available = request_with_attachment(authored_relation=True)
    assert {'vent','hob'} <= protected_entities(original)
    with pytest.raises(ValueError, match='Explicit furnishing requirement unavailable'):
        project_available_furnishing(available, {}, original=original)


def test_required_child_stays_protected_with_generated_relation():
    original, available = request_with_attachment(required_child=True)
    assert 'vent' in protected_entities(original)
    with pytest.raises(ValueError, match='Explicit furnishing requirement unavailable'):
        project_available_furnishing(available, {}, original=original)
