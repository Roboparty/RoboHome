"""Exercise the native window bands without requiring Blender on the client."""
import ast
from pathlib import Path
from typing import Any

import pytest
from shapely.geometry import box
from shapely.ops import unary_union

SOURCE = (Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation/build_native_shell_blender_v16_1g.py'


def build_bands(orient, lo, hi, line, thickness, sill=.9, head=2.4, height=3.):
    # Blender creation is the only adapter: run the actual production function.
    node = next(n for n in ast.parse(SOURCE.read_text()).body
                if isinstance(n, ast.FunctionDef) and n.name == 'add_window_wall_infill')
    cubes = []

    def add_cube(name, center, dims, material, collection):
        cube = dict(name=name, center=center, dims=dims)
        cubes.append(cube)
        return cube

    scope = dict(Any=Any, add_cube_col=add_cube, v8_mat=lambda name: name,
                 decorative_wall_trim_enabled_v16_21p=lambda: False,
                 WINDOW_SILL_HEIGHT_M_V16_21P=.9, WINDOW_HEAD_HEIGHT_M_V16_21P=2.4)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(SOURCE), 'exec'), scope)
    counts = scope['add_window_wall_infill'](
        dict(window_id='regression', sill_height_m=sill, head_height_m=head),
        orient, line, lo, hi, thickness, height)
    return cubes, counts


@pytest.mark.parametrize('orient', ['H', 'V'])
@pytest.mark.parametrize('lo,line,thickness', [(3.24,3.66,.2), (-7.3,15.8,.24)])
def test_window_bands_join_adjacent_walls_without_overlap_or_gap(orient, lo, line, thickness):
    hi = lo + 1.8
    cubes, counts = build_bands(orient, lo, hi, line, thickness)
    assert counts == dict(sill_wall_count=1, lintel_wall_count=1)
    axis = 0 if orient == 'H' else 1
    normal = 1-axis
    left = box(lo-1, line-thickness/2, lo, line+thickness/2)
    right = box(hi, line-thickness/2, hi+1, line+thickness/2)
    expected = box(lo-1, line-thickness/2, hi+1, line+thickness/2)
    for cube in cubes:
        c, d = cube['center'], cube['dims']
        band = box(c[axis]-d[axis]/2, c[normal]-d[normal]/2,
                   c[axis]+d[axis]/2, c[normal]+d[normal]/2)
        assert band.intersection(left).area < 1e-10, 'duplicate wall surface at low jamb'
        assert band.intersection(right).area < 1e-10, 'duplicate wall surface at high jamb'
        assert unary_union([left,band,right]).symmetric_difference(expected).area < 1e-10
        assert band.distance(left) < 1e-10 and band.distance(right) < 1e-10


@pytest.mark.parametrize('orient', ['H', 'V'])
@pytest.mark.parametrize('sill,head', [(.9,2.4), (1.5,2.7)])
def test_bands_preserve_glazing_opening_and_wall_height(orient, sill, head):
    cubes, _ = build_bands(orient, 1, 3, 5, .2, sill=sill, head=head)
    ranges = [(c['center'][2]-c['dims'][2]/2, c['center'][2]+c['dims'][2]/2) for c in cubes]
    assert ranges[0] == pytest.approx((0, sill))
    assert ranges[1] == pytest.approx((head, 3))


def test_existing_tiny_window_guard_is_preserved():
    cubes, counts = build_bands('H', 1, 1.5, 5, .2)
    assert cubes == []
    assert counts == dict(sill_wall_count=0, lintel_wall_count=0)
