"""Measured rigid cooktops may bridge interior seams, never holes or edges."""
import copy
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support_regions as support
from test_repair_v2_support_contact import fixtures, quad


def seam_pair(width=.003126, child_width=.2):
    parent, child = fixtures(quad(-.5,-.5,-width/2,.5,1.) +
                             quad(width/2,-.5,.5,.5,1.))
    parent.update(role='cabinet', binding_semantic_key='kitchen_counter',
                  layout_slot_id='kitchen_counter',
                  source_visual_footprint_polygon_xy_m=[[-.5,-.5],[.5,-.5],[.5,.5],[-.5,.5]])
    child.update(role='oven', binding_semantic_key='cooktop', layout_slot_id='kitchen_cooktop',
                 dimensions_m=[child_width,.2,.04],
                 _layout_contact_hull=[[-child_width/2,-.1],[child_width/2,-.1],
                                       [child_width/2,.1],[-child_width/2,.1]])
    return parent, child


class CooktopSeamTests(unittest.TestCase):
    def setUp(self):
        support._REGIONS.clear()
        support._CENTER_DOMAINS.clear()
        support._CONTACT_TRIANGLES.clear()

    def test_narrow_interior_seam_reports_actual_area_and_strict_contact(self):
        parent, child = seam_pair()
        before = copy.deepcopy((parent,child))
        pose, errors = support.contact_pose(parent, child)
        self.assertEqual(errors, [])
        measurement = pose['support_contact_measurement']
        seam = measurement['seam_bridging']
        self.assertAlmostEqual(seam['maximum_unsupported_width_m'], .003126)
        self.assertAlmostEqual(seam['actual_support_fraction'], 1-.003126/.2)
        self.assertAlmostEqual(measurement['unsupported_projection_area_m2'], .003126*.2)
        self.assertEqual(seam['physical_stability'], 'unknown_not_simulated')
        self.assertLessEqual(measurement['maximum_saved_gap_bound_m'], 1e-5)
        self.assertGreater(pose['base_z_m'], 1.2)
        self.assertEqual(support.errors(parent, pose), [])
        self.assertEqual(support.contact_pose(parent, pose)[0], pose)
        self.assertEqual((parent,child), before)

    def test_maximum_width_and_minimum_area_are_independent_limits(self):
        for width, size, accepted in ((.01,.3,True),(.01001,.3,False),(.009,.1,False)):
            with self.subTest(width=width,size=size):
                parent,child=seam_pair(width,size)
                self.assertEqual(not support.contact_pose(parent,child)[1], accepted)

    def test_cup_and_other_parent_cannot_use_cooktop_policy(self):
        parent,child=seam_pair()
        for changed_parent,changed_child in (
            (parent,dict(child,role='cup',binding_semantic_key='cup',layout_slot_id='cup')),
            (dict(parent,binding_semantic_key='dining_table',layout_slot_id='dining_table'),child)):
            self.assertTrue(support.contact_pose(changed_parent,changed_child)[1])

    def test_wide_sink_hole_and_small_enclosed_hole_remain_missing(self):
        for width in (.2,.004):
            parent,child=seam_pair(child_width=.4)
            half=width/2
            parent['_surface_feedback']['triangles_xyz_m']=(
                quad(-.5,-.5,-half,.5,1.)+quad(half,-.5,.5,.5,1.)+
                quad(-half,-.5,half,-half,1.)+quad(-half,half,half,.5,1.))
            parent['_surface_feedback']['evidence_sha256']=str(width)
            self.assertTrue(support.contact_pose(parent,child)[1])

    def test_overhanging_edge_is_not_a_seam(self):
        parent,child=seam_pair()
        child['center_xy_m']=[.401,0]
        self.assertTrue(support.contact_pose(parent,child)[1])

    def test_ending_in_seam_without_support_on_other_side_is_rejected(self):
        parent,child=seam_pair()
        child['center_xy_m']=[-.1,0]
        self.assertTrue(support.contact_pose(parent,child)[1])

    def test_slope_or_step_is_not_flattened_across_seam(self):
        for slope,step in ((.002,0),(0,.0002)):
            parent,child=seam_pair()
            for triangle in parent['_surface_feedback']['triangles_xyz_m']:
                for point in triangle:
                    point[2] += point[0]*slope+(step if point[0]>0 else 0)
            self.assertTrue(support.contact_pose(parent,child)[1])

    def test_xy_sampler_discovers_bridging_pose_without_changing_region(self):
        parent,child=seam_pair()
        geometry=support.regions(parent['_surface_feedback'],.04)[0]['geometry']
        before=geometry.wkb_hex
        centers=support.feasible_centers(parent,child,[[0,0]])
        self.assertIn([0,0],centers)
        self.assertEqual(geometry.wkb_hex,before)

    def test_actual_two_flat_native_cooktops(self):
        configured=os.environ.get('RHG_SUPPORT_REAL_CASE')
        if not configured:
            self.skipTest('Set RHG_SUPPORT_REAL_CASE to an immutable native geometry fixture')
        directory=Path(configured)
        if not (directory/'_candidate_snapshot.json').is_file():
            self.skipTest('Immutable native case fixture is not installed')
        from layout_surface_feedback import load, attach
        from source_support import polygon_hull
        request=json.loads((directory/'eligible_scene_request.json').read_text())
        rows=json.loads((directory/'_candidate_snapshot.json').read_text())
        parent=attach(next(r for r in rows if r['asset_id']=='r9_derived_kitchen:native_counter:20261014_v1'),load(request))
        parent.update(entity_id='counter',center_xy_m=[0,0],yaw_deg=0,base_z_m=0,
                      role='cabinet',binding_semantic_key='kitchen_counter',layout_slot_id='kitchen_counter')
        for asset in ('f722b112aa56dd8a45dcac5a0b93a28576f2fec8',
                      '20c1f9e918e3f5c28ea4012347c6d76a3745eecc'):
            with self.subTest(asset=asset):
                raw=next(r for r in rows if asset in r['asset_id'])
                hull=polygon_hull([(x,y) for x,y,z in raw['source_support_geometry']['bottom_vertices_xyz_m'] if z<=.005])
                child=dict(raw,entity_id='cooktop',role='oven',layout_slot_id='kitchen_cooktop',
                           binding_semantic_key='cooktop',supported_by_entity_id='counter',
                           center_xy_m=[.3,0],yaw_deg=0,base_z_m=.9,_layout_contact_hull=hull)
                pose,errors=support.contact_pose(parent,child)
                self.assertEqual(errors,[])
                measurement=pose['support_contact_measurement']
                seam=measurement['seam_bridging']
                self.assertAlmostEqual(seam['maximum_unsupported_width_m'],.0031256079673767)
                self.assertGreaterEqual(seam['actual_support_fraction'],.95)
                self.assertLessEqual(measurement['maximum_saved_gap_bound_m'],1e-5)
                self.assertEqual(support.errors(parent,pose),[])
                self.assertIn([.3,0],support.feasible_centers(parent,child,[[.3,0]]))


if __name__ == '__main__':
    unittest.main()
