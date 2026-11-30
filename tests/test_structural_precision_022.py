"""Precision gates and orthogonal soffit decomposition, without Blender."""
import importlib.util
import itertools
import json
import math
from pathlib import Path
import sys

import pytest

CODE = (Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation'
sys.path.insert(0, str(CODE))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ssr = load('precision_ssr', CODE / 'structural_surface_resolution.py')
materials = load('precision_materials', CODE / 'real_assets/structural_material_application.py')
SOFFIT = 'wall__door_lintel__door__hallway__dining__structural_soffit_shadow'


def surface(cells, shift=(0, 0, 0)):
    """Outward elementary quads of a unit voxel solid (including concavities)."""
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
                p = [float(cell[i] + shift[i]) for i in range(3)]
                p[axis] += sign > 0
                p[tang[0]] += a
                p[tang[1]] += b
                points.append(p)
            faces.append(dict(axis=axis, sign=sign, plane=points[0][axis], points=points))
    points = [p for f in faces for p in f['points']]
    return faces, [min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)]


@pytest.mark.parametrize('coordinate,expected', [
    (0, 1e-5), (1, 1e-5), (-15, 8 * 2**-23 * 15), (15, 8 * 2**-23 * 15),
    (1000, 1e-4), (1e9, 1e-4),
])
def test_tolerance_has_coordinate_scale_floor_and_hard_cap(coordinate, expected):
    assert hasattr(ssr, 'precision_tolerance'), 'coordinate-aware tolerance is missing'
    assert ssr.precision_tolerance([[coordinate, 0, 0]]) == pytest.approx(expected)


@pytest.mark.parametrize('coordinate', [float('nan'), float('inf'), -float('inf')])
def test_tolerance_rejects_nonfinite_coordinates(coordinate):
    assert hasattr(ssr, 'precision_tolerance'), 'coordinate-aware tolerance is missing'
    with pytest.raises(ValueError):
        ssr.precision_tolerance([[coordinate, 0, 0]])


def partition_diagnostic(**overrides):
    before = dict(volume=9., area=31., bounds=[[0, 15], [0, .2], [0, 3]])
    after = json.loads(json.dumps(before))
    metrics = dict(vertex_displacement=1.2e-5, surface_distance=3e-6,
                   face_distance=2e-6, normal_error=2e-7)
    metrics.update(overrides)
    return materials.partition_precision_diagnostic('wall__test', [[0, 0, 0], [15, .2, 3]],
                                                    before, after, **metrics)


def test_partition_diagnostic_records_all_metrics_units_and_decision():
    assert hasattr(materials, 'partition_precision_diagnostic'), 'numeric wall diagnostic is missing'
    record = partition_diagnostic()
    assert record['passed']
    assert record['stage'] == 'room_wall_partition'
    assert record['tolerance_m'] == pytest.approx(8 * 2**-23 * 15)
    assert record['absolute_cap_m'] == 1e-4
    assert record['metrics'] == dict(vertex_displacement=1.2e-5, surface_distance=3e-6,
                                     face_distance=2e-6, normal_error=2e-7)
    assert record['metric_units']['normal_error'] == '1'
    assert record['before']['volume'] == 9
    assert json.loads(json.dumps(record, allow_nan=False)) == record


@pytest.mark.parametrize('index', [0, 1])
def test_recorded_coplanar_partition_bvh_error_below_cap_is_accepted(index):
    rows = json.loads((Path(__file__).resolve().parents[1] / 'tests/fixtures/partition_precision_failures_20261123.json').read_text())
    recorded = rows[index]['record']
    points = list(itertools.product(*recorded['before']['bounds']))
    record = materials.partition_precision_diagnostic(recorded['object_name'], points,
        recorded['before'], recorded['after'], **recorded['metrics'])
    assert record['passed'], record['failures']
    assert record['metric_thresholds']['surface_distance'] == ssr.PRECISION_CAP_M
    assert record['metric_thresholds']['vertex_displacement'] == record['tolerance_m']


