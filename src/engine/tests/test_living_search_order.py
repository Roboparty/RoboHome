import math
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(NATIVE), str(NATIVE.parent)]

import joint_layout as joint


def _plan():
    return {
        'wall_thickness_m': .2,
        'rooms': [{'room_id': 'living', 'room_type': 'living_room',
                   'bounds_m': [0., 0., 4., 4.]}],
        'doors': [{'door_id': 'door__living__bed', 'room_ids': ['living', 'bed'],
                   'wall_orientation': 'H', 'wall_line_m': 4.,
                   'door_interval_m': [1., 2.]}],
        'topology_adjacencies': [],
        'windows': [{'window_id': 'window__living__s', 'room_id': 'living',
                     'wall_orientation': 'H', 'wall_line_m': 0.,
                     'side': 'S', 'window_interval_m': [0., 1.]}],
    }


def _sofa(x):
    return {
        'entity_id': 'sofa', 'room_id': 'living', 'role': 'sofa',
        'center_xy_m': [x, 1.], 'yaw_deg': 0., 'canonical_front_axis': '+Y',
        'dimensions_m': [1.6, .8, .8], 'wall_anchor': 'N',
    }


def test_living_wall_segments_reserve_doors_and_windows():
    room = _plan()['rooms'][0]
    walls = joint._living_wall_segments(_plan(), room)

    assert walls['N'] == [(0.0, 0.9), (2.1, 4.0)]
    assert walls['S'] == [(1.0, 4.0)]


def test_living_pair_score_prefers_centerable_tv_wall_over_wall_anchor_cost():
    room = _plan()['rooms'][0]
    sofa_good = _sofa(.45)
    sofa_bad = _sofa(2.0)
    console_candidates = [
        {'dimensions_m': [.8, .4, .7], 'canonical_front_axis': '+Y'},
    ]
    tv_candidates = [
        {'dimensions_m': [.8, .2, .5], 'canonical_front_axis': '+Y'},
    ]

    good = joint._living_pair_score(sofa_good, room, _plan(),
                                    console_candidates, tv_candidates)
    bad = joint._living_pair_score(sofa_bad, room, _plan(),
                                   console_candidates, tv_candidates)

    assert good[0] == 0
    assert bad[0] == 1
    assert good > bad or good[1] > bad[1]


def test_living_tv_memo_key_includes_parent_pose_and_sofa_context():
    console = {
        'entity_id': 'media_console', 'asset_id': 'console-a',
        'center_xy_m': [2., 3.5], 'yaw_deg': 180., 'wall_anchor': 'S',
        'dimensions_m': [1.2, .4, .7], 'uniform_scale': 1.,
    }
    sofa = _sofa(2.)
    first = joint._living_tv_memo_key(console, {'sofa': sofa},
                                      ['tv-a', 'tv-b'])
    second = joint._living_tv_memo_key(
        dict(console, center_xy_m=[2.4, 3.5]), {'sofa': sofa}, ['tv-a', 'tv-b'])
    assert first != second
    assert first == joint._living_tv_memo_key(console, {'sofa': sofa},
                                              ['tv-a', 'tv-b'])


def test_living_pair_priority_switch_orders_console_before_coffee_table():
    sofa = _sofa(1.)
    console = {'entity_id': 'media_console', 'room_id': 'living',
               'role': 'cabinet', 'category': 'media_console'}
    coffee = {'entity_id': 'coffee_table', 'room_id': 'living',
              'role': 'coffee_table'}
    context = {'sofa': sofa, 'console_ids': ('media_console',),
               'television_ids': ('tv',)}
    assert joint._living_priority_override(sofa, {}, context, {'search': {}}) < 0
    assert joint._living_priority_override(console, {'sofa': sofa}, context,
                                            {'search': {}}) == .05
    assert joint._living_priority_override(coffee,
                                            {'sofa': sofa, 'media_console': console},
                                            context, {'search': {}}) == .12
    assert joint._living_priority_override(console, {'sofa': sofa}, context,
                                            {'search': {'living_tv_pair_ordering': False}}) is None


def test_living_override_moves_console_ahead_of_existing_priority():
    from bind_fixed_layout import semantic_key
    from functional_layout import order_priority

    console = {'entity_id': 'media_console', 'room_id': 'living',
               'role': 'cabinet', 'category': 'media_console'}
    coffee = {'entity_id': 'coffee_table', 'room_id': 'living',
              'role': 'coffee_table'}
    existing_console = order_priority(console, {}, semantic_key)
    existing_coffee = order_priority(coffee, {}, semantic_key)
    assert joint._living_priority_override(console, {'sofa': _sofa(1.)},
                                            {'sofa': _sofa(1.),
                                             'console_ids': ('media_console',),
                                             'television_ids': ('tv',)},
                                            {'search': {}}) < min(existing_console, existing_coffee)


