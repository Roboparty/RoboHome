"""Real RPLAN door pairs supersede native circulation, with atomic fallback."""
import copy
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from adaptive_shell import restore_authored_openings
import build_native_shell_case as shell


GENERATED = 'circulation_graph_selected_v8'
RPLAN = 'rplan_png_interior_door'


def topology(room_type='guest_bedroom'):
    rooms = [dict(room_id='living', room_type='living_room', bounds_m=[0, 0, 4, 4]),
             dict(room_id='dining', room_type='dining_room', bounds_m=[4, 0, 8, 4]),
             dict(room_id='bed', room_type=room_type, bounds_m=[0, 4, 8, 8]),
             dict(room_id='balcony', room_type='balcony', bounds_m=[8, 4, 10, 8])]
    old = dict(door_id='native_living', room_ids=['living', 'bed'], source=GENERATED,
               wall_orientation='H', wall_line_m=4., door_interval_m=[1., 2.], door_width_m=1.)
    same = dict(old, door_id='native_dining', room_ids=['dining', 'bed'], door_interval_m=[5., 6.])
    entry = dict(old, door_id='entry', room_ids=['living'], source='v14_3_public_exterior_entry', wall_line_m=0.)
    adjacencies = [dict(room_ids=d['room_ids'], door_id=d['door_id'],
                        wall_orientation='H', wall_line_m=4., overlap_interval_m=span,
                        door_interval_m=d['door_interval_m'], open_connection=False,
                        connection_kind='selected_single_room_access')
                   for d, span in [(old, [0., 4.]), (same, [4., 8.])]]
    adjacencies += [dict(room_ids=['living', 'dining'], wall_orientation='V', wall_line_m=4.,
                         overlap_interval_m=[0., 4.], open_interval_m=[.5, 3.5], open_connection=True,
                         connection_kind='open_public_connection'),
                    dict(room_ids=['bed', 'balcony'], wall_orientation='V', wall_line_m=8.,
                         overlap_interval_m=[4., 8.], open_interval_m=[4.5, 7.5], open_connection=True,
                         connection_kind='balcony_open_connection_side_clearance_450mm')]
    return dict(rooms=rooms, doors=[entry, old, same], windows=[], topology_adjacencies=adjacencies)


def authored(source=RPLAN):
    return dict(door_id='real_dining', room_ids=['dining', 'bed'], source=source,
                wall_orientation='H', wall_line_m=4., door_interval_m=[6., 7.], door_width_m=1.)


@pytest.mark.parametrize('room_type', ['master_bedroom', 'guest_bedroom', 'bedroom', 'bedroom_3',
                                      'bathroom', 'kitchen'])
def test_real_pair_removes_other_generated_access_and_restores_solid_wall(room_type):
    generated = topology(room_type)
    before = copy.deepcopy(generated)
    door = authored()
    out = restore_authored_openings(generated, {'doors': [door]})
    assert generated == before
    assert out['doors'] == [before['doors'][0], door]
    old = out['topology_adjacencies'][0]
    assert 'door_id' not in old and 'door_interval_m' not in old
    assert old['connection_kind'] == 'solid_wall_replaced_by_authored_door'
    assert out['topology_adjacencies'][1]['door_id'] == door['door_id']
    assert out['topology_adjacencies'][1]['connection_kind'] == 'authored_fixed_door'


def test_other_authored_sources_only_replace_the_same_pair():
    generated = topology()
    door = authored('hand_authored')
    out = restore_authored_openings(generated, {'doors': [door]})
    assert out['doors'] == generated['doors'][:2] + [door]
    assert out['topology_adjacencies'][0] == generated['topology_adjacencies'][0]


def test_without_rplan_doors_authored_order_keeps_existing_semantics():
    generated = topology()
    original = generated['doors'][2]
    out = restore_authored_openings(generated, {'doors': [authored('hand_authored'), original]})
    assert out['doors'] == generated['doors']
    assert out['topology_adjacencies'][1]['door_id'] == original['door_id']
    assert out['topology_adjacencies'][0] == generated['topology_adjacencies'][0]


