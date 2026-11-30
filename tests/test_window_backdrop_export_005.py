"""Task 005: presentation-only window backdrops stay out of physical geometry."""
import ast
from pathlib import Path

import pytest

from engine.source.packages.sim2real.geometry.collision_policy import (
    classify_collision_mesh,
)


ROOT = (Path(__file__).resolve().parents[1] / 'src')
EXPORTER = ROOT / "engine/source/packages/sim2real/geometry/export_meshes.py"


def _box(name, low, high, entity_id=None):
    vertices = [[x, y, z] for z in (low[2], high[2])
                for y in (low[1], high[1]) for x in (low[0], high[0])]
    triangles = [[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6],
                 [0, 1, 4], [1, 5, 4], [2, 6, 3], [3, 6, 7],
                 [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]]
    return dict(name=name, entity_id=entity_id, vertices=vertices, triangles=triangles)


def _entity(identifier, low, high):
    return dict(entity_id=identifier, room_id="room", role="prop",
                center_xy_m=[(low[i] + high[i]) / 2 for i in (0, 1)], yaw_deg=0.,
                base_z_m=low[2], dimensions_m=[high[i] - low[i] for i in range(3)],
                world_bbox_m=[list(low), list(high)],
                visual_footprint_polygon_xy_m=[[low[0], low[1]], [high[0], low[1]],
                                               [high[0], high[1]], [low[0], high[1]]])


def _backdrop(name="pmp20_window_backdrop_0"):
    return dict(name=name, entity_id=None,
                vertices=[[2., -1., 1.], [2., 1., 1.], [2., 1., 2.], [2., -1., 2.]],
                triangles=[[0, 1, 2], [0, 2, 3]])


def test_delivery_visual_only_is_excluded_with_a_typed_reason():
    decision = classify_collision_mesh("pmp20_window_backdrop_0", None,
                                      delivery_visual_only=True)
    assert decision["include_in_physical_collision"] is False
    assert decision["reason"] == "delivery_visual_only_presentation_backdrop"


def test_door_swing_and_reserved_name_validation_are_unchanged():
    decision = classify_collision_mesh("door_swing_keepout__portal", "door_swing_keepout_v9")
    assert decision["include_in_physical_collision"] is False
    assert decision["reason"] == "authored_planning_only_door_swing_region"
    with pytest.raises(ValueError, match="Reserved planning keepout name"):
        classify_collision_mesh("door_swing_keepout__portal", "mesh",
                                delivery_visual_only=True)


def test_exporter_passes_delivery_visual_only_and_keeps_excluded_manifest_path():
    tree = ast.parse(EXPORTER.read_text())
    calls = [node for node in ast.walk(tree)
             if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name)
             and node.func.id == "classify_collision_mesh"]
    assert len(calls) == 1
    keywords = {keyword.arg: ast.unparse(keyword.value) for keyword in calls[0].keywords}
    assert keywords["delivery_visual_only"] == "bool(obj.get('delivery_visual_only'))"
    assert "excluded.append(decision)" in EXPORTER.read_text()


def test_audit_passes_without_backdrop_and_pending_when_backdrop_is_shell():
    geometry = pytest.importorskip("engine.geometry_validation")
    try:
        geometry.solid_backend()
    except ImportError:
        pytest.skip("compatible manifold3d runtime is unavailable")

    floor = _box("floor", [-5., -5., -.2], [5., 5., 0.])
    prop = _box("prop", [0., 0., 0.], [1., 1., 1.], "prop")
    manifest = dict(entities=[_entity("prop", [0., 0., 0.], [1., 1., 1.])])
    payload = dict(world_vertices=True, meshes=[floor, prop])
    passed = geometry.audit_meshes(manifest, payload, {})
    assert passed["geometry_passed"] is True, passed
    # A retained backdrop has no entity_id, so audit_meshes treats its open
    # photo plane as a physical shell and keeps the geometry gate pending.
    payload["meshes"].append(_backdrop())
    pending = geometry.audit_meshes(manifest, payload, {})
    assert pending["geometry_passed"] is False, pending
    assert "non_solid_mesh:pmp20_window_backdrop_0" in pending["pending_fields"]