def test_synthetic_living_search_enters_tv_pair_before_decor():
    entities = [
        dict(entity_id='sofa', room_id='living', role='sofa', category='sofa',
             center_xy_m=[3., 1.], yaw_deg=0., dimensions_m=[1.6, .8, .8], base_z_m=0.),
        dict(entity_id='media_console', room_id='living', role='cabinet', category='media_console',
             center_xy_m=[3., 5.5], yaw_deg=180., dimensions_m=[1.2, .4, .7], base_z_m=0.,
             layout_relation='media_console_on_solid_wall wall_flush_back'),
        dict(entity_id='television', room_id='living', role='television', category='television',
             center_xy_m=[3., 5.5], yaw_deg=180., dimensions_m=[.8, .2, .5], base_z_m=.7,
             support_entity_id='media_console', support_relation='on_top'),
        dict(entity_id='coffee_table', room_id='living', role='coffee_table', category='coffee_table',
             center_xy_m=[3., 1.5], yaw_deg=0., dimensions_m=[1., .5, .4], base_z_m=0.),
        dict(entity_id='lamp', room_id='living', role='lamp', category='lamp',
             center_xy_m=[1., 1.], yaw_deg=0., dimensions_m=[.3, .3, .8], base_z_m=0.),
    ]
    for entity in entities:
        entity['asset_id']=entity['entity_id']+'-native'
    plan = dict(rooms=[dict(room_id='living', room_type='living_room', bounds_m=[0., 0., 6., 6.])],
                wall_height_m=3., wall_thickness_m=.2,
                doors=[dict(door_id='door__living__dining', room_ids=['living', 'dining'],
                            wall_orientation='H', wall_line_m=6., door_interval_m=[2., 4.])],
                windows=[])
    request = dict(mode='pool', _sha256='a'*64, task_text='Synthetic living ordering',
                   relations=[dict(kind='faces', subject='sofa', object='television'),
                              dict(kind='faces', subject='television', object='sofa')],
                   furniture=[dict(entity_id=e['entity_id'], candidate_asset_ids=[e['asset_id']])
                              for e in entities],
                   search=dict(max_nodes_per_room=50, max_seconds_per_room=10,
                               relation_prefilter=True, functional_children_first=True),
                   support_region_policy='mesh_union', floor_cover_policy='legacy',
                   functional_layout_policy='source_attributes_v1')
    candidates=[dict(asset_id=e['asset_id'], dimensions_m=e['dimensions_m'], canonical_front_axis='+Y',
                      asset_sha256='a'*64, runtime_sha256='b'*64, pool_candidate_key=e['asset_id'],
                      source_support_geometry={'bottom_vertices_xyz_m': []},
                      _surface_feedback={'upward_planes': []}) for e in entities]
    visits=[]
    def fake_positions(entity, candidate, room, plan, assigned, request, **kwargs):
        visits.append(entity['entity_id'])
        base=dict(entity, asset_id=candidate['asset_id'], canonical_front_axis='+Y',
                  _inner=[.105, .105, 5.895, 5.895], _access=None,
                  _layout_support_ready=True, uniform_scale=1.)
        if entity['entity_id']=='sofa':
            return [dict(base, center_xy_m=[3., 1.], yaw_deg=0.),
                        dict(base, center_xy_m=[1.2, 1.], yaw_deg=0.)]
        if entity['entity_id']=='media_console':
            return [dict(base, center_xy_m=[3., 5.5], yaw_deg=180.),
                        dict(base, center_xy_m=[1.2, 5.5], yaw_deg=180.)]
        if entity['entity_id']=='television':
                return [dict(base, center_xy_m=[1.2, 5.5], yaw_deg=180., base_z_m=.7)]
        if entity['entity_id']=='coffee_table':
                # 0.55 m legroom in front of the sofa (032: a table may not overlap the sofa outline).
                return [dict(base, center_xy_m=[1.2, 1.95], yaw_deg=0.)]
        return [dict(base, center_xy_m=[1., 1.], yaw_deg=0.)]

    class Passage:
        def __init__(self, *args, **kwargs): pass
        def structure_error(self): return None
        def errors(self, *args, **kwargs): return []
        def report(self): return {}

    with tempfile.TemporaryDirectory() as temporary, \
            patch('required_passage.RequiredPassage', Passage), \
            patch('bind_fixed_layout.prepared_candidate', return_value=True), \
            patch('bind_fixed_layout.semantic_match', return_value=True), \
            patch.object(joint, 'candidate_suitability', return_value=None), \
            patch.object(joint, 'dimension_reason', return_value=None), \
            patch.object(joint, 'requires_qualified_front', return_value=False), \
            patch.object(joint, 'support_geometry_prepared', return_value=True), \
            patch.object(joint, 'positions', side_effect=fake_positions), \
            patch.object(joint, 'placement_errors', return_value=[]), \
            patch.object(joint, 'centered_tv_relation_errors', return_value=[]), \
            patch('functional_asset_policy.errors', return_value=[]), \
            patch('support_regions.errors', return_value=[]), \
            patch('layout_surface_feedback.load', return_value={}), \
            patch('layout_surface_feedback.attach', side_effect=lambda candidate, surfaces: candidate), \
            patch('floor_body_geometry.load', return_value={}):
        chosen, report = joint.solve(dict(entities=entities, floor_plan=plan), candidates,
                                     request, temporary)

    assert report['passed']
    first = {eid: visits.index(eid) for eid in set(visits)}
    assert first['sofa'] < first['media_console'] < first['television'] < first['coffee_table']
    assert chosen['sofa'][1]['center_xy_m'] == [1.2, 1.]
    assert chosen['media_console'][1]['center_xy_m'] == [1.2, 5.5]
