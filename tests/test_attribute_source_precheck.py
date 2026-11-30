"""Source metadata precheck accepts the real eager and indexed asset mappings."""
import hashlib,json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=(Path(__file__).resolve().parents[1] / 'src')
RA=ROOT/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(RA),str(ROOT),str(ROOT/'engine')]
from style_attribute_consumer import load_attribute_releases
from source_admission_precheck import build_precheck,_members
from selection_session_cache import SelectionSession

class AttributeSourcePrecheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.source=self.root/'records.jsonl';self.cache=self.root/'index'
        self.row={'schema_version':'1.0.0','scope_sha256':'s','record_id':'r','asset_id':'asset',
            'identity':{'source':{'status':'verified','value':{'sha256':'a'*64,'uri':str(self.root/'source.glb')}},
                        'runtime':{'status':'verified','value':{'sha256':'b'*64,'uri':str(self.root/'runtime.glb')}},
                        'canonical_transform':{'status':'verified','value':{'matrix_row_major':[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]}}},
            'attributes':{},'evidence_registry':{}}
        self.source.write_text(json.dumps(self.row)+'\n')
        receipt={'scope_sha256':'s','release':'test','artifacts':{'records.jsonl':{'uri':str(self.source),'sha256':hashlib.sha256(self.source.read_bytes()).hexdigest()}}}
        (self.root/'delivery.json').write_text(json.dumps(receipt))
        self.runtime={'attribute_release':str(self.source),'attribute_index_cache_root':str(self.cache)}
    def check_mode(self,indexed,hit=None,session=False):
        with patch.dict(os.environ,{},clear=False):
            if indexed:os.environ['RHG_ATTRIBUTE_INDEX_CACHE']=str(self.cache)
            else:os.environ.pop('RHG_ATTRIBUTE_INDEX_CACHE',None)
            checker=build_precheck(self.runtime,session=SelectionSession() if session else None)
            result=checker(hit or {'asset_id':'asset'},{},{'entity_id':'probe','role':'cabinet'})
            return result,checker.last_result
    def test_real_indexed_release_is_recognized_as_member(self):
        with patch.dict(os.environ,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)}):
            reader=load_attribute_releases(self.source)
            self.assertNotIsInstance(reader.by_asset,dict)
            self.assertEqual(list(_members(reader)),[reader])
    def test_indexed_and_eager_precheck_match_without_qualification_promotion(self):
        eager=self.check_mode(False)
        indexed=self.check_mode(True)
        self.assertEqual(eager,indexed)
        self.assertIsNone(indexed[0])
        self.assertEqual(indexed[1]['reason'],'source_precheck_geometry_metadata_pending')
        self.assertFalse(indexed[1]['geometry_qualified'])
        self.assertFalse(indexed[1]['current_bytes_verified'])
    def test_indexed_precheck_with_real_selection_session(self):
        self.assertEqual(self.check_mode(False,session=True),self.check_mode(True,session=True))
    def test_observed_identity_mismatch_is_still_rejected(self):
        hit={'asset_id':'asset','appearance_observation':{'source_sha256':'c'*64,'runtime_sha256':'d'*64}}
        eager=self.check_mode(False,hit)
        indexed=self.check_mode(True,hit)
        self.assertEqual(eager,indexed)
        self.assertEqual(indexed[0],'source_precheck_observed_variant_missing')
        self.assertEqual(indexed[1]['status'],'rejected')
    def test_missing_asset_is_still_deferred(self):
        hit={'asset_id':'absent'}
        self.assertEqual(self.check_mode(False,hit),self.check_mode(True,hit))
        self.assertEqual(self.check_mode(True,hit)[1]['reason'],'source_precheck_source_metadata_unavailable')
    def test_source_hash_change_is_still_rejected_before_precheck(self):
        self.source.write_bytes(self.source.read_bytes()+b'\n')
        for indexed in [False,True]:
            with self.subTest(indexed=indexed),self.assertRaisesRegex(ValueError,'Published attribute release hash mismatch'):
                self.check_mode(indexed)
if __name__=='__main__':unittest.main()
