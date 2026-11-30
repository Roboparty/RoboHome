"""Blender regression test for the s16 coplanar partition-edge ray."""

import importlib.util
from pathlib import Path
import sys
import unittest


CODE = Path(__file__).resolve().parents[1] / "source/scripts/internal/scene_generation"
sys.path.insert(0, str(CODE))


@unittest.skipUnless(importlib.util.find_spec("bpy"), "Run inside Blender for actual mesh tests")
class ShellOpeningGeometryBlenderTests(unittest.TestCase):
    def setUp(self):
        import bpy

        self.bpy = bpy
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.object.delete(use_global=False)

    def cube(self, name, low, high):
        self.bpy.ops.mesh.primitive_cube_add(
            size=1,
            location=[(a + b) / 2 for a, b in zip(low, high)],
        )
        obj = self.bpy.context.object
        obj.name = name
        obj.dimensions = [b - a for a, b in zip(low, high)]
        self.bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        return obj

    def test_hallway_guest_ray_on_material_partition_edge_passes(self):
        import bmesh
        from mathutils import Vector
        from shell_opening_geometry import measure_blender_opening

        target = self.cube(
            "wall__interior__hallway__bath__0",
            (6.160000324249268, 4.759999752044678, 0.0),
            (6.360000133514404, 6.940000057220459, 3.0),
        )
        # Match the room-wall material partition at guest.bounds_m.x1=6.31.
        mesh = bmesh.new()
        mesh.from_mesh(target.data)
        bmesh.ops.bisect_plane(
            mesh,
            geom=list(mesh.verts) + list(mesh.edges) + list(mesh.faces),
            dist=1e-6,
            plane_co=Vector((6.31, 0, 0)),
            plane_no=Vector((1, 0, 0)),
            clear_inner=False,
            clear_outer=False,
        )
        mesh.to_mesh(target.data)
        mesh.free()
        self.cube(
            "wall__interior__hallway__guest__0",
            (6.210000038146973, 3.549999952316284, 0.0),
            (6.409999847412109, 3.754999876022339, 3.0),
        )
        self.cube(
            "wall__interior__hallway__guest__1",
            (6.210000038146973, 4.755000114440918, 0.0),
            (6.409999847412109, 4.960000038146973, 3.0),
        )
        self.bpy.context.view_layer.update()

        record = measure_blender_opening(
            self.bpy,
            dict(orient="V", const=6.31, lo=3.755, hi=4.755, height=2.4),
            0.2,
        )

        self.assertTrue(record["passed"], record)
        self.assertAlmostEqual(record["actual_clear_width_m"], 1.0, places=6)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
