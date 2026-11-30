import ast
import importlib.util
import copy
import json
import struct
from itertools import product
from pathlib import Path
from types import SimpleNamespace
import unittest
from tempfile import TemporaryDirectory


HELPERS = Path(__file__).resolve().parents[2]


class Translation:
    def __init__(self, offset=(0, 0, 0)):
        self.offset = offset

    def __matmul__(self, point):
        return tuple(a + b for a, b in zip(point, self.offset))


class Mesh(dict):
    def __init__(self, name, bounds, top=0, thickness=.032, offset=(0, 0, 0)):
        super().__init__()
        self.name, self.type = name, 'MESH'
        self.matrix_world = Translation(offset)
        self.data = SimpleNamespace(vertices=[SimpleNamespace(co=p) for p in product(
            (bounds[0], bounds[2]), (bounds[1], bounds[3]), (top - thickness, top))], materials=['floor_material'])
        self.hide_render = False


class PortalFloorSupportTests(unittest.TestCase):
    def setUp(self):
        path = HELPERS / 'portal_floor_support.py'
        self.assertTrue(path.is_file(), 'Measured portal floor support implementation is missing')
        spec = importlib.util.spec_from_file_location('portal_floor_under_test', path)
        self.helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.helper)
        self.objects = {'floor__a': Mesh('floor__a', [0, 0, 1, 2]),
                        'floor__b': Mesh('floor__b', [1.3, 0, 3, 2])}
        self.created = []
        self.bpy = SimpleNamespace(data=SimpleNamespace(objects=self.objects),
                                   context=SimpleNamespace(view_layer=SimpleNamespace(update=lambda: None)))
        self.portal = dict(portal_id='a_b', kind='door', room_ids=['a', 'b'],
                           opening_segment_xy_m=[[1.15, .3], [1.15, 1.3]], clear_width_m=1.)
        self.manifest = dict(floor_plan={'rooms': [{'room_id': 'a'}, {'room_id': 'b'}]},
                             metric_layout_contract={'portals': [self.portal]})

    def cube(self, name, center, dimensions, material, collection, custom):
        self.created.append(name)
        x, y, z = center
        dx, dy, dz = dimensions
        obj = Mesh(name, [x-dx/2, y-dy/2, x+dx/2, y+dy/2], z+dz/2, dz)
        obj.update(custom)
        self.objects[name] = obj
        return obj

    def apply(self):
        return self.helper.apply_portal_floor_support(self.bpy, self.manifest, self.cube)

    def test_internal_door_bridges_only_the_declared_width(self):
        records = self.apply()
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record['name'], 'floor__portal_bridge__a_b')
        self.assertEqual(record['bounds_xy_m'], [.98, .3, 1.32, 1.3])
        self.assertEqual(record['thickness_m'], .032)
        self.assertEqual(record['overlap_with_each_room_m'], .02)
        self.assertEqual(record['room_ids'], ['a', 'b'])
        self.assertEqual(record['geometry_source'], 'actual_room_floor_mesh_vertices_world')
        self.assertTrue(record['collision_enabled'])

    def test_actual_transformed_meshes_override_authored_room_bounds(self):
        self.objects['floor__b'] = Mesh('floor__b', [0, 0, 1.7, 2], offset=(1.3, 0, .0008))
        self.manifest['floor_plan']['rooms'][1]['bounds_m'] = [100, 100, 200, 200]
        record = self.apply()[0]
        self.assertEqual(record['bounds_xy_m'], [.98, .3, 1.32, 1.3])
        self.assertAlmostEqual(record['top_z_m'], .0004)
        self.assertEqual(record['room_floor_measurements']['b']['top_z_m'], .0008)

    def test_horizontal_open_passage_is_supported(self):
        self.objects['floor__a'] = Mesh('floor__a', [0, 0, 2, 1])
        self.objects['floor__b'] = Mesh('floor__b', [0, 1.3, 2, 3])
        self.portal.update(kind='open_passage', opening_segment_xy_m=[[.3, 1.15], [1.3, 1.15]])
        self.assertEqual(self.apply()[0]['bounds_xy_m'], [.3, .98, 1.3, 1.32])

    def test_exterior_opening_creates_no_support(self):
        self.portal.clear()
        self.portal.update(room_ids=['a'], kind='door')
        self.assertEqual(self.apply(), [])

    def test_no_declared_portal_cannot_fill_a_room_gap(self):
        self.manifest['metric_layout_contract']['portals'] = []
        self.assertEqual(self.apply(), [])
        self.assertEqual(self.created, [])

    def test_touching_room_slabs_create_no_bridge(self):
        self.objects['floor__b'] = Mesh('floor__b', [1, 0, 3, 2])
        self.assertEqual(self.apply(), [])

    def test_invalid_gap_height_width_and_outside_segment_are_rejected(self):
        variants = [([1.601, 0, 3, 2], 0, None),
                    ([1.3, 0, 3, 2], .0011, None),
                    ([1.3, 0, 3, 2], 0, [[1.15, -.2], [1.15, .8]]),
                    ([1.3, 0, 3, 2], 0, [[1.15, .3], [1.15, 1.5]])]
        for bounds, height, segment in variants:
            with self.subTest(bounds=bounds, height=height, segment=segment):
                self.objects['floor__b'] = Mesh('floor__b', bounds, height)
                self.portal['opening_segment_xy_m'] = segment or [[1.15, .3], [1.15, 1.3]]
                with self.assertRaises(ValueError):
                    self.apply()
                self.assertEqual(self.created, [])

    def test_gap_and_height_limits_are_inclusive(self):
        self.objects['floor__b'] = Mesh('floor__b', [1.6, 0, 3, 2], .001)
        self.assertAlmostEqual(self.apply()[0]['top_z_m'], .0005)

    def test_missing_actual_floor_fails(self):
        del self.objects['floor__b']
        with self.assertRaisesRegex(ValueError, 'actual room floor'):
            self.apply()

    def test_second_call_verifies_existing_bridge_without_duplicate_meshes(self):
        original = copy.deepcopy(self.apply())
        self.assertEqual(self.apply(), original)
        self.assertEqual(self.created, ['floor__portal_bridge__a_b'])
        self.objects['floor__portal_bridge__a_b'].data.vertices[0].co = (-20, 0, 0)
        with self.assertRaisesRegex(ValueError, 'bridge geometry'):
            self.apply()

    def test_new_bridge_is_measured_before_claiming_support(self):
        def wrong_cube(*args):
            obj = self.cube(*args)
            obj.matrix_world = Translation((.1, 0, 0))
            return obj
        with self.assertRaisesRegex(ValueError, 'bridge geometry'):
            self.helper.apply_portal_floor_support(self.bpy, self.manifest, wrong_cube)

    def test_blender_float32_world_coordinate_roundoff_is_accepted(self):
        self.objects['floor__a'] = Mesh('floor__a', [75, 0, 76, 2])
        self.objects['floor__b'] = Mesh('floor__b', [76.3, 0, 78, 2])
        self.portal['opening_segment_xy_m'] = [[76.15, .3], [76.15, 1.3]]
        def float32_cube(*args):
            obj = self.cube(*args)
            for vertex in obj.data.vertices:
                vertex.co = tuple(struct.unpack('f', struct.pack('f', value))[0] for value in vertex.co)
            return obj
        try:
            records = self.helper.apply_portal_floor_support(self.bpy, self.manifest, float32_cube)
        except ValueError as error:
            self.fail('Blender float32 coordinate roundoff must preserve valid support: ' + str(error))
        self.assertEqual(len(records), 1)

    def test_readback_evidence_contains_actual_bridge_mesh_dimensions(self):
        record = self.apply()[0]
        self.assertIn('bridge_mesh_measurement', record)
        for actual, expected in zip(record['bridge_mesh_measurement']['bounds_xy_m'], record['bounds_xy_m']):
            self.assertAlmostEqual(actual, expected)
        self.assertAlmostEqual(record['bridge_mesh_measurement']['thickness_m'], .032)

    def test_both_manifest_evidence_records_match_without_changing_task_acceptance(self):
        supports = self.apply()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('composition_manifest.runtime.json', 'SceneManifest.v16.json'):
                (root / name).write_text(json.dumps({'scene_id': 'new-scene', 'whole_task_acceptance': False}))
            self.helper.write_shell_evidence(root, supports)
            for name in ('composition_manifest.runtime.json', 'SceneManifest.v16.json'):
                result = json.loads((root / name).read_text())
                self.assertEqual(result['portal_floor_support'], supports)
                self.assertIs(result['whole_task_acceptance'], False)

    def test_existing_bridge_inherits_new_room_finish_without_changing_floors(self):
        self.apply()
        points = [v.co for v in self.objects['floor__a'].data.vertices]
        self.objects['floor__a'].data.materials[:] = ['selected_floor_pbr']
        self.apply()
        self.assertEqual(self.objects['floor__portal_bridge__a_b'].data.materials, ['selected_floor_pbr'])
        self.assertEqual([v.co for v in self.objects['floor__a'].data.vertices], points)


