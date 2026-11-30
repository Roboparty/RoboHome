import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from floor_body_geometry import collision
from support_regions import feasible_centers,errors


def quad(x0,y0,x1,y1,z):
    a,b,c,d=[x0,y0,z],[x1,y0,z],[x1,y1,z],[x0,y1,z]
    return [[a,b,c],[a,c,d]]


class FloorBodyTests(unittest.TestCase):
    def objects(self,triangles,base=0):
        rug={'entity_id':'rug','asset_id':'rug','dimensions_m':[.5,.5,.02],
            'center_xy_m':[0,0],'base_z_m':0,'yaw_deg':0,
            '_surface_feedback':{'identity':{'asset_id':'rug'},'evidence_sha256':'rug-flat',
                                 'triangles_xyz_m':quad(-.25,-.25,.25,.25,.02)}}
        rug['_floor_body_geometry']=dict(rug['_surface_feedback'],band_height_m=.2,record_id='flat-rug')
        body={'entity_id':'body','asset_id':'body','dimensions_m':[2,1,1],
            'center_xy_m':[0,0],'base_z_m':base,'yaw_deg':0,
            '_floor_body_geometry':{'identity':{'asset_id':'body'},'record_id':self.id(),
                'evidence_sha256':self.id(),'evidence_path':'fixture','band_height_m':.2,
                'triangles_xyz_m':triangles}}
        return rug,body

    def test_face_crossing_rug_with_all_bottom_vertices_outside_is_rejected(self):
        rug,body=self.objects([[[-1,0,0],[1,0,0],[1,0,.2]]])
        self.assertEqual(collision(rug,body,True)['reason'],'floor_cover_mesh_intersection')

    def test_shallow_intersection_above_floor_contact_band_is_rejected(self):
        rug,body=self.objects([[[-.1,-.1,.018],[.1,-.1,.022],[.1,.1,.022]]])
        self.assertEqual(collision(rug,body,True)['reason'],'floor_cover_mesh_intersection')

    def test_projection_overlap_without_triangle_contact_is_not_rejected(self):
        rug,body=self.objects(quad(-.1,-.1,.1,.1,.01))
        self.assertIsNone(collision(rug,body,True))

    def test_supported_furniture_on_the_rug_is_not_rejected(self):
        rug,body=self.objects([[[-1,0,0],[1,0,0],[1,0,.2]]],base=.02)
        self.assertIsNone(collision(rug,body,True))

    def test_separate_legs_do_not_create_a_filled_hull_under_furniture(self):
        triangles=[]
        for x in (-.4,.4):
            for y in (-.4,.4):triangles.extend(quad(x-.025,y-.025,x+.025,y+.025,0))
        rug,body=self.objects(triangles)
        self.assertIsNone(collision(rug,body,True))

    def test_tall_fold_away_from_body_does_not_raise_the_whole_rug(self):
        rug,body=self.objects(quad(-.1,-.1,.1,.1,0))
        rug['dimensions_m']=[2,2,.03]
        rug['_surface_feedback']={'identity':{'asset_id':'rug-fold'},'evidence_sha256':'fold-away',
            'triangles_xyz_m':quad(-1,-1,1,1,.003)+quad(.8,.8,.9,.9,.03)}
        rug['_floor_body_geometry']=dict(rug['_surface_feedback'],band_height_m=.2,record_id='fold-rug')
        self.assertIsNone(collision(rug,body,True))


