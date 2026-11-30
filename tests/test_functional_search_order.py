import copy
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=(Path(__file__).resolve().parents[1] / 'src')
CODE=ROOT/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(CODE),str(CODE.parent)]
from functional_search_order import distance_band_points,surface_points
from functional_asset_policy import constrain_tv_points
from joint_layout import relation_errors

def entity(eid,role,**kw):return dict(entity_id=eid,role=role,room_id='room',**kw)
def semantic(e):return e['role']

class FunctionalSearchOrderTests(unittest.TestCase):
    def test_narrow_band_midpoint_satisfies_unchanged_exact_constraint(self):
        table=entity('coffee','coffee_table',dimensions_m=[.5,.5,.5],yaw_deg=0)
        sofa=entity('sofa','sofa',center_xy_m=[2,2],dimensions_m=[1,.5,1],yaw_deg=0)
        relations=[dict(subject='coffee',object='sofa',kind='distance',minimum_m=1.4,maximum_m=1.6)]
        before=copy.deepcopy(relations)
        points=distance_band_points(table,{'sofa':sofa},relations,lambda p:[0,1])
        self.assertEqual(len(points),3)
        self.assertAlmostEqual(math.dist(points[1],sofa['center_xy_m']),1.5)
        self.assertEqual(relation_errors({'coffee':dict(table,center_xy_m=points[1]),'sofa':sofa},relations),[])
        self.assertEqual(relations,before)

    def test_no_relation_or_unassigned_partner_adds_nothing(self):
        self.assertEqual(distance_band_points(entity('a','coffee_table'),{},[],lambda p:[0,1]),[])

    def test_centered_surface_tv_equivalence_without_sampling(self):
        parent=entity('console','media_console',center_xy_m=[2,3],yaw_deg=0)
        tv=entity('tv','television',supported_by_entity_id='console',support_mode='surface')
        front=lambda pose:[0,1]
        for prior_points in [[],[[0,0]],[[1,2],[3,4]]]:
            with patch('support_regions.feasible_centers',side_effect=AssertionError('irrelevant sampling')):
                actual=surface_points(parent,tv,tv,prior_points,{},front)
            expected=constrain_tv_points(tv,tv,parent,prior_points,front)
            self.assertEqual(actual,expected)
            self.assertEqual(actual,[[2.,3.]])

    def test_tv_wrong_yaw_has_same_empty_domain(self):
        parent=entity('console','media_console',center_xy_m=[2,3],yaw_deg=0)
        tv=entity('tv','television',supported_by_entity_id='console',support_mode='surface')
        front=lambda p:[0,1] if p['role']=='media_console' else [1,0]
        self.assertEqual(surface_points(parent,tv,tv,[[1,2]],{},front),[])

    def test_other_surface_props_keep_exact_sampler(self):
        parent=entity('console','media_console')
        lamp=entity('lamp','lamp',supported_by_entity_id='console')
        with patch('support_regions.feasible_centers',return_value=[[7,8]]) as sampler:
            self.assertEqual(surface_points(parent,lamp,lamp,[],{},lambda p:[0,1]),[[7,8]])
            sampler.assert_called_once_with(parent,lamp,[])
if __name__=='__main__':unittest.main()
