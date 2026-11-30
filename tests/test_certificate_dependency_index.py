"""Certificate dependency projection preserves the real session invalidation contract."""
import copy
import hashlib
import json
import time
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
RA = ROOT/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(ROOT), str(RA)]
from style_attribute_consumer import load_attribute_releases
from selection_session_cache import SelectionSession, _paths


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def legacy_dependencies(rows):
    paths = set()
    for row in rows.values():
        front = (row.get('attributes', {}).get('functional_front', {}).get('value') or {})
        if isinstance(front, dict) and front.get('certificate'):
            paths.update(_paths(row.get('evidence_registry', {}).get(front['certificate'], {})))
    return paths


class CertificateDependencyIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root/'records.jsonl'
        self.cache = self.root/'index'
        self.certs = []
        self.rows = []
        for i in range(4):
            cert = self.root/('certificate_'+str(i)+'.json')
            cert.write_text(json.dumps({'certificate': i}))
            self.certs.append(cert)
            self.rows.append({'schema_version':'1.0.0','scope_sha256':'scope',
                'record_id':str(i),'asset_id':'asset'+str(i),
                'identity':{k:{'value':{'id':k}} for k in ('source','runtime','canonical_transform')},
                'attributes':{'functional_front':{'status':'inferred','value':{'certificate':'front'},'evidence':['front']}},
                'evidence_registry':{'front':{'uri':str(cert),'sha256':digest(cert),'kind':'functional_front'}}})
        self.publish()
        self.runtime = {'attribute_release':str(self.source),'attribute_index_cache_root':str(self.cache)}
        self.env = patch.dict(os.environ, {'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def publish(self):
        self.source.write_text('\n'.join(json.dumps(r) for r in self.rows)+'\n')
        self.delivery = self.root/'delivery.json'
        self.delivery.write_text(json.dumps({'scope_sha256':'scope','release':'test',
            'artifacts':{'records.jsonl':{'uri':str(self.source),'sha256':digest(self.source)}}}))

    def projected_dependencies(self, reader):
        return set(p for value in reader.rows.iter_front_certificate_evidence() for p in _paths(value))

    def test_cold_and_warm_keep_unrequested_dependencies_without_row_decode(self):
        expected = set(map(str,self.certs))
        for hit in (False, True):
            session = SelectionSession()
            reader = session.attribute_reader(self.runtime,load_attribute_releases)
            self.assertEqual(reader.rows.stats['index_cache_hit'],hit)
            self.assertEqual(reader.rows.stats['decoded_rows'],0)
            self.assertEqual(self.projected_dependencies(reader),expected)
            self.assertTrue(expected <= session._entries['attribute_reader']['dependencies'])
            self.assertIs(session.attribute_reader(self.runtime,load_attribute_releases),reader)
            self.assertEqual(session.stats['attribute_reader']['hits'],1)

    def test_inplace_mutation_and_top_level_edits_match_legacy_scan(self):
        reader = load_attribute_releases(self.source)
        extra = self.root/'replacement.json'
        extra.write_text('{}')
        reader.rows['0']['evidence_registry']['front']['uri'] = str(extra)
        reader.rows['1'] = copy.deepcopy(reader.rows['0'])
        del reader.rows['2']
        reader.rows['new'] = copy.deepcopy(reader.rows['3'])
        actual = self.projected_dependencies(reader)
        self.assertEqual(actual,legacy_dependencies(reader.rows))
        self.assertNotIn(str(self.certs[0]),actual)
        self.assertNotIn(str(self.certs[1]),actual)
        self.assertNotIn(str(self.certs[2]),actual)
        self.assertIn(str(extra),actual)

    def test_projection_values_cannot_contaminate_later_reads(self):
        reader = load_attribute_releases(self.source)
        values = list(reader.rows.iter_front_certificate_evidence())
        values[0]['uri'] = '/not/the/source/certificate'
        self.assertEqual(self.projected_dependencies(reader),set(map(str,self.certs)))
        self.assertEqual(reader.rows.stats['decoded_rows'],0)

    def test_unrequested_certificate_change_invalidates_session(self):
        session = SelectionSession()
        reader = session.attribute_reader(self.runtime,load_attribute_releases)
        self.assertEqual(reader.rows.stats['decoded_rows'],0)
        # same byte length as the original ('{"certificate": 3}'): detection is stat-based, so let the timestamp tick first
        time.sleep(.05)
        self.certs[-1].write_text('{"different":true}')
        changed = session.attribute_reader(self.runtime,load_attribute_releases)
        self.assertIsNot(changed,reader)
        self.assertEqual(session.stats['attribute_reader']['loads'],2)
        with self.assertRaisesRegex(ValueError,'evidence_hash_mismatch'):
            changed.field(changed.rows['3'],'attributes','functional_front',{'inferred'})

    def test_source_change_still_rejected_by_projection_and_loader(self):
        session = SelectionSession()
        reader = session.attribute_reader(self.runtime,load_attribute_releases)
        self.source.write_bytes(self.source.read_bytes()+b'\n')
        with self.assertRaisesRegex(ValueError,'source changed'):
            self.projected_dependencies(reader)
        with self.assertRaisesRegex(ValueError,'hash mismatch'):
            session.attribute_reader(self.runtime,load_attribute_releases)

    def test_functional_patch_registry_override_and_patch_invalidation(self):
        replacement = self.root/'patched-front.json'
        replacement.write_text('{"patched":true}')
        patch_path = self.root/'functional_patch.json'
        patch_path.write_text(json.dumps({'schema':'rhg.functional_attribute_patch.v1','records':[{
            'record_id':'0','identity':{k:v['value'] for k,v in self.rows[0]['identity'].items()},
            'attributes':{},'evidence_registry':{'front':{'uri':str(replacement),'sha256':digest(replacement),'kind':'functional_front'}}}]}))
        manifest = self.root/'releases.json'
        manifest.write_text(json.dumps({'schema':'rhg.attribute_release_set.v1',
            'releases':[{'delivery':str(self.delivery),'sha256':digest(self.delivery)}],
            'functional_patches':[{'path':str(patch_path),'sha256':digest(patch_path)}]}))
        runtime = dict(self.runtime,attribute_release=str(manifest))
        session = SelectionSession()
        reader = session.attribute_reader(runtime,load_attribute_releases)
        member = reader.releases[0]
        self.assertEqual(member.rows.stats['decoded_rows'],1)
        expected = set(map(str,self.certs[1:]))|{str(replacement)}
        self.assertEqual(self.projected_dependencies(member),expected)
        deps = session._entries['attribute_reader']['dependencies']
        self.assertTrue(expected <= deps)
        self.assertIn(str(patch_path),deps)
        self.assertNotIn(str(self.certs[0]),deps)
        patch_path.write_bytes(patch_path.read_bytes()+b'\n')
        with self.assertRaisesRegex(ValueError,'Functional attribute patch changed'):
            session.attribute_reader(runtime,load_attribute_releases)

    def test_eager_dictionary_fallback_preserves_dependencies(self):
        with patch.dict(os.environ,{},clear=False):
            os.environ.pop('RHG_ATTRIBUTE_INDEX_CACHE',None)
            session = SelectionSession()
            reader = session.attribute_reader(self.runtime,load_attribute_releases)
        self.assertIsInstance(reader.rows,dict)
        self.assertEqual(legacy_dependencies(reader.rows),set(map(str,self.certs)))
        self.assertTrue(set(map(str,self.certs)) <= session._entries['attribute_reader']['dependencies'])

    def test_malformed_unrequested_row_keeps_standalone_and_session_behavior(self):
        self.rows[-1]['attributes'] = None
        self.publish()
        reader = load_attribute_releases(self.source)
        self.assertEqual(reader.rows.stats['decoded_rows'],0)
        with self.assertRaises(AttributeError):
            self.projected_dependencies(reader)
        with self.assertRaises(AttributeError):
            legacy_dependencies(reader.rows)

    def test_rows_without_front_do_not_add_unused_registry_dependencies(self):
        self.rows[0]['attributes']['functional_front']['value'] = {}
        self.publish()
        reader = load_attribute_releases(self.source)
        self.assertEqual(self.projected_dependencies(reader),set(map(str,self.certs[1:])))
        self.assertEqual(reader.rows.stats['decoded_rows'],0)
        self.assertEqual(self.projected_dependencies(reader),legacy_dependencies(reader.rows))


if __name__ == '__main__':
    unittest.main()
