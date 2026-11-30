"""Regression for plan 44838's 168 mm nominal/shared-wall discrepancy."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wall_mount_layout import align
from real_dimension_layout import bounds
from joint_layout import front_vector


class WallMountTests(unittest.TestCase):
    def setUp(self):
        self.room={'room_id':'bath','bounds_m':[5.64,1.599,7.829,4.377]}
        self.plan={'wall_thickness_m':.2,'topology_adjacencies':[
            {'room_ids':['bath','guest'],'wall_orientation':'V','wall_line_m':7.997}],
            '_wall_mesh_bounds':{'wall__interior__bath__guest__0':[[7.897,1.499,0],[8.097,4.477,3]]}}
        self.pose={'entity_id':'mirror','dimensions_m':[.55,.07,.66],
            'center_xy_m':[7.689,2.988],'base_z_m':1.05,'yaw_deg':90,'canonical_front_axis':'+Y'}
        self.inner=[5.745,1.704,7.724,4.272]

    def test_real_shared_wall_replaces_nominal_room_face_without_changing_shell(self):
        before=copy.deepcopy((self.plan,self.pose,self.inner))
        self.assertAlmostEqual(7.897-bounds(self.pose)[2],.173)
        pose,inner=align(self.pose,self.room,self.plan,self.inner,bounds,front_vector)
        self.assertAlmostEqual(7.897-bounds(pose)[2],.005)
        self.assertAlmostEqual(pose['measured_wall_mount']['layout_delta_m'],.168)
        self.assertAlmostEqual(inner[2],7.892)
        self.assertEqual(before,(self.plan,self.pose,self.inner))

    def test_missing_wall_or_opening_is_not_certified_from_room_bounds(self):
        self.plan['_wall_mesh_bounds']={}
        self.assertIsNone(align(self.pose,self.room,self.plan,self.inner,bounds,front_vector))
        self.plan['_wall_mesh_bounds']={'wall__door_lintel':[[7.897,1.499,2.4],[8.097,4.477,3]]}
        self.assertIsNone(align(self.pose,self.room,self.plan,self.inner,bounds,front_vector))

    def test_partial_span_cannot_support_full_mirror(self):
        self.plan['_wall_mesh_bounds']={'wall__partial':[[7.897,2.9,0],[8.097,4.477,3]]}
        self.assertIsNone(align(self.pose,self.room,self.plan,self.inner,bounds,front_vector))

    def test_unrelated_nearby_wall_is_not_used(self):
        self.plan['_wall_mesh_bounds']={'wall__elsewhere':[[7.5,1.499,0],[7.7,4.477,3]]}
        self.assertIsNone(align(self.pose,self.room,self.plan,self.inner,bounds,front_vector))


if __name__=='__main__':unittest.main()