class SupportCenterTests(unittest.TestCase):
    def test_prop_body_must_clear_parent_protrusions_even_when_its_foot_fits(self):
        from shapely.geometry import box
        from shapely.prepared import prep
        region=box(-.3,-.3,.3,.3)
        surface={'height_m':1.,'geometry':region,'prepared':prep(region),'lateral_tolerance_m':0.,
            'area_m2':region.area,'polygons':[],'obstacle_area_m2':0.,'maximum_height_deviation_m':0.}
        parent={'entity_id':'sink','asset_id':'sink','yaw_deg':0,'center_xy_m':[0,0],'base_z_m':0,
            '_surface_feedback':{'identity':{'asset_id':'sink'},'evidence_sha256':'body-clearance','evidence_path':'fixture'},
            '_support_obstacles':{'identity':{'asset_id':'sink'},'evidence_sha256':'all-faces','evidence_path':'fixture',
                'record_id':'sink-protrusion','plane_height_m':1.,'method':'actual_native_faces',
                'projection_wkb_hex':box(.03,-.1,.05,.1).wkb_hex}}
        child={'entity_id':'bottle','asset_id':'bottle','yaw_deg':0,'center_xy_m':[0,0],'base_z_m':1.,
            'dimensions_m':[.1,.1,.2],'_layout_contact_hull':[[-.01,-.01],[.01,-.01],[.01,.01],[-.01,.01]]}
        with patch('support_regions.regions',return_value=[surface]):
            self.assertEqual(errors(parent,child)[0]['reason'],'native_support_obstacle_intersects_prop_body')
            centers=feasible_centers(parent,child,[[0,0]])
            self.assertTrue(centers)
            self.assertTrue(all(not errors(parent,dict(child,center_xy_m=p)) for p in centers))

    def test_degenerate_contact_is_rejected_without_aborting_source_search(self):
        parent={'_surface_feedback':{'identity':{},'evidence_sha256':'degenerate'}}
        child={'_layout_contact_hull':[[0,0],[1,0]]}
        self.assertEqual(feasible_centers(parent,child,[[0,0]]),[])

    def test_same_asset_variants_cannot_share_an_empty_pose_domain(self):
        from shapely.geometry import box
        from shapely.prepared import prep
        parent={'entity_id':'sink','asset_id':'same-source-name','pool_candidate_key':'same-old-key','yaw_deg':0,
            'center_xy_m':[0,0],'base_z_m':0,'_surface_feedback':{'identity':{'runtime_sha256':'variant-A'},
                'evidence_sha256':'shared-shard','evidence_path':'fixture'}}
        child={'entity_id':'bottle','asset_id':'bottle','yaw_deg':0,'center_xy_m':[10,10],
            'base_z_m':1.,'_layout_contact_hull':[[-.02,-.02],[.02,-.02],[.02,.02],[-.02,.02]]}
        def surface(region):
            return {'height_m':1.,'geometry':region,'prepared':prep(region),'lateral_tolerance_m':0.,
                'area_m2':region.area,'polygons':[],'obstacle_area_m2':0.,'maximum_height_deviation_m':0.}
        with patch('support_regions.regions',return_value=[surface(box(0,0,.01,.01))]):
            self.assertEqual(feasible_centers(parent,child,[[10,10]]),[])
        other=copy.deepcopy(parent);other['_surface_feedback']['identity']['runtime_sha256']='variant-B'
        with patch('support_regions.regions',return_value=[surface(box(-.1,-.1,.1,.1))]):
            self.assertTrue(feasible_centers(other,child,[[10,10]]))

    def test_narrow_measured_ring_generates_supported_centers_outside_hole(self):
        from shapely.geometry import Polygon
        from shapely.prepared import prep
        region=Polygon([(-.3,-.2),(.3,-.2),(.3,.2),(-.3,.2)],
                       holes=[[(-.24,-.14),(-.24,.14),(.24,.14),(.24,-.14)]])
        surface={'height_m':1.,'geometry':region,'prepared':prep(region),'lateral_tolerance_m':0.,
            'area_m2':region.area,'polygons':[],'obstacle_area_m2':0.,'maximum_height_deviation_m':0.}
        parent={'entity_id':'sink','asset_id':'sink','pool_candidate_key':'sink','yaw_deg':90,
            'center_xy_m':[7,2],'base_z_m':0,'_surface_feedback':{'identity':{'asset_id':'sink'},
                'evidence_sha256':'sink-ring','evidence_path':'fixture'}}
        child={'entity_id':'bottle','asset_id':'bottle','yaw_deg':0,'center_xy_m':[7,2],
            'base_z_m':1.,'_layout_contact_hull':[[-.02,-.02],[.02,-.02],[.02,.02],[-.02,.02]]}
        with patch('support_regions.regions',return_value=[surface]):
            centers=feasible_centers(parent,child,[[7,2]])
            self.assertTrue(centers)
            self.assertTrue(all(not errors(parent,dict(child,center_xy_m=p)) for p in centers))
            moved=copy.deepcopy(parent);moved['center_xy_m']=[107,202]
            repeated=feasible_centers(moved,child,[[107,202]])
            self.assertTrue(repeated)
            self.assertTrue(all(not errors(moved,dict(child,center_xy_m=p)) for p in repeated))


