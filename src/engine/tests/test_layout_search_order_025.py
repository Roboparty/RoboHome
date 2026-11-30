"""Regression coverage for task 025 search ordering and dead-branch checks."""

from pathlib import Path
import sys
import json

import pytest


ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(NATIVE), str(NATIVE.parent)]

import joint_layout as joint


def _plan(room_type, bounds=(0., 0., 4., 4.)):
    return {
        'rooms': [{'room_id': 'r', 'room_type': room_type, 'bounds_m': list(bounds)}],
        'doors': [],
        'windows': [],
        'topology_adjacencies': [],
    }


def _pose(eid, role, center, dims, *, wall='S', front='+Y'):
    return {
        'entity_id': eid,
        'room_id': 'r',
        'role': role,
        'category': role,
        'center_xy_m': list(center),
        'dimensions_m': list(dims),
        'yaw_deg': 0.,
        'canonical_front_axis': front,
        'wall_anchor': wall,
        'base_z_m': 0.,
    }


def test_task_025_switches_are_enabled_by_default():
    assert joint._search_switch({}, 'kitchen_fridge_first', False) is False
    assert joint._search_switch({}, 'kitchen_counter_reserve') is True
    assert joint._search_switch({}, 'bathroom_shower_reserve') is True
    assert joint._search_switch({}, 'living_pair_decor_pruning') is True


def test_load_request_persists_task_025_defaults(tmp_path):
    path = tmp_path / 'request.json'
    path.write_text(json.dumps({
        'schema': 'rhg.scene_request.v1', 'mode': 'pool', 'task_text': 'task',
        'furniture': [{'entity_id': 'x', 'candidate_asset_ids': ['a']}],
    }))
    request = joint.load_request(path)
    assert request['search']['kitchen_fridge_first'] is False
    assert all(request['search'][key] is True for key in (
        'kitchen_counter_reserve', 'bathroom_shower_reserve',
        'living_pair_decor_pruning'))


def test_kitchen_fridge_first_override_precedes_counter_without_soft_config():
    plan = _plan('kitchen')
    fridge = _pose('f', 'refrigerator', [1., .4], [.8, .8, 1.8])
    counter = _pose('c', 'kitchen_counter', [2., .4], [1.6, .6, .9])
    request = {'search': {'kitchen_fridge_first': True}}
    assert joint._kitchen_priority_override(fridge, {}, plan, request) < 0
    assert joint._kitchen_priority_override(fridge, {}, plan, request) < joint._kitchen_priority_override(counter, {}, plan, request)


def test_counter_reserve_key_prefers_pose_leaving_a_fridge_wall_run():
    plan = _plan('kitchen', (0., 0., 4., 3.))
    blocked = _pose('c', 'kitchen_counter', [2., .3], [3.6, .6, .9], wall='S')
    open_run = _pose('c', 'kitchen_counter', [.5, 2.7], [.8, .6, .9], wall='N', front='-Y')
    assert joint._kitchen_counter_reserve_key(blocked, plan['rooms'][0], plan) > joint._kitchen_counter_reserve_key(open_run, plan['rooms'][0], plan)


def test_shower_reserve_key_prefers_corner_pose_with_two_fixture_wall_space():
    plan = _plan('bathroom', (0., 0., 2.4, 3.2))
    center = _pose('sh', 'shower', [1.2, 1.6], [.9, .9, 2.1], wall='S')
    corner = _pose('sh', 'shower', [2., 2.8], [.8, .8, 2.1], wall='E', front='-X')
    assert joint._bathroom_shower_reserve_key(center, plan['rooms'][0], plan) > joint._bathroom_shower_reserve_key(corner, plan['rooms'][0], plan)


def test_living_decor_key_changes_when_tv_pair_changes():
    sofa = _pose('sofa', 'sofa', [2., 1.], [1.6, .8, .8], wall='N')
    console = _pose('console', 'media_console', [2., 3.6], [1.2, .4, .7], wall='S', front='-Y')
    tv = _pose('tv', 'television', [2., 3.6], [.8, .2, .5], wall='S', front='-Y')
    first = joint._living_decor_key({'sofa': sofa, 'console': console, 'tv': tv})
    second = joint._living_decor_key({'sofa': sofa, 'console': console, 'tv': dict(tv, center_xy_m=[1.5, 3.6])})
    assert first != second


def test_living_decor_cache_separates_blocked_dead_state_from_open_live_state():
    sofa = _pose('sofa', 'sofa', [2., 1.], [1.6, .8, .8], wall='N')
    console = _pose('console', 'media_console', [2., 3.6], [1.2, .4, .7], wall='S', front='-Y')
    tv = _pose('tv', 'television', [2., 3.6], [.8, .2, .5], wall='S', front='-Y')
    blocker = _pose('blocker', 'bookcase', [2., 2.], [3.8, 1.8, 1.8])

    # State A is the dead branch: the extra furniture blocks every coffee-table pose.
    # State B has the same sofa/TV pair but remains live because the blocker is absent.
    dead_state = {'sofa': sofa, 'console': console, 'tv': tv, 'blocker': blocker}
    live_state = {'sofa': sofa, 'console': console, 'tv': tv}

    assert joint._living_decor_cache_key('r', dead_state) != joint._living_decor_cache_key('r', live_state)
    assert joint._living_decor_cache_key('r', {
        **dead_state,
        'blocker': dict(blocker, base_z_m=.15),
    }) != joint._living_decor_cache_key('r', dead_state)

