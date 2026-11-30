import copy

import pytest

from residential_profile import apply_policy, load_profile, validate_profile


def test_v2_profile_activates_bounded_soft_search_and_receipts():
    profile = load_profile()
    before = copy.deepcopy(profile)
    request, runtime = {}, {}
    receipt = apply_policy(request, runtime, profile, {})
    config = request['search'].get('residential_soft_layout')
    assert isinstance(config, dict), 'residential group preferences must reach the native search'
    assert config['enabled'] is True
    assert config['max_complete_solutions'] <= 8
    assert config['max_extra_seconds'] <= 3
    assert config['max_extra_nodes'] <= 1500
    assert receipt['effective_search']['residential_soft_layout'] == config
    assert profile == before


def test_explicit_disable_and_old_profile_keep_group_search_off():
    profile = load_profile()
    request = {'search': {'residential_soft_layout': None}}
    apply_policy(request, {}, profile, {})
    assert request['search']['residential_soft_layout'] is None
    profile.pop('group_layout', None)
    request = {}
    apply_policy(request, {}, profile, {})
    assert 'residential_soft_layout' not in request['search']


@pytest.mark.parametrize('config', [
    {'enabled': True, 'max_extra_seconds': float('nan')},
    {'enabled': True, 'max_complete_solutions': 9},
    {'enabled': True, 'unknown_option': 1},
])
def test_invalid_group_policy_is_rejected(config):
    profile = load_profile()
    profile.pop('config_sha256')
    profile['group_layout'] = config
    with pytest.raises(ValueError):
        validate_profile(profile)


def test_smaller_user_group_budget_is_kept():
    request = {'search': {'residential_soft_layout': {'max_extra_seconds': .1}}}
    apply_policy(request, {}, load_profile(), {})
    assert request['search']['residential_soft_layout']['max_extra_seconds'] == .1
    assert request['search']['residential_soft_layout'].get('enabled') is True
    assert request['search']['max_seconds_total'] <= 240


def test_invalid_explicit_search_option_is_rejected():
    request = {'search': {'residential_soft_layout': {'max_extra_nodes': -1}}}
    with pytest.raises(ValueError):
        apply_policy(request, {}, load_profile(), {})


def test_desk_soft_dimensions_reach_selection_without_overriding_explicit_values():
    profile = load_profile()
    profile['use_quality']['desk_target_depth_m'] = .65
    request = {'constraints': {'furnishing': {'suitability': {'desk_min_depth_m': .48}}}}
    apply_policy(request, {}, profile, {})
    preferences = request['constraints']['furnishing']['suitability']
    assert preferences['desk_min_depth_m'] == .48
    assert preferences.get('desk_target_depth_m') == .65
    assert preferences.get('desk_min_height_m') == .68


def test_armchair_front_preference_is_declared_and_keeps_search_caps():
    profile = load_profile()
    assert profile['group_layout']['armchair_front_m'] == .55
    assert profile['group_layout']['armchair_front_weight'] == 2.
    request = {}
    receipt = apply_policy(request, {}, profile, {})
    policy = receipt['effective_search']['residential_soft_layout']
    assert policy['armchair_front_m'] == .55
    assert policy['max_complete_solutions'] == 8
    assert policy['max_extra_seconds'] == 3.
