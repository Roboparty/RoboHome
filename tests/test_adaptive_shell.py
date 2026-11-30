import copy
import json
from pathlib import Path

import pytest


SOURCE = Path(__file__).resolve().parents[1] / 'fixtures/r8_opening_plan.json'


def fixture():
    # Recorded topology, before any furniture is placed (RPLAN-derived, not distributed).
    if not SOURCE.is_file():
        pytest.skip('RPLAN-derived fixture is not distributed: ' + SOURCE.name)
    return json.loads(SOURCE.read_text())


def adapt(plan):
    from adaptive_shell import adapt_generated_shell
    return adapt_generated_shell(plan)


def test_generated_bedroom_door_moves_to_actual_hall_shared_wall():
    plan = fixture(); original = copy.deepcopy(plan)
    out = adapt(plan)
    assert plan == original
    assert not any(set(d['room_ids']) == {'living', 'bedroom_3'} for d in out['doors'])
    door = next(d for d in out['doors'] if set(d['room_ids']) == {'hallway', 'bedroom_3'})
    assert door['wall_orientation'] == 'H' and door['wall_line_m'] == 8.72
    assert 6.5 < door['door_interval_m'][0] < 6.8
    assert out['adaptive_shell']['connected_before'] == out['adaptive_shell']['connected_after']
    adj = next(a for a in out['topology_adjacencies'] if set(a['room_ids']) == {'living', 'bedroom_3'})
    assert 'door_interval_m' not in adj and 'door_id' not in adj


def test_fixed_doors_and_non_adjacent_hall_are_not_relocated():
    p = fixture()
    d = next(d for d in p['doors'] if 'bedroom_3' in d['room_ids'])
    d['fixed'] = True
    assert next(d for d in adapt(p)['doors'] if 'bedroom_3' in d['room_ids']) == d
    p = fixture()
    p['topology_adjacencies'] = [a for a in p['topology_adjacencies'] if set(a['room_ids']) != {'hallway','bedroom_3'}]
    assert any(set(d['room_ids']) == {'living','bedroom_3'} for d in adapt(p)['doors'])


def test_window_standard_sizes_use_real_exterior_and_preserve_fixed():
    p = fixture(); out = adapt(p)
    windows = {w['room_id']:w for w in out['windows']}
    assert windows['master']['window_width_m'] == 2.2
    assert windows['guest']['window_width_m'] == 1.8
    assert windows['bedroom_3']['window_width_m'] == 1.8
    assert windows['living'] == next(w for w in p['windows'] if w['room_id']=='living')
    fixed = next(w for w in p['windows'] if w['room_id']=='master'); fixed['fixed'] = True
    assert next(w for w in adapt(p)['windows'] if w['room_id']=='master') == fixed


def test_compact_exterior_window_falls_back_and_cannot_cross_neighbor():
    p = {'rooms':[{'room_id':'bed','room_type':'bedroom','bounds_m':[0,0,3,3]},
                  {'room_id':'neighbor','room_type':'living_room','bounds_m':[0,3,1.6,6]}],
         'wall_thickness_m':.2,'wall_height_m':3.,'doors':[], 'topology_adjacencies':[],
         'windows':[{'window_id':'w','room_id':'bed','room_type':'bedroom','side':'N',
                     'wall_orientation':'H','wall_line_m':3.,'window_interval_m':[1.8,2.7],
                     'window_width_m':.9,'sill_height_m':.9,'head_height_m':2.4,
                     'source':'v14_4_exterior_daylight_ventilation_glazing','exterior':True}]}
    out = adapt(p); w=out['windows'][0]
    assert w['window_interval_m'][0] >= 1.8-1e-6
    assert w['window_interval_m'][1] <= 2.8+1e-6
    assert w['window_width_m'] < 1.8
    assert out['adaptive_shell']['window_changes'][0]['status']=='compact_legal_fallback'


def test_internal_window_is_reported_and_never_enlarged():
    p=fixture(); w=next(w for w in p['windows'] if w['room_id']=='bedroom_3')
    w.update(side='S',wall_line_m=8.72)
    out=adapt(p)
    assert next(x for x in out['windows'] if x['window_id']==w['window_id'])==w
    row=next(x for x in out['adaptive_shell']['window_changes'] if x['window_id']==w['window_id'])
    assert row['status']=='no_legal_exterior_interval'


def test_repeated_adaptation_does_not_move_again():
    out=adapt(fixture()); again=adapt(out)
    assert again==out


def test_native_gap_adjacency_is_not_mistaken_for_exterior():
    p={'rooms':[dict(room_id='bed',room_type='bedroom',bounds_m=[0,0,5,3]),
                dict(room_id='neighbor',room_type='living_room',bounds_m=[0,3.2,2.4,6])],
       'wall_thickness_m':.2,'wall_height_m':3.,'doors':[],
       'topology_adjacencies':[dict(room_ids=['bed','neighbor'],wall_orientation='H',wall_line_m=3.1,overlap_interval_m=[0,2.4])],
       'windows':[dict(window_id='w',room_id='bed',room_type='bedroom',side='N',wall_orientation='H',wall_line_m=3.,
                       window_interval_m=[2.9,4.7],window_width_m=1.8,sill_height_m=.9,head_height_m=2.4,
                       source='v14_4_exterior_daylight_ventilation_glazing',exterior=True)]}
    w=adapt(p)['windows'][0]
    assert w['window_interval_m'][0]>=2.6-1e-6


def test_authored_openings_restored_before_native_envelope_compilation():
    from adaptive_shell import restore_authored_openings
    source=fixture();generated=fixture()
    d=next(d for d in source['doors'] if 'master' in d['room_ids'])
    d.update(fixed=True,door_interval_m=[7.4,8.4])
    w=next(w for w in source['windows'] if w['room_id']=='master')
    w.update(fixed=True,window_interval_m=[1.3,2.9],window_width_m=1.6)
    out=restore_authored_openings(generated,{'doors':[d],'windows':[w]})
    assert next(x for x in out['doors'] if x['door_id']==d['door_id'])==d
    assert next(x for x in out['windows'] if x['window_id']==w['window_id'])==w
    assert next(a for a in out['topology_adjacencies'] if a.get('door_id')==d['door_id'])['door_interval_m']==[7.4,8.4]


def test_two_authored_windows_on_one_face_are_both_kept():
    from adaptive_shell import restore_authored_openings
    p=fixture();w=next(w for w in p['windows'] if w['room_id']=='master')
    first=copy.deepcopy(w);second=copy.deepcopy(w)
    first.update(window_id='authored1',window_interval_m=[.3,1.3],window_width_m=1.,fixed=True)
    second.update(window_id='authored2',window_interval_m=[2.,3.],window_width_m=1.,fixed=True)
    out=restore_authored_openings(p,{'windows':[first,second]})
    assert [w for w in out['windows'] if w['room_id']=='master']==[first,second]
