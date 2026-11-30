"""Real SelectionSession binding must ignore only derived index writes."""
import hashlib,json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=(Path(__file__).resolve().parents[1] / 'src')
RA=ROOT/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(ROOT),str(RA)]
from style_attribute_consumer import load_attribute_releases
import selection_session_cache as session_module
from selection_session_cache import SelectionSession

class AttributeSessionCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source=self.root/'records.jsonl';self.cache=self.root/'derived-index'
        self.cert=self.root/'front-certificate.json';self.cert.write_text('{"checked":true}')
        cert_sha=hashlib.sha256(self.cert.read_bytes()).hexdigest()
        self.rows=[{'schema_version':'1.0.0','scope_sha256':'s','record_id':str(i),'asset_id':str(i),
            'attributes':{'functional_front':{'status':'inferred','value':{'certificate':'front'},'evidence':['front']}},
            'evidence_registry':{'front':{'uri':str(self.cert),'sha256':cert_sha,'kind':'functional_front'}}} for i in range(3)]
        self.source.write_text('\n'.join(json.dumps(r) for r in self.rows)+'\n')
        receipt={'scope_sha256':'s','release':'test','artifacts':{'records.jsonl':{'uri':str(self.source),'sha256':hashlib.sha256(self.source.read_bytes()).hexdigest()}}}
        (self.root/'delivery.json').write_text(json.dumps(receipt))
        self.runtime={'attribute_release':str(self.source),'attribute_index_cache_root':str(self.cache)}
        self.env=patch.dict(os.environ,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)})
        self.env.start();self.addCleanup(self.env.stop)
        self.calls=[]
    def bind_loader(self,runtime,request):
        reader=load_attribute_releases(runtime['attribute_release'])
        self.calls.append(dict(reader.rows.stats))
        return {'record':reader.rows['0'],'request':request}
    def test_old_input_classification_reproduces_cold_failure(self):
        with patch.object(session_module,'_OUTPUTS',session_module._OUTPUTS-{'attribute_index_cache_root'}):
            with self.assertRaisesRegex(ValueError,'session_input_changed_during_bind'):
                SelectionSession().bind(self.runtime,{'id':1},self.bind_loader)
        self.assertTrue(list(self.cache.glob('*.index.json')))
    def test_bind_cold_index_creation_and_session_hit(self):
        session=SelectionSession()
        loader=self.bind_loader  # Session identity includes the callable object.
        first=session.bind(self.runtime,{'id':1},loader)
        second=session.bind(self.runtime,{'id':1},loader)
        self.assertEqual(first,second)
        self.assertIsNot(first,second)
        self.assertFalse(self.calls[0]['index_cache_hit'])
        self.assertEqual(len(self.calls),1)
        self.assertEqual(session.stats['bind']['hits'],1)
        self.assertTrue(list(self.cache.glob('*.index.json')))
    def test_source_change_during_bind_still_raises(self):
        def changing(runtime,request):
            result=self.bind_loader(runtime,request)
            self.source.write_bytes(self.source.read_bytes()+b'\n')
            return result
        with self.assertRaisesRegex(ValueError,'session_input_changed_during_bind'):
            SelectionSession().bind(self.runtime,{},changing)
    def test_source_change_after_bind_still_fails_original_hash_gate(self):
        session=SelectionSession()
        loader=self.bind_loader
        session.bind(self.runtime,{},loader)
        self.source.write_bytes(self.source.read_bytes()+b'\n')
        with self.assertRaisesRegex(ValueError,'Published attribute release hash mismatch'):
            session.bind(self.runtime,{},loader)
    def test_certificate_change_invalidates_session_and_is_rejected_by_native_reader(self):
        session=SelectionSession()
        reader=session.attribute_reader(self.runtime,load_attribute_releases)
        self.assertEqual(reader.field(reader.rows['0'],'attributes','functional_front',{'inferred'}),{'certificate':'front'})
        self.cert.write_text('{"checked":false,"changed":true}')
        changed=session.attribute_reader(self.runtime,load_attribute_releases)
        self.assertIsNot(reader,changed)
        self.assertEqual(session.stats['attribute_reader']['loads'],2)
        with self.assertRaisesRegex(ValueError,'evidence_hash_mismatch'):
            changed.field(changed.rows['0'],'attributes','functional_front',{'inferred'})
    def test_attribute_reader_keeps_all_certificate_dependencies_without_decoding(self):
        session=SelectionSession()
        reader=session.attribute_reader(self.runtime,load_attribute_releases)
        self.assertEqual(reader.rows.stats['decoded_rows'],0)
        self.assertIn(str(self.cert),session._entries['attribute_reader']['dependencies'])
if __name__=='__main__':unittest.main()
