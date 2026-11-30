"""[claude] C14 unit checks (native helpers are imported from the engine tree)."""
import inspect, sys, unittest
from pathlib import Path
sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'))


class C14(unittest.TestCase):
    def test_static_reasons(self):
        src = ((Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets/joint_layout.py').read_text()
        ns = {}
        start = src.index('STATIC_POSE_REASONS='); end = src.index('def parent_id_of(entity):')
        exec(src[start:end], ns)
        f = ns['static_pose_reason']
        for r in ('retained_window', 'opening', 'actual_authored_door_swing_keepout', 'actual_door_motion_volume',
                  'native_furniture_outside_room', 'door_frame_clearance'):
            self.assertTrue(f(r), r)
        for r in ('furniture_collision', 'functional_access', 'existing_functional_access', 'entity_relation',
                  'floor_cover_partially_under_feet', None):
            self.assertFalse(f(r), r)
        key = ns['static_pose_key']
        pose = dict(center_xy_m=[1.00001, 2.0], yaw_deg=450, base_z_m=0, dimensions_m=[1, 2, 3], wall_anchor='N')
        self.assertEqual(key('e', dict(asset_id='a'), pose), key('e', dict(asset_id='a'), dict(pose, center_xy_m=[1.0, 2.0], yaw_deg=90)))
        self.assertNotEqual(key('e', dict(asset_id='a'), pose), key('e', dict(asset_id='b'), pose))

    def test_flags(self):
        import task_scene_setup
        src = inspect.getsource(task_scene_setup)
        self.assertIn('static_pose_memo=True', src); self.assertIn('bedside_after_bed=True', src); self.assertIn('dead_pair_limit=20', src)


if __name__ == '__main__':
    unittest.main()
