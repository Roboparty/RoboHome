"""The bundled demo floor-plan library makes the repository usable without any third-party floor-plan data."""
import itertools
import json
from pathlib import Path

import pytest

from scene_input import DEFAULT_FLOORPLAN_LIBRARY, select_rplan

ROOT = (Path(__file__).resolve().parents[1] / 'src')
MIN_SIDE_M = {'balcony': 1.2, 'bath': 1.65, 'hallway': 1.0}   # tools/rplan_library/convert_rplan.py; other rooms 2.0 m


def _plans():
    return json.loads(DEFAULT_FLOORPLAN_LIBRARY.read_text())['plans']


def test_default_library_is_the_bundled_demo_library():
    assert DEFAULT_FLOORPLAN_LIBRARY == ROOT / 'engine/source/configs/floorplans/demo_floorplans.json'
    assert DEFAULT_FLOORPLAN_LIBRARY.is_file()
    for script in ('build_native_shell_case.py', 'prepare_task_runtime.py'):
        text = (ROOT / script).read_text()
        assert 'floorplans/demo_floorplans.json' in text
        assert 'rplan_production_16.json' not in text


def test_demo_plans_are_valid_rectangles_with_required_rooms():
    plans = _plans()
    assert len(plans) >= 5
    for plan in plans:
        assert plan['source'] == 'robohome_hand_authored_demo_v1'
        assert plan['rplan_screening']['usable_wall_check']['passed'] is True
        rooms = {r['room_id']: r for r in plan['rooms']}
        assert {'living', 'kitchen', 'bath', 'master'} <= set(rooms)
        for rid, room in rooms.items():
            x0, y0, x1, y1 = room['bounds_m']
            assert min(x1 - x0, y1 - y0) >= MIN_SIDE_M.get(rid, 2.0) - 1e-9, (plan['plan_id'], rid)
        for a, b in itertools.combinations(rooms.values(), 2):
            ax0, ay0, ax1, ay1 = a['bounds_m']; bx0, by0, bx1, by1 = b['bounds_m']
            overlap = max(0, min(ax1, bx1) - max(ax0, bx0)) * max(0, min(ay1, by1) - max(ay0, by0))
            assert overlap < 1e-9, (plan['plan_id'], a['room_id'], b['room_id'])


def test_text_requests_select_matching_demo_plans():
    plan, _ = select_rplan(DEFAULT_FLOORPLAN_LIBRARY, '两室住宅', seed=7)
    assert sum('bedroom' in r['room_type'] for r in plan['rooms']) == 2
    plan, _ = select_rplan(DEFAULT_FLOORPLAN_LIBRARY, '一室住宅', seed=7)
    assert sum('bedroom' in r['room_type'] for r in plan['rooms']) == 1
    with pytest.raises(ValueError, match='No floor plan in the library'):
        select_rplan(DEFAULT_FLOORPLAN_LIBRARY, '三室住宅', seed=7)


def test_missing_library_explains_how_to_get_floor_plans(tmp_path):
    with pytest.raises(FileNotFoundError) as error:
        select_rplan(tmp_path / 'missing.json', '', seed=1)
    message = str(error.value)
    assert 'RHG_RPLAN_SEEDS' in message and 'tools/rplan_library' in message and '--floorplan-image' in message
