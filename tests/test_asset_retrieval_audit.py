"""Real SQLite fixtures matching the inspected production annotation index."""
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

import asset_retrieval_audit as audit


DDL = '''
CREATE TABLE annotations(asset_id TEXT PRIMARY KEY, core_complete INTEGER,
 generation_eligible INTEGER, runtime_verified INTEGER, category TEXT,
 reasons_json TEXT, record_json TEXT);
CREATE INDEX annotations_category ON annotations(category);
CREATE TABLE assets(asset_id TEXT PRIMARY KEY, asset_kind TEXT,
 normalized_category TEXT, source TEXT, admission_status TEXT,
 dimensions_json TEXT, dimension_confidence REAL, quality_tier TEXT, record_json TEXT);
CREATE TABLE asset_descriptors(asset_id TEXT PRIMARY KEY, asset_sha256 TEXT,
 source TEXT, category TEXT, support_type TEXT, quality_overall REAL,
 canonical_path TEXT, descriptor_json TEXT, status TEXT);
CREATE TABLE functional_slots(asset_id TEXT, slot TEXT, PRIMARY KEY(asset_id,slot));
CREATE INDEX slots_by_name ON functional_slots(slot,asset_id);
CREATE TABLE function_tags(asset_id TEXT, tag TEXT, PRIMARY KEY(asset_id,tag));
CREATE TABLE metadata(key TEXT PRIMARY KEY, value_json TEXT);
CREATE VIEW completed_annotations AS SELECT * FROM annotations WHERE core_complete=1;
'''


class RetrievalAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'index #?.sqlite3'
        with sqlite3.connect(self.path) as db:
            db.executescript(DDL)
            db.execute('INSERT INTO metadata VALUES(?,?)', ('manifest', json.dumps({
                'schema': 'rhg.annotation_integration.v1',
                'source_ledger': {'sha256': 'ledger-identity'}})))
            for aid, category, dims in [('a', 'sofa', [2., 1., 1.]),
                                        ('b', 'couch', [3., 1., 1.]),
                                        ('c', 'sofa', None), ('n', 'nightstand', [1., 1., 1.])]:
                raw = {'asset_id': aid, 'category': category, 'canonical_path': '/raw/'+aid,
                       'source': 'fixture'}
                if dims is not None:
                    raw['dimensions_m'] = dims
                db.execute('INSERT INTO annotations VALUES(?,1,0,0,?,?,?)',
                           (aid, category, '["not_admitted"]', json.dumps(raw)))
            db.executemany('INSERT INTO function_tags VALUES(?,?)', [('a','sit'),('a','relax')])
            db.executemany('INSERT INTO functional_slots VALUES(?,?)', [('a','sofa_general'),('b','sofa_general')])
        self.catalog = {'r1': {'asset_id': 'a', 'catalog_roles': ['sofa']},
                        'r2': {'asset_id': 'a', 'catalog_roles': ['couch']},
                        'r3': {'asset_id': 'n', 'category': 'side_table'}}
        self.request = {'entities': [{'entity_id': 's', 'role': 'Couch'},
                                     {'entity_id': 'n', 'category': 'bedside-table_general'}],
                        'furniture': [{'entity_id':'s', 'asset_id':'a', 'record_id':'r1'}]}

    def test_full_index_vs_prepared_counts_do_not_multiply_tag_rows(self):
        r = audit.audit_retrieval(self.path, self.catalog, self.request)
        self.assertEqual(r['status'], 'ok', r)
        self.assertEqual(r['source_counts']['annotations'], {'records':4,'distinct_assets':4})
        self.assertEqual(r['source_counts']['function_tags'], {'records':2,'distinct_assets':1})
        self.assertEqual(r['prepared_counts'], {'records':3,'distinct_assets':2})
        sofa = r['roles']['sofa']
        self.assertEqual((sofa['raw_records'],sofa['raw_distinct_assets']), (3,3))
        self.assertEqual((sofa['prepared_records'],sofa['prepared_distinct_assets']), (2,1))
        self.assertEqual(sofa['missing_distinct_assets'], 2)
        self.assertEqual(r['roles']['side_table']['raw_records'], 1)

    def test_bounded_raw_hits_are_not_admitted_and_retain_raw_rows(self):
        r = audit.audit_retrieval(self.path, self.catalog, self.request, limit_per_role=1)
        sofa = r['roles']['sofa']
        self.assertEqual(len(sofa['missing_raw_hits']), 1)
        hit = sofa['missing_raw_hits'][0]
        self.assertEqual(hit['asset_id'], 'b')
        self.assertEqual(hit['dimensions_m'], [3.,1.,1.])
        self.assertEqual(hit['status'], 'discovery_only_unprepared')
        self.assertFalse(hit['admitted'])
        self.assertEqual(json.loads(hit['raw_record_json'])['asset_id'], 'b')
        self.assertTrue(sofa['hits_truncated'])

    def test_readonly_preserves_files_inputs_and_pins(self):
        before = self.path.read_bytes()
        listing = sorted(p.name for p in self.path.parent.iterdir())
        inputs = copy.deepcopy((self.catalog,self.request))
        r = audit.audit_retrieval(self.path,self.catalog,self.request)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), listing)
        self.assertEqual((self.catalog,self.request), inputs)
        self.assertEqual(r['database']['sha256'], hashlib.sha256(before).hexdigest())
        self.assertIn('native_admission_not_checked',r['unverified'])

    def test_missing_index_is_explicit_and_never_created(self):
        p = self.path.parent / 'missing.sqlite3'
        r = audit.audit_retrieval(p,{},self.request)
        self.assertEqual(r['status'],'failed')
        self.assertIn('missing_index',r['errors'][0])
        self.assertFalse(p.exists())
        self.assertEqual(r['source_counts'],{})

    def test_wrong_schema_is_explicit_not_empty_success(self):
        with sqlite3.connect(self.path) as db:
            db.execute('DROP TABLE annotations')
        r = audit.audit_retrieval(self.path,{},self.request)
        self.assertEqual(r['status'],'failed')
        self.assertIn('unsupported_index_schema',r['errors'][0])

    def test_wrong_manifest_is_rejected(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE metadata SET value_json='{}'")
        r = audit.audit_retrieval(self.path,{},self.request)
        self.assertEqual(r['status'],'failed')
        self.assertIn('unsupported_index_manifest',r['errors'][0])

    def test_missing_dimensions_are_unknown_not_invented(self):
        hits = audit.audit_retrieval(self.path,self.catalog,self.request)['roles']['sofa']['missing_raw_hits']
        hit = next(h for h in hits if h['asset_id']=='c')
        self.assertNotIn('dimensions_m',hit)
        self.assertIn('dimensions_unavailable',hit['unverified'])

    def test_slot_discovery_is_deduplicated_with_category(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO functional_slots VALUES('n','sofa_general')")
        r = audit.audit_retrieval(self.path,self.catalog,self.request)
        self.assertEqual(r['roles']['sofa']['raw_records'],4)
        self.assertEqual(r['roles']['sofa']['missing_distinct_assets'],2)

    def test_limits_rejected_explicitly(self):
        for value in (0,-1,257,True,1.5):
            with self.subTest(value=value):
                r=audit.audit_retrieval(self.path,{},self.request,limit_per_role=value)
                self.assertEqual(r['status'],'failed')
                self.assertIn('invalid_limit_per_role',r['errors'][0])

    def test_corrupt_sqlite_is_explicit(self):
        self.path.write_text('not a sqlite database')
        r = audit.audit_retrieval(self.path,{},self.request)
        self.assertEqual(r['status'],'failed')
        self.assertTrue(r['errors'])

    def test_size_shortlist_queries_beyond_id_sample_and_labels_default_target(self):
        with sqlite3.connect(self.path) as db:
            for i in range(40):
                raw=json.dumps({'asset_id':'early%02d'%i,'dimensions_m':[1.,1.,1.]})
                db.execute('INSERT INTO annotations VALUES(?,1,0,0,?,?,?)',
                           ('early%02d'%i,'sofa','[]',raw))
            raw=json.dumps({'asset_id':'zz-large','dimensions_m':[2.61,1.,1.]})
            db.execute("INSERT INTO annotations VALUES('zz-large',1,0,0,'sofa','[]',?)",(raw,))
        r=audit.audit_retrieval(self.path,self.catalog,self.request,limit_per_role=2)
        role=r['roles']['sofa']
        self.assertNotIn('zz-large',[h['asset_id'] for h in role['missing_raw_hits']])
        best=role['size_ranked_unprepared_hits'][0]
        self.assertEqual(best['asset_id'],'zz-large')
        self.assertAlmostEqual(best['target_distance_m'],.01)
        self.assertEqual(role['size_targets'][0]['basis'],'assumed_soft_sofa_target')
        self.assertIn('metadata_dimensions_unmeasured',best['unverified'])
        self.assertFalse(best['admitted'])

    def test_size_target_uses_declared_functional_zone_and_policy(self):
        self.request['furnishing_zones']=[dict(zone_id='seating',room_id='living',
            entity_ids=['s'],bounds_xy_m=[0.,0.,5.,3.])]
        self.request['constraints']={'furnishing':{'suitability':{'sofa_target_zone_width_ratio':.6}}}
        role=audit.audit_retrieval(self.path,self.catalog,self.request)['roles']['sofa']
        target=role['size_targets'][0]
        self.assertEqual(target['target_width_m'],3.)
        self.assertEqual(target['zone_id'],'seating')
        self.assertEqual(target['basis'],'declared_functional_zone_width_times_policy_ratio')

    def test_size_ranking_uses_registry_dimensions_when_available(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO assets(asset_id,dimensions_json) VALUES('c','[2.6,1,1]')")
        best=audit.audit_retrieval(self.path,self.catalog,self.request)['roles']['sofa']['size_ranked_unprepared_hits'][0]
        self.assertEqual(best['asset_id'],'c')
        self.assertEqual(best['dimensions_m'],[2.6,1,1])
        self.assertEqual(best['dimensions_basis'],'assets.dimensions_json')

    def test_wal_index_rejected_without_creating_sidecars(self):
        db=sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.execute('PRAGMA journal_mode=WAL')
        db.execute("UPDATE annotations SET runtime_verified=1")
        db.commit()
        # Keep the writer alive; a read-only connection could recreate the shm file.
        before=sorted(p.name for p in self.path.parent.iterdir())
        r=audit.audit_retrieval(self.path,self.catalog,self.request)
        self.assertEqual(r['status'],'failed')
        self.assertIn('unsupported_index_wal_snapshot',r['errors'][0])
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()),before)

    def test_parent_deadline_covers_blocked_filesystem_stat(self):
        # A tiny deadline exercises a real child process before its result arrives.
        with patch.object(audit,'WALL_TIMEOUT_S',.00001):
            start=time.monotonic()
            r=audit.audit_retrieval(self.path,self.catalog,self.request)
        self.assertLess(time.monotonic()-start,2.)
        self.assertEqual(r['status'],'failed')
        self.assertIn('index_io_timeout',r['errors'][0])

    def test_request_procedural_hints_preserve_native_roles(self):
        self.request['entities']=[dict(entity_id='light',role='lamp',procedural_kind='bedside_lamp'),
            dict(entity_id='cup',role='cup',procedural_kind='table_cup'),
            dict(entity_id='shower',role='shower',procedural_kind='shower_stall'),
            dict(entity_id='stove',role='oven',procedural_kind='cooktop'),
            dict(entity_id='ks',role='sink',procedural_kind='kitchen_sink')]
        r=audit.audit_retrieval(self.path,self.catalog,self.request)
        self.assertEqual(set(r['roles']),{'lamp','cup','shower','cooktop','kitchen_sink'})

    def test_size_target_selection_policy_is_explicit(self):
        self.request['constraints']={'furnishing':{'selection_policy':{'sofa_target_width_m':3.}}}
        target=audit.audit_retrieval(self.path,self.catalog,self.request)['roles']['sofa']['size_targets'][0]
        self.assertEqual(target['target_width_m'],3.)
        self.assertEqual(target['basis'],'constraints.furnishing.selection_policy')

    def test_large_local_database_skips_full_hash(self):
        with self.path.open('ab') as stream:
            stream.truncate(audit.HASH_MAX_BYTES+4096)
        r=audit.audit_retrieval(self.path,self.catalog,self.request)
        self.assertEqual(r['status'],'ok',r['errors'])
        self.assertIsNone(r['database']['sha256'])
        self.assertIn('database_sha256_skipped_size_limit',r['unverified'])


if __name__ == '__main__':
    unittest.main()
