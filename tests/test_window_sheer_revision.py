import copy

import pytest

from window_sheer_revision import (
    CURTAIN_ASSET_ID,
    CURTAIN_ASSET_PATH,
    CURTAIN_ASSET_DIMENSIONS_M,
    build_sheer_plan,
    target_windows,
)


def _manifest():
    return {
        'floor_plan': {
            'wall_thickness_m': 0.20,
            'wall_height_m': 3.0,
            'windows': [
                {
                    'window_id': 'window__master__n',
                    'room_id': 'master',
                    'room_type': 'master_bedroom',
                    'wall_orientation': 'H',
                    'wall_line_m': 11.85,
                    'window_interval_m': [0.99, 3.19],
                    'sill_height_m': 0.90,
                    'head_height_m': 2.40,
                },
                {
                    'window_id': 'window__guest__s',
                    'room_id': 'guest',
                    'room_type': 'guest_bedroom',
                    'wall_orientation': 'H',
                    'wall_line_m': 3.66,
                    'window_interval_m': [3.24, 5.04],
                    'sill_height_m': 0.90,
                    'head_height_m': 2.40,
                },
                {
                    'window_id': 'window__bedroom_3__n',
                    'room_id': 'bedroom_3',
                    'room_type': 'guest_bedroom',
                    'wall_orientation': 'H',
                    'wall_line_m': 11.85,
                    'window_interval_m': [5.155, 6.955],
                    'sill_height_m': 0.90,
                    'head_height_m': 2.40,
                },
                {
                    'window_id': 'window__living__e',
                    'room_id': 'living',
                    'room_type': 'living_room',
                    'wall_orientation': 'V',
                    'wall_line_m': 12.99,
                    'window_interval_m': [7.55, 10.75],
                    'sill_height_m': 0.90,
                    'head_height_m': 2.40,
                },
                {
                    'window_id': 'window__kitchen__w',
                    'room_id': 'kitchen',
                    'room_type': 'kitchen',
                    'wall_orientation': 'V',
                    'wall_line_m': 7.93,
                    'window_interval_m': [1.13, 2.53],
                    'sill_height_m': 1.05,
                    'head_height_m': 2.40,
                },
            ],
        }
    }


def test_target_windows_selects_living_and_all_bedrooms_only():
    selected = target_windows(_manifest())
    assert [w['window_id'] for w in selected] == [
        'window__master__n',
        'window__guest__s',
        'window__bedroom_3__n',
        'window__living__e',
    ]


def test_sheer_plan_covers_each_window_without_changing_window_geometry():
    manifest = _manifest()
    before = copy.deepcopy(manifest['floor_plan']['windows'])
    plan = build_sheer_plan(manifest)
    assert len(plan) == 4
    assert manifest['floor_plan']['windows'] == before
    for row in plan:
        assert row['room_id'] in {'master', 'guest', 'bedroom_3', 'living'}
        assert len(row['panels']) == 2
        assert row['track']['height_m'] > row['window']['head_height_m']
        assert row['panel_height_m'] == pytest.approx(
            row['window']['head_height_m'] - row['window']['sill_height_m']
        )
        assert row['asset_depth_m'] == pytest.approx(CURTAIN_ASSET_DIMENSIONS_M[1])
        width = row['window'].get('window_width_m') or (
            row['window']['window_interval_m'][1] - row['window']['window_interval_m'][0]
        )
        assert row['panel_span_m'] > width / 2
        assert all(p['entity_id'].startswith('window_sheer__') for p in row['panels'])


def test_vertical_living_window_uses_x_as_fixed_coordinate():
    living = next(row for row in build_sheer_plan(_manifest()) if row['room_id'] == 'living')
    assert living['axis'] == 'x'
    assert living['interior_coordinate_m'] == pytest.approx(12.89)
    assert [p['low_m'] for p in living['panels']] == pytest.approx([7.486, 8.958])
    assert [p['high_m'] for p in living['panels']] == pytest.approx([9.342, 10.814])


def test_curtain_revision_references_a_real_usd_asset():
    assert CURTAIN_ASSET_ID == 'interioragent:kujiale_0066/Meshes/curtain_0000'
    assert CURTAIN_ASSET_PATH.suffix == '.usd'
    assert CURTAIN_ASSET_DIMENSIONS_M == pytest.approx((2.8520536423, 0.1927373037, 2.8598862886))

