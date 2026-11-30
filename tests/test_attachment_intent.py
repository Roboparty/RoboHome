import pytest
from installation_contracts import attachment_intent

@pytest.mark.parametrize('category,parent', [('range_hood','cooktop'), ('upper_cabinet','kitchen_counter'), ('mirror','vanity'), ('sink','kitchen_counter'), ('cooktop','kitchen_counter')])
def test_unique_same_room_parent(category,parent):
    child=dict(entity_id='child',room_id='room',category=category)
    result=attachment_intent(child,[child,dict(entity_id='parent',room_id='room',category=parent)])
    assert result['parent']=='parent'
    assert not result['physical_qualified']

@pytest.mark.parametrize('category', ['range_hood','upper_cabinet','mirror','sink','cooktop'])
def test_missing_parent_is_explicit(category):
    result=attachment_intent(dict(entity_id='child',room_id='room',category=category),[])
    assert result['status']=='parent_missing'
    assert result['parent'] is None

def test_cross_room_parent_is_rejected():
    assert attachment_intent(dict(entity_id='c',room_id='a',category='mirror'),[dict(entity_id='p',room_id='b',category='vanity')])['status']=='parent_missing'

def test_ambiguous_parent_is_not_arbitrarily_chosen():
    result=attachment_intent(dict(entity_id='c',room_id='a',category='mirror'),[dict(entity_id=k,room_id='a',category='vanity') for k in ('p','q')])
    assert result['status']=='parent_ambiguous'


def test_hood_alias_routes_to_wall():
    assert attachment_intent({'category':'hood'},[])['layout_kind']=='wall'

def test_wall_cabinet_alias_routes_to_wall():
    assert attachment_intent({'category':'wall_cabinet'},[])['layout_kind']=='wall'

def test_wall_lamp_requires_anchor_without_fake_parent():
    result=attachment_intent({'category':'wall_lamp'},[])
    assert result['status']=='wall_anchor_required' and result['parent'] is None

def test_unrelated_furniture_has_no_attachment_intent():
    assert attachment_intent({'category':'sofa'},[]) is None

def test_explicit_parent_resolves_ambiguity():
    parents=[dict(entity_id=k,room_id='a',category='vanity') for k in ('p','q')]
    result=attachment_intent(dict(entity_id='c',room_id='a',category='mirror',support_entity_id='q'),parents)
    assert result['parent']=='q'

def test_explicit_missing_parent_does_not_fall_back():
    result=attachment_intent(dict(entity_id='c',room_id='a',category='mirror',support_entity_id='missing'),[dict(entity_id='p',room_id='a',category='vanity')])
    assert result['status']=='parent_missing'

def test_child_cannot_be_its_own_parent():
    child=dict(entity_id='c',room_id='a',category='sink',support_entity_id='c')
    assert attachment_intent(child,[child])['parent'] is None

def test_intent_preserves_input():
    child={'category':'wall_lamp'}
    attachment_intent(child,[])
    assert child=={'category':'wall_lamp'}
