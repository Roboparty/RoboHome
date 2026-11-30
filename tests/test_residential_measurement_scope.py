from tools import measure_residential_case as measurement


def test_diagnostic_acceptance_comes_from_the_selected_scene_not_later_result():
    assert measurement.selected_scene_qualified({'geometry_passed': True},
        {'full_geometry_passed': False}) is False
    assert measurement.selected_scene_qualified({'geometry_passed': False},
        {'full_geometry_passed': True}) is True


def test_missing_geometry_success_never_becomes_a_pass():
    assert measurement.selected_scene_qualified({'geometry_passed': True}, {}) is False
    assert measurement.selected_scene_qualified({'geometry_passed': True}) is True
    assert measurement.selected_scene_qualified({}) is False
