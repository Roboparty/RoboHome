from furnishing_adapter import restore_furnishing_fields


def test_restore_explicit_parent_and_mount_fields_without_mutating_input():
    request = {'entities': [{'entity_id': 'fixture'}]}
    fields = dict(entity_id='fixture', support_entity_id='counter',
                  supported_by_entity_id='counter', layout_kind='wall',
                  layout_slot_id='kitchen_range_hood')
    result = restore_furnishing_fields(request, {'entities': [fields]})
    assert result['entities'][0] == fields
    assert request == {'entities': [{'entity_id': 'fixture'}]}


def test_absent_parent_is_not_invented():
    result = restore_furnishing_fields({'entities': [{'entity_id': 'fixture'}]},
                                     {'entities': [{'entity_id': 'fixture'}]})
    assert 'support_entity_id' not in result['entities'][0]
