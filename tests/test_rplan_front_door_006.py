import pytest

from adaptive_shell import restore_authored_openings


def generated_with_entry():
    return {
        'rooms': [
            {'room_id': 'living', 'room_type': 'living_room', 'bounds_m': [0, 0, 4, 4]},
            {'room_id': 'bed', 'room_type': 'master_bedroom', 'bounds_m': [4, 0, 8, 4]},
        ],
        'doors': [{
            'door_id': 'door__entry__living', 'room_ids': ['living'],
            'room_types': ['living_room', 'exterior'],
            'wall_orientation': 'H', 'wall_line_m': 0.0,
            'door_interval_m': [1.0, 2.0], 'door_width_m': 1.0,
            'source': 'v14_3_public_exterior_entry', 'exterior': True,
        }],
        'windows': [],
        'topology_adjacencies': [],
    }


def front_authored(interval=(1.0, 2.0), room_id='living'):
    return {
        'door_id': 'door__entry__' + room_id, 'room_ids': [room_id],
        'room_types': ['living_room', 'exterior'],
        'wall_orientation': 'H', 'wall_line_m': 4.0,
        'door_interval_m': list(interval), 'door_width_m': 1.0,
        'door_height_m': 2.4, 'sill_height_m': 0.0,
        'source': 'rplan_png_front_door', 'exterior': True,
    }


def test_rplan_front_door_replaces_native_entry_and_keeps_one_exterior_door():
    generated = generated_with_entry()
    out = restore_authored_openings(generated, {'doors': [front_authored()]})
    exterior = [d for d in out['doors'] if d.get('exterior') or 'exterior' in d.get('room_types', [])]
    assert len(exterior) == 1
    assert exterior[0]['source'] == 'rplan_png_front_door'
    assert exterior[0]['wall_line_m'] == 4.0
    assert generated['doors'][0]['source'] == 'v14_3_public_exterior_entry'


def test_rplan_front_door_outside_exterior_interval_is_snapped():
    out = restore_authored_openings(generated_with_entry(), {
        'doors': [front_authored((0.0, 1.0))],
    })
    door = out['doors'][0]
    assert door['door_interval_m'] == [.1, 1.1]
    assert door['snapped_from_interval_m'] == [0.0, 1.0]
    assert door['snap_distance_m'] == .1
    assert door['snap_reason'] == 'outside_legal_exterior_interval'
    assert 'authored_front_door_fallback' not in out


@pytest.mark.parametrize('invalid', [
    {'wall_orientation': 'BAD'}, {'wall_line_m': float('nan')},
    {'wall_line_m': float('inf')}, {'door_interval_m': [1., float('nan')]},
    {'door_interval_m': [1., 3.]}, {'door_width_m': 2.},
    {'door_interval_m': [1.]},
])
def test_front_door_invalid_geometry_falls_back(invalid):
    front = dict(front_authored(), **invalid)
    out = restore_authored_openings(generated_with_entry(), {'doors': [front]})
    assert out['doors'][0]['source'] == 'v14_3_public_exterior_entry'
    assert out['authored_front_door_fallback']['door_id'] == front['door_id']
    assert out['authored_front_door_fallback']['reason'] == 'invalid_exterior_geometry_or_width'


@pytest.mark.parametrize('window_interval, expected', [
    ([.5, 1.5], [2.4, 3.4]), ([.2, 3.8], None),
])
def test_front_reconciles_conflicting_generated_windows(window_interval, expected):
    generated = generated_with_entry()
    window = dict(window_id='native_window', room_id='living', wall_orientation='H',
                  wall_line_m=4., window_interval_m=window_interval,
                  window_width_m=window_interval[1] - window_interval[0],
                  source='v14_4_exterior_daylight_ventilation_glazing')
    generated['windows'] = [window]
    out = restore_authored_openings(generated, {'doors': [front_authored()]})
    assert out['doors'] == [front_authored()]
    assert [w['window_interval_m'] for w in out['windows']] == ([] if expected is None else [expected])
    assert generated['windows'] == [window]


def test_front_cannot_displace_a_fixed_or_authored_window():
    for attributes in ({'fixed': True}, {'source': 'hand_authored'}):
        generated = generated_with_entry()
        window = dict(window_id='protected', room_id='living', wall_orientation='H',
                      wall_line_m=4., window_interval_m=[.5, 1.5],
                      source='v14_4_exterior_daylight_ventilation_glazing')
        window.update(attributes)
        generated['windows'] = [window]
        out = restore_authored_openings(generated, {'doors': [front_authored()]})
        assert out['doors'][0]['source'] == 'rplan_png_front_door'
        assert out['windows'] == [window]


