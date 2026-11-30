"""Check cached bounds against uncached geometry, including real cache eviction."""
import copy
import math
import os
from pathlib import Path
import random
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / 'src'
REL = Path('engine/source/scripts/internal/scene_generation/real_assets')
sys.path.insert(0, str(ROOT / REL))
import joint_layout as PATCH


def uncached_bounds(entity):
    points = entity.get('source_visual_footprint_polygon_xy_m')
    return (PATCH._footprint_bounds(points, entity) if points
            else PATCH.rectangular_bounds(entity))


COMPARISONS=0
CAPACITY_OBSERVATION={}
def pose():
    return dict(entity_id='differential_fixture',dimensions_m=[2.6,1.7,.9],
                source_visual_footprint_polygon_xy_m=[[-1.2,-.7],[.9,-.4],[1.4,.8],[-.6,.9]],
                uniform_scale=1.1,yaw_deg=17.,center_xy_m=[3.2,-1.7])

class BoundsCacheCompatibilityTests(unittest.TestCase):
    def setUp(self):
        PATCH._BOUNDS_CACHE.clear()
    def same(self,entity):
        global COMPARISONS
        before=copy.deepcopy(entity)
        expected=uncached_bounds(entity)
        actual=PATCH.bounds(entity)
        self.assertEqual(actual,expected)
        self.assertEqual(entity,before)
        self.assertIsInstance(actual,list)
        COMPARISONS+=1
        return actual
    def test_repeated_equal_values_and_distinct_input_objects(self):
        e=pose()
        initial=self.same(e)
        for i in range(50):
            actual=self.same(copy.deepcopy(e) if i%2 else e)
            self.assertEqual(actual,initial)
            self.assertIsNot(actual,initial)
    def test_every_geometric_key_input_change(self):
        original=pose(); baseline_box=self.same(original)
        changes=[
            ('polygon',lambda e:e['source_visual_footprint_polygon_xy_m'][2].__setitem__(0,3.1)),
            ('scale',lambda e:e.__setitem__('uniform_scale',.6)),
            ('yaw',lambda e:e.__setitem__('yaw_deg',64.)),
            ('center_x',lambda e:e['center_xy_m'].__setitem__(0,-9.1)),
            ('center_y',lambda e:e['center_xy_m'].__setitem__(1,4.7)),
        ]
        for name,change in changes:
            with self.subTest(field=name):
                e=copy.deepcopy(original);change(e)
                changed=self.same(e)
                self.assertNotEqual(changed,baseline_box)
                self.same(original);self.same(e)
    def test_in_place_polygon_edits_and_restoration(self):
        e=pose();first=self.same(e)
        saved=copy.deepcopy(e['source_visual_footprint_polygon_xy_m'])
        e['source_visual_footprint_polygon_xy_m'][0][0]=-8.
        self.assertNotEqual(self.same(e),first)
        e['source_visual_footprint_polygon_xy_m'].append([7.,9.])
        self.same(e)
        e['source_visual_footprint_polygon_xy_m'][:]=saved
        self.assertEqual(self.same(e),first)
    def test_mutating_returned_list_does_not_poison_cache(self):
        e=pose();expected=uncached_bounds(e);result=self.same(e)
        result[0]=123456.;result.append('external mutation')
        self.assertEqual(self.same(e),expected)
        result.clear()
        self.assertEqual(self.same(e),expected)
    def test_rectangular_missing_empty_and_none_polygon(self):
        for mode in ('missing','empty','none'):
            for yaw in (0.,31.,90.,-170.):
                with self.subTest(mode=mode,yaw=yaw):
                    e=pose();e['yaw_deg']=yaw
                    if mode=='missing':del e['source_visual_footprint_polygon_xy_m']
                    else:e['source_visual_footprint_polygon_xy_m']=[] if mode=='empty' else None
                    self.same(e)
                    e['dimensions_m']=[5.2,.5,.7];e['center_xy_m'][0]+=3
                    self.same(e)
    def test_default_scale_yaw_and_non_geometric_changes(self):
        e=pose();e.pop('uniform_scale');e.pop('yaw_deg')
        expected=self.same(e)
        e.update(entity_id='another',room_id='room2',role='cabinet',base_z_m=4.,dimensions_m=[9,8,7])
        self.assertEqual(self.same(e),expected)
        e.update(uniform_scale=1,yaw_deg=0)
        self.assertEqual(self.same(e),expected)
    def test_seeded_finite_poses_and_polygon_shapes(self):
        rng=random.Random(731104)
        for i in range(750):
            e=pose()
            count=rng.randrange(3,9)
            e['source_visual_footprint_polygon_xy_m']=[
                [rng.uniform(.1,3)*math.cos(2*math.pi*j/count),
                 rng.uniform(.1,2)*math.sin(2*math.pi*j/count)] for j in range(count)]
            e.update(uniform_scale=rng.uniform(.1,2.7),yaw_deg=rng.uniform(-720,720),
                     center_xy_m=[rng.uniform(-20,20),rng.uniform(-20,20)])
            self.same(e);self.same(e)
    def test_verify_mode_checks_hit_against_original(self):
        e=pose();self.same(e)
        with patch.dict(os.environ,{'RHG_BOUNDS_CACHE_VERIFY':'1'}):
            for _ in range(20):self.same(e)
    def test_actual_cache_capacity_boundary_preserves_results(self):
        limit=PATCH._BOUNDS_CACHE_LIMIT
        self.assertGreater(limit,0)
        # Reach the real configured boundary; do not substitute a toy limit.
        e=pose(); first=copy.deepcopy(e);self.same(first)
        reset_observed=False
        prior_size=len(PATCH._BOUNDS_CACHE)
        for i in range(1,limit+4):
            e['center_xy_m'][0]=3.2+i*.03125
            self.same(e)
            size=len(PATCH._BOUNDS_CACHE)
            reset_observed |= size < prior_size
            self.assertLessEqual(size,limit)
            prior_size=size
        self.assertTrue(reset_observed,'The real eviction boundary was not exercised')
        self.same(first);self.same(e)
        CAPACITY_OBSERVATION.update(configured_limit=limit,
            compared_unique_poses=limit+4,eviction_observed=reset_observed,
            post_eviction_old_and_recent_pose_equal=True)

if __name__ == '__main__':
    unittest.main()
