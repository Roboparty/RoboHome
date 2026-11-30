"""Door evidence must reject missing or contradictory saved-scene evidence."""
import importlib

import pytest


def test_complete_original_door_inventory_is_accepted():
    helper = importlib.import_module('acceptance_doors')
    result = helper.door_degradation_evidence(
        {'floor_plan': {'doors': [{'door_id': 'hall'}]}}, {}, {})
    assert result['passed'] is True
    assert result['all_original_doors_installed'] is True
    assert result['original_door_count'] == 1


def test_unbound_saved_door_degradation_is_rejected():
    helper = importlib.import_module('acceptance_doors')
    with pytest.raises(ValueError, match='door_saved_reread_without_matching_receipt'):
        helper.door_degradation_evidence(
            {'floor_plan': {'doors': []}}, {},
            {'door_leaf_fallback_readback': {'passed': True, 'degraded': True,
                                             'omitted_doors': []}})


def test_missing_shell_decision_is_rejected():
    helper = importlib.import_module('acceptance_doors')
    with pytest.raises(ValueError, match='door_fallback_missing_on_one_artifact'):
        helper.door_degradation_evidence(
            {'floor_plan': {'doors': []}, 'door_leaf_fallback': {}}, {}, {})