def test_front_validates_against_final_authored_window_position():
    generated = generated_with_entry()
    window = dict(window_id='same_id', room_id='living', wall_orientation='H',
                  wall_line_m=4., window_interval_m=[.5, 1.5], window_width_m=1.,
                  source='v14_4_exterior_daylight_ventilation_glazing')
    generated['windows'] = [window]
    supplied = dict(window, source='hand_authored', window_interval_m=[2.5, 3.5])
    out = restore_authored_openings(generated, {'doors': [front_authored()], 'windows': [supplied]})
    assert out['doors'] == [front_authored()]
    assert out['windows'] == [supplied]


def test_front_replacement_can_move_to_a_different_room():
    generated = generated_with_entry()
    authored = front_authored((5.0, 6.0), room_id='bed')
    authored['room_types'] = ['master_bedroom', 'exterior']
    authored['wall_line_m'] = 4.0
    out = restore_authored_openings(generated, {'doors': [authored]})
    assert [d['room_ids'] for d in out['doors']] == [['bed']]
    assert out['doors'][0]['source'] == 'rplan_png_front_door'


@pytest.mark.parametrize('front_first', [True, False])
def test_supplied_native_entry_cannot_reintroduce_a_second_front_door(front_first):
    generated = generated_with_entry()
    front = front_authored((5.0, 6.0), room_id='bed')
    supplied = [front, generated['doors'][0]] if front_first else [generated['doors'][0], front]
    out = restore_authored_openings(generated, {'doors': supplied})
    assert out['doors'] == [front]


def test_front_door_accepts_ten_centimetre_corner_clearance_and_is_idempotent():
    generated = generated_with_entry()
    front = front_authored((0.1, 1.1))
    out = restore_authored_openings(generated, {'doors': [front]})
    assert restore_authored_openings(out, {'doors': [front]})['doors'] == [front]


def test_real_54386_front_door_restores_on_native_topology(monkeypatch):
    import json
    from pathlib import Path

    root = (Path(__file__).resolve().parents[1] / 'src')
    fixtures = root.parent / 'fixtures_rplan'
    if not fixtures.exists():
        pytest.skip('task 006 fixtures are not packaged with this tree')
    monkeypatch.syspath_prepend(str(root / 'tools/rplan_library'))
    from tools.rplan_library.test_rplan_doors import native_topology, rd

    plan = next(p for p in json.loads((fixtures / 'rplan_fixture_plans.json').read_text())['plans']
                if p['rplan_source_id'] == '54386')
    authored, _ = rd.attach_doors(plan, rd.extract_doors(fixtures / '54386.png'), replace_existing=True)
    generated = native_topology(include_entry=True)(dict(plan, doors=[]))
    assert any(d.get('source') == 'v14_3_public_exterior_entry' for d in generated['doors'])
    out = restore_authored_openings(generated, authored)
    assert [d['room_ids'] for d in out['doors'] if d.get('exterior')] == [['living']]


def test_connectivity_rollback_keeps_rplan_front_and_restores_native_interior(tmp_path):
    from test_authored_rplan_doors_035 import authored, prepare_case, topology

    generated = topology()
    generated['topology_adjacencies'][2]['open_connection'] = False
    generated['topology_adjacencies'][2].pop('open_interval_m')
    front = front_authored((1., 2.), room_id='dining')
    front.update(wall_orientation='V', wall_line_m=8., room_types=['dining_room', 'exterior'])
    composition, provenance, compiled = prepare_case(tmp_path, generated, {'doors': [front, authored()]})
    out = composition['floor_plan']
    assert out['doors'] == generated['doors'][1:] + [front]
    assert out['topology_adjacencies'] == generated['topology_adjacencies']
    assert 'authored_doors_rejected' in provenance
    assert len(compiled) == 2


def test_real_front_doors_restore_with_native_windows(monkeypatch):
    import copy
    import json
    import os
    import sys
    from pathlib import Path

    from PIL import Image  # Load Pillow before the native supervisor site path.
    from tools.rplan_library import rplan_doors as rd, screen_library as screen

    root = (Path(__file__).resolve().parents[1] / 'src')
    fixtures = root.parent / 'fixtures_rplan'
    if not fixtures.exists():
        pytest.skip('task 006 fixtures are not packaged with this tree')
    monkeypatch.setattr(sys, 'path', list(sys.path))
    for key in ('RHG_BASE_SCRIPT', 'RHG_OUT_ROOT', 'RHG_CANDIDATE_CACHE_DIR',
                'RHG_WALL_HEIGHT_M', 'RHG_DOOR_WIDTH_M', 'RHG_DOOR_HEIGHT_M', 'RHG_TEST_SCENE_COUNT'):
        monkeypatch.setenv(key, os.environ.get(key, ''))
    screen.init_worker(root)
    for plan in json.loads((fixtures / 'rplan_fixture_plans.json').read_text())['plans']:
        if plan['rplan_source_id'] not in ('54386', '35289'):
            continue
        authored, _ = rd.attach_doors(plan, rd.extract_doors(fixtures / (plan['rplan_source_id'] + '.png')),
                                      replace_existing=True)
        generated = screen.NATIVE.add_plan_topology(copy.deepcopy(plan), include_windows=True)
        assert generated['windows']
        restored = restore_authored_openings(generated, authored)
        entries = [d for d in restored['doors'] if d.get('exterior')]
        assert len(entries) == 1 and entries[0]['source'] == 'rplan_png_front_door'
        metric = screen.NATIVE.build_metric_layout_contract_v14(restored)
        assert len(screen.ADAPTER.validate_connectivity(restored, metric)['connected_room_ids']) == len(plan['rooms'])


