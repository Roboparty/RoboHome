"""A null historical template must not disable residential exterior textures."""
import copy
import json
from pathlib import Path

import pytest

from residential_profile import apply_policy, load_profile, validate_profile


def test_residential_profile_enables_exterior_images_for_null_runtime():
    profile = load_profile()
    runtime = {'window_scenery': None}
    request = {}
    receipt = apply_policy(request, runtime, profile, {})
    assert runtime['window_scenery'], 'residential windows still have no exterior texture manifest'
    manifest = Path(runtime['window_scenery'])
    data = json.loads(manifest.read_text())
    assert data['schema'] == 'rhg.presentation_window_scenery.v1'
    assert data['assets']
    assert all(a.get('sha256') and a.get('source_url') and a.get('license') for a in data['assets'])
    assert receipt['effective_window_scenery'] == str(manifest)
    assert request['search']['max_seconds_total'] == 240
    assert runtime['layout_recovery_budget']['max_attempts'] == 5


def test_explicit_scenery_manifest_is_preserved():
    runtime = {'window_scenery': '/explicit/exterior.json'}
    apply_policy({}, runtime, load_profile(), {})
    assert runtime['window_scenery'] == '/explicit/exterior.json'


def test_profile_can_explicitly_disable_scenery():
    profile = load_profile()
    profile['window_scenery'] = {'enabled': False, 'manifest': 'window_scenery.json'}
    runtime = {'window_scenery': '/explicit/exterior.json'}
    apply_policy({}, runtime, profile, {})
    assert runtime['window_scenery'] is None


def test_historical_profile_without_rule_is_unchanged():
    profile = load_profile()
    profile.pop('window_scenery', None)
    runtime = {'window_scenery': None}
    apply_policy({}, runtime, profile, {})
    assert runtime['window_scenery'] is None


@pytest.mark.parametrize('rule', [
    {'enabled': 'true', 'manifest': 'x.json'},
    {'enabled': True, 'manifest': ''},
    {'enabled': True, 'manifest': 'x.json', 'unknown': 1},
])
def test_window_rule_rejects_ambiguous_values(rule):
    profile = copy.deepcopy(load_profile())
    profile.pop('config_sha256')
    profile['window_scenery'] = rule
    with pytest.raises(ValueError):
        validate_profile(profile)