def test_bvh_allowance_does_not_relax_original_vertex_displacement():
    record = partition_diagnostic(vertex_displacement=2e-5, surface_distance=8.2e-5)
    assert not record['passed']
    assert record['failures'] == ['vertex_displacement']


@pytest.mark.parametrize('distance', [1.00001e-4, float('nan'), float('inf')])
def test_surface_distance_rejects_above_cap_and_nonfinite(distance):
    record = partition_diagnostic(surface_distance=distance)
    assert not record['passed'] and 'surface_distance' in record['failures']


@pytest.mark.parametrize('metric', ['vertex_displacement', 'surface_distance', 'face_distance', 'normal_error'])
def test_partition_still_rejects_real_displacement_or_normal_change(metric):
    assert hasattr(materials, 'partition_precision_diagnostic'), 'numeric wall diagnostic is missing'
    record = partition_diagnostic(**{metric: 1.01e-4})
    assert not record['passed']
    assert metric in record['failures']


def test_translation_never_relaxes_normal_gate():
    assert hasattr(materials, 'partition_precision_diagnostic'), 'numeric wall diagnostic is missing'
    assert not partition_diagnostic(normal_error=1.1e-5)['passed']


@pytest.mark.parametrize('quantity', ['volume', 'area', 'bounds'])
def test_extent_area_volume_use_same_tolerance_and_report_actual_delta(quantity):
    assert hasattr(materials, 'partition_precision_diagnostic'), 'numeric wall diagnostic is missing'
    before = dict(volume=2., area=10., bounds=[[0, 15], [0, .2], [0, 3]])
    after = json.loads(json.dumps(before))
    tol = 8 * 2**-23 * 15
    if quantity == 'bounds':
        after['bounds'][0][1] += 1.2e-5
    else:
        after[quantity] += 1.2e-5 * before[quantity]
    def check():
        return materials.partition_precision_diagnostic('wall', [[15, 0, 0]], before, after,
            vertex_displacement=0, surface_distance=0, face_distance=0, normal_error=0)
    assert check()['passed']
    assert check()['comparison_tolerances']['bounds_m'] == pytest.approx(tol)
    if quantity == 'bounds':
        after['bounds'][0][1] += 2e-4
    else:
        after[quantity] += 2e-4 * before[quantity]
    assert not check()['passed']
    assert quantity in check()['failures']


def test_box_gate_uses_raw_planes_and_reports_every_bad_face():
    assert hasattr(ssr, 'component_boxes'), 'component precision diagnostic is missing'
    faces, lo, hi = surface([(0, 0, 0)], shift=(14, 0, 0))
    # Simulate a plane measurement drift; q(14.999988) used to make it 2e-5.
    next(f for f in faces if f['axis'] == 0 and f['sign'] == 1)['plane'] -= 1.2e-5
    boxes, record = ssr.component_boxes('wall__box::0', faces, lo, hi)
    assert len(boxes) == 1 and record['passed']
    assert record['max_face_boundary_deviation_m'] == pytest.approx(1.2e-5)
    for f in faces:
        if f['axis'] == 0:
            f['plane'] += 2e-4 * (-f['sign'])
    with pytest.raises(ValueError) as error:
        ssr.component_boxes('wall__box::0', faces, lo, hi)
    record = error.value.diagnostic
    assert len(record['face_boundary_violations']) == 2
    for violation in record['face_boundary_violations']:
        assert {'face_index', 'axis', 'sign', 'plane_m', 'bbox_boundary_m', 'deviation_m'} <= violation.keys()
        assert violation['deviation_m'] > record['tolerance_m']
    assert 'face_boundary_violations' in str(error.value)


