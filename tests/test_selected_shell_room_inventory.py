"""Text preparation binds furniture to selected rooms before assigning entities."""
import copy
import json
import sys
import types

import pytest

from engine.scene_spec import parse_text_scene
from furnishing_adapter import align_to_shell
from task_scene_setup import configure_scene

RAW = '生成完整住宅场景，包含客厅、餐厅、厨房、卫生间、卧室和阳台。'
# Exact captured coll_h1_0001 rooms (rplan_graph2plan_33572), not a nominal plan.
ACTUAL_ROOMS = [
    ('hallway', 'hallway', [3.06, 6.29, 5.63, 8.19]),
    ('kitchen', 'kitchen', [4.63, 10.59, 8.69, 12.99]),
    ('dining', 'dining_room', [5.71, 2.23, 10.42, 6.29]),
    ('bath', 'bathroom', [3.06, 8.19, 5.63, 10.59]),
    ('master', 'master_bedroom', [1.82, 2.23, 5.71, 6.29]),
    ('living', 'living_room', [5.63, 6.29, 10.42, 10.59]),
    ('guest', 'guest_bedroom', [0.0, 6.29, 3.06, 10.59]),
    ('balcony', 'balcony', [5.71, 0.0, 10.42, 2.23]),
]


def shell(bedrooms=2):
    rooms = [dict(room_id=i, room_type=t, bounds_m=b[:]) for i,t,b in ACTUAL_ROOMS]
    if bedrooms == 1:
        rooms = [r for r in rooms if r['room_id'] != 'guest']
    for index in range(3, bedrooms+1):
        rooms.append(dict(room_id=f'bedroom_{index}', room_type='guest_bedroom',
                          bounds_m=[20*index, 0, 20*index+4, 4]))
    return dict(floor_plan=dict(rooms=rooms, wall_height_m=3.))


class ReachedFurnishing(Exception):
    pass


def prepare_until_furnishing(tmp_path, monkeypatch, description, chosen):
    """Run actual prepare parsing/alignment, stop before asset selection/Blender."""
    import task_scene_pipeline as pipeline
    import full_furnishing
    import generation_dependencies
    scene = tmp_path / 'layout/fullhome_asset_v16_000'
    scene.mkdir(parents=True)
    (scene / 'fullhome_asset_v16_000.blend').touch()
    (scene / 'composition_manifest.runtime.json').write_text(json.dumps(chosen))
    (tmp_path / 'scene_input.json').write_text(json.dumps(dict(description=description)))
    monkeypatch.setattr(generation_dependencies, 'validate_generation_dependencies', lambda _: {})
    monkeypatch.setitem(sys.modules, 'yaml', types.SimpleNamespace(safe_load=lambda _: {'robots': {'g1': {}}}))
    captured = []
    def stop(spec, **kwargs):
        captured.append(spec)
        raise ReachedFurnishing()
    monkeypatch.setattr(full_furnishing, 'enrich_furnishing', stop)
    with pytest.raises(ReachedFurnishing):
        pipeline.prepare(tmp_path, tmp_path, seed=120001)
    return captured[0]


def test_actual_collection_prompt_prepares_against_captured_two_bedroom_shell(tmp_path, monkeypatch):
    spec = prepare_until_furnishing(tmp_path, monkeypatch, RAW, shell())
    assert spec['description'] == RAW == spec['source']['text']
    assert {r['room_id'] for r in spec['rooms']} == {
        'hallway', 'kitchen', 'dining', 'bathroom', 'bedroom_1', 'living', 'bedroom_2', 'balcony'}
    beds = [e for e in spec['entities'] if e['category'] == 'bed']
    assert {e['room_id'] for e in beds} == {'bedroom_1', 'bedroom_2'}
    assert all(e['room_id'] != 'hallway' for e in spec['entities'])


@pytest.mark.parametrize('count', [1, 2, 3, 4])
@pytest.mark.parametrize('count_text', ['', '{n}室，', '{n}个卧室，', '{n} bedrooms, '])
def test_selected_bedroom_count_handles_unspecified_and_explicit_forms(tmp_path, monkeypatch, count, count_text):
    text = RAW.replace('包含', count_text.format(n=count)+'包含')
    spec = prepare_until_furnishing(tmp_path, monkeypatch, text, shell(count))
    rooms = {r['room_id'] for r in spec['rooms'] if r['room_type'] == 'bedroom'}
    assert rooms == {f'bedroom_{i}' for i in range(1, count+1)}
    assert {e['room_id'] for e in spec['entities'] if e['category'] == 'bed'} == rooms
    ids = {e['entity_id'] for e in spec['entities']}
    assert len(ids) == len(spec['entities'])
    for e in spec['entities']:
        if e.get('support_entity_id'):
            parent = next(p for p in spec['entities'] if p['entity_id'] == e['support_entity_id'])
            assert parent['room_id'] == e['room_id']


