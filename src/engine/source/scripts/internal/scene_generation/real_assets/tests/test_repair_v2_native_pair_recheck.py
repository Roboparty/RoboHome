"""Rechecking a certified inset must not turn its enclosing box into a solid."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from joint_layout import measured_support_updates, placement_errors


class NativePairRecheckTests(unittest.TestCase):
    def setUp(self):
        self.parent = dict(entity_id='counter', room_id='kitchen', role='cabinet',
            layout_slot_id='kitchen_counter', dimensions_m=[1.5,.6,.9],
            center_xy_m=[1.,1.], yaw_deg=0., base_z_m=0., uniform_scale=1.,
            native_kitchen_pair={'role':'parent'}, _inner=[0.,0.,4.,4.])
        self.child = dict(entity_id='sink', room_id='kitchen', role='sink',
            layout_slot_id='kitchen_sink', supported_by_entity_id='counter',
            dimensions_m=[.55,.55,.43], center_xy_m=[.6,1.], yaw_deg=0.,
            base_z_m=.73, uniform_scale=1., native_kitchen_pair={'role':'child'},
            _inner=[0.,0.,4.,4.])
        self.expected = {k: copy.deepcopy(self.child[k]) for k in
                         ('center_xy_m','base_z_m','yaw_deg')}
        self.plan = dict(wall_height_m=3., doors=[], windows=[])

    def collisions(self, child):
        return [e for e in placement_errors(self.parent, {'sink':child}, self.plan, [])
                if e['reason']=='furniture_collision']

    def test_verified_authored_inset_survives_complete_assignment_recheck(self):
        poses = {'counter':self.parent, 'sink':self.child}
        with patch('native_kitchen_contract.native_child_pose', return_value=self.expected):
            resolved, errors = measured_support_updates(poses, poses, self.plan, [])
        self.assertEqual(errors, [])
        self.assertEqual(resolved, poses)

    def test_missing_certificate_retains_coarse_collision(self):
        with patch('native_kitchen_contract.native_child_pose', return_value=None):
            self.assertTrue(self.collisions(self.child))

    def test_moved_rotated_or_scaled_sink_retains_collision(self):
        for key, value in [('center_xy_m',[.61,1.]), ('base_z_m',.74),
                           ('yaw_deg',1.), ('uniform_scale',.9)]:
            child = dict(self.child, **{key:value})
            with self.subTest(key=key), patch('native_kitchen_contract.native_child_pose',
                                              return_value=self.expected):
                self.assertTrue(self.collisions(child))

    def test_unrelated_or_surface_child_retains_collision(self):
        for change in ({'supported_by_entity_id':'other'},
                       {'layout_slot_id':'counter_bowl'}, {'native_kitchen_pair':None}):
            with self.subTest(change=change), patch('native_kitchen_contract.native_child_pose',
                                                    return_value=self.expected):
                self.assertTrue(self.collisions(dict(self.child, **change)))


if __name__=='__main__':
    unittest.main()