class PortalFloorIntegrationTests(unittest.TestCase):
    def test_shell_build_creates_continuous_floor_slab_before_saving(self):
        tree = ast.parse((HELPERS / 'build_native_shell_blender_v16_1g.py').read_text())
        build = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'build_one')
        calls = [ast.unparse(node.func) for node in ast.walk(build) if isinstance(node, ast.Call)]
        self.assertIn('create_floor_slab', calls,
                      'The formal shell build must create a single room-partitioned floor slab')
        self.assertNotIn('add_floor_v8', calls,
                         'The formal shell build must not create one independent floor per room')

    def test_assembly_audits_continuous_floor_before_freezing_shell_identities(self):
        tree = ast.parse((HELPERS / 'real_assets/blender_replace_render.py').read_text())
        run = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'run')
        applies = [node.lineno for node in ast.walk(run) if isinstance(node, ast.Call)
                   and ast.unparse(node.func) == 'timing.call'
                   and len(node.args) > 1 and isinstance(node.args[1], ast.Name)
                   and node.args[1].id == 'audit_floor_slab']
        shell = next(node.lineno for node in run.body if isinstance(node, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == 'shell_names' for target in node.targets))
        self.assertTrue(applies, 'Formal assembly must audit the continuous floor slab')
        self.assertLess(min(applies), shell)


if __name__ == '__main__':
    unittest.main()
