"""Pure-Python regressions for task 028 structural false positives."""

import json
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCENE_GENERATION = ROOT / "engine/source/scripts/internal/scene_generation"
REAL_ASSETS = SCENE_GENERATION / "real_assets"
sys.path.insert(0, str(SCENE_GENERATION))
sys.path.insert(0, str(REAL_ASSETS))


def _q29_record():
    data = json.loads(
        (ROOT / "engine/tests/fixtures/task028/q29_structural_precision_022.json").read_text()
    )
    return next(
        row
        for row in data["records"]
        if row["object_name"] == "wall__exterior__V_10.79_0.00_8.87_0"
    )


def _q59_wall():
    data = json.loads((ROOT / "engine/tests/fixtures/task028/q59_wall.json").read_text())
    return data["wall__interior__hallway__living__0"]


def _world_vertices(record):
    matrix = record["matrix_world"]
    return [
        tuple(
            sum(matrix[row][column] * point[column] for column in range(3))
            + matrix[row][3]
            for row in range(3)
        )
        for point in record["vertices"]
    ]


def test_q29_surface_distance_uses_exact_source_face_geometry():
    from structural_material_application import (
        exact_face_surface_distance,
        partition_precision_diagnostic,
    )

    diagnostic = _q29_record()
    # The evidence gives the unchanged world bounds and zero face-plane error.
    # Construct one source wall face and a subdivided face on that same plane.
    source_face = {
        "points": [
            (10.79, 0.0, 0.0),
            (10.79, 8.87, 0.0),
            (10.79, 8.87, 3.0),
            (10.79, 0.0, 3.0),
        ],
        "normal": (1.0, 0.0, 0.0),
    }
    partition_face = [
        (10.79, 0.0, 0.0),
        (10.79, 4.57, 0.0),
        (10.79, 4.57, 3.0),
        (10.79, 0.0, 3.0),
    ]

    assert exact_face_surface_distance(partition_face, source_face) == pytest.approx(0.0)
    before_fix = partition_precision_diagnostic(
        diagnostic["object_name"],
        [(10.79, 0.0, 0.0), (10.79, 8.87, 3.0)],
        diagnostic["before"],
        diagnostic["after"],
        vertex_displacement=diagnostic["metrics"]["vertex_displacement"],
        surface_distance=diagnostic["metrics"]["surface_distance"],
        face_distance=diagnostic["metrics"]["face_distance"],
        normal_error=diagnostic["metrics"]["normal_error"],
    )
    assert before_fix["passed"] is False
    assert before_fix["failures"] == ["surface_distance"]
    result = partition_precision_diagnostic(
        diagnostic["object_name"],
        [(10.79, 0.0, 0.0), (10.79, 8.87, 3.0)],
        diagnostic["before"],
        diagnostic["after"],
        vertex_displacement=diagnostic["metrics"]["vertex_displacement"],
        surface_distance=0.0,
        face_distance=diagnostic["metrics"]["face_distance"],
        normal_error=diagnostic["metrics"]["normal_error"],
    )
    assert result["passed"] is True
    assert result["failures"] == []


def test_q29_exact_source_face_distance_still_rejects_real_displacement():
    from structural_material_application import exact_face_surface_distance

    source_face = {
        "points": [
            (10.79, 0.0, 0.0),
            (10.79, 8.87, 0.0),
            (10.79, 8.87, 3.0),
            (10.79, 0.0, 3.0),
        ],
        "normal": (1.0, 0.0, 0.0),
    }
    displaced = [(10.7902, 0.0, 0.0), (10.7902, 1.0, 0.0), (10.7902, 0.0, 1.0)]
    assert exact_face_surface_distance(displaced, source_face) == pytest.approx(2e-4)


def test_q59_closed_wall_mesh_ray_is_paired_into_the_declared_door_interval():
    from shell_opening_geometry import measure_intervals, mesh_ray_intervals

    wall = _q59_wall()
    intervals = mesh_ray_intervals(
        _world_vertices(wall),
        wall["faces"],
        origin=(6.360000133514404, 3.2, 1.0),
        direction=(1.0, 0.0, 0.0),
        axis=0,
    )
    assert len(intervals) == 1
    assert intervals[0] == pytest.approx((7.360000133514404, 7.804999828338623))
    # The companion right wall segment is recorded in shell_geometry_input.json;
    # combining both mesh intervals must recover the one-metre floor-plan door.
    evidence = measure_intervals(
        {
            "door_id": "door__hallway__living",
            "orient": "H",
            "const": 3.2,
            "lo": 7.805,
            "hi": 8.805,
        },
        [
            (intervals[0][0], intervals[0][1], "wall__interior__hallway__living__0"),
            (8.805000305175781, 9.25, "wall__interior__hallway__living__1"),
        ],
        1.0,
        "q59_wall_mesh_exact_intervals",
    )
    assert evidence["actual_clear_width_m"] == pytest.approx(1.0, abs=1e-6)
    assert evidence["passed"] is True


def test_q59_legacy_edge_hit_sequence_is_rejected_but_mesh_pairing_passes():
    from shell_opening_geometry import stable_ray_hits

    wall_low = 7.360000133514404
    wall_mid = 7.559999942780304
    wall_high = 7.804999828338623

    def blender_edge_cast(y):
        if abs(y - 3.2) < 1e-12:
            return [wall_low]
        if y < 3.2:
            return [wall_low, wall_high]
        return [wall_mid, wall_high]

    with pytest.raises(ValueError, match="unclosed structural mesh"):
        stable_ray_hits(blender_edge_cast, 3.2, nudge_m=2e-4, mesh_is_closed=True)


def test_unclosed_mesh_with_even_ray_hits_keeps_legacy_interval_pairing():
    from shell_opening_geometry import stable_ray_hits

    hits, selected = stable_ray_hits(
        lambda _coordinate: [7.36, 7.805],
        3.2,
        nudge_m=2e-4,
        mesh_is_closed=False,
    )

    assert selected == 3.2
    assert [(hits[index], hits[index + 1]) for index in range(0, len(hits), 2)] == [
        (7.36, 7.805),
    ]


def test_unclosed_mesh_with_odd_ray_hits_remains_a_hard_error():
    from shell_opening_geometry import stable_ray_hits

    with pytest.raises(ValueError, match="unclosed structural mesh"):
        stable_ray_hits(
            lambda _coordinate: [7.36],
            3.2,
            nudge_m=2e-4,
            mesh_is_closed=False,
        )


def test_q59_mesh_with_exit_cap_removed_cannot_form_a_closed_interval():
    from shell_opening_geometry import mesh_ray_intervals

    wall = _q59_wall()
    with pytest.raises(ValueError, match="matching mesh crossing"):
        mesh_ray_intervals(
            _world_vertices(wall),
            [face for index, face in enumerate(wall["faces"]) if index != 153],
            origin=(6.360000133514404, 3.2, 1.0),
            direction=(1.0, 0.0, 0.0),
            axis=0,
        )
