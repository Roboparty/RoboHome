"""Blender-only task 028 regression using the exported q59 wall mesh."""

import json
from pathlib import Path
import sys

import bpy


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine/source/scripts/internal/scene_generation"))


def test_q59_exported_closed_wall_uses_exact_mesh_intervals_in_blender():
    from shell_opening_geometry import measure_blender_opening

    record = json.loads(
        (ROOT.parent / "evidence/q59/wall_q59.json").read_text()
    )["wall__interior__hallway__living__0"]
    mesh = bpy.data.meshes.new("task028_q59_wall_mesh")
    mesh.from_pydata(record["vertices"], [], record["faces"])
    mesh.update()
    obj = bpy.data.objects.new("wall__interior__hallway__living__0", mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = (7.582499980926514, 3.200000047683716, 1.5)

    right_mesh = bpy.data.meshes.new("task028_q59_right_wall_mesh")
    right_mesh.from_pydata(
        [
            (8.805000305175781, 3.1000001430511475, 0.0),
            (9.25, 3.1000001430511475, 0.0),
            (9.25, 3.299999952316284, 0.0),
            (8.805000305175781, 3.299999952316284, 0.0),
            (8.805000305175781, 3.1000001430511475, 3.0),
            (9.25, 3.1000001430511475, 3.0),
            (9.25, 3.299999952316284, 3.0),
            (8.805000305175781, 3.299999952316284, 3.0),
        ],
        [],
        [
            (0, 1, 2, 3),
            (4, 7, 6, 5),
            (0, 4, 5, 1),
            (1, 5, 6, 2),
            (2, 6, 7, 3),
            (4, 0, 3, 7),
        ],
    )
    right_mesh.update()
    right_obj = bpy.data.objects.new("wall__interior__hallway__living__1", right_mesh)
    bpy.context.scene.collection.objects.link(right_obj)

    try:
        opening = {
            "door_id": "door__hallway__living",
            "orient": "H",
            "const": 3.2,
            "lo": 7.805,
            "hi": 8.805,
            "height": 2.4,
        }
        result = measure_blender_opening(bpy, opening, 0.2)
        assert result["passed"] is True, result
        assert abs(result["actual_clear_width_m"] - 1.0) <= 1e-6, result
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.objects.remove(right_obj, do_unlink=True)
        bpy.data.meshes.remove(right_mesh)


if __name__ == "__main__":
    test_q59_exported_closed_wall_uses_exact_mesh_intervals_in_blender()