@pytest.mark.parametrize('description', ['生成完整住宅场景，3室，包含客厅。',
                                         'complete home with 3 bedrooms',
                                         '生成完整住宅场景，两个卫生间，书房。'])
def test_explicit_room_count_or_missing_type_is_rejected_before_furnishing(tmp_path, monkeypatch, description):
    with pytest.raises(ValueError, match='requires rooms absent'):
        prepare_until_furnishing(tmp_path, monkeypatch, description, shell(2))


def test_multiple_bathrooms_extra_rooms_and_purposes_remain_distinct(tmp_path, monkeypatch):
    chosen = shell(3)
    chosen['floor_plan']['rooms'].extend([
        dict(room_id='bath_2', room_type='bathroom', bounds_m=[30, 0, 33, 3], room_purpose='private_bath'),
        dict(room_id='study', room_type='study', bounds_m=[30, 4, 34, 8], purpose_explicit=True, purpose='office'),
        dict(room_id='otherroom_2', room_type='otherroom', bounds_m=[35, 0, 38, 3], intended_use='storage'),
    ])
    chosen['floor_plan']['rooms'][4].update(room_purpose='guest', purpose_explicit=True)
    before = copy.deepcopy(chosen)
    text = RAW + '两个卫生间；书房有书桌。'
    spec = prepare_until_furnishing(tmp_path, monkeypatch, text, chosen)
    rooms = {r['room_id']:r for r in spec['rooms']}
    assert rooms['bedroom_1']['room_purpose'] == 'guest'
    assert rooms['bath_2']['room_purpose'] == 'private_bath'
    assert rooms['study']['purpose'] == 'office' and rooms['study']['purpose_explicit']
    assert rooms['otherroom_2']['intended_use'] == 'storage'
    assert {e['room_id'] for e in spec['entities'] if e['category'] == 'toilet'} == {'bathroom', 'bath_2'}
    assert {e['room_id'] for e in spec['entities'] if e['category'] == 'desk'} == {'study'}
    assert len({e['entity_id'] for e in spec['entities']}) == len(spec['entities'])
    assert chosen == before


def test_source_entities_support_and_task_references_survive_inventory_binding():
    from furnishing_adapter import shell_room_inventory
    text = RAW + '茶几上有杯子。把杯子放到餐桌上。'
    nominal = parse_text_scene(text, seed=6)
    chosen = shell(3)
    parsed = parse_text_scene(text, seed=6, room_inventory=shell_room_inventory(chosen))
    result = align_to_shell(configure_scene(parsed, {}, 'unused'), chosen)
    assert parsed['description'] == text == parsed['source']['text']
    assert parsed['tasks'] == nominal['tasks']
    # Automatic defaults use each physical room's ID. Explicit entities and
    # task/support references retain their identifiers across that expansion.
    original_ids = {e['entity_id'] for e in nominal['entities']
                    if not e.get('requirements', {}).get('best_effort_furnishing')}
    assert original_ids <= {e['entity_id'] for e in parsed['entities']}
    cup = next(e for e in result['entities'] if e['entity_id'] == 'cup')
    assert cup['support_entity_id'] == 'coffee_table'
    assert cup['room_id'] == 'living'
    assert result['tasks'][0]['subject_entity_id'] == 'cup'
    assert result['tasks'][0]['target_entity_id'] == 'dining_table'


def test_captured_shell_enrichment_compiles_to_distinct_native_rooms(tmp_path, monkeypatch):
    from engine.scene_spec import compile_native_inputs
    from full_furnishing import enrich_furnishing
    from furnishing_adapter import restore_furnishing_fields
    from task_scene_setup import native_request
    chosen = shell()
    spec = prepare_until_furnishing(tmp_path, monkeypatch, RAW, chosen)
    enriched = enrich_furnishing(spec)
    request = restore_furnishing_fields(native_request(compile_native_inputs(enriched)['request']), enriched)
    actual = {r['room_id'] for r in chosen['floor_plan']['rooms']}
    assert all(e['room_id'] in actual for e in request['entities'])
    assert {e['room_id'] for e in request['entities'] if e['category'] == 'bed'} == {'master', 'guest'}
    assert len({e['entity_id'] for e in request['entities']}) == len(request['entities'])


@pytest.mark.parametrize('inventory', [[], {}, [None], [dict(room_id='x')],
                                      [dict(room_id='x', room_type='bedroom')]*2])
def test_invalid_selected_inventory_fails_without_implicit_room_merging(inventory):
    with pytest.raises(ValueError):
        parse_text_scene(RAW, room_inventory=inventory)


def test_native_alias_collision_is_rejected_without_merging():
    from furnishing_adapter import shell_room_inventory
    chosen = shell()
    chosen['floor_plan']['rooms'].append(dict(room_id='bedroom_1', room_type='bedroom', bounds_m=[30,0,34,4]))
    with pytest.raises(ValueError, match='duplicate public room IDs'):
        shell_room_inventory(chosen)


