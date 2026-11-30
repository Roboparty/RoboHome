"""Text kitchen fixtures must use the template's native support contracts."""
import copy
from pathlib import Path

import pytest

from engine.scene_spec import compile_native_inputs, parse_text_scene
from full_furnishing import REVISION, enrich_furnishing
from furnishing_adapter import align_to_shell, restore_furnishing_fields
from scene_input import select_rplan
from task_scene_pipeline import default_scene_description
from task_scene_setup import configure_scene, native_request, residential_plan


ROOT = (Path(__file__).resolve().parents[1] / 'src')
LAYOUT_FIELDS = (
    'category', 'role', 'procedural_kind', 'support_entity_id',
    'supported_by_entity_id', 'support_relation', 'layout_relation',
    'layout_slot_id', 'layout_kind', 'parent', 'attachment_intent',
    'attachment_status',
)


def shell_plan(bedrooms):
    if bedrooms == 3:
        return residential_plan()
    from scene_input import DEFAULT_FLOORPLAN_LIBRARY
    plan, _ = select_rplan(DEFAULT_FLOORPLAN_LIBRARY, '两室住宅', seed=3)
    return plan


def configured(description, plan):
    parsed = parse_text_scene(description, seed=3)
    return align_to_shell(configure_scene(parsed, {}, 'unused'),
                          {'floor_plan': plan})


def native(spec):
    compiled = compile_native_inputs(spec)
    return restore_furnishing_fields(native_request(compiled['request']), spec)


def kitchen_entity(spec, category):
    return next(e for e in spec['entities']
                if e['room_id'] == 'kitchen' and e['category'] == category)


def requirement(spec, function, rid='kitchen'):
    return next(r for r in spec['constraints']['furnishing']['quantity_program']
                ['requirements'] if r['room_id'] == rid and r['function'] == function)


def layout_fields(entity, counter_id):
    """Normalize only the room-local counter ID, retaining absent-field checks."""
    result = {k: copy.deepcopy(entity[k]) for k in LAYOUT_FIELDS if k in entity}
    for key in ('support_entity_id', 'supported_by_entity_id', 'parent'):
        if result.get(key) == counter_id:
            result[key] = 'worktop'
    if result.get('attachment_intent', {}).get('parent') == counter_id:
        result['attachment_intent']['parent'] = 'worktop'
    return result


@pytest.mark.parametrize('bedrooms', [2, 3])
@pytest.mark.parametrize('function,category,mode', [
    ('cooking', 'stove', 'surface'), ('washing', 'sink', 'inset_sink')])
def test_text_kitchen_matches_template_support_and_native_fields(
        bedrooms, function, category, mode, monkeypatch):
    plan = shell_plan(bedrooms)
    text = enrich_furnishing(configured(f'{bedrooms}室住宅', plan))
    template = enrich_furnishing(configured(default_scene_description(plan), plan))
    counter = kitchen_entity(text, 'kitchen_counter')
    child = kitchen_entity(text, category)
    assert child.get('support_entity_id') == counter['entity_id']
    # Match configure_scene: declare the parent, without inventing an on_top
    # installation or claiming that a source-native pair is already qualified.
    assert 'support_relation' not in child
    assert 'layout_relation' not in child
    row = requirement(text, function)
    assert row['installation_status'] == 'requires_native_installation_contract'
    assert row['native_asset_status'] == row['layout_status'] == 'unverified'
    template_native, text_native = native(template), native(text)
    expected = kitchen_entity(template_native, category)
    actual = kitchen_entity(text_native, category)
    template_counter = kitchen_entity(template, 'kitchen_counter')
    assert layout_fields(actual, counter['entity_id']) == layout_fields(
        expected, template_counter['entity_id'])
    monkeypatch.syspath_prepend(str(ROOT / 'engine/source/scripts/internal/'
                                   'scene_generation/real_assets'))
    from source_support import support_mode
    assert support_mode(actual) == support_mode(expected) == mode
    # Nominal sizes are filled by the existing compiler, not invented here.
    for cat in ('kitchen_counter', 'sink', 'stove', 'refrigerator'):
        manifests = [compile_native_inputs(s)['manifest'] for s in (text, template)]
        assert (kitchen_entity(manifests[0], cat)['dimensions_m'] ==
                kitchen_entity(manifests[1], cat)['dimensions_m'])


