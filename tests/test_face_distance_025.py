"""Task 027: vertex-mean face distances and independent precision thresholds."""
import importlib.util
import json
import math
from pathlib import Path
import sys

import pytest


CODE = (Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation'
sys.path.insert(0, str(CODE))
spec = importlib.util.spec_from_file_location(
    'face_distance_materials', CODE / 'real_assets/structural_material_application.py')
materials = importlib.util.module_from_spec(spec)
spec.loader.exec_module(materials)


def gate(coordinate=5., face_distance_details=None, **overrides):
    before = dict(volume=2., area=22., bounds=[[0, coordinate], [0, 6], [0, .2]])
    metrics = dict(vertex_displacement=0., surface_distance=0.,
                   normal_error=0., face_distance=0.)
    metrics.update(overrides)
    return materials.partition_precision_diagnostic(
        'wall__test', [[coordinate, 0, 0]], before, before,
        face_distance_details=face_distance_details, **metrics)


@pytest.mark.parametrize('distance,passed', [
    (9.95e-5, True), (1e-4, True), (1.2e-4, False),
])
@pytest.mark.parametrize('coordinate', [5., 15., 1000.])
@pytest.mark.parametrize('metric', ['face_distance', 'surface_distance'])
def test_bvh_distance_uses_fixed_point_one_mm_threshold(distance, passed, coordinate, metric):
    record = gate(coordinate, **{metric: distance})
    assert record['passed'] is passed
    assert record['failures'] == ([] if passed else [metric])


@pytest.mark.parametrize('metric', ['vertex_displacement', 'normal_error'])
def test_other_metrics_at_five_metres_retain_task_022_tolerance(metric):
    assert gate(**{metric: 1e-5})['passed']
    record = gate(**{metric: 2e-5})
    assert not record['passed']
    assert record['failures'] == [metric]


@pytest.mark.parametrize('coordinate,expected', [
    (5., 1e-5), (15., 8 * 2**-23 * 15), (1000., 1e-4),
])
@pytest.mark.parametrize('metric', ['vertex_displacement'])
def test_pointwise_metrics_keep_coordinate_scaled_tolerance(coordinate, expected, metric):
    assert gate(coordinate, **{metric: expected})['passed']
    record = gate(coordinate, **{metric: expected * 1.01})
    assert record['failures'] == [metric]
    assert record['metric_thresholds'][metric] == pytest.approx(expected)
    assert record['metric_thresholds']['face_distance'] == 1e-4


@pytest.mark.parametrize('metric', [
    'vertex_displacement', 'surface_distance', 'face_distance', 'normal_error',
])
@pytest.mark.parametrize('value', [float('nan'), float('inf')])
def test_nonfinite_metric_still_fails_with_strict_json_evidence(metric, value):
    record = gate(**{metric: value})
    assert not record['passed']
    assert record['failures'] == [metric]
    assert record['metrics'][metric] == str(value)
    assert json.loads(json.dumps(record, allow_nan=False)) == record


@pytest.mark.parametrize('vertices,area,center,longest', [
    ([(0., 0., 0.), (6., 0., 0.), (6., 1., 0.),
      (1., 1., 0.), (1., 6., 0.), (0., 6., 0.)], 11., (7/3, 7/3, 0.), 6.),
    ([(0., 0., 0.), (6., 0., 0.), (6., 2e-6, 0.)],
     6e-6, (4., 2e-6/3, 0.), math.hypot(6., 2e-6)),
    ([(1e16, 0., 0.), (1., 1., 0.), (-1e16, 0., 0.)],
     1e16, (1/3, 1/3, 0.), 2e16),
])
def test_face_distance_queries_double_precision_vertex_mean_once(vertices, area, center, longest):
    samples = []

    def distance(point):
        samples.append(point)
        return 9.95e-5

    measurement = materials.face_distance_measurement(vertices, distance, area_m2=area)
    assert samples == [center]
    assert measurement['distance_m'] == 9.95e-5
    assert measurement['point_type'] == 'vertex_mean'
    assert measurement['area_m2'] == area
    assert measurement['longest_edge_m'] == pytest.approx(longest)


@pytest.mark.parametrize('value', [float('nan'), float('inf'), -float('inf')])
def test_invalid_face_sample_is_not_hidden_when_selecting_worst_face(value):
    vertices = [(0., 0., 0.), (4., 0., 0.), (4., .2, 0.), (0., .2, 0.)]
    valid = materials.face_distance_measurement(vertices, lambda point: 0., area_m2=.8)
    invalid = materials.face_distance_measurement(vertices, lambda point: value, area_m2=.8)
    worst = max((valid, invalid), key=lambda record: record['distance_m'])
    record = gate(face_distance=worst['distance_m'], face_distance_details=worst)
    assert not record['passed']
    assert record['failures'] == ['face_distance']
    assert json.loads(json.dumps(record, allow_nan=False)) == record


def test_diagnostic_records_vertex_mean_details_and_each_threshold_in_json(tmp_path):
    vertices = [(0., 0., 0.), (4., 0., 0.), (4., .2, 0.), (0., .2, 0.)]
    measurement = materials.face_distance_measurement(vertices, lambda point: 9.95e-5, area_m2=.8)
    measurement['face_index'] = 17
    record = gate(face_distance=measurement['distance_m'], face_distance_details=measurement)
    from structural_surface_resolution import write_precision_diagnostic
    path = write_precision_diagnostic(record, tmp_path)
    saved = json.loads(path.read_text())['records'][0]
    assert saved['passed']
    assert saved['metric_thresholds'] == dict(
        vertex_displacement=1e-5, surface_distance=1e-4,
        face_distance=1e-4, normal_error=1e-5)
    assert saved['face_distance_details'] == dict(
        face_index=17, distance_m=9.95e-5, area_m2=.8,
        longest_edge_m=4., point_type='vertex_mean')
    assert json.loads(json.dumps(saved, allow_nan=False)) == saved