def test_alignment_does_not_silently_redirect_unrecognized_authored_room():
    spec = parse_text_scene('完整住宅，书房有书桌。')
    with pytest.raises(ValueError, match='absent from the native shell'):
        align_to_shell(spec, shell())


@pytest.mark.parametrize('count', [2, 3])
def test_existing_explicit_count_preserves_entity_order_ids_and_relations(count):
    from furnishing_adapter import shell_room_inventory
    from task_scene_pipeline import default_scene_description
    chosen = shell(count)
    text = default_scene_description(chosen['floor_plan']) + '茶几上有杯子。把杯子放到餐桌上。'
    old = align_to_shell(configure_scene(parse_text_scene(text, seed=6), {}, 'unused'), chosen)
    new = align_to_shell(configure_scene(parse_text_scene(
        text, seed=6, room_inventory=shell_room_inventory(chosen)), {}, 'unused'), chosen)
    assert new['entities'] == old['entities']
    assert new['tasks'] == old['tasks']
    assert new['rooms'] == old['rooms']


@pytest.mark.parametrize('text', ['阳台有盆栽。', '卫生间有洗手池。',
                                  '完整住宅，卫生间有洗手池。', '阳台有床。', '客厅有水槽。'])
def test_explicit_furniture_keeps_original_mentioned_room_priority(text):
    from furnishing_adapter import shell_room_inventory
    chosen = shell()
    old = parse_text_scene(text)
    new = parse_text_scene(text, room_inventory=shell_room_inventory(chosen))
    authored = [e for e in old['entities'] if not e.get('requirements', {}).get('best_effort_furnishing')]
    for entity in authored:
        assert next(e for e in new['entities'] if e['entity_id'] == entity['entity_id']) == entity
    align_to_shell(configure_scene(new, {}, 'unused'), chosen)


def test_text_parser_room_alias_missing_from_shell_remains_an_error(tmp_path, monkeypatch):
    # '办公室' is recognized by scene_spec but not by the selection parser.
    # Inventory binding must not erase that request and redirect its desk.
    with pytest.raises(ValueError, match='absent'):
        prepare_until_furnishing(tmp_path, monkeypatch, '办公室有书桌。', shell())


@pytest.mark.parametrize('target', ['主卧', '次卧', '儿童房', '客卧', '第2间卧室',
                                   'bedroom_2', 'guest bedroom', "children's room"])
@pytest.mark.parametrize('prefix', ['', '完整住宅，2室，'])
def test_unsupported_explicit_bedroom_target_fails_closed(tmp_path, monkeypatch, target, prefix):
    # The flat parser cannot bind individual furniture clauses to bedroom
    # roles/indices. Selecting a real inventory must not silently turn a
    # formerly absent generic room into the first/master bedroom.
    with pytest.raises(ValueError, match='Unsupported explicit room target') as exc:
        prepare_until_furnishing(tmp_path, monkeypatch, prefix + target + '有床。', shell())
    assert target in str(exc.value)
    assert 'room_id' in str(exc.value) and 'structured' in str(exc.value)


def test_structured_children_purpose_and_appearance_still_preserve_old_bindings():
    from appearance_requirements import apply_appearance_requirements
    from engine.scene_spec import compile_native_inputs
    from full_furnishing import enrich_furnishing
    from furnishing_adapter import restore_furnishing_fields, shell_room_inventory
    from task_scene_pipeline import default_scene_description
    from task_scene_setup import native_request
    chosen = shell()
    guest = next(r for r in chosen['floor_plan']['rooms'] if r['room_id'] == 'guest')
    guest.update(room_purpose='children', purpose_explicit=True)
    text = default_scene_description(chosen['floor_plan'])
    old = enrich_furnishing(align_to_shell(configure_scene(
        parse_text_scene(text), {}, 'unused'), chosen))
    new = enrich_furnishing(align_to_shell(configure_scene(parse_text_scene(
        text, room_inventory=shell_room_inventory(chosen)), {}, 'unused'), chosen))
    # Inventory adds the selected hallway's empty furnishing entry; all
    # entity order, room purposes, task references and other fields stay exact.
    assert new['constraints']['furnishing']['required_by_room'].pop('hallway') == []
    assert new == old
    styled = apply_appearance_requirements(new, '儿童房的蓝色床')
    request = restore_furnishing_fields(native_request(compile_native_inputs(styled)['request']), styled)
    assert request['room_purposes']['guest']['room_purpose'] == 'children'
    assert request['room_purposes']['guest']['purpose_explicit']
    child_bed = next(e for e in styled['entities']
                     if e['room_id'] == 'bedroom_2' and e['category'] == 'bed')
    assert child_bed['requirements']['appearance']['colors'] == ['blue']
    assert all('appearance' not in e.get('requirements', {})
               for e in styled['entities'] if e['room_id'] == 'bedroom_1')