@pytest.mark.parametrize('real_first', [True, False])
def test_supplied_generated_doors_cannot_reintroduce_replaced_private_access(real_first):
    generated = topology()
    door = authored()
    supplied = [door] + generated['doors'] if real_first else generated['doors'] + [door]
    out = restore_authored_openings(generated, {'doors': supplied})
    assert {d['door_id']: d for d in out['doors']} == {d['door_id']: d for d in [generated['doors'][0], door]}
    assert out['topology_adjacencies'][0]['connection_kind'] == 'solid_wall_replaced_by_authored_door'
    assert 'door_interval_m' not in out['topology_adjacencies'][0]


@pytest.mark.parametrize('custom_last', [True, False])
def test_custom_and_rplan_same_pair_keep_their_relative_authored_order(custom_last):
    generated = topology()
    real, custom = authored(), authored('hand_authored')
    custom['door_id'] = 'custom_dining'
    supplied = [real, custom] if custom_last else [custom, real]
    supplied.insert(1, generated['doors'][1])
    out = restore_authored_openings(generated, {'doors': supplied})
    assert out['doors'][-1] == (custom if custom_last else real)
    assert all(d['source'] != GENERATED for d in out['doors'])


def test_rplan_does_not_change_unrelated_custom_and_generated_pair_precedence():
    generated = topology()
    generated['rooms'].append(dict(room_id='bath', room_type='bathroom', bounds_m=[-4, 0, 0, 4]))
    native = dict(generated['doors'][1], door_id='native_bath', room_ids=['living', 'bath'],
                  wall_orientation='V', wall_line_m=0.)
    generated['doors'].append(native)
    generated['topology_adjacencies'].append(dict(generated['topology_adjacencies'][0],
        room_ids=native['room_ids'], wall_orientation='V', wall_line_m=0., door_id=native['door_id']))
    custom = dict(native, door_id='custom_bath', source='hand_authored', door_interval_m=[2., 3.])
    for real in ([], [authored()]):
        out = restore_authored_openings(generated, {'doors': [custom, native] + real})
        assert [d for d in out['doors'] if 'bath' in d['room_ids']] == [native]


def test_entry_open_balcony_windows_and_other_sources_are_preserved():
    generated = topology()
    # Even a generated balcony door must not be removed for sharing a bedroom.
    balcony = dict(generated['doors'][1], door_id='balcony_door', room_ids=['bed', 'balcony'])
    protected = dict(generated['doors'][1], door_id='custom', source='hand_authored')
    generated['doors'] += [balcony, protected]
    generated['windows'] = [dict(window_id='window', room_id='bed', wall_orientation='H',
                                  wall_line_m=8., window_interval_m=[1., 3.])]
    before = copy.deepcopy(generated)
    out = restore_authored_openings(generated, {'doors': [authored()]})
    assert out['doors'][0] == before['doors'][0]
    assert balcony in out['doors']
    assert out['topology_adjacencies'][2:] == before['topology_adjacencies'][2:]
    assert out['windows'] == before['windows']
    # Same-pair replacement keeps its established semantics; other pairs' custom doors survive.
    generated['doors'][-1] = dict(protected, room_ids=['living', 'bed'])
    out = restore_authored_openings(generated, {'doors': [authored()]})
    assert generated['doors'][-1] in out['doors']


@pytest.mark.parametrize('pair', [['living', 'dining'], ['bed', 'balcony']])
def test_rplan_input_cannot_replace_open_or_balcony_connection(pair):
    generated = topology()
    adj = next(a for a in generated['topology_adjacencies'] if a['room_ids'] == pair)
    door = dict(authored(), room_ids=pair, wall_orientation=adj['wall_orientation'],
                wall_line_m=adj['wall_line_m'], door_interval_m=adj['open_interval_m'])
    assert restore_authored_openings(generated, {'doors': [door]}) == generated


