"""Opening-cut walls preserve their exact solid, including the n1_scene_005 notch."""
import importlib.util
import itertools
import math
from pathlib import Path

import pytest

MODULE = (Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation/structural_surface_resolution.py'
spec = importlib.util.spec_from_file_location('wall_resolution', MODULE)
ssr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ssr)
EXTERIOR = 'wall__exterior__H_3.18_3.58_6.12_0::0'
INTERIOR = 'wall__interior__hallway__dining__0::0'

# Raw world coordinates and polygon winding from the original projected_layout
# n1_scene_005_11047/fullhome_asset_v16_000.blend; no synthetic AABB replacement.
VERTICES = [
    [3.4800000190734863, 3.080000162124634, 3.0],
    [3.4800000190734863, 3.2799999713897705, 3.0],
    [3.4800000190734863, 3.2799999713897705, 0.0],
    [3.4800000190734863, 3.0850000381469727, 0.0],
    [3.4800000190734863, 3.0850000381469727, 2.4000000953674316],
    [3.4800000190734863, 3.080000162124634, 2.4000000953674316],
    [6.21999979019165, 3.2799999713897705, 3.0],
    [6.21999979019165, 3.2799999713897705, 0.0],
    [6.21999979019165, 3.080000162124634, 3.0],
    [6.21999979019165, 3.080000162124634, 0.0],
    [3.6981000900268555, 3.080000162124634, 0.0],
    [3.6981000900268555, 3.080000162124634, 2.4000000953674316],
    [3.6981000900268555, 3.0850000381469727, 0.0],
    [3.6981000900268555, 3.0850000381469727, 2.4000000953674316],
]
FACES = [
    (0, -1, [0, 1, 2, 3, 4, 5]),
    (1, 1, [2, 1, 6, 7]),
    (0, 1, [7, 6, 8, 9]),
    (1, -1, [10, 9, 8, 0, 5, 11]),
    (2, -1, [2, 7, 9, 10, 12, 3]),
    (2, 1, [6, 1, 0, 8]),
    (1, -1, [12, 13, 4, 3]),
    (0, -1, [10, 11, 13, 12]),
    (2, -1, [5, 4, 13, 11]),
]


def bounds(faces):
    points = [p for f in faces for p in f['points']]
    return ([min(p[i] for p in points) for i in range(3)],
            [max(p[i] for p in points) for i in range(3)])


def actual_wall():
    faces = [dict(axis=axis, sign=sign, plane=VERTICES[indices[0]][axis],
                  points=[VERTICES[i][:] for i in indices])
             for axis, sign, indices in FACES]
    return faces, *bounds(faces)


def surface(cells):
    """Boundary of a unit-cell solid; internal faces are omitted."""
    cells = set(cells)
    faces = []
    for cell in sorted(cells):
        for axis, sign in itertools.product(range(3), (-1, 1)):
            neighbor = list(cell)
            neighbor[axis] += sign
            if tuple(neighbor) in cells:
                continue
            tang = [i for i in range(3) if i != axis]
            points = []
            for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                p = list(cell)
                p[axis] += sign > 0
                p[tang[0]] += a
                p[tang[1]] += b
                points.append(p)
            faces.append(dict(axis=axis, sign=sign, plane=points[0][axis], points=points))
    return faces, *bounds(faces)


def volume(boxes):
    return sum(math.prod(b['high'][i] - b['low'][i] for i in range(3)) for b in boxes)


def test_original_005_exterior_wall_retains_opening_notch_and_volume():
    faces, low, high = actual_wall()
    boxes, record = ssr.component_boxes(EXTERIOR, faces, low, high)
    assert record['passed'] and record['disposition'] == 'decomposed_orthogonal_solid'
    assert len(boxes) == 7
    # Wall width x thickness x height minus the actual opening cutter notch.
    expected = 2.74 * .2 * 3 - .2181 * .005 * 2.4
    assert volume(boxes) == pytest.approx(expected, rel=0, abs=1e-12)
    assert record['max_vertex_snap_m'] < 3e-7
    assert record['tolerance_m'] <= 1e-4
    notch = [3.59, 3.0825, 1.2]
    assert not any(all(b['low'][i] < notch[i] < b['high'][i] for i in range(3)) for b in boxes)
    assert volume(ssr.partition_boxes(boxes)) == pytest.approx(expected, rel=0, abs=1e-12)


@pytest.mark.parametrize('name', [EXTERIOR, INTERIOR])
@pytest.mark.parametrize('cells', [
    [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
    [(x, 0, z) for x in range(3) for z in range(3) if (x, z) != (1, 1)],
    [(x, 0, z) for x in range(3) for z in range(3) if x != 1 or z == 2],
])
def test_generated_wall_decomposition_preserves_corners_windows_and_doors(name, cells):
    boxes, record = ssr.component_boxes(name, *surface(cells))
    assert record['passed']
    assert {tuple(b['low']) for b in boxes} == set(cells)
    assert volume(boxes) == len(cells)
    assert len({b['name'] for b in boxes}) == len(boxes)


@pytest.mark.parametrize('name', [EXTERIOR, INTERIOR])
@pytest.mark.parametrize('damage', ['open', 'flipped', 'warped', 'duplicate_face', 'missing_triangle'])
def test_wall_decomposition_rejects_malformed_actual_geometry(name, damage):
    faces, low, high = actual_wall()
    if damage == 'open':
        faces.pop()
    elif damage == 'flipped':
        faces[-1]['sign'] *= -1
    elif damage == 'warped':
        faces[-1]['points'][0][2] += .001
    elif damage == 'duplicate_face':
        faces.append(faces[-1])
    else:
        faces[-1]['points'] = [faces[-1]['points'][i] for i in (0, 1, 3)]
    with pytest.raises(ssr.StructuralPrecisionError) as error:
        ssr.component_boxes(name, faces, low, high)
    assert not error.value.diagnostic['passed']
    assert (error.value.diagnostic['face_planarity_violations']
            or 'decomposition_error' in error.value.diagnostic)


@pytest.mark.parametrize('name', ['wall__unexpected::0', 'wall__exterior_trim::0',
                                  'wall__interior_asset::0', 'asset__wall__exterior__a::0',
                                  'ceiling__full_house_top_plate::0'])
def test_decomposition_allowlist_does_not_expand_to_other_component_types(name):
    with pytest.raises(ssr.StructuralPrecisionError, match='Structure component is not a box'):
        ssr.component_boxes(name, *actual_wall())
