"""Typed reconciliation of independently measured, file-bound cooktop seams."""
import copy
import gzip
import hashlib
import importlib
import json
from pathlib import Path
import tempfile
import unittest

from engine import feedback, geometry_validation as geometry
from engine import saved_mesh_seams


class SeamFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(Path(feedback.__file__).resolve(),
                         Path(__file__).resolve().parents[1]/'feedback.py')
        temporary=tempfile.TemporaryDirectory(prefix='seam_feedback_')
        self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        self.fixture=importlib.import_module(
            'engine.tests.test_saved_mesh_seams').SavedMeshSeamTests()

    @staticmethod
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def measured(self, *, center_vertex=False, open_parent=False, **fixture_options):
        manifest,payload=self.fixture.fixture(center_vertex=center_vertex,**fixture_options)
        manifest['floor_plan']=dict(rooms=[dict(room_id='kitchen',bounds_m=[-3,-3,3,3])])
        if open_parent:
            payload['meshes'][1]['triangles']=payload['meshes'][1]['triangles'][2:]
        scene=self.root/'scene.blend'
        scene.write_bytes(b'independent-saved-scene-fixture')
        payload['source_blend_sha256']=self.digest(scene)
        payload['source_runtime_sha256']='a'*64
        mesh=self.root/'physical_meshes.json.gz'
        with gzip.open(mesh,'wt') as stream:json.dump(payload,stream)
        # The real audit worker crosses a JSON file boundary before feedback.
        if open_parent:
            # Keep the open parent unresolved: no collision proxy for it.
            from unittest.mock import patch
            with patch.object(geometry,'_proxy_solid',return_value=(None,None)):
                raw=geometry.audit_meshes(manifest,payload,{})
        else:
            raw=geometry.audit_meshes(manifest,payload,{})
        evidence=json.loads(json.dumps(raw))
        evidence['provenance'].update(scene_path=str(scene),mesh_path=str(mesh),mesh_sha256=self.digest(mesh))
        evidence.update(schema=geometry.SCHEMA,status='measured' if evidence['complete'] else 'pending',
            inputs_unchanged=True,manifest_fingerprint=geometry.fingerprint(manifest),
            scene_sha256=self.digest(scene),physical_qualified=False,whole_task_acceptance=False,
            result_path=str(self.root/'result.json'))
        pins={str(p):self.digest(p) for p in
              (scene,mesh,Path(geometry.__file__),Path(saved_mesh_seams.__file__))}
        evidence['input_sha256']=pins
        self.rebind(evidence)
        return manifest,evidence

    def rebind(self,evidence):
        path=self.root/'solid_audit.json'
        audit={k:copy.deepcopy(evidence[k]) for k in
               ('contact_checks','entity_checks','provenance')}
        path.write_text(json.dumps(audit,allow_nan=True))
        evidence['input_sha256'][str(path)]=self.digest(path)

    @staticmethod
    def contact(evidence):
        return evidence['contact_checks'][1]

    def reconciles(self,manifest,evidence):
        entities={r['entity_id']:r for r in manifest['entities']}
        return feedback._measured_contact(entities['cooktop'],entities,self.contact(evidence),
            evidence['entity_checks']['cooktop'],evidence)

    def test_real_geometry_seam_measurement_reconciles_with_raw_area(self):
        manifest,evidence=self.measured()
        self.assertTrue(self.contact(evidence)['passed'])
        self.assertGreater(self.contact(evidence)['unsupported_area_m2'],0)
        self.assertTrue(self.reconciles(manifest,evidence))
        self.assertTrue(feedback.geometry_scope_supported(manifest,evidence,['counter','cooktop']))

    def test_misses_only_in_proven_unsupported_partition_reconcile(self):
        manifest,evidence=self.measured(center_vertex=True)
        self.assertIn(None,self.contact(evidence)['gaps_m'])
        self.assertTrue(self.reconciles(manifest,evidence))

    def test_inclusive_policy_endpoints_from_actual_mesh_measurement(self):
        manifest,evidence=self.measured(width=.01,
            child_bounds=([-.1,-.234,.9],[.1,.234,1.]))
        self.assertAlmostEqual(self.contact(evidence)['support_coverage'],.95)
        self.assertTrue(self.reconciles(manifest,evidence))

    def test_stale_mesh_or_scene_stays_rejected_by_scope_provenance(self):
        for name in ('scene.blend','physical_meshes.json.gz'):
            manifest,evidence=self.measured()
            (self.root/name).write_bytes(b'changed bytes after measurement')
            with self.subTest(name=name):
                self.assertFalse(feedback.geometry_scope_supported(manifest,evidence,['counter','cooktop']))

    def test_native_raw_triangle_method_allowed_only_with_valid_seam(self):
        manifest,evidence=self.measured(open_parent=True)
        contact=self.contact(evidence)
        self.assertEqual(contact['method'],'saved_triangle_extreme_vertices_and_face_centroids_rays')
        self.assertTrue(self.reconciles(manifest,evidence))
        self.assertFalse(feedback.geometry_scope_supported(manifest,evidence,['counter','cooktop']))
        self.assertFalse(evidence['geometry_passed'])
        self.assertFalse(evidence['physical_qualified'])

    def test_contact_false_cannot_be_hidden_by_valid_seam_fields(self):
        manifest,evidence=self.measured()
        self.contact(evidence)['passed']=False
        evidence['entity_checks']['cooktop']['contact_passed']=False
        self.rebind(evidence)
        self.assertFalse(self.reconciles(manifest,evidence))

    def test_negative_raw_gap_fails_even_in_unsupported_partition(self):
        for gap in (-1e-15,-1e-7,-.001):
            manifest,evidence=self.measured(center_vertex=True)
            contact=self.contact(evidence)
            index=contact['seam_bridging']['unsupported_sample_indices'][0]
            contact['gaps_m'][index]=gap
            self.rebind(evidence)
            with self.subTest(gap=gap):self.assertFalse(self.reconciles(manifest,evidence))

    def test_supported_partition_rejects_miss_excess_and_negative(self):
        for gap in (None,1.01e-5,-1e-15):
            manifest,evidence=self.measured(center_vertex=True)
            contact=self.contact(evidence)
            unsupported=contact['seam_bridging']['unsupported_sample_indices']
            index=next(i for i in range(len(contact['gaps_m'])) if i not in unsupported)
            contact['gaps_m'][index]=gap
            self.rebind(evidence)
            with self.subTest(gap=gap):self.assertFalse(self.reconciles(manifest,evidence))

    def test_partition_indices_are_unique_integer_bounded_and_counted(self):
        for indices in ([True],[1.0],[-1],[999],[3,3],[],[None]):
            manifest,evidence=self.measured(center_vertex=True)
            self.contact(evidence)['seam_bridging']['unsupported_sample_indices']=indices
            self.rebind(evidence)
            with self.subTest(indices=indices):self.assertFalse(self.reconciles(manifest,evidence))

    def test_invalid_typed_or_inconsistent_seam_numbers_fail_even_when_repinned(self):
        changes={
            'maximum_allowed_width_m':(.02,True,float('nan')),
            'maximum_unsupported_width_m':(.010001,0.,-.001,float('inf'),True),
            'minimum_actual_support_fraction':(.9,True),
            'actual_support_fraction':(.94,1.01,True,float('nan')),
            'actual_support_area_m2':(0.,-.1,1.,True),
            'unsupported_projection_area_m2':(0.,-.1,.1,True),
            'bottom_area_m2':(0.,-.1,10.,True),
            'actual_contact_tolerance_m':(.005,0.,True),
            'minimum_actual_contact_gap_m':(-1e-15,1e-6,True),
            'maximum_actual_contact_gap_m':(-1e-15,1.01e-5,True),
            'supported_sample_count':(True,-1,0,999,1.0),
            'unsupported_sample_count':(True,-1,999,0.0),
        }
        for field,values in changes.items():
            for value in values:
                manifest,evidence=self.measured(center_vertex=True)
                self.contact(evidence)['seam_bridging'][field]=value
                self.rebind(evidence)
                with self.subTest(field=field,value=value):
                    self.assertFalse(self.reconciles(manifest,evidence))

    def test_policy_method_scope_and_semantics_must_match(self):
        for field,value in (('policy','generic_hole_fill'),('method','native_receipt_pass'),
                ('physical_qualified',True),('whole_task_acceptance',True),
                ('physical_stability','passed'),('source_region_modified',True)):
            manifest,evidence=self.measured()
            self.contact(evidence)['seam_bridging'][field]=value
            self.rebind(evidence)
            with self.subTest(field=field):self.assertFalse(self.reconciles(manifest,evidence))
        for side,field,value in ((1,'role','cup'),(1,'layout_slot_id','table_cup'),
                (0,'layout_slot_id','table'),(1,'supported_by_entity_id',None),
                (1,'uniform_scale',.5)):
            manifest,evidence=self.measured()
            manifest['entities'][side][field]=value
            with self.subTest(side=side,field=field):self.assertFalse(self.reconciles(manifest,evidence))

    def test_outer_contact_fields_must_agree_with_seam_areas(self):
        for field,value in (('unsupported_area_m2',0.),('support_coverage',1.),
                ('flat_contact_region_checked',False),('sample_count',999),
                ('expected_gap_m',True),('entity_id','unrelated')):
            manifest,evidence=self.measured()
            self.contact(evidence)[field]=value
            self.rebind(evidence)
            with self.subTest(field=field):self.assertFalse(self.reconciles(manifest,evidence))

    def test_missing_or_changed_code_pin_rejects_seam(self):
        for module in (geometry,saved_mesh_seams):
            for value in (None,'0'*64):
                manifest,evidence=self.measured()
                path=str(Path(module.__file__))
                if value is None:evidence['input_sha256'].pop(path)
                else:evidence['input_sha256'][path]=value
                with self.subTest(module=module.__name__,value=value):
                    self.assertFalse(self.reconciles(manifest,evidence))

    def test_measurement_must_match_bound_audit_not_only_its_pass_flag(self):
        for change in ('receipt','contact','summary','provenance','path'):
            manifest,evidence=self.measured()
            if change=='receipt':(self.root/'solid_audit.json').write_text('{}')
            elif change=='contact':self.contact(evidence)['seam_bridging']['maximum_unsupported_width_m']=.004
            elif change=='summary':evidence['entity_checks']['cooktop']['solid_complete']=False
            elif change=='provenance':evidence['provenance']['mesh_fingerprint']='0'*64
            else:evidence['input_sha256'].pop(str(self.root/'solid_audit.json'))
            with self.subTest(change=change):self.assertFalse(self.reconciles(manifest,evidence))

    def test_bad_world_corridor_fields_fail_even_when_repinned(self):
        for value in ([],None,[[[0,0],[1,0],[1,float('nan')],[0,0]]],
                [[[0,0],[1,0],[2,0],[0,0]]],[[[0,0],[1,0],[1,1]]]):
            manifest,evidence=self.measured()
            self.contact(evidence)['seam_bridging']['seam_polygons_world_xy_m']=value
            self.rebind(evidence)
            with self.subTest(value=value):self.assertFalse(self.reconciles(manifest,evidence))

    def test_raw_method_metadata_is_typed_and_does_not_select_other_targets(self):
        for field,value in (('direction',[False,0.,-1.]),('direction',[0.,0.,1.]),
                ('accepted_gap_range_m',[False,1e-5]),('accepted_gap_range_m',[0.,.005]),
                ('target_selection','nearest_contact_plane'),('measurement_backend','native_receipt')):
            manifest,evidence=self.measured(open_parent=True)
            self.contact(evidence)[field]=value
            self.rebind(evidence)
            with self.subTest(field=field,value=value):self.assertFalse(self.reconciles(manifest,evidence))

    def test_reported_width_must_match_independently_measured_world_corridor(self):
        manifest,evidence=self.measured()
        self.contact(evidence)['seam_bridging']['maximum_unsupported_width_m']=.004
        self.rebind(evidence)
        self.assertFalse(self.reconciles(manifest,evidence))

    def test_reconciliation_preserves_all_inputs_and_pending_flags(self):
        manifest,evidence=self.measured(open_parent=True)
        before=copy.deepcopy((manifest,evidence))
        self.assertTrue(self.reconciles(manifest,evidence))
        self.assertFalse(feedback.geometry_scope_supported(manifest,evidence,['counter','cooktop']))
        self.assertEqual((manifest,evidence),before)


if __name__=='__main__':unittest.main()