def prepare_case(tmp_path, generated, supplied):
    """Exercise the actual prepare/restore/validate/write path without optional native imports."""
    helpers = tmp_path / 'source/scripts/internal/scene_generation'
    helpers.mkdir(parents=True)
    (helpers / 'build_native_shell_blender_v16_1g.py').write_text('# test native boundary\n')
    compiled = []

    def metric(plan):
        compiled.append(copy.deepcopy(plan))
        portals = [dict(portal_id=d['door_id'], room_ids=d['room_ids'], clear_width_m=1.)
                   for d in plan['doors']]
        portals += [dict(portal_id='open_' + str(i), room_ids=a['room_ids'], clear_width_m=3.)
                    for i, a in enumerate(plan['topology_adjacencies']) if a.get('open_connection')]
        return dict(portals=portals)

    native = SimpleNamespace(__file__=shell.__file__, CHAIN_VERSION='test',
        add_plan_topology=lambda plan, **kw: copy.deepcopy(generated),
        apply_scene_envelope_contract_v16_21p=lambda plan: plan,
        build_metric_layout_contract_v14=metric, build_scene_manifest_v16=lambda c: {})
    args = SimpleNamespace(engine=tmp_path, case=tmp_path / 'case', prompt_file=None,
                           description='', floorplan_image=None, seed=35, rootfs=None, execute=False)
    source = dict(rooms=generated['rooms'], **supplied)
    with patch.dict(os.environ), patch.object(sys, 'path', list(sys.path)), \
            patch.object(shell, 'DEFAULT_ENGINE', tmp_path), \
            patch.object(shell, 'select_rplan', return_value=(source, {})), \
            patch.object(shell.importlib, 'import_module', return_value=native):
        result = shell.prepare(args)
    assert result['status'] == 'prepared', result
    provenance = json.loads((args.case / 'native_shell_preparation.json').read_text())
    composition = json.loads((args.case / 'layout/fullhome_asset_v16_000/composition_manifest.runtime.json').read_text())
    return composition, provenance, compiled


def test_disconnected_real_doors_roll_back_as_a_batch_and_record_reason(tmp_path):
    generated = topology()
    # Native living -> bed -> dining is connected. Replacing both bedroom doors
    # with the real dining door disconnects living (and the exterior entry).
    public = generated['topology_adjacencies'][2]
    public['open_connection'] = False
    public.pop('open_interval_m')
    generated['rooms'].append(dict(room_id='bath', room_type='bathroom', bounds_m=[0, -4, 4, 0]))
    bath = dict(generated['doors'][1], door_id='native_bath', room_ids=['living', 'bath'], wall_line_m=0.)
    generated['doors'].append(bath)
    generated['topology_adjacencies'].append(dict(generated['topology_adjacencies'][0],
        room_ids=bath['room_ids'], wall_line_m=0., door_id=bath['door_id']))
    real_bath = dict(bath, door_id='real_bath', source=RPLAN, door_interval_m=[2., 3.])
    composition, provenance, compiled = prepare_case(tmp_path, generated, {'doors': [authored(), real_bath]})
    assert composition['floor_plan'] == generated
    assert composition['metric_layout_contract']['portals'][1]['portal_id'] == 'native_living'
    assert 'Disconnected native rooms:' in provenance['authored_doors_rejected']
    assert len(compiled) == 2
    assert all(d['source'] != RPLAN for d in composition['floor_plan']['doors'])
    assert provenance['connectivity']['connected_room_ids'] == ['balcony', 'bath', 'bed', 'dining', 'living']
    assert any(d['door_id'] == 'real_bath' for d in compiled[0]['doors'])
    assert generated['doors'] == compiled[1]['doors']


def test_rollback_preserves_non_rplan_authored_entry_and_window(tmp_path):
    generated = topology()
    generated['topology_adjacencies'][2]['open_connection'] = False
    generated['topology_adjacencies'][2].pop('open_interval_m')
    entry = dict(generated['doors'][0], door_id='custom_entry', source='hand_authored',
                 door_interval_m=[2., 3.])
    window = dict(window_id='custom_window', room_id='bed', room_type='guest_bedroom',
                  wall_orientation='H', wall_line_m=8., window_interval_m=[1., 2.],
                  window_width_m=1., sill_height_m=.9, head_height_m=2.4, source='hand_authored')
    composition, provenance, compiled = prepare_case(tmp_path, generated,
        {'doors': [entry, authored()], 'windows': [window]})
    out = composition['floor_plan']
    assert out['doors'] == generated['doors'][1:] + [entry]
    assert out['topology_adjacencies'] == generated['topology_adjacencies']
    assert {k: out['windows'][0][k] for k in window} == window
    assert 'authored_doors_rejected' in provenance
    assert len(compiled) == 2


def test_connected_real_doors_are_used_without_rejection(tmp_path):
    composition, provenance, compiled = prepare_case(tmp_path, topology(), {'doors': [authored()]})
    assert any(d['source'] == RPLAN for d in composition['floor_plan']['doors'])
    assert 'native_living' not in [d['door_id'] for d in composition['floor_plan']['doors']]
    assert 'authored_doors_rejected' not in provenance
    assert len(compiled) == 1
