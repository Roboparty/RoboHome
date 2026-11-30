"""033: dataset bins use the scene's actual area (sum of room areas), not the RPLAN conversion target."""
import pytest

from tools.collection.package_scene import actual_area_m2, area_bin_name, conversion_target_area_m2


def test_actual_area_sums_room_bounds():
    plan = dict(rooms=[dict(bounds_m=[0, 0, 4, 5]), dict(bounds_m=[4, 0, 7, 3.5])],
                rplan_conversion=dict(target_area_m2=105.0))
    assert actual_area_m2(plan) == pytest.approx(30.5)
    assert conversion_target_area_m2(plan) == 105.0


def test_explicit_room_area_wins_over_bounds():
    assert actual_area_m2(dict(rooms=[dict(area_m2=12.5, bounds_m=[0, 0, 1, 1])])) == 12.5


@pytest.mark.parametrize('area,name', [(90.8, '090-099m2'), (99.999, '090-099m2'), (100.0, '100-109m2'), (138.6, '130-139m2')])
def test_bin_names(area, name):
    assert area_bin_name(area) == name


@pytest.mark.parametrize('plan', [dict(rooms=[]), dict(), dict(rooms=[dict(bounds_m=[0, 0, -1, 1])])])
def test_invalid_plans_raise(plan):
    with pytest.raises(ValueError):
        actual_area_m2(plan)