def generated_with_front_legal_interval(interval=(7.615, 11.18)):
    legal_lo, legal_hi = interval
    return {
        'rooms': [
            {'room_id': 'living', 'room_type': 'living_room',
             'bounds_m': [0, 0, legal_hi + .1, 8]},
            {'room_id': 'bed', 'room_type': 'master_bedroom',
             'bounds_m': [20, 0, 24, 4]},
        ],
        'doors': [{
            'door_id': 'door__entry__living', 'room_ids': ['living'],
            'room_types': ['living_room', 'exterior'],
            'wall_orientation': 'H', 'wall_line_m': 0.0,
            'door_interval_m': [1.0, 2.0], 'door_width_m': 1.0,
            'source': 'v14_3_public_exterior_entry', 'exterior': True,
        }],
        'windows': [],
        'topology_adjacencies': [{
            'room_ids': ['living', 'bed'], 'wall_orientation': 'H',
            'wall_line_m': 8.0, 'overlap_interval_m': [0.0, legal_lo - .1],
        }],
    }


def test_front_door_partial_interval_snaps_to_nearest_legal_position():
    generated = generated_with_front_legal_interval()
    front = front_authored((7.35, 8.35))
    front.update(wall_line_m=8.0)
    out = restore_authored_openings(generated, {'doors': [front]})
    door = out['doors'][0]
    assert door['door_interval_m'] == [7.615, 8.615]
    assert door['wall_line_m'] == 8.0
    assert door['snapped_from_interval_m'] == [7.35, 8.35]
    assert door['snap_distance_m'] == .265
    assert door['snap_reason'] == 'outside_legal_exterior_interval'
    assert 'authored_front_door_fallback' not in out


def test_front_door_falls_back_when_legal_interval_is_narrower_than_one_metre():
    generated = generated_with_front_legal_interval((7.615, 8.4))
    front = front_authored((7.35, 8.35))
    front.update(wall_line_m=8.0)
    out = restore_authored_openings(generated, {'doors': [front]})
    assert [d['source'] for d in out['doors'] if d.get('exterior')] == ['v14_3_public_exterior_entry']
    assert out['authored_front_door_fallback'] == {
        'door_id': front['door_id'],
        'reason': 'no_legal_exterior_interval',
        'interval': [7.35, 8.35],
        'legal_intervals': [[7.615, 8.4]],
    }


def test_front_door_falls_back_when_snap_distance_exceeds_limit(monkeypatch):
    monkeypatch.setenv('RHG_FRONT_DOOR_MAX_SNAP_M', '.2')
    generated = generated_with_front_legal_interval()
    front = front_authored((7.35, 8.35))
    front.update(wall_line_m=8.0)
    out = restore_authored_openings(generated, {'doors': [front]})
    assert [d['source'] for d in out['doors'] if d.get('exterior')] == ['v14_3_public_exterior_entry']
    assert out['authored_front_door_fallback']['reason'] == 'snap_distance_exceeds_limit'


def test_front_door_already_inside_legal_interval_is_unchanged():
    generated = generated_with_front_legal_interval()
    front = front_authored((8.0, 9.0))
    front.update(wall_line_m=8.0)
    out = restore_authored_openings(generated, {'doors': [front]})
    assert out['doors'] == [front]
    assert 'authored_front_door_fallback' not in out


def test_front_door_fallback_keeps_native_entry_through_shell_prepare(tmp_path):
    from test_authored_rplan_doors_035 import prepare_case, topology

    generated = topology()
    front = front_authored((100.0, 101.0))
    front.update(wall_orientation='H', wall_line_m=0.0)
    composition, provenance, compiled = prepare_case(tmp_path, generated, {'doors': [front]})
    out = composition['floor_plan']
    assert {d['door_id']: d for d in out['doors']} == {d['door_id']: d for d in generated['doors']}
    assert len(out['doors']) == len(generated['doors'])
    assert [d for d in out['doors'] if d.get('source') == 'v14_3_public_exterior_entry'] == [generated['doors'][0]]
    assert out['authored_front_door_fallback']['reason'] == 'snap_distance_exceeds_limit'
    assert 'authored_doors_rejected' not in provenance
    assert len(compiled) == 1