@pytest.mark.parametrize('cells', [
    [(0, 0, 0), (1, 0, 0), (0, 1, 0)],  # L: missing corner must remain empty.
    [(x, y, 0) for x in range(3) for y in range(3) if (x, y) != (1, 1)],  # Hole.
    [(0, 0, 0), (1, 0, 0), (1, 0, 1)],  # Step in Z.
    [(0, 0, 0), (3, 0, 0)],  # Separate solids are safe too.
])
def test_soffit_decomposition_preserves_exact_solid_and_holes(cells):
    assert hasattr(ssr, 'component_boxes'), 'orthogonal soffit decomposition is missing'
    faces, lo, hi = surface(cells)
    boxes, record = ssr.component_boxes(SOFFIT + '::0', faces, lo, hi)
    assert record['passed'] and record['disposition'] == 'decomposed_orthogonal_solid'
    assert {tuple(b['low']) for b in boxes} == set(cells)
    assert all(all(b['high'][i] - b['low'][i] == 1 for i in range(3)) for b in boxes)
    assert sum(math.prod(b['high'][i]-b['low'][i] for i in range(3)) for b in boxes) == len(cells)
    assert len(ssr.partition_boxes(boxes)) == len(cells)
    assert len({b['name'] for b in boxes}) == len(boxes)


def test_concave_ngon_is_not_treated_as_its_bounding_rectangle():
    assert hasattr(ssr, 'component_boxes'), 'orthogonal soffit decomposition is missing'
    faces, lo, hi = surface([(0, 0, 0), (1, 0, 0), (0, 1, 0)])
    faces = [f for f in faces if f['axis'] != 2]
    outline = [(0, 0), (2, 0), (2, 1), (1, 1), (1, 2), (0, 2)]
    for z, sign in ((0, -1), (1, 1)):
        faces.append(dict(axis=2, sign=sign, plane=z, points=[[x, y, z] for x, y in outline]))
    boxes, _ = ssr.component_boxes(SOFFIT + '::0', faces, lo, hi)
    assert len(boxes) == 3
    assert not any(b['low'][0] <= 1.5 <= b['high'][0] and b['low'][1] <= 1.5 <= b['high'][1] for b in boxes)


@pytest.mark.parametrize('damage', ['open', 'flipped', 'warped', 'missing_triangle'])
def test_decomposition_rejects_invalid_solid(damage):
    assert hasattr(ssr, 'component_boxes'), 'orthogonal soffit decomposition is missing'
    faces, lo, hi = surface([(0, 0, 0), (1, 0, 0), (0, 1, 0)])
    if damage == 'open':
        faces.pop()
    elif damage == 'flipped':
        faces[0]['sign'] *= -1
    elif damage == 'warped':
        faces[0]['points'][0][faces[0]['axis']] += .001
    else:
        face = next(f for f in faces if f['axis'] == 2 and f['sign'] == 1)
        face['points'] = [face['points'][i] for i in (0, 1, 3)]
    with pytest.raises(ValueError) as error:
        ssr.component_boxes(SOFFIT + '::0', faces, lo, hi)
    assert not error.value.diagnostic['passed']


def test_non_soffit_nonbox_is_still_rejected():
    assert hasattr(ssr, 'component_boxes'), 'component precision diagnostic is missing'
    faces, lo, hi = surface([(0, 0, 0), (1, 0, 0), (0, 1, 0)])
    with pytest.raises(ValueError, match='Structure component is not a box'):
        ssr.component_boxes('wall__unexpected::0', faces, lo, hi)


def test_box_gate_cannot_exceed_point_one_mm_even_at_large_coordinates():
    faces, lo, hi = surface([(0, 0, 0)], shift=(1000, 0, 0))
    next(f for f in faces if f['axis'] == 0 and f['sign'] == 1)['plane'] -= 1.01e-4
    with pytest.raises(ValueError) as error:
        ssr.component_boxes('wall__box::0', faces, lo, hi)
    assert error.value.diagnostic['tolerance_m'] == 1e-4


