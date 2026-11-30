"""A support parent's faucet can enlarge its box without hitting its child."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from joint_layout import measured_support_updates, placement_errors
from layout_surface_feedback import identity


class SurfacePairRecheckTests(unittest.TestCase):
    def setUp(self):
        from shapely.geometry import box
        from shapely import to_wkb
        self.parent = dict(entity_id='basin', asset_id='basin_asset', room_id='bath',
            role='sink', dimensions_m=[1.,1.,1.1], center_xy_m=[2.,2.], yaw_deg=0.,
            base_z_m=0., uniform_scale=1., _inner=[0.,0.,5.,5.])
        self.parent['_surface_feedback'] = dict(identity=identity(self.parent),
            evidence_path='fixture', evidence_sha256='a'*64,
            triangles_xyz_m=[[[-.5,-.5,.9],[.5,-.5,.9],[.5,.5,.9]],
                             [[-.5,-.5,.9],[.5,.5,.9],[-.5,.5,.9]]],
            upward_planes=[dict(height_m=.9,area_m2=1.)])
        self.parent['_support_obstacles'] = dict(identity=identity(self.parent),
            evidence_path='fixture_obstacles', evidence_sha256='b'*64, record_id='basin',
            plane_height_m=.9, contact_tolerance_m=.005,
            method='all_native_faces_clipped_above_measured_support_plane_plus_5mm',
            projection_wkb_hex=to_wkb(box(.35,.35,.45,.45),hex=True))
        self.child = dict(entity_id='bottle', asset_id='bottle_asset', room_id='bath',
            role='bottle', supported_by_entity_id='basin', dimensions_m=[.1,.1,.2],
            center_xy_m=[2.,2.], yaw_deg=0., base_z_m=.9000002384185791,
            uniform_scale=1., _layout_contact_hull=[[-.05,-.05],[.05,-.05],[.05,.05],[-.05,.05]],
            _inner=[0.,0.,5.,5.])
        self.plan = dict(wall_height_m=3., doors=[], windows=[])

    def collisions(self, parent, child):
        return [e for e in placement_errors(parent, {'bottle':child}, self.plan, [])
                if e['reason']=='furniture_collision']

    def test_measured_surface_pair_survives_complete_recheck(self):
        poses = {'basin':self.parent, 'bottle':self.child}
        resolved, errors = measured_support_updates(poses, poses, self.plan, [])
        self.assertEqual(errors, [])
        self.assertIsNotNone(resolved)

    def test_floating_penetrating_or_faucet_intersecting_child_still_collides(self):
        for change in ({'base_z_m':.901}, {'base_z_m':.899}, {'center_xy_m':[2.4,2.4]}):
            with self.subTest(change=change):
                self.assertTrue(self.collisions(self.parent, dict(self.child,**change)))

    def test_nonfinite_pose_cannot_defer_collision(self):
        from joint_layout import measured_surface_bbox_overlap
        self.assertFalse(measured_surface_bbox_overlap(self.parent,
                         dict(self.child,base_z_m=float('nan'))))

    def test_missing_or_wrong_identity_evidence_retains_collision(self):
        for field in ('_surface_feedback','_support_obstacles'):
            for invalid in ('missing','identity'):
                parent = copy.deepcopy(self.parent)
                if invalid=='missing': parent.pop(field)
                else: parent[field]['identity']['asset_id']='another_asset'
                with self.subTest(field=field,invalid=invalid):
                    self.assertTrue(self.collisions(parent,self.child))


if __name__=='__main__':
    unittest.main()
