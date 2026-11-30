"""Real native-schema SQLite tests for independent request-driven discovery."""
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from test_asset_retrieval_audit import DDL

try:
    import dynamic_retrieval as retrieval
except ImportError:
    retrieval = None


class DynamicRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'native #?.sqlite3'
        with sqlite3.connect(self.path) as db:
            db.executescript(DDL)
            db.execute('INSERT INTO metadata VALUES (?,?)', ('manifest', json.dumps({
                'schema': 'rhg.annotation_integration.v1',
                'source_ledger': {'sha256': 'ledger'}, 'registry_sha256': 'registry'})))
        self.need = dict(entity_id='sofa_1', role='sofa', room_dimensions_m=[4,3,2.8],
                         min_width_m=1, target_width_m=2, max_width_m=3, style={})

    def add(self, aid, dims=(2,1,.8), category='sofa', **extra):
        extra.setdefault('dimensions_frame','canonical_z_up')
        raw = dict(asset_id=aid, category=category, dimensions_m=dims,
                   canonical_front_axis='-Y', source='fixture',
                   annotation_source={'row_sha256': 'source-row'}, **extra)
        text = json.dumps(raw, ensure_ascii=False, indent=1)
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO annotations VALUES (?,1,0,0,?,?,?)',
                       (aid, category, '[]', text))
        return text

    def run_need(self, needs=None, **kw):
        self.assertIsNotNone(retrieval, 'dynamic_retrieval implementation missing')
        result = retrieval.retrieve_candidates(self.path, needs or [self.need], **kw)
        self.assertEqual(result['status'], 'ok', result)
        return result

    def test_all_ranked_hits_keep_native_placement_metadata_before_hydration(self):
        matrix=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        for aid in ['first','second']:
            self.add(aid,canonical_path='/source/'+aid+'.urdf',
                     annotation_status={'direction':'unknown'},
                     field_values={'coordinate_transform':{'source_to_canonical':matrix},
                                   'units_and_up_axis':{'up_axis':'Z','meters_per_unit':1},
                                   'direction':{'orientation_policy':'symmetric'}})
        r=self.run_need(batch_size=1)['needs'][0]
        self.assertEqual(len(r['ranked_assets']),2)
        for h in r['ranked_assets']:
            meta=h['source_admission_metadata']
            self.assertEqual(meta['canonical_path'],'/source/'+h['asset_id']+'.urdf')
            self.assertEqual(meta['annotation_status'],{'direction':'unknown'})
            self.assertEqual(meta['field_values']['direction']['orientation_policy'],'symmetric')
            self.assertEqual(meta['field_values']['coordinate_transform']['source_to_canonical'],matrix)
        self.assertEqual(r['hits'][0]['source_admission_metadata'],
                         r['ranked_assets'][0]['source_admission_metadata'])

    def test_early_admission_view_omits_unconsumed_evidence_trees(self):
        self.add('source', field_values={
            'direction':{'front_axis':'+Y','axis_frame':'canonical','large_evidence':'x'*10000},
            'coordinate_transform':{'source_to_canonical':list(range(16)), 'evidence':'x'*10000},
            'semantic':{'fine_type':'sofa','notes':'x'*10000},
            'style':{'images':['x'*10000]}},
            units_and_up_axis={'up_axis':'Z','meters_per_unit':1,'notes':'x'*10000})
        r=self.run_need()['needs'][0]
        m=r['ranked_assets'][0]['source_admission_metadata']
        self.assertNotIn('large_evidence',m['field_values']['direction'])
        self.assertNotIn('style',m['field_values'])
        self.assertNotIn('evidence',m['field_values']['coordinate_transform'])
        self.assertEqual(m['field_values']['semantic'],{'fine_type':'sofa'})
        self.assertEqual(m['units_and_up_axis'],{'up_axis':'Z','meters_per_unit':1})
        self.assertEqual(m['field_values']['direction']['axis_frame'],'canonical')

    def test_projection_preserves_nonempty_top_level_fallback_precedence(self):
        raw={'direction_annotation':{'notes':'unknown direction'},
             'units_and_up_axis':{'notes':'unknown units'},
             'field_values':{'direction':{'front_axis':'+Y','axis_frame':'canonical'},
                             'units_and_up_axis':{'up_axis':'Z','meters_per_unit':1}}}
        meta=retrieval._admission_metadata(raw)
        self.assertTrue(meta['direction_annotation'])
        self.assertNotIn('front_axis',meta['direction_annotation'])
        self.assertTrue(meta['units_and_up_axis'])
        self.assertNotIn('up_axis',meta['units_and_up_axis'])

    def test_full_domain_beats_id_prefix_and_ignores_prepared_eligibility(self):
        for i in range(120):
            self.add('a%03d' % i, dims=(1.1,1,.8))
        raw = self.add('zz_best_not_cached')
        r = self.run_need(batch_size=1)['needs'][0]
        self.assertEqual(r['full_match_count'], 121)
        self.assertEqual(r['examined_count'], 121)
        hit = r['hits'][0]
        self.assertEqual(hit['asset_id'], 'zz_best_not_cached')
        self.assertEqual(hit['raw_record_json'], raw)
        self.assertEqual(hit['raw_record_sha256'], hashlib.sha256(raw.encode()).hexdigest())
        self.assertFalse(hit['admitted'])
        self.assertEqual(hit['status'], 'discovery_only_unprepared')
        self.assertEqual(hit['index_flags']['generation_eligible'], 0)
        self.assertEqual(hit['source_identities']['annotation_source']['row_sha256'], 'source-row')
        self.assertEqual(r['style_status'], 'style_not_requested')

    def test_bad_dimensions_room_and_height_limits_are_rejected(self):
        for aid, dims in [('negative',[-1,1,1]), ('string',['2',1,1]),
                          ('nan',[float('nan'),1,1]), ('tall',[2,1,4]),
                          ('wide',[3.5,1,1]), ('deep',[2,6,1]), ('null',None)]:
            self.add(aid,dims=dims)
        self.add('valid')
        r = self.run_need()['needs'][0]
        self.assertEqual(r['full_match_count'],8)
        self.assertEqual(r['dimensionally_suitable_count'],1)
        self.assertEqual([h['asset_id'] for h in r['hits']],['valid'])
        self.assertEqual(r['hits'][0]['dimensions_m'],[2,1,.8])
        self.assertEqual(r['dimensional_status'],'metadata_only')

    def test_native_front_axis_defines_width_without_sorting_dimensions(self):
        self.add('native_x_front',dims=(.7,2,.8))
        with sqlite3.connect(self.path) as db:
            raw=json.loads(db.execute('SELECT record_json FROM annotations').fetchone()[0])
            raw['canonical_front_axis']='+X'
            db.execute('UPDATE annotations SET record_json=?',(json.dumps(raw),))
        h=self.run_need()['needs'][0]['hits'][0]
        self.assertEqual(h['metadata_width_m'],2)
        self.assertEqual(h['dimensions_m'],[.7,2,.8])

    def test_role_aliases_and_native_slots_descriptors_and_function_tags(self):
        self.add('night',dims=(.5,.4,.6),category='nightstand')
        self.add('slot',category='unclassified')
        self.add('descriptor',category='unclassified')
        self.add('function',category='unclassified')
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO functional_slots VALUES (?,?)',('slot','sofa_general'))
            db.execute('INSERT INTO asset_descriptors(asset_id,category,descriptor_json) VALUES (?,?,?)',
                       ('descriptor','couch','{}'))
            db.execute('INSERT INTO function_tags VALUES (?,?)',('function','couch'))
        n=dict(entity_id='n',role='bedside-table_general',style={})
        r=self.run_need([self.need,n])
        self.assertEqual(r['needs'][0]['full_match_count'],3)
        self.assertEqual(r['needs'][1]['hits'][0]['asset_id'],'night')

    def test_explicit_style_known_unknown_mismatch_without_filename_guess(self):
        self.add('known',style_tags=['modern'])
        self.add('modern_unknown_filename',canonical_path='/modern/modern.usd',tags=['sofa'])
        self.add('mismatch',style={'tags':['rustic']})
        need=dict(self.need,style={'tags':['modern']})
        r=self.run_need([need])['needs'][0]
        self.assertEqual([h['asset_id'] for h in r['hits']],
                         ['known','modern_unknown_filename','mismatch'])
        self.assertEqual([h['style_status'] for h in r['hits']],
                         ['style_match','style_unknown','style_mismatch'])
        self.assertEqual(r['style_counts'],{'style_match':1,'style_unknown':1,'style_mismatch':1})

    def test_exclusion_retries_and_explicit_pin(self):
        self.add('first')
        self.add('second',dims=(2.1,1,.8))
        r=self.run_need(batch_size=1,exclude_asset_ids=(x for x in ['first']))['needs'][0]
        self.assertEqual(r['hits'][0]['asset_id'],'second')
        self.assertEqual(r['full_match_count'],2)
        r=self.run_need([dict(self.need,asset_id='second')])['needs'][0]
        self.assertEqual([h['asset_id'] for h in r['hits']],['second'])
        self.assertEqual(r['pin_status'],'explicit_asset_pin')
        r=self.run_need([dict(self.need,asset_id='absent')])['needs'][0]
        self.assertEqual(r['hits'],[])
        self.assertEqual(r['status'],'pinned_asset_unavailable')

    def test_multiple_entities_paired_seed_and_input_order(self):
        for i in range(10):self.add(str(i))
        needs=[dict(self.need,entity_id=x,pair_group='bedsides') for x in ['left','right']]
        before=copy.deepcopy(needs)
        a=self.run_need(needs,seed=17,batch_size=2)
        b=self.run_need(list(reversed(needs)),seed=17,batch_size=2)
        self.assertEqual(needs,before)
        self.assertEqual(a['needs'][0]['hits'],a['needs'][1]['hits'])
        self.assertEqual(a['needs'][0]['hits'],b['needs'][1]['hits'])
        self.assertEqual(a['needs'][0]['hits'],self.run_need(needs,seed=17,batch_size=2)['needs'][0]['hits'])
        self.assertNotEqual(a['needs'][0]['hits'],self.run_need(needs,seed=18,batch_size=2)['needs'][0]['hits'])

    def test_missing_schema_manifest_fail_explicitly_without_mutation(self):
        self.assertIsNotNone(retrieval,'dynamic_retrieval implementation missing')
        missing=self.path.parent/'missing.db'
        r=retrieval.retrieve_candidates(missing,[self.need])
        self.assertEqual(r['status'],'failed');self.assertIn('missing_index',str(r['errors']))
        self.assertFalse(missing.exists())
        with sqlite3.connect(self.path) as db:db.execute('DROP TABLE function_tags')
        r=retrieval.retrieve_candidates(self.path,[self.need])
        self.assertEqual(r['status'],'failed');self.assertIn('unsupported_index_schema',str(r['errors']))

    def test_read_only_preserves_database_directory_and_input(self):
        self.add('a'); before=self.path.read_bytes(); listing=sorted(self.path.parent.iterdir())
        needs=[copy.deepcopy(self.need)]; self.run_need(needs)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(sorted(self.path.parent.iterdir()),listing)
        self.assertEqual(needs,[self.need])

    def test_asset_dimensions_and_descriptor_style_metadata_are_used(self):
        self.add('joined',dims=(20,1,1))
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO assets(asset_id,dimensions_json,record_json) VALUES (?,?,?)',
                       ('joined','[2,1,0.8]',json.dumps({'source_sha256':'asset-source-hash','dimensions_frame':'canonical_z_up'})))
            db.execute('INSERT INTO asset_descriptors(asset_id,descriptor_json,asset_sha256) VALUES (?,?,?)',
                       ('joined',json.dumps({'style_tags':['modern']}),'descriptor-hash'))
        h=self.run_need([dict(self.need,style={'tags':['modern']})])['needs'][0]['hits'][0]
        self.assertEqual(h['dimensions_basis'],'assets.dimensions_json')
        self.assertEqual(h['style_status'],'style_match')
        self.assertEqual(h['source_identities'].get('assets.record_json',{}).get('source_sha256'),'asset-source-hash')
        self.assertEqual(h['source_identities']['descriptor_asset_sha256'],'descriptor-hash')

    def test_namespaced_style_function_tags_are_explicit_evidence(self):
        self.add('tagged')
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO function_tags VALUES (?,?)',('tagged','style:modern'))
        r=self.run_need([dict(self.need,style_tags=['modern'])])['needs'][0]
        self.assertEqual(r['hits'][0]['style_status'],'style_match')
        self.assertIn('function_tags.tag[style:]',r['hits'][0]['style_basis'])

    def test_explicit_height_and_function_constraints(self):
        self.add('short',dims=(2,1,.7));self.add('tall',dims=(2,1,1.4))
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO function_tags VALUES (?,?)',('short','seating'))
        n=dict(self.need,min_height_m=.6,max_height_m=1,function_tags=['seating'])
        r=self.run_need([n])['needs'][0]
        self.assertEqual([h['asset_id'] for h in r['hits']],['short'])
        self.assertEqual(r['dimensionally_suitable_count'],1)

    def test_independent_same_role_targets_and_explicit_weights(self):
        self.add('small',dims=(1.2,1,.8),style_tags=['rustic'])
        self.add('large',dims=(2.9,1,.8),style_tags=['modern'])
        n1=dict(self.need,entity_id='small_need',target_width_m=1.2)
        n2=dict(self.need,entity_id='large_need',target_width_m=2.9)
        r=self.run_need([n1,n2],batch_size=1)
        self.assertEqual([n['hits'][0]['asset_id'] for n in r['needs']],['small','large'])
        n=dict(n1,style={'tags':['modern']},weights={'dimension':10,'style':0})
        self.assertEqual(self.run_need([n],batch_size=1)['needs'][0]['hits'][0]['asset_id'],'small')
        n['weights']={'dimension':0,'style':10}
        self.assertEqual(self.run_need([n],batch_size=1)['needs'][0]['hits'][0]['asset_id'],'large')

    def test_invalid_requests_fail_and_manifest_is_required(self):
        self.assertIsNotNone(retrieval)
        for n in [dict(self.need,target_width_m=-1),dict(self.need,max_width_m=.1),
                  dict(self.need,room_dimensions_m=[4,0]),dict(self.need,asset_id=''),
                  dict(self.need,weights={'style':-1}),dict(self.need,role='')]:
            r=retrieval.retrieve_candidates(self.path,[n])
            self.assertEqual(r['status'],'failed',r)
            self.assertTrue(r['errors'])
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE metadata SET value_json='{}'")
        r=retrieval.retrieve_candidates(self.path,[self.need])
        self.assertIn('unsupported_index_manifest',str(r['errors']))

    def test_wal_snapshot_is_rejected_and_no_partial_success(self):
        self.assertIsNotNone(retrieval)
        wal=self.path.with_name(self.path.name+'-wal');wal.touch()
        r=retrieval.retrieve_candidates(self.path,[self.need])
        self.assertEqual(r['status'],'failed')
        self.assertIn('unsupported_index_wal_snapshot',str(r['errors']))
        self.assertEqual(r['needs'],[])

    def test_full_rank_includes_low_rank_cache_candidate_without_raw_payload(self):
        for i in range(12):self.add('best%02d'%i,dims=(2+i*.01,1,.8))
        raw=self.add('cached_low_rank',dims=(2.8,1,.8))
        n=self.run_need(batch_size=4)['needs'][0]
        self.assertEqual(len(n.get('ranked_assets',[])),13)
        cached=[r for r in n['ranked_assets'] if r['asset_id']=='cached_low_rank']
        self.assertEqual(len(cached),1)
        self.assertEqual(cached[0]['raw_record_sha256'],hashlib.sha256(raw.encode()).hexdigest())
        self.assertNotIn('cached_low_rank',[h['asset_id'] for h in n['hits']])
        self.assertTrue(all('raw_record_json' not in r for r in n['ranked_assets']))
        self.assertEqual(n['available_count'],len(n['ranked_assets']))
        self.assertEqual([r['asset_id'] for r in n['ranked_assets'][:4]],
                         [h['asset_id'] for h in n['hits']])

    def test_native_dimensions_reject_stale_cached_fit_from_full_rank(self):
        self.add('cached_stale_fit',dims=(2,1,.8))
        self.add('valid')
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO assets(asset_id,dimensions_json) VALUES (?,?)',
                       ('cached_stale_fit','[7,1,0.8]'))
            db.execute('UPDATE assets SET record_json=? WHERE asset_id=?',
                       (json.dumps({'dimensions_frame':'canonical_z_up'}),'cached_stale_fit'))
        n=self.run_need()['needs'][0]
        self.assertEqual(n['full_match_count'],2)
        self.assertEqual([r['asset_id'] for r in n.get('ranked_assets',[])],['valid'])

    def test_query_deadline_reports_explicit_timeout_without_partial_needs(self):
        self.add('a')
        with sqlite3.connect(self.path) as db:
            db.executemany('INSERT INTO annotations(asset_id,category,record_json) VALUES (?,?,?)',
                           [('noise'+str(i),'category'+str(i),'{}') for i in range(3000)])
        with patch.object(retrieval,'QUERY_TIMEOUT_S',-1):
            r=retrieval._worker(dict(path=str(self.path),needs=[self.need],seed=0,
                                     batch_size=4,excluded=[]))
        self.assertEqual(r['status'],'failed')
        self.assertIn('index_query_timeout',str(r['errors']))
        self.assertEqual(r['needs'],[])

    def test_actual_bookcase_preview_frame_is_not_native_height_proof(self):
        aid='hssd:objects/5/545ba71af93927c59471a56c36677ce8d616da1d'
        dims=[1.7958236932754517,1.3232653141021729,.30540240556001663]
        matrix=[1.,0,0,0,0,0,-1.,0,0,1.,0,0,0,0,0,1.]
        self.add(aid,dims=dims,category='unclassified',canonical_transform=matrix,
                 canonical_transform_scope='offline_measurement_preview_only',
                 units_and_up_axis={'up_axis':'Y','meters_per_unit':1.},
                 field_values={'dimensions':{'dimensions_m':dims,'measurement_frame':'right_handed_Z_up_X_preserved','unit':'m'},
                               'coordinate_transform':{'source_to_canonical':None,'source_to_offline_canonical':matrix,
                                                       'transform_scope':'offline_measurement_frame_not_final_import_contract'}})
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO functional_slots VALUES (?,?)',(aid,'bookcase'))
        n=self.run_need([dict(entity_id='shelf',role='bookcase',max_height_m=.5)])['needs'][0]
        self.assertEqual(n['full_match_count'],1)
        self.assertEqual(len(n['ranked_assets']),1)
        self.assertEqual(n['ranked_assets'][0]['dimensional_status'],'metadata_frame_unknown')
        self.assertEqual(n['dimensionally_suitable_count'],0)
        self.assertEqual(n.get('dimension_frame_unknown_count'),1)
        self.assertEqual(n['unresolved_assets'][0]['dimensional_status'],'metadata_frame_unknown')
        self.assertEqual(n['unresolved_assets'][0]['metadata_dimensions_m'],dims)
        self.assertIsNone(n['hits'][0]['dimensions_m'])
        # Actual original GLB accessors have no node transforms. Their extents
        # are [1.795824,.305402,1.323265], whereas the preview already swaps Y/Z.
        source=[1.795823693275452,.3054024055600167,1.3232653141021729]
        preview=[sum(abs(matrix[4*i+j])*source[j] for j in range(3)) for i in range(3)]
        for a,b in zip(preview,dims):self.assertAlmostEqual(a,b,places=6)

    def test_proven_source_frame_transform_and_already_canonical_assets(self):
        matrix=[1.,0,0,0,0,0,-1.,0,0,1.,0,0,0,0,0,1.]
        self.add('source',dims=(1.8,1.3,.3),dimensions_frame='source_native',
                 units_and_up_axis={'up_axis':'Y','meters_per_unit':1.},
                 field_values={'coordinate_transform':{'source_to_canonical':matrix,
                                                       'transform_scope':'source_to_canonical'}})
        n=dict(entity_id='shelf',role='sofa',min_height_m=1,max_height_m=1.4)
        hits=self.run_need([n])['needs'][0]['hits']
        self.assertTrue(hits,'proven source-frame dimensions must be converted before height screening')
        h=hits[0]
        self.assertEqual(h['dimensions_m'],[1.8,.3,1.3])
        self.assertIn('abs_linear3x3',h['dimensions_basis'])
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO assets(asset_id,dimensions_json,record_json) VALUES (?,?,?)',
                       ('source','[1.8,0.3,1.3]',json.dumps({'asset_id':'source','dimensions_m':[1.8,.3,1.3],
                         'dimensions_frame':'canonical_z_up'})))
        h=self.run_need([n])['needs'][0]['hits'][0]
        self.assertEqual(h['dimensions_m'],[1.8,.3,1.3])
        self.assertEqual(h['dimensions_basis'],'assets.dimensions_json')

    def test_unlabeled_dimensions_never_prove_room_height_fit(self):
        self.add('unlabeled')
        with sqlite3.connect(self.path) as db:
            r=json.loads(db.execute('SELECT record_json FROM annotations').fetchone()[0]);r.pop('dimensions_frame',None)
            db.execute('UPDATE annotations SET record_json=?',(json.dumps(r),))
        n=self.run_need()['needs'][0]
        self.assertEqual(len(n['ranked_assets']),1)
        self.assertEqual(n['ranked_assets'][0]['dimensional_status'],'metadata_frame_unknown')
        self.assertEqual(n['dimensionally_suitable_count'],0)
        self.assertEqual(n.get('dimension_frame_unknown_count'),1)

    def test_legitimate_hob_alias_and_oven_component_shortlisting_exclude_firepit(self):
        for role in ('gas_hob','electric_hob','stove','stovetop','oven','firepit'):
            self.add(role,dims=(.6,.5,.08),category=role)
        n=self.run_need([dict(entity_id='cooking',role='cooktop')])['needs'][0]
        self.assertEqual({a['asset_id'] for a in n['ranked_assets']},
                         {'gas_hob','electric_hob','stove','stovetop','oven'})
        self.assertEqual(n.get('role_evidence_status'),'component_discovery_requires_native_gate')

    def test_actual_sofa_width_agrees_but_preview_height_is_not_native_proof(self):
        # Values read from the actual SQLite rows, original GLB POSITION accessor
        # bounds (all nodes have identity transforms), and r9 measured geometry.
        actual=[('60e5ba61ecf4d85bd5bcb59525a43bfeb12fc2cf',
                 [2.5999958515167236,.7599999904632568,.6499999761581422],
                 [2.59999585151672,.6499999761581421,.759999990463256],
                 '1a02749e39d2acdbac731b2d5003774a6fa0c0c5d588a65654307f6c663b473a'),
                ('1998d6723c302890a62cea330a975315587d0fdf',
                 [2.586814522743225,1.7140728831291199,1.028496472610314],
                 [2.58681452274323,1.0284964726103172,1.7140728831291199],
                 '8c2796a2d01c16a6558ad5953743395b53bf116ed194b5d1199aab8cc6b64845')]
        matrix=[1.,0,0,0,0,0,-1.,0,0,1.,0,0,0,0,0,1.]
        for short,dims,source,release_id in actual:
            self.assertEqual(len(release_id),64)
            projected=[sum(abs(matrix[4*i+j])*source[j] for j in range(3)) for i in range(3)]
            for a,b in zip(projected,dims):self.assertAlmostEqual(a,b,places=6)
            self.add('hssd:objects/'+short[0]+'/'+short,dims=dims,
                     canonical_transform=matrix,canonical_transform_scope='offline_measurement_preview_only',
                     field_values={'dimensions':{'measurement_frame':'right_handed_Z_up_X_preserved','dimensions_m':dims},
                                   'coordinate_transform':{'source_to_canonical':None,
                                                           'source_to_offline_canonical':matrix,
                                                           'transform_scope':'offline_measurement_frame_not_final_import_contract'}})
        n=self.run_need()['needs'][0]
        self.assertEqual(n['full_match_count'],2)
        self.assertEqual(len(n['ranked_assets']),2)
        self.assertEqual(n['dimensionally_suitable_count'],0)
        self.assertEqual(n['dimension_frame_unknown_count'],2)
        self.assertEqual(len(n['hits']),2)
        self.assertTrue(all(h['dimensions_m'] is None for h in n['hits']))

    def test_proven_canonical_annotation_is_not_double_transformed(self):
        dims=[2.6,.76,.65];matrix=[1.,0,0,0,0,0,-1.,0,0,1.,0,0,0,0,0,1.]
        self.add('canonical',dims=dims,dimensions_frame='',
                 field_values={'dimensions':{'measurement_frame':'right_handed_Z_up_X_preserved','dimensions_m':dims},
                               'coordinate_transform':{'source_to_canonical':matrix,
                                                       'transform_scope':'existing_strict_evidence'}})
        h=self.run_need()['needs'][0]['hits'][0]
        self.assertEqual(h['dimensions_m'],dims)
        self.assertIn('no_transform',h['dimension_frame_basis'])

    def test_unknown_and_valid_raw_hits_share_one_batch_budget(self):
        for i in range(7):
            self.add('unknown'+str(i),canonical_transform_scope='offline_measurement_preview_only')
        self.add('valid')
        n=self.run_need(batch_size=4)['needs'][0]
        self.assertEqual(len(n['ranked_assets']),8)
        self.assertEqual(len(n['unresolved_assets']),7)
        self.assertEqual(len(n['hits']),4)
        self.assertEqual(n['hits'][0]['asset_id'],'valid')
        self.assertTrue(all(h['dimensional_status']=='metadata_frame_unknown' for h in n['hits'][1:]))

    def test_unknown_huge_preview_is_retained_while_known_canonical_oversize_is_rejected(self):
        self.add('cached_unknown',dims=(100,90,80),canonical_transform_scope='offline_measurement_preview_only')
        self.add('known_oversize',dims=(100,90,80))
        n=self.run_need(batch_size=1)['needs'][0]
        self.assertEqual(n['full_match_count'],2)
        self.assertEqual(n['available_count'],1)
        self.assertEqual(n['dimensionally_suitable_count'],0)
        self.assertEqual(n['ranked_assets'][0]['asset_id'],'cached_unknown')
        self.assertEqual(n['ranked_assets'][0]['dimensional_status'],'metadata_frame_unknown')
        self.assertIsNone(n['ranked_assets'][0]['dimensions_m'])
        self.assertIsNone(n['hits'][0]['metadata_width_m'])
        self.assertFalse(n['hits'][0]['dimensional_fit_verified'])
        self.assertIn('native_source_identity_verification_required',n['cache_identity_status'])

    def test_per_need_failure_exclusions_advance_only_that_need_beyond_batch(self):
        for i in range(9):self.add('asset'+str(i),dims=(2+i*.05,1,.8))
        n1=dict(self.need,entity_id='first',exclude_asset_ids=['asset'+str(i) for i in range(4)])
        n2=dict(self.need,entity_id='second')
        before=copy.deepcopy([n1,n2])
        r=self.run_need([n1,n2],batch_size=4,exclude_asset_ids=['asset8'])['needs']
        self.assertEqual([n['full_match_count'] for n in r],[9,9])
        self.assertEqual([n['examined_count'] for n in r],[9,9])
        # Same-band candidates are ordered by the seeded tie (dynamic_retrieval.SCORE_BAND): assert the
        # first hit lies in the best band and respects only this need's exclusions.
        import math
        band=lambda h:math.floor(h['score']/retrieval.SCORE_BAND)
        for need_result,blocked in ((r[0],{'asset'+str(i) for i in range(4)}|{'asset8'}),(r[1],{'asset8'})):
            first=need_result['hits'][0]
            self.assertNotIn(first['asset_id'],blocked)
            self.assertEqual(band(first),min(band(h) for h in need_result['ranked_assets']))
        self.assertIn('asset0',[h['asset_id'] for h in r[1]['ranked_assets']])
        self.assertNotIn('asset8',[a['asset_id'] for n in r for a in n['ranked_assets']])
        self.assertEqual([n1,n2],before)

    def test_explicit_user_candidate_domain_and_pin_beyond_original_batch(self):
        for i in range(12):self.add('asset'+str(i),dims=(2+i*.05,1,.8))
        n=dict(self.need,candidate_asset_ids=['asset11'],asset_id='asset11')
        result=self.run_need([n],batch_size=4)['needs'][0]
        self.assertEqual(result['full_match_count'],12)
        self.assertEqual(result['examined_count'],12)
        self.assertEqual([h['asset_id'] for h in result['hits']],['asset11'])
        self.assertEqual([h['asset_id'] for h in result['ranked_assets']],['asset11'])
        n['candidate_asset_ids']=[]
        self.assertEqual(self.run_need([n])['needs'][0]['hits'],[])
        for key in ('candidate_asset_ids','exclude_asset_ids'):
            r=retrieval.retrieve_candidates(self.path,[dict(self.need,**{key:'asset0'})])
            self.assertEqual(r['status'],'failed')
            self.assertIn('invalid_need_'+key,str(r['errors']))

    def test_kitchen_counter_family_discovers_island_and_cabinets_without_id_whitelist(self):
        family=('cabinet','base_cabinet','kitchen_cabinet','sideboard','counter','kitchen_island')
        for name in family:self.add('source_'+name,dims=(2,.8,.95),category=name)
        self.add('source_table',dims=(2,.8,.95),category='dining_table')
        self.add('source_wall',dims=(2,.8,.95),category='upper_cabinet')
        need=dict(entity_id='worktop',role='kitchen_counter',min_width_m=1.2,target_width_m=2)
        result=self.run_need([need])['needs'][0]
        self.assertEqual(result['full_match_count'],6)
        self.assertEqual({r['asset_id'] for r in result['ranked_assets']},{'source_'+name for name in family})
        self.assertEqual(result['role_evidence_status'],'counter_family_discovery_requires_native_gate')
        self.assertTrue(all(not h['admitted'] for h in result['hits']))

    def test_worker_timeout_is_bounded(self):
        self.assertIsNotNone(retrieval,'dynamic_retrieval implementation missing')
        started=time.monotonic()
        with patch.object(retrieval,'WALL_TIMEOUT_S',.000001):
            r=retrieval.retrieve_candidates(self.path,[self.need])
        self.assertEqual(r['status'],'failed');self.assertIn('index_io_timeout',str(r['errors']))
        self.assertLess(time.monotonic()-started,2)


if __name__=='__main__': unittest.main()