def test_wall_gate_cannot_exceed_point_one_mm_even_at_large_coordinates():
    before = dict(volume=2., area=10., bounds=[[1000, 1015], [0, .2], [0, 3]])
    record = materials.partition_precision_diagnostic('wall', [[1015, 0, 0]], before, before,
        vertex_displacement=1.01e-4, surface_distance=0, face_distance=0, normal_error=0)
    assert record['tolerance_m'] == 1e-4 and not record['passed']


def test_triangulated_soffit_decomposition():
    faces, lo, hi = surface([(0, 0, 0), (1, 0, 0), (0, 1, 0)])
    triangles = [dict(f, points=[f['points'][i] for i in indices])
                 for f in faces for indices in ((0, 1, 2), (0, 2, 3))]
    boxes, _ = ssr.component_boxes(SOFFIT + '::0', triangles, lo, hi)
    assert len(boxes) == 3


def test_scan_avoids_diagonal_even_when_it_crosses_default_probe():
    faces, _, _ = surface([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (0, 2, 0)])
    xs, ys = [0, 1, 3.71], [0, 1, 6.13, 7.13]
    for f in faces:
        f['points'] = [[xs[int(x)], ys[int(y)], z] for x, y, z in f['points']]
        f['plane'] = f['points'][0][f['axis']]
    faces = [f for f in faces if not (f['axis'] == 2 and f['sign'] == 1
                                     and max(p[1] for p in f['points']) <= 6.13)]
    for triangle in ([[0, 0, 1], [3.71, 0, 1], [3.71, 6.13, 1]],
                     [[0, 0, 1], [3.71, 6.13, 1], [0, 6.13, 1]]):
        faces.append(dict(axis=2, sign=1, plane=1., points=triangle))
    boxes, _ = ssr.component_boxes(SOFFIT + '::0', faces, [0, 0, 0], [3.71, 7.13, 1])
    assert sum(math.prod(b['high'][i]-b['low'][i] for i in range(3)) for b in boxes) == pytest.approx(3.71*6.13+1)


def test_decomposition_tolerates_sub_tolerance_plane_noise_without_filling_hole():
    faces, lo, hi = surface([(0, 0, 0), (1, 0, 0), (0, 1, 0)], shift=(14, 0, 0))
    faces[0]['points'][0][faces[0]['axis']] += 8e-6
    boxes, record = ssr.component_boxes(SOFFIT + '::0', faces, lo, hi)
    assert record['passed'] and len(boxes) == 3
    assert not any(b['low'][0] < 15.5 < b['high'][0] and b['low'][1] < 1.5 < b['high'][1] for b in boxes)


def test_json_is_written_to_scene_argument_not_baseline_directory(tmp_path, monkeypatch):
    assert hasattr(ssr, 'write_precision_diagnostic'), 'scene JSON diagnostic is missing'
    scene = tmp_path / 'scene with spaces'
    baseline = tmp_path / 'baseline'
    monkeypatch.setattr(sys, 'argv', ['blender', '-b', str(baseline / 'source.blend'), '--',
                                   '--baseline-scene', str(baseline), '--scene', str(scene)])
    record = partition_diagnostic()
    path = ssr.write_precision_diagnostic(record)
    assert path.parent == scene
    ssr.write_precision_diagnostic(dict(record, passed=False), scene)
    document = json.loads(path.read_text())
    assert document['schema'] == 'rhg.structural-precision-diagnostics.v1'
    assert document['records'] == [record, dict(record, passed=False)]
    assert not baseline.exists()


def test_numeric_exception_contains_same_diagnostic_as_json(tmp_path):
    assert hasattr(ssr, 'component_boxes'), 'component precision diagnostic is missing'
    faces, lo, hi = surface([(0, 0, 0), (1, 0, 0), (0, 1, 0)])
    with pytest.raises(ValueError) as error:
        ssr.component_boxes('wall__bad::0', faces, lo, hi)
    path = ssr.write_precision_diagnostic(error.value.diagnostic, tmp_path)
    record = json.loads(path.read_text())['records'][0]
    assert json.loads(str(error.value).split('; diagnostic=', 1)[1]) == record


