"""Joint orientation must survive an off-axis leaf mass/geometry centroid."""
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

CODE = Path(__file__).resolve().parents[1] / 'source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(CODE))
from door_joint_pose import read_joint_pose


class Matrix(list):
    translation = [1., 2., 0.]


class Object(dict):
    pass


class DoorJointPoseTests(unittest.TestCase):
    def fixture(self):
        rig = Object(joint_type='revolute', joint_axis='Z', closed_yaw_deg=0.,
                     opening_sign=1, lower_limit_deg=0., upper_limit_deg=90.)
        rig.matrix_world = Matrix([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])
        leaf = Object(hinge_xy_m=[1., 2.])
        leaf.parent = rig
        # No mesh/centroid is available; it must not be needed to read a joint.
        bpy = SimpleNamespace(data=SimpleNamespace(objects={
            'door_hinge_joint__test': rig, 'door_leaf__test': leaf}))
        return bpy, rig, leaf

    def test_read_actual_rig_basis_without_using_leaf_centroid(self):
        bpy, _, _ = self.fixture()
        result = read_joint_pose(bpy, dict(door_id='test'))
        self.assertEqual(result['authored_opening_deg'], 90.)
        self.assertEqual(result['hinge_xyz_m'], [1., 2., 0.])

    def test_reject_mismatched_leaf_pivot(self):
        bpy, _, leaf = self.fixture()
        leaf['hinge_xy_m'] = [1.01, 2.]
        with self.assertRaises(ValueError):
            read_joint_pose(bpy, dict(door_id='test'))

    def test_reject_unreliable_axis_or_out_of_range_joint(self):
        bpy, rig, _ = self.fixture()
        rig['joint_axis'] = 'X'
        with self.assertRaises(ValueError):
            read_joint_pose(bpy, dict(door_id='test'))
        rig['joint_axis'] = 'Z'
        rig['upper_limit_deg'] = 80.
        with self.assertRaises(ValueError):
            read_joint_pose(bpy, dict(door_id='test'))

    def test_reject_malformed_pivot_sign_or_sheared_basis(self):
        for mutation in ('short_pivot', 'nan_pivot', 'boolean_sign', 'scaled_y'):
            with self.subTest(mutation=mutation):
                bpy, rig, leaf = self.fixture()
                if mutation == 'short_pivot':
                    leaf['hinge_xy_m'] = [1.]
                elif mutation == 'nan_pivot':
                    leaf['hinge_xy_m'] = [float('nan'), 2.]
                elif mutation == 'boolean_sign':
                    rig['opening_sign'] = True
                else:
                    rig.matrix_world[0][1] = -2.
                with self.assertRaises(ValueError):
                    read_joint_pose(bpy, dict(door_id='test'))


if __name__ == '__main__':
    unittest.main()
