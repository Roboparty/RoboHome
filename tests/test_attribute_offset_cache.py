"""Regression tests for the opt-in attribute offset index."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

RA=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0,str(RA))
from style_attribute_consumer import AttributeRelease
from verified_attribute_index import load_indexed_rows

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

class AttributeOffsetIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.source=self.root/'records.jsonl'
        self.cache=self.root/'cache'
        self.records=[{'schema_version':'1.0.0','scope_sha256':'scope',
          'record_id':str(i),'asset_id':'asset'+str(i//2),
          'identity':{},'attributes':{'mutable':[i]}} for i in range(5)]
        self.write(self.records)
    def write(self,records):
        self.source.write_text('\n'.join(json.dumps(r) for r in records)+'\n')
        self.delivery={'scope_sha256':'scope','release':'test','artifacts':{
          'records.jsonl':{'uri':str(self.source),'sha256':digest(self.source)}}}
        (self.root/'delivery.json').write_text(json.dumps(self.delivery))
    def load(self):
        return load_indexed_rows(self.source,self.delivery,digest(self.source),self.cache)
    def test_cold_warm_same_rows_and_asset_order(self):
        a,aa,scope=self.load()
        self.assertFalse(a.stats['index_cache_hit'])
        b,ba,_=self.load()
        self.assertTrue(b.stats['index_cache_hit'])
        self.assertEqual(scope,'scope')
        self.assertEqual(list(b),['0','1','2','3','4'])
        self.assertEqual([b[k] for k in b],self.records)
        self.assertEqual(ba['asset0'],self.records[:2])
        self.assertEqual(ba['asset0'],aa['asset0'])
    def test_lazy_lookup_and_membership(self):
        r,a,_=self.load()
        self.assertIn('4',r)
        self.assertEqual(r.stats['decoded_rows'],0)
        self.assertEqual(a['asset0'],self.records[:2])
        self.assertEqual(r.stats['decoded_rows'],2)
    def test_mutable_rows_shared_with_asset_view(self):
        r,a,_=self.load()
        a['asset0'][0]['attributes']['mutable'].append(99)
        self.assertEqual(r['0']['attributes']['mutable'],[0,99])
        other,_,_=self.load()
        self.assertEqual(other['0']['attributes']['mutable'],[0])
    def test_source_mutation_rejected_during_lazy_read(self):
        r,a,_=self.load()
        self.source.write_text(self.source.read_text().replace('mutable','changed'))
        with self.assertRaisesRegex(ValueError,'changed after|differs from source bytes'):
            r['1']
    def test_corrupted_index_rebuilt(self):
        self.load()
        p=next(self.cache.glob('*.index.json'))
        p.write_text('{}')
        r,_,_=self.load()
        self.assertFalse(r.stats['index_cache_hit'])
        self.assertEqual(r['4'],self.records[4])
    def test_corrupted_receipt_rebuilt(self):
        self.load()
        next(self.cache.glob('*.receipt.json')).write_text('{}')
        r,_,_=self.load()
        self.assertFalse(r.stats['index_cache_hit'])
        self.assertEqual(r['1'],self.records[1])
    def test_duplicate_record_even_if_not_requested(self):
        self.write(self.records+[self.records[-1]])
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            self.load()
    def test_invalid_schema_even_if_not_requested(self):
        self.records[-1]['schema_version']='broken'
        self.write(self.records)
        with self.assertRaisesRegex(ValueError,'schema'):
            self.load()
    def test_invalid_scope_even_if_not_requested(self):
        self.records[-1]['scope_sha256']='wrong'
        self.write(self.records)
        with self.assertRaises(ValueError):
            self.load()
    def test_release_hash_gate_retained(self):
        self.source.write_text(self.source.read_text()+' ')
        with patch.dict(os.environ,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)}):
            with self.assertRaisesRegex(ValueError,'hash mismatch'):
                AttributeRelease(self.source)
    def test_opt_in_default_and_active_equivalent(self):
        with patch.dict(os.environ,{},clear=False):
            os.environ.pop('RHG_ATTRIBUTE_INDEX_CACHE',None)
            eager=AttributeRelease(self.source)
        with patch.dict(os.environ,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)}):
            lazy=AttributeRelease(self.source)
        self.assertEqual(dict(eager.rows),dict(lazy.rows))
        self.assertEqual(dict(eager.by_asset),dict(lazy.by_asset))
    def test_empty_source_preserves_none_scope(self):
        self.write([])
        r,_,scope=self.load()
        self.assertEqual(len(r),0)
        self.assertIsNone(scope)

    def test_top_level_replacement_preserves_original_asset_references(self):
        r,a,_=self.load()
        replacement=dict(self.records[0],attributes={'mutable':['replacement']})
        r['0']=replacement
        self.assertIs(r['0'],replacement)
        self.assertEqual(a['asset0'],self.records[:2])
        self.assertIsNot(a['asset0'][0],replacement)
        self.assertIs(a['asset0'][1],r['1'])
    def test_top_level_delete_preserves_original_asset_references(self):
        r,a,_=self.load()
        del r['0']
        self.assertNotIn('0',r)
        self.assertEqual(a['asset0'],self.records[:2])
        self.assertIs(a['asset0'][1],r['1'])
    def test_top_level_insert_does_not_change_independent_asset_index(self):
        r,a,_=self.load()
        r['new']={'record_id':'new','asset_id':'new_asset'}
        self.assertIn('new',r)
        self.assertNotIn('new_asset',a)
        self.assertEqual(len(a),3)
    def test_unavailable_cache_directory_falls_back_observably(self):
        self.cache.write_text('a file is not a directory')
        with patch.dict(os.environ,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)}):
            with self.assertWarnsRegex(RuntimeWarning,'using eager loader'):
                reader=AttributeRelease(self.source)
        self.assertIsInstance(reader.rows,dict)
        self.assertEqual(list(reader.rows.values()),self.records)
        self.assertIn('FileExistsError',reader.index_cache_fallback_reason)
    def test_cache_disk_full_falls_back_observably(self):
        with patch.dict(os.environ,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)}):
            with patch('verified_attribute_index._atomic',side_effect=OSError(28,'No space left')):
                with self.assertWarnsRegex(RuntimeWarning,'No space left'):
                    reader=AttributeRelease(self.source)
        self.assertIsInstance(reader.rows,dict)
        self.assertEqual(list(reader.rows.values()),self.records)
        self.assertIn('No space left',reader.index_cache_fallback_reason)
    def test_validation_error_is_not_converted_to_fallback(self):
        self.records[-1]['scope_sha256']='wrong'
        self.write(self.records)
        with patch.dict(os.environ,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)}):
            with self.assertRaises(ValueError):
                AttributeRelease(self.source)

if __name__=='__main__':
    unittest.main()
