import unittest
from engine.tests.test_floor_cover_contacts import FloorCoverContactsTests


class FurnitureFloorContactTests(FloorCoverContactsTests):
    def test_sofa_on_measured_rug_passes_exact_solid_proof(self):
        self.rows[1]['role'] = 'sofa'
        self.assertTrue(self.audit()['geometry_passed'])

    def test_bed_on_measured_rug_passes_exact_solid_proof(self):
        self.rows[1]['role'] = 'bed'
        self.assertTrue(self.audit()['geometry_passed'])

    def test_dining_table_on_measured_rug_passes_exact_solid_proof(self):
        self.rows[1]['role'] = 'dining_table'
        self.assertTrue(self.audit()['geometry_passed'])

    def test_thick_cover_stays_rejected_for_sofa(self):
        self.rows[1]['role'] = 'sofa'
        for vertex in self.meshes[1]['vertices']: vertex[2] *= 4
        self.rows[0].pop('world_bbox_m')
        self.assert_rejected()


class MeasuredCoverThicknessTests(unittest.TestCase):
    setUp = FloorCoverContactsTests.setUp
    save_evidence = FloorCoverContactsTests.save_evidence
    audit = FloorCoverContactsTests.audit
    assert_rejected = FloorCoverContactsTests.assert_rejected

    def test_contact_band_tracks_two_millimetre_saved_cover(self):
        for vertex in self.meshes[1]['vertices']:
            vertex[2] *= .4
        self.rows[0].pop('world_bbox_m')
        self.rows[1]['floor_cover_contact_evidence'][0]['measured_cover_plane_z_m'] = .002
        result = self.audit()
        self.assertTrue(result['geometry_passed'], result['diagnostics'])
        certificate = result['permitted_floor_cover_contacts'][0]
        self.assertEqual(certificate['permitted_band_m'], [0., .002])
        self.assertEqual(certificate['measured_cover_thickness_m'], .002)

    def test_rug_intersecting_wall_remains_collision(self):
        from engine.tests.test_geometry_validation import box
        self.meshes.append(box('wall__partition', [.9, -.1, 0], [1.1, 2.1, 3]))
        result = self.audit()
        self.assertFalse(result['geometry_passed'])
        self.assertTrue(any(p['passed'] is False and 'wall__partition' in str(p)
                            for p in result['pair_checks']))

    def test_rug_into_raised_cabinet_side_remains_collision(self):
        self.rows[1]['role'] = 'cabinet'
        for vertex in self.meshes[2]['vertices']:
            vertex[2] += .002
        self.rows[1].pop('world_bbox_m')
        self.assert_rejected()


    def test_source_patch_average_is_not_saved_mesh_maximum(self):
        self.save_evidence({'schema':'rhg.layout_surface_feedback.v1', 'records':{
            'rug-key': {'identity':self.identity, 'upward_planes':[{'height_m':.0046}]}}})
        receipt=self.rows[1]['floor_cover_contact_evidence'][0]
        receipt['source_evidence_sha256']=self.sha
        receipt['measured_cover_plane_z_m']=.0046
        self.assertTrue(self.audit()['geometry_passed'])

    def test_float32_export_roundoff_at_five_millimetre_boundary(self):
        for vertex in self.meshes[1]['vertices']:
            if vertex[2]>0:vertex[2]+=.0000000036
        self.rows[0].pop('world_bbox_m')
        self.assertTrue(self.audit()['geometry_passed'])

    def test_real_excess_thickness_is_not_float32_roundoff(self):
        for vertex in self.meshes[1]['vertices']:
            if vertex[2]>0:vertex[2]+=.0000001
        self.rows[0].pop('world_bbox_m')
        self.assert_rejected()

    def test_patch_receipt_height_must_match_hash_bound_source_patch(self):
        self.save_evidence({'schema':'rhg.layout_surface_feedback.v1', 'records':{
            'rug-key': {'identity':self.identity, 'upward_planes':[{'height_m':.0046}]}}})
        self.rows[1]['floor_cover_contact_evidence'][0]['source_evidence_sha256']=self.sha
        self.assert_rejected()

    def test_selected_source_patch_need_not_be_highest(self):
        for heights in ([.0041, .0046], [.0046, .0041]):
            with self.subTest(heights=heights):
                self.save_evidence({'schema':'rhg.layout_surface_feedback.v1', 'records':{
                    'rug-key': {'identity':self.identity,
                                'upward_planes':[{'height_m':h} for h in heights]}}})
                receipt=self.rows[1]['floor_cover_contact_evidence'][0]
                receipt.update(source_evidence_sha256=self.sha, measured_cover_plane_z_m=.0041)
                result=self.audit()
                self.assertTrue(result['geometry_passed'], result['diagnostics'])
                self.assertEqual(result['permitted_floor_cover_contacts'][0]
                                 ['measured_source_patch_plane_z_m'], .0041)

    def test_selected_middle_source_patch_is_verified(self):
        self.save_evidence({'schema':'rhg.layout_surface_feedback.v1', 'records':{
            'rug-key': {'identity':self.identity, 'upward_planes':[
                {'height_m':.0041}, {'height_m':.0044}, {'height_m':.0048}]}}})
        receipt=self.rows[1]['floor_cover_contact_evidence'][0]
        receipt.update(source_evidence_sha256=self.sha, measured_cover_plane_z_m=.0044)
        self.assertTrue(self.audit()['geometry_passed'])

    def test_unrecorded_height_between_source_patches_is_rejected(self):
        self.save_evidence({'schema':'rhg.layout_surface_feedback.v1', 'records':{
            'rug-key': {'identity':self.identity,
                        'upward_planes':[{'height_m':.0041}, {'height_m':.0046}]}}})
        receipt=self.rows[1]['floor_cover_contact_evidence'][0]
        receipt.update(source_evidence_sha256=self.sha, measured_cover_plane_z_m=.0043)
        self.assert_rejected()
