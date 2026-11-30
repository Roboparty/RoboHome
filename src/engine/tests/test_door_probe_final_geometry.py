"""Final door readback and five collisions measured in frozen furnished houses."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / 'source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(CODE), str(CODE.parent), str(ROOT / 'tests')]


class SavedDoorCollisionRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The two furnished houses are RPLAN-derived and are not distributed.
        source = ROOT / 'tests/fixtures/door_furnished_v2_3_regression.json'
        if not source.is_file():
            raise unittest.SkipTest('RPLAN-derived fixture is not distributed: ' + source.name)
        cls.fixture = json.loads(source.read_text())

    def errors(self, row, pose=None):
        from joint_layout import placement_errors
        return placement_errors(copy.deepcopy(pose or row['pose']), {},
                                copy.deepcopy(self.fixture['plans'][row['case']]), [])

    def is_motion_error(self, error, door_id):
        return error.get('reason') == 'actual_door_motion_volume' and error.get('opening_id') == door_id

    def test_five_actual_colliding_door_body_pairs_are_rejected(self):
        self.assertEqual(len(self.fixture['records']), 5)
        for row in self.fixture['records']:
            with self.subTest(case=row['case'], door=row['door_id']):
                errors = self.errors(row)
                self.assertTrue(any(self.is_motion_error(e, row['door_id']) for e in errors), errors)

    def test_actual_saved_furniture_bounds_match_solver_footprints(self):
        from joint_layout import bounds
        for row in self.fixture['records']:
            with self.subTest(case=row['case'], door=row['door_id']):
                low, high = row['actual_saved_body_bbox_m']
                box = bounds(row['pose'])
                for actual, expected in zip(box, low[:2] + high[:2]):
                    self.assertAlmostEqual(actual, expected, delta=1e-6)
                self.assertAlmostEqual(row['pose']['base_z_m'], low[2], delta=1e-6)
                self.assertAlmostEqual(row['pose']['base_z_m'] + row['pose']['dimensions_m'][2], high[2], delta=1e-6)

    def test_sub_five_mm_vertical_penetration_is_rejected(self):
        row = self.fixture['records'][0]
        pose = copy.deepcopy(row['pose'])
        pose['base_z_m'] = .006
        pose['dimensions_m'][2] = .002
        self.assertTrue(any(self.is_motion_error(e, row['door_id']) for e in self.errors(row, pose)))

    def test_vertical_separation_does_not_create_motion_collision(self):
        for row in self.fixture['records']:
            for base in (-2., 3.):
                with self.subTest(case=row['case'], door=row['door_id'], base=base):
                    pose = copy.deepcopy(row['pose'])
                    pose['base_z_m'] = base
                    pose['dimensions_m'][2] = .001
                    self.assertFalse(any(self.is_motion_error(e, row['door_id']) for e in self.errors(row, pose)))


@unittest.skipUnless(importlib.util.find_spec('bpy'), 'Run inside Blender for saved mesh readback')
class FinalDoorProbeBlenderTests(unittest.TestCase):
    def test_static_leaf_and_swept_geometry_share_final_preparation(self):
        import bpy
        import probe_shell_geometry
        from test_door_installation_blender import DoorInstallationTests
        fixture = DoorInstallationTests()
        fixture.setUp()
        plan, leaf, _, _, _ = fixture.fixture()
        plan['windows'] = []
        bpy.context.view_layer.update()

        def box(obj):
            points = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
            return [[min(p[i] for p in points) for i in range(3)],
                    [max(p[i] for p in points) for i in range(3)]]

        original_leaf_box = box(leaf)
        with tempfile.TemporaryDirectory(prefix='door_probe_final_') as tmp:
            scene = Path(tmp)
            blend = scene / 'fixture.blend'
            manifest = scene / 'composition_manifest.runtime.json'
            manifest.write_text(json.dumps(dict(scene_id='fixture', floor_plan=plan, entities=[])))
            bpy.ops.wm.save_as_mainfile(filepath=str(blend))
            before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (blend, manifest)}
            output = scene / 'probe.json'
            with patch.object(sys, 'argv', ['probe', '--', '--source-scene', str(scene), '--out', str(output)]), \
                    patch.dict(os.environ, {'RHG_DOOR_DESIGN_POLICY': 'follow_home_v1'}):
                probe_shell_geometry.main()
            result = json.loads(output.read_text())
            measured = next(v for v in result['door_swing_keepouts'] if v['object_name'] == 'door_leaf__fixture')
            actual_leaf = bpy.data.objects['door_leaf__fixture']
            self.assertNotEqual(box(actual_leaf), original_leaf_box)
            self.assertEqual(measured['bbox_m'], box(actual_leaf))
            details = {o.name for o in bpy.context.scene.objects
                       if o.get('derived_from_door_leaf') == actual_leaf.name}
            self.assertTrue(details)
            self.assertEqual(len(result['door_motion_volumes']), 18)
            for volume in result['door_motion_volumes']:
                self.assertTrue(details <= set(volume['collision_objects']))
            frames=result['door_frame_bounds']
            self.assertEqual(len(frames),3)
            self.assertEqual({f['frame_role'] for f in frames},{'hinge_jamb','strike_jamb','head'})
            for frame in frames:
                self.assertEqual(frame['bbox_m'],box(bpy.data.objects[frame['object_name']]))
                self.assertEqual(frame['portal_id'],'fixture')
            self.assertTrue(result['source_unchanged'])
            self.assertEqual(before, {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (blend, manifest)})


if __name__ == '__main__':
    unittest.main(argv=[__file__])
