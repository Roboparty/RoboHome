"""Thin cover proof requires actual saved solids, floor and source evidence."""
import copy
import hashlib
import importlib
import json
from pathlib import Path
import tempfile
import unittest
from engine.tests.test_geometry_validation import box, entity


class FloorCoverContactsTests(unittest.TestCase):
    def setUp(self):
        self.gv = importlib.import_module('engine.geometry_validation')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'surfaces.json'
        self.meshes = [box('floor',[-5,-5,-.2],[5,5,0]),
            box('rug',[0,0,0],[2,2,.005],'rug'), box('chair',[.5,.5,0],[1,1,1],'chair')]
        self.rows = [entity('rug',[0,0,0],[2,2,.005]),entity('chair',[.5,.5,0],[1,1,1])]
        rug, chair = self.rows
        rug.update(role='rug',asset_id='asset:rug',asset_sha256='a'*64,runtime_sha256='b'*64,
                   canonical_transform=[1,0,0,0,1,0,0,0,1],pool_candidate_key='rug-key')
        chair['role']='chair'
        self.identity={k:rug[k] for k in ('asset_id','asset_sha256','runtime_sha256','canonical_transform')}
        self.save_evidence({'schema':'rhg.layout_surface_feedback.v1','records':{'rug-key':{'identity':self.identity}}})
        chair['floor_cover_contact_evidence']=[dict(floor_cover_entity_id='rug',floor_cover_asset_id='asset:rug',
            measured_cover_plane_z_m=.005,furniture_bottom_z_m=0.,floor_remains_primary_support=True,
            contact_tolerance_m=.005,source_evidence_path=str(self.path),source_evidence_sha256=self.sha,
            required_gate='actual_all_triangle_intersections_within_5mm_of_common_floor_contact_plane',
            physical_compression_model='unknown_not_assumed')]

    def save_evidence(self,data):
        self.path.write_text(json.dumps(data)); self.sha=hashlib.sha256(self.path.read_bytes()).hexdigest()

    def audit(self):
        return self.gv.audit_meshes({'entities':self.rows},dict(world_vertices=True,
            source_blend_sha256='c'*64,meshes=self.meshes),{})

    def assert_rejected(self):
        r=self.audit()
        self.assertFalse(r['geometry_passed'],r)
        self.assertEqual(r.get('permitted_floor_cover_contacts',[]),[])
        return r

    def test_strict_saved_common_floor_contact_retains_positive_overlap(self):
        r=self.audit()
        self.assertTrue(r['geometry_passed'],r['diagnostics'])
        c=r['permitted_floor_cover_contacts'][0]
        self.assertEqual(c['schema'],'rhg.permitted_floor_cover_contact.v1')
        self.assertEqual(c['entity_ids'],['chair','rug'])
        self.assertTrue(c['complete'] and c['passed'])
        self.assertFalse(c['physical_qualified'])
        self.assertEqual(c['permitted_band_m'],[0.,.005])
        p=next(p for p in r['pair_checks'] if {p['left'],p['right']}=={'chair','rug'})
        self.assertGreater(p['overlap_volume_m3'],0.)
        self.assertEqual(c['overlap_volume_m3'],p['overlap_volume_m3'])
        self.assertEqual(p['permitted_contact_certificate_id'],c['certificate_id'])
        self.assertEqual(r['evidence_input_sha256'][str(self.path.resolve())],self.sha)

    def test_identical_receipts_deduplicate(self):
        receipts=self.rows[1]['floor_cover_contact_evidence']; receipts.extend(copy.deepcopy(receipts)*3)
        r=self.audit();self.assertTrue(r['geometry_passed'],r['diagnostics'])
        self.assertEqual(len(r['permitted_floor_cover_contacts']),1)

    def test_exact_carpet_role_also_requires_the_full_proof(self):
        self.rows[0]['role']='carpet'
        r=self.audit();self.assertTrue(r['geometry_passed'],r['diagnostics'])
        self.assertEqual(len(r['permitted_floor_cover_contacts']),1)

    def test_two_covers_do_not_certify_a_furniture_pair(self):
        self.rows[1]['role']='carpet';self.assert_rejected()

    def test_missing_current_scene_binding_stays_collision(self):
        r=self.gv.audit_meshes({'entities':self.rows},dict(world_vertices=True,meshes=self.meshes),{})
        self.assertFalse(r['geometry_passed']);self.assertEqual(r['permitted_floor_cover_contacts'],[])

    def test_missing_receipt_stays_collision(self):
        self.rows[1].pop('floor_cover_contact_evidence');self.assert_rejected()

    def test_conflicting_receipts_stay_collision(self):
        r=copy.deepcopy(self.rows[1]['floor_cover_contact_evidence'][0]);r['measured_cover_plane_z_m']=.004
        self.rows[1]['floor_cover_contact_evidence'].append(r);self.assert_rejected()

    def test_stale_evidence_bytes_stay_collision(self):
        self.path.write_text('{}');self.assert_rejected()

    def test_wrong_record_identity_stays_collision(self):
        for key,value in [('canonical_transform',[9]*9),('asset_id','another'),
                          ('asset_sha256','d'*64),('runtime_sha256','e'*64)]:
            with self.subTest(identity_field=key):
                other=dict(self.identity,**{key:value})
                self.save_evidence({'schema':'rhg.layout_surface_feedback.v1','records':{'rug-key':{'identity':other}}})
                self.rows[1]['floor_cover_contact_evidence'][0]['source_evidence_sha256']=self.sha;self.assert_rejected()

    def test_wrong_schema_stays_collision(self):
        self.save_evidence({'schema':'wrong','records':{'rug-key':{'identity':self.identity}}})
        self.rows[1]['floor_cover_contact_evidence'][0]['source_evidence_sha256']=self.sha;self.assert_rejected()

    def test_cross_room_stays_collision(self):
        self.rows[1]['room_id']='another';self.assert_rejected()

    def test_nonrug_role_stays_collision(self):
        self.rows[0]['role']='floor_mat_like';self.assert_rejected()

    def test_parented_or_derived_support_stays_collision(self):
        self.rows[1]['supported_by_entity_id']='rug';self.assert_rejected()
        self.rows[1].pop('supported_by_entity_id');self.rows[1]['derived_support_relation']={};self.assert_rejected()

    def test_actual_raised_thin_cover_stays_collision(self):
        for v in self.meshes[1]['vertices']:v[2]+=.02
        self.rows[0].pop('world_bbox_m');self.assert_rejected()

    def test_actual_thick_cover_stays_collision(self):
        for v in self.meshes[1]['vertices']:
            if v[2]>.001:v[2]=.006
        self.rows[0].pop('world_bbox_m');self.assert_rejected()

    def test_fold_above_band_stays_collision(self):
        self.meshes[1]['vertices'][7][2]=.02;self.rows[0].pop('world_bbox_m');self.assert_rejected()

    def test_lowered_cover_stays_collision_and_floor_failure(self):
        for v in self.meshes[1]['vertices']:v[2]-=.002
        self.rows[0].pop('world_bbox_m');r=self.assert_rejected()
        self.assertTrue(any(p['passed'] is False and p['right']=='shell:floor' for p in r['pair_checks']))

    def test_open_unknown_cover_never_certifies(self):
        # A cover whose open surface has no collision proxy stays unknown.
        from unittest.mock import patch
        self.meshes[1]['triangles'].pop()
        with patch.object(self.gv,'_proxy_solid',return_value=(None,None)):self.assert_rejected()

    def test_declared_floor_height_does_not_substitute_actual_floor(self):
        for v in self.meshes[0]['vertices']:v[2]-=.01
        self.rows[0]['base_z_m']=0.;self.assert_rejected()

    def test_complete_bottom_edge_over_a_hole_is_not_endpoint_sampling(self):
        from engine.floor_cover_contacts import _bottom_contact_region
        import numpy as np
        from shapely.geometry import box as region_box,Point
        # Both contact endpoints lie on floor, while the complete edge crosses a hole.
        mesh=dict(vertices=np.asarray([[0.,0.,0.],[2.,0.,0.],[0.,1.,1.]]),
                  triangles=np.asarray([[0,1,2]]))
        floor=region_box(-1.,-1.,.8,1.).union(region_box(1.2,-1.,3.,1.))
        self.assertTrue(floor.covers(Point(0.,0.)) and floor.covers(Point(2.,0.)))
        complete=_bottom_contact_region([mesh],0.)
        self.assertAlmostEqual(complete.difference(floor).length,.4)

    def test_ordinary_submillimeter_collision_unchanged(self):
        self.rows[0]['role']='chair';self.assert_rejected()

if __name__=='__main__':unittest.main()