class RugBoundaryTests(unittest.TestCase):
    def test_binding_does_not_inset_a_measured_floor_cover_contact(self):
        from bind_fixed_layout import correct_demonstrated_surface_edges
        from source_support import SUPPORT_GEOMETRY_SCHEMA,SOURCE_BOTTOM_BAND_M,geometry_signature
        rug={'entity_id':'rug','role':'rug','dimensions_m':[2,2,.02],'center_xy_m':[0,0],
            'base_z_m':0,'yaw_deg':0,'uniform_scale':1.,
            'source_visual_footprint_polygon_xy_m':[[-1,-1],[1,-1],[1,1],[-1,1]]}
        footprint=[[-1,-.5],[1,-.5],[1,.5],[-1,.5]]
        bed={'entity_id':'bed','role':'bed','support_entity_id':'rug','dimensions_m':[2,1,.8],
            'center_xy_m':[0,0],'base_z_m':.02,'yaw_deg':0,'uniform_scale':1.,
            'selected_support_surface':{'status':'measured'},
            'source_support_geometry':{'schema':SUPPORT_GEOMETRY_SCHEMA,'producer_sha256':geometry_signature(),
                'bottom_band_m':SOURCE_BOTTOM_BAND_M,'bottom_vertices_xyz_m':[[x,y,0] for x,y in footprint],
                'visual_footprint_polygon_xy_m':footprint}}
        with self.assertRaises(ValueError):correct_demonstrated_surface_edges(copy.deepcopy([rug,bed]),require_measured=True)
        bound=copy.deepcopy([rug,bed])
        correct_demonstrated_surface_edges(bound,require_measured=True,authoritative_entities={'bed'})
        self.assertEqual(bound,[rug,bed])

    def test_binding_does_not_move_a_measured_prop_at_a_table_edge(self):
        from bind_fixed_layout import correct_verified_tabletop_fit
        table={'entity_id':'table','role':'coffee_table','dimensions_m':[.4,.3,.7],'center_xy_m':[0,0],'yaw_deg':0}
        book={'entity_id':'book','role':'book','supported_by_entity_id':'table','dimensions_m':[.3,.2,.02],
            'center_xy_m':[.05,0],'selected_support_surface':{'status':'measured'}}
        legacy=copy.deepcopy([table,book]);correct_verified_tabletop_fit(legacy)
        self.assertNotEqual(legacy[1]['center_xy_m'],book['center_xy_m'])
        bound=copy.deepcopy([table,book]);correct_verified_tabletop_fit(bound,authoritative_entities={'book'})
        self.assertEqual(bound,[table,book])

    def test_wall_aligned_bed_gets_exact_room_boundary_rug_pose(self):
        from joint_layout import positions
        bed={'entity_id':'bed','role':'bed','dimensions_m':[.95,1.95,.8],
            'center_xy_m':[2.97,2.],'base_z_m':0,'yaw_deg':90,
            'source_support_geometry':{'bottom_vertices_xyz_m':[[x,y,0] for x in (-.475,.475) for y in (-.975,.975)]}}
        rug={'entity_id':'rug','role':'rug','room_id':'room','center_xy_m':[2.97,2.],
            'base_z_m':0,'yaw_deg':0,'_layout_kind':'rug','_layout_parent_id':'bed','_layout_targets':['bed']}
        candidate={'asset_id':'rug-source','dimensions_m':[2.,1.4,.02],'canonical_front_axis':'+Y'}
        room={'room_id':'room','bounds_m':[0,0,4.05,4.]}
        plan={'rooms':[room],'wall_thickness_m':.2,'wall_height_m':3.}
        request={'search':{'grid_step_m':.4,'critical_boundary_poses':True,'rug_center_offsets_m':[0,-.1,.1,-.2,.2,-.3,.3]}}
        poses=positions(rug,candidate,room,plan,{'bed':bed},request)
        self.assertTrue(any(abs(p['center_xy_m'][0]-2.945)<1e-8 and abs(p['center_xy_m'][1]-2.)<1e-8
                            and p['yaw_deg']==0 for p in poses))


if __name__=='__main__':unittest.main()