@pytest.mark.parametrize('bedrooms', [2, 3])
def test_template_entities_remain_verbatim(bedrooms):
    plan = shell_plan(bedrooms)
    spec = configured(default_scene_description(plan), plan)
    before = copy.deepcopy(spec)
    enriched = enrich_furnishing(spec)
    assert spec == before
    assert enriched['entities'][:len(spec['entities'])] == spec['entities']
    counter = kitchen_entity(enriched, 'kitchen_counter')
    assert counter['entity_id'] == 'kitchen_counter'
    assert counter['dimensions_m'] == [2., .65, .9]
    for function, category in [('washing', 'sink'), ('cooking', 'stove')]:
        child = kitchen_entity(enriched, category)
        assert child['entity_id'] == category
        assert child['support_entity_id'] == 'kitchen_counter'
        assert 'support_relation' not in child
        assert requirement(enriched, function)['entity_ids'] == [category]


def test_text_sink_uses_template_unverified_counter_deferral(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'engine/source/scripts/internal/'
                                   'scene_generation/real_assets'))
    from dynamic_selection import _defer_unpaired_kitchen_sinks
    plan = shell_plan(2)
    for description in ('两室住宅', default_scene_description(plan)):
        spec = enrich_furnishing(configured(description, plan))
        request = native(spec)
        counter = kitchen_entity(request, 'kitchen_counter')
        sink = kitchen_entity(request, 'sink')
        rules = {r['entity_id']: r for r in request['furniture']}
        for entity, ref in [(counter, 'plain_counter'), (sink, 'basin')]:
            rules[entity['entity_id']].update(candidate_record_ids=[ref],
                                            candidate_asset_ids=[ref])
        deferred = _defer_unpaired_kitchen_sinks(request, {
            'plain_counter': {'asset_id': 'plain_counter'},
            'basin': {'asset_id': 'basin'}})
        assert deferred == {sink['entity_id']: dict(
            reason='sink_counter_pair_requires_verified_component',
            counter_entity_id=counter['entity_id'],
            counter_candidate_record_ids=['plain_counter'],
            resolution='pin a verified counter component (e.g. a native kitchen pair) via --asset-plan')}
        assert rules[sink['entity_id']]['candidate_record_ids'] == []
        assert requirement(spec, 'washing')['installation_status'] == 'requires_native_installation_contract'


def test_multiple_kitchens_bind_only_to_their_own_worktops_and_are_idempotent():
    spec = dict(rooms=[dict(room_id=rid, room_type='kitchen')
                       for rid in ('kitchen_a', 'kitchen_b')], entities=[])
    result = enrich_furnishing(spec)
    for room in result['rooms']:
        rid = room['room_id']
        for function in ('washing', 'cooking'):
            child = next(e for e in result['entities']
                         if e.get('furnishing_function') == function and e['room_id'] == rid)
            assert child.get('support_entity_id') == f'{rid}__worktop__01'
    assert enrich_furnishing(result) == result
    assert spec['entities'] == []


def test_missing_worktop_does_not_bind_to_a_different_kitchen():
    spec = dict(rooms=[dict(room_id='k', room_type='kitchen'),
                       dict(room_id='other', room_type='kitchen')], entities=[
                    dict(entity_id='other_counter', room_id='other',
                         category='kitchen_counter', role='cabinet')],
                constraints={'furnishing': {'native_capabilities': {
                    'kitchen_counter': {'candidate_count': 0}}}})
    result = enrich_furnishing(spec)
    for function in ('washing', 'cooking'):
        row = requirement(result, function, 'k')
        assert row['status'] == 'requires_support_parent'
        assert row['installation_status'] == 'requires_native_installation_contract'
        child = next(e for e in result['entities'] if e['entity_id'] in row['entity_ids'])
        assert 'support_entity_id' not in child
        other = requirement(result, function, 'other')
        other_child = next(e for e in result['entities'] if e['entity_id'] in other['entity_ids'])
        assert other_child['support_entity_id'] == 'other_counter'


def test_caller_kitchen_entities_and_bathroom_handwashing_are_preserved():
    spec = dict(rooms=[dict(room_id='k', room_type='kitchen'),
                       dict(room_id='bath', room_type='bathroom')], entities=[
        dict(entity_id='counter', room_id='k', category='kitchen_counter', role='cabinet'),
        dict(entity_id='custom_stove', room_id='k', category='stove', role='oven'),
        dict(entity_id='custom_sink', room_id='k', category='sink', role='sink')])
    before = copy.deepcopy(spec)
    result = enrich_furnishing(spec)
    assert spec == before
    assert result['entities'][:3] == before['entities']
    basin = next(e for e in result['entities'] if e.get('furnishing_function') == 'handwashing')
    assert basin['furnishing_program'] == REVISION
    assert 'support_entity_id' not in basin
    assert 'support_relation' not in basin
    assert requirement(result, 'handwashing', 'bath')['installation_status'] == 'requires_native_installation_contract'
