import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch
import unittest


MODULE_PATH = Path(__file__).resolve().parents[2] / "floor_slab.py"
SPEC = importlib.util.spec_from_file_location("floor_slab", MODULE_PATH)
floor_slab = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(floor_slab)


def plan_for_rooms(adjacencies=()):
    return {
        "rooms": [
            {"room_id": "left", "room_type": "living_room", "bounds_m": [0.0, 0.0, 2.0, 2.0]},
            {"room_id": "right", "room_type": "bedroom", "bounds_m": [2.2, 0.0, 4.0, 2.0]},
        ],
        "topology_adjacencies": list(adjacencies),
    }


def adjacency(interval=(0.0, 2.0)):
    return {
        "room_ids": ["left", "right"],
        "wall_orientation": "V",
        "wall_line_m": 2.1,
        "overlap_interval_m": list(interval),
    }


class Point:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __getitem__(self, index):
        return (self.x, self.y, self.z)[index]

    def __iter__(self):
        return iter((self.x, self.y, self.z))


class IdentityMatrix:
    def __matmul__(self, point):
        return point


class FakePolygon:
    def __init__(self, vertices, coordinates):
        self.vertices = tuple(vertices)
        a, b, c = (coordinates[index] for index in vertices[:3])
        ab = [b[i] - a[i] for i in range(3)]
        ac = [c[i] - a[i] for i in range(3)]
        normal = (ab[1]*ac[2]-ab[2]*ac[1], ab[2]*ac[0]-ab[0]*ac[2],
                  ab[0]*ac[1]-ab[1]*ac[0])
        length = sum(value*value for value in normal) ** .5
        self.normal = Point(*(value/length for value in normal))
        self.material_index = 0


class FakeMesh:
    def __init__(self, name):
        self.name = name
        self.materials = []
        self.vertices = []
        self.polygons = []

    def from_pydata(self, vertices, _edges, faces):
        self.vertices = [SimpleNamespace(co=Point(*vertex)) for vertex in vertices]
        coordinates = [vertex.co for vertex in self.vertices]
        self.polygons = [FakePolygon(face, coordinates) for face in faces]

    def update(self):
        pass


class FakeObject(dict):
    def __init__(self, name, mesh):
        super().__init__()
        self.name, self.type, self.data = name, "MESH", mesh
        self.matrix_world = IdentityMatrix()
        self.material_slots = [SimpleNamespace(material=material) for material in mesh.materials]


class FloorSlabCompilerTests(unittest.TestCase):
    def areas_by_room(self, compiled):
        areas = {room_id: 0.0 for room_id in compiled["room_ids"]}
        for _, _, x0, y0, x1, y1, room_id in compiled["cells"]:
            areas[room_id] += (x1 - x0) * (y1 - y0)
        return areas

    def test_shared_gap_is_filled_to_centerline_and_assigned_without_overlap(self):
        compiled = floor_slab.compile_floor_cells(plan_for_rooms([adjacency()]))
        areas = self.areas_by_room(compiled)
        self.assertAlmostEqual(areas["left"], 4.2)
        self.assertAlmostEqual(areas["right"], 3.8)
        self.assertAlmostEqual(sum(areas.values()), 8.0)
        for _, _, x0, _, x1, _, room_id in compiled["cells"]:
            if x0 >= 2.0 and x1 <= 2.1:
                self.assertEqual(room_id, "left")
            if x0 >= 2.1 and x1 <= 2.2:
                self.assertEqual(room_id, "right")

    def test_only_declared_overlap_interval_is_extended(self):
        compiled = floor_slab.compile_floor_cells(plan_for_rooms([adjacency((0.5, 1.5))]))
        areas = self.areas_by_room(compiled)
        self.assertAlmostEqual(sum(areas.values()), 7.8)
        gap_cells = [cell for cell in compiled["cells"] if cell[2] >= 2.0 and cell[4] <= 2.2]
        self.assertTrue(gap_cells)
        self.assertTrue(all(cell[3] >= 0.5 and cell[5] <= 1.5 for cell in gap_cells))

    def test_unrelated_room_gap_is_not_filled(self):
        plan = plan_for_rooms()
        plan["rooms"].append({"room_id": "upper", "room_type": "living_room",
                              "bounds_m": [0.0, 2.0, 4.0, 4.0]})
        compiled = floor_slab.compile_floor_cells(plan)
        self.assertAlmostEqual(sum(self.areas_by_room(compiled).values()), 15.6)
        self.assertFalse(any(cell[2] >= 2.0 and cell[4] <= 2.2
                             and cell[3] < 2.0 and cell[5] > 0.0 for cell in compiled["cells"]))

    def test_disconnected_room_floor_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "disconnected"):
            floor_slab.compile_floor_cells(plan_for_rooms())

    def test_overlapping_wall_footprints_are_split_at_centerline(self):
        plan = plan_for_rooms()
        plan["rooms"][1]["bounds_m"] = [1.8, 0.0, 4.0, 2.0]
        plan["topology_adjacencies"] = [adjacency()]
        compiled = floor_slab.compile_floor_cells(plan)
        areas = self.areas_by_room(compiled)
        self.assertAlmostEqual(areas["left"], 4.2)
        self.assertAlmostEqual(areas["right"], 3.8)

    def test_overlapping_unrelated_room_footprints_fail_closed(self):
        plan = plan_for_rooms()
        plan["rooms"][1]["bounds_m"] = [1.8, 0.0, 4.0, 2.0]
        with self.assertRaisesRegex(ValueError, "overlap"):
            floor_slab.compile_floor_cells(plan)

    def test_adjacency_must_match_room_geometry(self):
        with self.assertRaisesRegex(ValueError, "overlap"):
            floor_slab.compile_floor_cells(plan_for_rooms([adjacency((0.0, 2.1))]))
        invalid = adjacency()
        invalid["wall_line_m"] = 0.5
        with self.assertRaisesRegex(ValueError, "centerline"):
            floor_slab.compile_floor_cells(plan_for_rooms([invalid]))

    def test_created_mesh_passes_saved_geometry_and_manifold_audit(self):
        mesh = FakeMesh("mesh")
        objects = {}
        class ObjectFactory:
            def new(self, name, data):
                obj = FakeObject(name, data)
                objects[name] = obj
                return obj
            def get(self, name):
                return objects.get(name)
        bpy = SimpleNamespace(
            data=SimpleNamespace(meshes=SimpleNamespace(new=lambda name: mesh),
                                 objects=ObjectFactory(),
                                 collections={"01_Floors":SimpleNamespace(objects=SimpleNamespace(link=lambda _obj:None))}))
        class FakeBMesh:
            def new(self):
                class MeshAdapter:
                    def from_mesh(self, value):
                        self.mesh = value
                        self.faces = value.polygons
                    def to_mesh(self, value):
                        value.polygons = self.faces
                    def free(self):
                        pass
                return MeshAdapter()
        fake_bmesh = SimpleNamespace(new=FakeBMesh().new,
                                     ops=SimpleNamespace(recalc_face_normals=lambda _bm, **_kwargs:None))
        with patch.dict(sys.modules, {"bmesh": fake_bmesh}):
            floor_slab.create_floor_slab(bpy, plan_for_rooms([adjacency()]), lambda _kind:"material")
            audit = floor_slab.audit_floor_slab(bpy, plan_for_rooms([adjacency()]))
        self.assertTrue(audit["passed"])
        self.assertEqual(audit["room_ids"], ["left", "right"])


if __name__ == "__main__":
    unittest.main()
