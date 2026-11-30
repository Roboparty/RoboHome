"""Regression tests for saved-shell opening ray selection."""

from pathlib import Path
import sys

import pytest


CODE = Path(__file__).resolve().parents[1] / "source/scripts/internal/scene_generation"
sys.path.insert(0, str(CODE))


def test_boundary_ray_is_recovered_from_consistent_neighbouring_samples():
    """The s16 wall is closed, but its partition edge is exactly x=6.31."""
    from shell_opening_geometry import stable_ray_hits

    wall_low_x = 6.160000324249268
    wall_high_x = 6.360000133514404
    wall_low_y = 4.759999752044678
    wall_high_y = 6.940000057220459
    partition_x = 6.31
    calls = []

    def cast(x):
        calls.append(x)
        if abs(x - partition_x) < 1e-12:
            # Blender can return one cap hit when the ray runs through the
            # coplanar material-partition edge at the guest-room boundary.
            return [wall_low_y]
        if wall_low_x < x < wall_high_x:
            return [wall_low_y, wall_high_y]
        return []

    hits, selected = stable_ray_hits(cast, partition_x, nudge_m=0.0002, mesh_is_closed=True)

    assert hits == [wall_low_y, wall_high_y]
    assert selected in (partition_x - 0.0002, partition_x + 0.0002)
    assert calls == [partition_x, partition_x - 0.0002, partition_x + 0.0002]


def test_boundary_ray_remains_an_error_when_neighbours_are_also_open():
    from shell_opening_geometry import stable_ray_hits

    with pytest.raises(ValueError, match="unclosed structural mesh"):
        stable_ray_hits(lambda _x: [4.759999752044678], 6.31, nudge_m=0.0002, mesh_is_closed=True)


def test_boundary_recovery_requires_a_closed_mesh_certificate():
    from shell_opening_geometry import stable_ray_hits

    def cast(x):
        return [4.759999752044678] if abs(x - 6.31) < 1e-12 else [4.759999752044678, 6.940000057220459]

    with pytest.raises(ValueError, match="unclosed structural mesh"):
        stable_ray_hits(cast, 6.31, nudge_m=0.0002, mesh_is_closed=False)
