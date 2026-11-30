import copy,hashlib,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=(Path(__file__).resolve().parents[1] / 'src')
F=(ROOT.parents[2]/'candidate4/tree') if (ROOT/'candidate').is_dir() else ROOT
SOURCE=ROOT/'candidate' if (ROOT/'candidate').is_dir() else ROOT
sys.path[:0]=[str(SOURCE),str(F),str(F/'engine/source/scripts/internal/scene_generation/real_assets'),str(F/'engine')]
import source_admission_precheck as pre
import furnishing_suitability as size
I=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
ENTITY=dict(entity_id='outdoor',role='dining_table',category='dining_table',furnishing_function='outdoor_surface')
GOOD=dict(evidence_verification='current_bytes_verified',match_status='exact_source_runtime_and_canonical_frame')

class FakeReader:
    def __init__(self,row):
        self.by_asset={'a':[row]};self.calls=[];self.verified_result=GOOD;self.verification_reason=None;self.tampered=False
    def consume(self,candidate,request,entity,verify_files=True):
        self.calls.append(verify_files)
        if verify_files and self.tampered:return None,'selected_source_bytes_changed'
        return (copy.deepcopy(self.verified_result),self.verification_reason) if verify_files else ({},None)

class OutdoorPrecheckTests(unittest.TestCase):
    def setUp(self):
        self.row=dict(asset_id='a',record_id='record',identity={
            'source':dict(status='verified',value=dict(sha256='a'*64,uri='/source.glb')),
            'runtime':dict(status='verified',value=dict(sha256='b'*64,uri='/runtime.glb')),
            'canonical_transform':dict(status='verified',value=dict(matrix_row_major=I))},
            attributes=dict(geometry=dict(status='measured',value=dict(dimensions_xyz_m=[1.4,.7,.75]))))
        self.hit=dict(asset_id='a',appearance_observation=dict(source_sha256='a'*64,runtime_sha256='b'*64),
            source_admission_projection='native_annotation_entry_v1',source_admission_metadata=dict(canonical_transform=I))
        self.reader=FakeReader(self.row)
        self.entity=copy.deepcopy(ENTITY)
    def check(self):
        stack=[patch('style_attribute_consumer.load_attribute_releases',return_value=self.reader),
            patch('semantic_eligibility.source_semantic_evidence',return_value={}),
            patch('semantic_eligibility.candidate_suitability',return_value=None),
            patch('joint_layout.annotation_blocker_reason',return_value=None),
            patch('annotation_retrieval.build_candidate',side_effect=lambda x,**kw:copy.deepcopy(x)),
            patch('source_admission_precheck.task_candidate_reason',return_value=None)]
        for x in stack:x.start();self.addCleanup(x.stop)
        checker=pre.build_precheck(dict(attribute_release='fixture'));self.checker=checker
        before=copy.deepcopy((self.hit,self.entity,self.row))
        reason=checker(self.hit,dict(entities=[self.entity]),self.entity)
        self.assertEqual(before,(self.hit,self.entity,self.row))
        return reason,checker.last_result
    def test_verified_exact_source_is_rejected_before_preparation(self):
        reason,audit=self.check();self.assertEqual(reason,'outdoor_table_too_large_for_balcony')
        self.assertTrue(audit['current_bytes_verified']);self.assertFalse(audit['geometry_qualified'])
        self.assertEqual(self.reader.calls,[False,True])
    def test_unverified_discovery_dimensions_do_not_reject(self):
        self.row['attributes']['geometry']['status']='inferred'
        self.assertIsNone(self.check()[0]);self.assertNotIn(True,self.reader.calls)
    def test_missing_observed_identity_defers(self):
        self.hit.pop('appearance_observation');self.assertIsNone(self.check()[0]);self.assertNotIn(True,self.reader.calls)
    def test_unknown_staging_frame_defers(self):
        self.hit['source_admission_metadata'].pop('canonical_transform');self.assertIsNone(self.check()[0])
    def test_other_staging_frame_defers(self):
        self.hit['source_admission_metadata']['canonical_transform']=I[:];self.hit['source_admission_metadata']['canonical_transform'][0]=-1
        self.assertIsNone(self.check()[0])
    def test_scale_frame_defers_even_when_equal(self):
        matrix=I[:];matrix[0]=2;self.row['identity']['canonical_transform']['value']['matrix_row_major']=matrix
        self.hit['source_admission_metadata']['canonical_transform']=matrix;self.assertIsNone(self.check()[0])
    def test_arbitrary_rotation_defers(self):
        matrix=I[:];matrix[0]=matrix[5]=.70710678;matrix[1]=-.70710678;matrix[4]=.70710678
        self.row['identity']['canonical_transform']['value']['matrix_row_major']=matrix;self.hit['source_admission_metadata']['canonical_transform']=matrix
        self.assertIsNone(self.check()[0])
    def test_source_bytes_changed_defers_without_false_size_proof(self):
        self.reader.tampered=True;reason,audit=self.check();self.assertIsNone(reason)
        self.assertFalse(audit['current_bytes_verified']);self.assertEqual(audit['dimension_precheck']['status'],'deferred')
    def test_native_verification_failure_does_not_size_reject(self):
        self.reader.verification_reason='measured_dimensions_mismatch';self.assertIsNone(self.check()[0])
    def test_metadata_only_result_does_not_size_reject(self):
        self.reader.verified_result=dict(GOOD,evidence_verification='sealed_release_metadata_only_pending_selection')
        self.assertIsNone(self.check()[0])
    def test_ambiguous_release_is_not_size_rejected(self):
        self.reader.by_asset['a'].append(copy.deepcopy(self.row));self.assertIsNone(self.check()[0])
    def test_core_dining_table_unaffected(self):
        self.entity.pop('furnishing_function');self.assertIsNone(self.check()[0]);self.assertNotIn(True,self.reader.calls)
    def test_exact_hard_boundary_is_kept_not_soft_09(self):
        self.row['attributes']['geometry']['value']['dimensions_xyz_m']=[1,.95,.75]
        self.assertIsNone(self.check()[0]);self.assertNotIn(True,self.reader.calls)
    def test_axis_swap_uses_same_max_horizontal_dimension(self):
        self.row['attributes']['geometry']['value']['dimensions_xyz_m']=[.7,1.4,.75]
        self.assertEqual(self.check()[0],'outdoor_table_too_large_for_balcony')
    def test_single_rule_controls_precheck_and_final_gate(self):
        with patch.object(size,'OUTDOOR_TABLE_HARD_MAX_M',1.5):
            self.assertIsNone(self.check()[0])
            self.assertNotIn('outdoor_table_too_large_for_balcony',size._hard_size_reasons(self.entity,dict(dimensions_m=[1.4,.7,.75]),dict(dimensions_m=[3,3,3]),dict(dimensions_m=[3,3]),{}))
    def test_helper_unknown_invalid_and_bool_dimensions_defer(self):
        for dims in [None,[1,2],[-1,2,3],[float('nan'),2,3],[True,2,3]]:
            with self.subTest(dims=dims):self.assertIsNone(size.outdoor_table_size_rejection(self.entity,dims))
    def test_native_2mm_measurement_margin_keeps_borderline(self):
        self.row['attributes']['geometry']['value']['dimensions_xyz_m']=[1.001,.8,.75]
        self.assertIsNone(self.check()[0]);self.assertNotIn(True,self.reader.calls)
    def test_explicit_other_transform_or_record_pin_defers(self):
        candidate=dict(asset_sha256='a'*64,runtime_sha256='b'*64,canonical_transform=I)
        for pin in [dict(canonical_transform=[2*x for x in I]),dict(record_id='specific'),dict(runtime_sha256='c'*64)]:
            with self.subTest(pin=pin):
                self.assertFalse(pre._source_size_pin_compatible(dict(furniture=[dict(entity_id='outdoor',**pin)]),self.entity,candidate))
    def test_real_controller_skips_large_source_but_keeps_qualified_small_table(self):
        self.check()  # Keep the native metadata/byte-verification boundaries patched.
        small_row=copy.deepcopy(self.row);small_row.update(asset_id='b',record_id='small-record')
        small_row['identity']['source']['value']['sha256']='c'*64
        small_row['identity']['runtime']['value']['sha256']='d'*64
        small_row['attributes']['geometry']['value']['dimensions_xyz_m']=[.8,.8,.75]
        self.reader.by_asset['b']=[small_row]
        small_hit=copy.deepcopy(self.hit);small_hit.update(asset_id='b')
        small_hit['appearance_observation']=dict(source_sha256='c'*64,runtime_sha256='d'*64)
        rows=[self.hit,small_hit]
        request=dict(entities=[dict(self.entity,room_id='balcony')],furniture=[dict(entity_id='outdoor')])
        spec=dict(rooms=[dict(room_id='balcony',bounds_m=[0,0,3,3])],style={})
        cat=dict(small=dict(asset_id='b',dimensions_m=[.8,.8,.75],asset_sha256='c'*64,runtime_sha256='d'*64))
        def bind(rt,req):
            out=copy.deepcopy(req);out['furniture'][0].update(candidate_record_ids=['small'],candidate_asset_ids=['b'])
            return out,dict(entities=[])
        def retrieve(*args,**kwargs):
            return dict(status='ok',errors=[],needs=[dict(entity_id='outdoor',ranked_assets=rows,hits=rows)])
        from dynamic_selection import prepare_dynamic_domains
        outcomes=[]
        for source_check in [lambda *args:None,self.checker]:
            calls=[]
            def activate(rt,pending,out):
                calls.extend(x['asset_id'] for x in pending);return dict(status='ok',assets=[])
            with tempfile.TemporaryDirectory() as td:
                _,out,report=prepare_dynamic_domains(dict(annotation_index='fixture'),request,spec,Path(td),seed=1,max_rounds=1,
                    retrieve=retrieve,bind=bind,load_catalog=lambda rt:cat,activate=activate,
                    qualify=lambda *a:None,source_precheck=source_check,layout_cache_check=lambda *a:({},dict(passed=True)),
                    installation_bind=lambda req,cat:(req,{}))
            outcomes.append((calls,out,report))
        self.assertEqual(outcomes[0][0],['a'])
        self.assertEqual(outcomes[1][0],[])
        self.assertTrue(outcomes[1][2]['passed'])
        self.assertEqual(outcomes[1][1]['furniture'][0]['candidate_asset_ids'],['b'])
    def test_signed_axis_matrix_scope(self):
        self.assertTrue(pre._unscaled_axis_frame([1,0,0,0,0,0,-1,0,0,1,0,0,0,0,0,1]))
        for idx in [3,7,11,12]:
            a=I[:];a[idx]=1;self.assertFalse(pre._unscaled_axis_frame(a))

if __name__=='__main__':unittest.main(verbosity=2)
