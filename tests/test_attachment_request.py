from furnishing_adapter import restore_furnishing_fields


def test_request_contains_wall_layout_parent_and_above_relation():
    entities=[dict(entity_id='hood',category='range_hood',room_id='room'),
              dict(entity_id='stove',category='cooktop',room_id='room')]
    result=restore_furnishing_fields({'entities':entities},{'entities':entities})
    hood=result['entities'][0]
    assert hood['layout_kind']=='wall' and hood['parent']=='stove'
    assert any(r['kind']=='above' and r['subject']=='hood' and r['object']=='stove'
               for r in result['relations'])
    assert not hood['attachment_intent']['physical_qualified']


def test_request_missing_parent_records_mount_gap_without_floor_layout():
    entities=[dict(entity_id='mirror',category='mirror',room_id='room')]
    result=restore_furnishing_fields({'entities':entities},{'entities':entities})
    assert result['entities'][0]['parent'] is None
    assert result['entities'][0]['layout_kind']=='wall'
    assert result['entities'][0]['attachment_status']=='parent_missing'
