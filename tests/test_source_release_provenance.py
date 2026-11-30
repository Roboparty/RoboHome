import copy,hashlib,json,tempfile,unittest,sys
from pathlib import Path
ROOT=(Path(__file__).resolve().parents[1] / 'src')
sys.path.insert(0,str(ROOT/'engine/source/scripts/internal/scene_generation/real_assets'))
from source_release_preparation import verify_candidates
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
class SourceReleaseProvenanceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(prefix='provenance_');self.addCleanup(self.tmp.cleanup);self.p=Path(self.tmp.name)
  self.source=self.p/'source.bin';self.source.write_bytes(b'real-source')
  self.dep=self.p/'dep.bin';self.dep.write_bytes(b'dep')
  self.frame=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
  self.row=dict(asset_id='asset',source_release_record_id='record',canonical_path=str(self.source),runtime_path=str(self.source),asset_sha256=sha(self.source),runtime_sha256=sha(self.source),canonical_transform=self.frame)
  self.record=dict(asset_id='asset',record_id='record',processing={'pool_status':'prepared'},identity={'source':{'value':{'sha256':sha(self.source)}},'runtime':{'value':{'sha256':sha(self.source)}},'canonical_transform':{'value':{'matrix_row_major':self.frame}},'dependencies':{'value':[{'uri':str(self.dep),'sha256':sha(self.dep)}]}})
  self.seal()
 def seal(self):
  self.records=self.p/'records.jsonl';self.records.write_text(json.dumps(self.record)+'\n')
  self.delivery=self.p/'delivery.json';self.delivery.write_text(json.dumps({'artifacts':{'records.jsonl':{'uri':str(self.records),'sha256':sha(self.records)}}}))
  self.pin={'delivery':str(self.delivery),'sha256':sha(self.delivery)}
 def run_verify(self):return verify_candidates([self.row],self.pin)
 def test_attaches_verified_pointer(self):
  before=copy.deepcopy(self.row);result=self.run_verify();ptr=result[0].pop('source_attribute_release')
  self.assertEqual(result[0],before);self.assertEqual(ptr,dict(self.pin,records_sha256=sha(self.records)))
 def test_untrusted_pointer_replaced(self):
  self.row['source_attribute_release']={'delivery':'untrusted'};self.assertEqual(self.run_verify()[0]['source_attribute_release']['sha256'],self.pin['sha256'])
 def test_delivery_change_rejected(self):
  self.delivery.write_text('{}')
  with self.assertRaises(ValueError):self.run_verify()
  self.assertNotIn('source_attribute_release',self.row)
 def test_records_change_rejected(self):
  self.records.write_text('{}')
  with self.assertRaises(ValueError):self.run_verify()
 def test_source_change_rejected(self):
  self.source.write_bytes(b'changed')
  with self.assertRaises(ValueError):self.run_verify()
 def test_dependency_change_rejected(self):
  self.dep.write_bytes(b'changed')
  with self.assertRaises(ValueError):self.run_verify()
 def test_asset_identity_mismatch(self):
  self.row['asset_id']='other'
  with self.assertRaises(ValueError):self.run_verify()
 def test_frame_mismatch(self):
  self.row['canonical_transform']=[0]*16
  with self.assertRaises(ValueError):self.run_verify()
 def test_batch_failure_atomic(self):
  other=copy.deepcopy(self.row);other['asset_id']='other'
  with self.assertRaises(ValueError):verify_candidates([self.row,other],self.pin)
  self.assertNotIn('source_attribute_release',self.row)
 def test_unprepared_release_rejected(self):
  self.record['processing']['pool_status']='failed';self.seal()
  with self.assertRaises(ValueError):self.run_verify()
if __name__=='__main__':unittest.main()