@pytest.mark.parametrize('value', [float('nan'), float('inf')])
def test_nonfinite_measurement_fails_with_serializable_numeric_evidence(value, tmp_path):
    record = partition_diagnostic(surface_distance=value)
    assert not record['passed'] and 'surface_distance' in record['failures']
    assert record['metrics']['surface_distance'] == str(value)
    error = ssr.StructuralPrecisionError('Invalid measured geometry', record)
    path = ssr.write_precision_diagnostic(error.diagnostic, tmp_path)
    assert json.loads(path.read_text())['records'][0] == record


def test_partition_face_matching_uses_coplanar_original_face_not_nearest_opposite_side():
    original = [
        {'face_index': 0, 'points': [(0., 0., 0.), (4., 0., 0.), (4., 3., 0.), (0., 3., 0.)],
         'normal': (0., 0., 1.)},
        {'face_index': 1, 'points': [(0., 0., .2), (0., 3., .2), (4., 3., .2), (4., 0., .2)],
         'normal': (0., 0., -1.)},
    ]
    match = materials.partition_face_correspondence(
        [(1., 1., 0.), (3., 1., 0.), (3., 2., 0.), (1., 2., 0.)],
        (0., 0., 1.), original, face_index=7)
    assert match['original_face_index'] == 0
    assert match['distance_m'] == pytest.approx(0.)
    assert match['normal_error'] == pytest.approx(0.)
    assert match['match_method'] == 'vertex_projection_and_plane'


def test_partition_face_matching_reports_a_true_reversed_face():
    original = [{'face_index': 3,
                 'points': [(0., 0., 0.), (4., 0., 0.), (4., 3., 0.), (0., 3., 0.)],
                 'normal': (0., 0., 1.)}]
    match = materials.partition_face_correspondence(
        [(1., 1., 0.), (1., 2., 0.), (3., 2., 0.), (3., 1., 0.)],
        (0., 0., -1.), original, face_index=8)
    assert match['original_face_index'] == 3
    assert match['distance_m'] == pytest.approx(0.)
    assert match['normal_dot'] == pytest.approx(-1.)
    assert match['normal_error'] > 1.


def test_partition_face_matching_does_not_use_a_concave_vertex_mean():
    original = [{'face_index': 4,
                 'points': [(0., 0., 0.), (4., 0., 0.), (4., 1., 0.),
                            (1., 1., 0.), (1., 4., 0.), (0., 4., 0.)],
                 'normal': (0., 0., 1.)}]
    match = materials.partition_face_correspondence(
        original[0]['points'], (0., 0., 1.), original, face_index=11)
    assert match['original_face_index'] == 4
    assert match['distance_m'] == pytest.approx(0.)
    assert match['normal_error'] == pytest.approx(0.)


def test_partition_face_matching_keeps_wrong_plane_visible():
    original = [{'face_index': 2,
                 'points': [(0., 0., 0.), (4., 0., 0.), (4., 3., 0.), (0., 3., 0.)],
                 'normal': (0., 0., 1.)}]
    match = materials.partition_face_correspondence(
        [(1., 1., .02), (3., 1., .02), (3., 2., .02), (1., 2., .02)],
        (0., 0., 1.), original, face_index=12)
    assert match['original_face_index'] == 2
    assert match['distance_m'] == pytest.approx(.02)
    assert match['normal_error'] == pytest.approx(0.)


def test_partition_face_matching_skips_degenerate_faces_and_reports_count():
    original = [{'face_index': 0,
                 'points': [(0., 0., 0.), (1., 0., 0.), (0., 1., 0.)],
                 'normal': (0., 0., 1.)}]
    match = materials.partition_face_correspondence(
        [(0., 0., 0.), (1e-8, 0., 0.), (2e-8, 0., 0.)],
        (0., 0., 0.), original, face_index=9)
    assert match['skipped'] is True
    assert match['skip_reason'] == 'degenerate'
