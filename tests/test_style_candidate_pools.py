import copy,json,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import test_dynamic_retrieval as retrieval_fixtures
from test_dynamic_selection import fixture
import dynamic_retrieval
try:
 import style_candidate_pools as pools
except ImportError:
 pools=None

class StylePoolTests(unittest.TestCase):
 add=retrieval_fixtures.DynamicRetrievalTests.add
 def setUp(self):
  retrieval_fixtures.DynamicRetrievalTests.setUp(self)
  self.add('modern_a',style_tags=['modern'])
  self.add('modern_b',style_tags=['modern'])
  self.add('traditional_a',style_tags=['traditional'])
  self.add('unknown',style_tags=[])
  self.matrix=Path(self.tmp.name)/'matrix.sqlite3'
  with sqlite3.connect(self.matrix) as db:
   db.executescript('CREATE TABLE corpus_assets(asset_id TEXT,asset_kind TEXT,category TEXT); CREATE TABLE corpus_style_taxonomy(style_id TEXT,name_zh TEXT,classification TEXT); CREATE TABLE corpus_style_memberships(asset_id TEXT,style_id TEXT,status TEXT); CREATE TABLE corpus_function_candidates(asset_id TEXT,label TEXT);')
   db.executemany('insert into corpus_style_taxonomy values(?,?,?)',[('modern','现代','aesthetic'),('traditional','传统','aesthetic'),('utilitarian','实用功能','functional'),('unclassified','待定','unknown')])
   for aid,kind,style in [('modern_a','OBJECT','modern'),('modern_b','OBJECT','modern'),('traditional_a','OBJECT','traditional'),('unknown','OBJECT','unclassified'),('fragment','FRAGMENT','modern'),('conflict','OBJECT','modern')]:
    db.execute('insert into corpus_assets values(?,?,?)',(aid,kind,'sofa'))
    db.execute('insert into corpus_style_memberships values(?,?,?)',(aid,style,'conflict' if aid=='conflict' else 'inferred'))
  self.assertIsNotNone(pools,'style-scoped candidate pools are not implemented')
  with sqlite3.connect(self.matrix) as src,sqlite3.connect(self.path) as dst:pools.write_style_domains(src,dst)
 def scope(self,style=None,seed=0):
  return pools.choose_style_scope(self.path,{},dict(style=style or {}),seed=seed)
 def scoped(self,style='modern'):
  n=copy.deepcopy(self.need);n['domain_style_ids']=[style];return n
 def test_memberships_are_object_only_and_exclude_unknown_or_conflict(self):
  with sqlite3.connect(self.path) as db:
   self.assertEqual(set(db.execute('select style_id,role,asset_id from style_role_candidates')),{('modern','sofa','modern_a'),('modern','sofa','modern_b'),('traditional','sofa','traditional_a')})
   plan=str(db.execute('explain query plan select asset_id from style_role_candidates where style_id=? and role=?',('modern','sofa')).fetchall())
   self.assertIn('SEARCH',plan);self.assertNotIn('SCAN',plan)
 def test_random_choice_uses_only_available_aesthetic_styles_and_seed(self):
  choices={self.scope(seed=i)['style_ids'][0] for i in range(30)}
  self.assertEqual(choices,{'modern','traditional'})
  self.assertEqual(self.scope(seed=9),self.scope(seed=9))
 def test_explicit_style_wins_without_mutating_the_request(self):
  request={'style':{'tags':['traditional']}};before=copy.deepcopy(request)
  s=pools.choose_style_scope(self.path,request,{'style':{'name':'modern'}},seed=1)
  self.assertEqual(s['style_ids'],['traditional']);self.assertEqual(s['mode'],'explicit')
  self.assertEqual(request,before)
 def test_local_style_exception_uses_its_own_function_pool(self):
  n=self.scoped();n['explicit_appearance']={'style_tags':['traditional']}
  applied=pools.scope_needs([n],self.scope('modern'),self.path)
  self.assertEqual(applied[0]['domain_style_ids'],['traditional'])
  self.assertEqual(n['domain_style_ids'],['modern'])
 def test_style_is_sql_domain_filter_and_never_admits_another_style(self):
  r=dynamic_retrieval.retrieve_candidates(self.path,[self.scoped()],seed=2)
  self.assertEqual(r['status'],'ok',r)
  self.assertEqual(r['needs'][0]['full_match_count'],2)
  self.assertEqual({h['asset_id'] for h in r['needs'][0]['ranked_assets']},{'modern_a','modern_b'})
 def test_pinned_source_hydration_uses_one_exact_row(self):
  n=self.scoped();n['asset_id']='modern_b'
  r=dynamic_retrieval.retrieve_candidates(self.path,[n],seed=2)
  self.assertEqual(r['status'],'ok',r);self.assertEqual(r['needs'][0]['full_match_count'],1)
  self.assertEqual([h['asset_id'] for h in r['needs'][0]['hits']],['modern_b'])
 def test_same_case_reuses_ranked_pool_and_advances_after_rejection(self):
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates)
  n=self.scoped()
  first=session(self.path,[n],seed=2,batch_size=1)
  aid=first['needs'][0]['ranked_assets'][0]['asset_id']
  second=session(self.path,[dict(n,exclude_asset_ids=[aid])],seed=2,batch_size=1)
  self.assertEqual(session.stats['discovery_queries'],1)
  self.assertEqual(len(second['needs'][0]['ranked_assets']),1)
  self.assertNotEqual(second['needs'][0]['ranked_assets'][0]['asset_id'],aid)
  self.assertEqual(len(first['needs'][0]['ranked_assets']),2)
  other=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates)
  self.assertEqual(other(self.path,[n],seed=2,batch_size=1),first)
 def test_hydration_does_not_repeat_domain_discovery(self):
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates);n=self.scoped()
  first=session(self.path,[n],seed=2,batch_size=1)
  aid=first['needs'][0]['ranked_assets'][-1]['asset_id']
  r=session(self.path,[dict(n,asset_id=aid)],seed=2,batch_size=1)
  self.assertEqual(r['status'],'ok',r);self.assertEqual(session.stats['discovery_queries'],1)
  self.assertEqual(session.stats['source_hydration_queries'],1)
  self.assertEqual(r['needs'][0]['full_match_count'],1)
 def test_changed_index_cannot_reuse_a_stale_candidate_snapshot(self):
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates);n=self.scoped()
  session(self.path,[n],seed=2)
  with sqlite3.connect(self.path) as db:db.execute("update annotations set record_json='{}' where asset_id='modern_a'")
  r=session(self.path,[n],seed=2)
  self.assertEqual(r['status'],'failed');self.assertIn('snapshot_changed',str(r['errors']))
 def test_controller_rejects_within_one_style_and_discovers_only_once(self):
  from dynamic_selection import prepare_dynamic_domains
  req,spec,_=fixture();req['tasks']=[];req['relations']=[];spec['style']={'name':'modern'}
  catalog={aid:dict(asset_id=aid,dimensions_m=[2.7,.9,.9]) for aid in ['modern_a','modern_b','traditional_a']}
  # Keep explicit style as metadata requirements in the adapter, not a native certificate.
  def bind(rt,original):
   out=copy.deepcopy(original);out['furniture'][0].update(candidate_record_ids=list(catalog),candidate_asset_ids=list(catalog));return out,{'passed':True}
  from dynamic_selection import retrieval_needs
  actual_needs=pools.scope_needs(retrieval_needs(req,spec),self.scope('modern'),self.path)
  ranked=dynamic_retrieval.retrieve_candidates(self.path,actual_needs,seed=2)['needs'][0]['ranked_assets'];bad=ranked[0]['asset_id']
  with tempfile.TemporaryDirectory() as td:
   with patch('dynamic_selection._placeholder_dimension_rejection',return_value=None):
    _,out,audit=prepare_dynamic_domains({'annotation_index':str(self.path),'retrieval_index':str(self.path)},req,spec,Path(td),seed=2,
     bind=bind,load_catalog=lambda rt:catalog,qualify=lambda c,*args:'bad_source' if c['asset_id']==bad else None,
     activate=lambda *args:None)
   self.assertTrue(audit['passed'],audit)
   self.assertEqual(audit['style_scope']['style_ids'],['modern'])
   self.assertEqual(audit['candidate_pool_queries']['discovery_queries'],1)
   self.assertEqual(len(audit['rounds']),2)
   self.assertNotIn('traditional_a',out['furniture'][0]['candidate_asset_ids'])
   self.assertNotIn(bad,out['furniture'][0]['candidate_asset_ids'])
   self.assertTrue((Path(td)/'selected_style.json').is_file())

 def test_two_local_style_domains_for_the_same_role_do_not_leak(self):
  modern=self.scoped();traditional=dict(self.scoped('traditional'),entity_id='sofa_2')
  r=dynamic_retrieval.retrieve_candidates(self.path,[modern,traditional],seed=2)
  self.assertEqual(r['status'],'ok',r)
  self.assertEqual({h['asset_id'] for h in r['needs'][0]['ranked_assets']},{'modern_a','modern_b'})
  self.assertEqual([h['asset_id'] for h in r['needs'][1]['ranked_assets']],['traditional_a'])
  self.assertEqual([n['full_match_count'] for n in r['needs']],[2,1])
 def test_cross_style_fallback_only_when_style_domain_is_empty(self):
  # Scene style is a preference: a function with no candidate in the style
  # domain falls back to the full role domain (closest style first).
  need=dict(self.scoped(),role='refrigerator')
  r=dynamic_retrieval.retrieve_candidates(self.path,[need])
  self.assertEqual(r['status'],'ok',r);self.assertEqual(r['needs'][0]['ranked_assets'],[])
  self.add('fridge_any',category='refrigerator',style_tags=['traditional'])
  r=dynamic_retrieval.retrieve_candidates(self.path,[need])
  self.assertEqual(r['status'],'ok',r)
  self.assertEqual([h['asset_id'] for h in r['needs'][0]['ranked_assets']],['fridge_any'])
  self.assertEqual(r['needs'][0]['style_domain_fallback']['status'],'cross_style_fallback_empty_style_domain')
  self.assertEqual(r['needs'][0]['style_domain_fallback']['domain_style_ids'],['modern'])
  r=dynamic_retrieval.retrieve_candidates(self.path,[self.scoped()])
  self.assertNotIn('style_domain_fallback',r['needs'][0])
  self.assertEqual({h['asset_id'] for h in r['needs'][0]['ranked_assets']},{'modern_a','modern_b'})

 def test_exhausted_style_domain_adds_cross_style_pool_once(self):
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates);n=self.scoped()
  first=session(self.path,[n],seed=2)
  self.assertEqual({h['asset_id'] for h in first['needs'][0]['ranked_assets']},{'modern_a','modern_b'})
  rejected=dict(n,exclude_asset_ids=['modern_a','modern_b'])
  second=session(self.path,[rejected],seed=2)
  self.assertEqual(second['status'],'ok',second)
  ids=[h['asset_id'] for h in second['needs'][0]['ranked_assets']]
  self.assertIn('traditional_a',ids);self.assertNotIn('modern_a',ids);self.assertNotIn('modern_b',ids)
  self.assertEqual(second['needs'][0]['style_domain_fallback']['status'],'cross_style_fallback_style_domain_exhausted')
  self.assertEqual(session.stats['discovery_queries'],1)
  self.assertEqual(session.stats['cross_style_fallback_queries'],1)
  session(self.path,[rejected],seed=2)
  self.assertEqual(session.stats['cross_style_fallback_queries'],1)
  hydrated=session(self.path,[dict(n,asset_id='traditional_a')],seed=2)
  self.assertEqual(hydrated['status'],'ok',hydrated)
  self.assertEqual([h['asset_id'] for h in hydrated['needs'][0]['hits']],['traditional_a'])

 def test_explicit_item_style_never_falls_back_after_exhaustion(self):
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates)
  n=dict(self.scoped(),explicit_appearance={'style_tags':['modern']})
  session(self.path,[n],seed=2)
  second=session(self.path,[dict(n,exclude_asset_ids=['modern_a','modern_b'])],seed=2)
  self.assertEqual(second['needs'][0]['ranked_assets'],[])
  self.assertNotIn('cross_style_fallback_queries',session.stats)

 def test_source_chosen_by_cross_style_fallback_can_be_hydrated_by_pin(self):
  self.add('fridge_any',category='refrigerator',style_tags=['traditional'])
  self.add('fridge_other',category='refrigerator',style_tags=['traditional'])
  need=dict(self.scoped(),role='refrigerator',asset_id='fridge_any')
  r=dynamic_retrieval.retrieve_candidates(self.path,[need],batch_size=1)
  self.assertEqual(r['status'],'ok',r)
  self.assertEqual([h['asset_id'] for h in r['needs'][0]['hits']],['fridge_any'])
  self.assertEqual(r['needs'][0]['full_match_count'],1)
  # A pin inside a populated style domain never needs the fallback.
  r=dynamic_retrieval.retrieve_candidates(self.path,[dict(self.scoped(),asset_id='modern_b')])
  self.assertNotIn('style_domain_fallback',r['needs'][0])
  self.assertEqual([h['asset_id'] for h in r['needs'][0]['hits']],['modern_b'])
 def test_unknown_explicit_style_is_not_replaced_by_random_style(self):
  with self.assertRaisesRegex(ValueError,'unknown_style'):self.scope('unpublished_style')

 def test_projected_function_roles_are_preserved(self):
  with sqlite3.connect(self.path) as db:
   db.execute("insert into functional_slots values('modern_a','side_table')")
   db.execute("insert into function_tags values('modern_b','desk')")
   db.executescript('DROP TABLE style_role_candidates; DROP TABLE retrieval_styles;')
   with sqlite3.connect(self.matrix) as src:pools.write_style_domains(src,db)
   self.assertEqual(set(db.execute("select role,asset_id from style_role_candidates where role in ('side_table','desk')")),{('side_table','modern_a'),('desk','modern_b')})

 def test_style_aliases_are_canonical_for_scope_and_hard_matching(self):
  for label in ['Modern','contemporary_modern','现代']:
   scope=self.scope(label)
   self.assertEqual(scope['style_ids'],['modern'])
   n=copy.deepcopy(self.need);n['style_tags']=[label];n['explicit_appearance']={'style_tags':[label]}
   n=pools.scope_needs([n],scope,self.path)[0]
   r=dynamic_retrieval.retrieve_candidates(self.path,[n])
   self.assertEqual(r['status'],'ok',r)
   self.assertEqual({h['style_status'] for h in r['needs'][0]['ranked_assets']},{'style_match'})
   self.assertEqual({h['explicit_appearance_status'] for h in r['needs'][0]['ranked_assets']},{'match'})


 def test_saved_pool_resumes_without_sql_discovery_and_hydrates_exact_id(self):
  statements=[];connect=sqlite3.connect
  def traced_connect(*args,**kwargs):
   db=connect(*args,**kwargs);db.set_trace_callback(statements.append);return db
  def retrieve(index,needs,*,seed=0,batch_size=4,exclude_asset_ids=(),appearance_index=None):
   return dynamic_retrieval._worker(dict(path=str(index),needs=needs,seed=seed,
    batch_size=batch_size,excluded=list(exclude_asset_ids),appearance_index=appearance_index))
  n=self.scoped();path=Path(self.tmp.name)/'case01'/'candidate_pool.json'
  with patch('dynamic_retrieval.sqlite3.connect',side_effect=traced_connect):
   session=pools.CandidatePoolSession(retrieve);first=session(self.path,[n],seed=2,batch_size=1)
   self.assertEqual(first['status'],'ok',first)
   original=copy.deepcopy(session.report)
   session(self.path,[n],seed=2,batch_size=1)
   session.save(path,case_id='case01',request_fingerprint='request-sha')
   query_count=len(statements)
   restored=pools.CandidatePoolSession.restore(path,retrieve,case_id='case01',
    request_fingerprint='request-sha',seed=2,index=self.path)
   self.assertEqual(restored.report,original)
   self.assertEqual(restored.initial,session.initial)
   self.assertEqual(restored.stats,session.stats)
   rejected=first['needs'][0]['ranked_assets'][0]['asset_id']
   resumed=restored(self.path,[dict(n,exclude_asset_ids=[rejected])],seed=2,batch_size=1)
   self.assertEqual(len(statements),query_count,'Restore and pool reuse must not query SQLite')
   aid=resumed['needs'][0]['ranked_assets'][0]['asset_id']
   hydrated=restored(self.path,[dict(n,asset_id=aid)],seed=2,batch_size=1)
   self.assertEqual(hydrated['status'],'ok',hydrated)
   self.assertEqual(hydrated['needs'][0]['full_match_count'],1)
   self.assertEqual(hydrated['needs'][0]['hits'][0]['asset_id'],aid)
   self.assertEqual(restored.stats['discovery_queries'],1)
   self.assertEqual(restored.stats['source_hydration_queries'],1)
   membership=[q for q in statements[query_count:] if 'SELECT DISTINCT style_id,asset_id FROM style_role_candidates' in q]
   self.assertEqual(len(membership),1)
   self.assertIn('AND asset_id IN',membership[0])

 def test_restore_rejects_wrong_case_request_or_seed_without_retrieval(self):
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates)
  session(self.path,[self.scoped()],seed=2);path=Path(self.tmp.name)/'pool.json'
  session.save(path,case_id='case01',request_fingerprint='request-sha')
  def forbidden(*args,**kwargs):raise AssertionError('Restore must not discover candidates')
  good=dict(case_id='case01',request_fingerprint='request-sha',seed=2,index=self.path)
  for field,value,error in [('case_id','case02','case_changed'),
    ('request_fingerprint','other-request','requirements_changed'),('seed',3,'seed_changed')]:
   with self.subTest(field=field),self.assertRaisesRegex(ValueError,error):
    pools.CandidatePoolSession.restore(path,forbidden,**dict(good,**{field:value}))

 def test_restore_rejects_database_change(self):
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates)
  session(self.path,[self.scoped()],seed=2);path=Path(self.tmp.name)/'pool.json'
  session.save(path,case_id='case01',request_fingerprint='request-sha')
  with sqlite3.connect(self.path) as db:
   db.execute("update annotations set record_json='{}' where asset_id='modern_a'")
  with self.assertRaisesRegex(ValueError,'snapshot_changed'):
   pools.CandidatePoolSession.restore(path,dynamic_retrieval.retrieve_candidates,
    case_id='case01',request_fingerprint='request-sha',seed=2,index=self.path)

 def test_restore_rejects_appearance_change_and_database_role_swap(self):
  appearance=Path(self.tmp.name)/'appearance.sqlite3'
  with sqlite3.connect(appearance) as db:
   db.execute('CREATE TABLE records(asset_id TEXT,record_id TEXT,source_sha256 TEXT,record_json TEXT)')
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates)
  first=session(self.path,[self.scoped()],seed=2,appearance_index=appearance)
  self.assertEqual(first['status'],'ok',first)
  path=Path(self.tmp.name)/'pool.json'
  session.save(path,case_id='case01',request_fingerprint='request-sha')
  with self.assertRaisesRegex(ValueError,'snapshot_changed'):
   pools.CandidatePoolSession.restore(path,dynamic_retrieval.retrieve_candidates,
    case_id='case01',request_fingerprint='request-sha',seed=2,index=appearance,appearance_index=self.path)
  with sqlite3.connect(appearance) as db:
   db.execute("INSERT INTO records VALUES('modern_a','updated','','{}')")
  with self.assertRaisesRegex(ValueError,'snapshot_changed'):
   pools.CandidatePoolSession.restore(path,dynamic_retrieval.retrieve_candidates,
    case_id='case01',request_fingerprint='request-sha',seed=2,index=self.path,appearance_index=appearance)

 def test_restored_pool_preserves_requirements_and_hard_pins(self):
  n=dict(self.scoped(),asset_id='modern_a')
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates)
  session(self.path,[n],seed=2);path=Path(self.tmp.name)/'pool.json'
  session.save(path,case_id='case01',request_fingerprint='request-sha')
  restored=pools.CandidatePoolSession.restore(path,dynamic_retrieval.retrieve_candidates,
   case_id='case01',request_fingerprint='request-sha',seed=2,index=self.path)
  for altered,error in [(dict(n,max_width_m=4),'requirements_changed'),
    (dict(n,asset_id='modern_b'),'pin_changed')]:
   result=restored(self.path,[altered],seed=2)
   self.assertEqual(result['status'],'failed');self.assertIn(error,str(result['errors']))

 def test_unsuccessful_pool_cannot_be_saved(self):
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates)
  path=Path(self.tmp.name)/'pool.json'
  with self.assertRaisesRegex(ValueError,'successful_session_required'):
   session.save(path,case_id='case01',request_fingerprint='request-sha')
  self.assertFalse(path.exists())

 def test_save_rejects_changed_database_and_cross_case_rebinding(self):
  session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates)
  session(self.path,[self.scoped()],seed=2);path=Path(self.tmp.name)/'pool.json'
  session.save(path,case_id='case01',request_fingerprint='request-sha')
  with self.assertRaisesRegex(ValueError,'case_changed'):
   session.save(path,case_id='case02',request_fingerprint='request-sha')
  with sqlite3.connect(self.path) as db:
   db.execute("update annotations set record_json='{}' where asset_id='modern_a'")
  with self.assertRaisesRegex(ValueError,'snapshot_changed'):
   session.save(path,case_id='case01',request_fingerprint='request-sha')


 def _pool_report(self,ids):
  hits=[dict(asset_id=aid,source='fake-index',rank=i) for i,aid in enumerate(ids)]
  return dict(schema='fake.candidates.v1',status='ok',errors=[],receipt={'unchanged':True},
   needs=[dict(entity_id=self.scoped()['entity_id'],ranked_assets=copy.deepcopy(hits),
    hits=copy.deepcopy(hits),unresolved_assets=[],full_match_count=len(hits),
    status='candidates_found' if hits else 'no_candidates')])

 def _pool_sequence(self,*responses):
  calls=[]
  def retrieve(index,needs,**kwargs):
   calls.append(copy.deepcopy(needs))
   response=responses[len(calls)-1]
   if isinstance(response,Exception):raise response
   return copy.deepcopy(response)
  return pools.CandidatePoolSession(retrieve),calls

 def test_fallback_timeout_once_then_success_is_retried(self):
  original=self._pool_report(['modern_a','modern_b'])
  timeout=dict(status='failed',needs=[],errors=['index_io_timeout: worker exceeded wall deadline'])
  session,calls=self._pool_sequence(original,timeout,self._pool_report(['traditional_a']))
  n=self.scoped();session(self.path,[n],seed=2)
  rejected=dict(n,exclude_asset_ids=['modern_a','modern_b'])
  failed=session(self.path,[rejected],seed=2)
  self.assertEqual(failed['status'],'failed',failed)
  self.assertEqual(failed['errors'],timeout['errors']);self.assertTrue(failed.get('retryable',False))
  self.assertEqual(session.report,original,'A failed fallback must not become cached evidence')
  recovered=session(self.path,[rejected],seed=2)
  self.assertEqual(recovered['status'],'ok',recovered)
  self.assertEqual([h['asset_id'] for h in recovered['needs'][0]['ranked_assets']],['traditional_a'])
  self.assertEqual(len(calls),3);self.assertEqual(session.stats['cross_style_fallback_queries'],2)

 def test_persistent_fallback_timeout_remains_failed_and_uncached(self):
  original=self._pool_report(['modern_a','modern_b'])
  timeout=dict(status='failed',needs=[],errors=['index_io_timeout: worker exceeded wall deadline'])
  session,calls=self._pool_sequence(original,timeout,timeout)
  n=self.scoped();session(self.path,[n],seed=2)
  rejected=dict(n,exclude_asset_ids=['modern_a','modern_b'])
  for attempt in range(2):
   with self.subTest(attempt=attempt):
    result=session(self.path,[rejected],seed=2)
    self.assertEqual(result['status'],'failed',result);self.assertTrue(result['retryable'])
    self.assertEqual(result['errors'],timeout['errors']);self.assertEqual(session.report,original)
  self.assertEqual(len(calls),3)

 def test_successful_empty_fallback_is_cached_once(self):
  session,calls=self._pool_sequence(self._pool_report(['modern_a','modern_b']),self._pool_report([]))
  n=self.scoped();session(self.path,[n],seed=2)
  rejected=dict(n,exclude_asset_ids=['modern_a','modern_b'])
  for attempt in range(2):
   result=session(self.path,[rejected],seed=2)
   self.assertEqual(result['status'],'ok',result)
   self.assertEqual(result['needs'][0]['status'],'no_candidates')
   self.assertEqual(result['needs'][0]['ranked_assets'],[])
   self.assertEqual(result['needs'][0]['style_domain_fallback']['cross_style_candidate_count'],0)
  self.assertEqual(len(calls),2);self.assertEqual(session.stats['cross_style_fallback_queries'],1)

 def test_successful_fallback_payload_is_unchanged(self):
  original=self._pool_report(['modern_a','modern_b']);extra=self._pool_report(['traditional_a'])
  session,calls=self._pool_sequence(original,extra)
  n=self.scoped();self.assertEqual(session(self.path,[n],seed=2),original)
  expected=copy.deepcopy(original);row=expected['needs'][0]
  for key in ('ranked_assets','hits','unresolved_assets'):row[key]=copy.deepcopy(extra['needs'][0][key])
  row.update(available_count=1,excluded_count=2,hits_truncated=False,
   style_domain_fallback=dict(status='cross_style_fallback_style_domain_exhausted',
    domain_style_ids=['modern'],style_domain_candidate_count=2,cross_style_candidate_count=1))
  actual=session(self.path,[dict(n,exclude_asset_ids=['modern_a','modern_b'])],seed=2)
  self.assertEqual(actual,expected);self.assertEqual(len(calls),2)

 def test_initial_discovery_timeout_reports_retryability_and_can_retry(self):
  success=self._pool_report(['modern_a']);timeout=dict(status='failed',needs=[],errors=['index_io_timeout: worker exceeded wall deadline'])
  session,calls=self._pool_sequence(timeout,success)
  n=self.scoped();failed=session(self.path,[n],seed=2)
  self.assertEqual(failed['status'],'failed');self.assertTrue(failed.get('retryable',False))
  self.assertEqual(failed['errors'],timeout['errors']);self.assertIsNone(session.report)
  self.assertEqual(session(self.path,[n],seed=2),success);self.assertEqual(len(calls),2)

 def test_raised_fallback_timeout_is_retryable_without_caching_failure(self):
  original=self._pool_report(['modern_a','modern_b'])
  session,calls=self._pool_sequence(original,TimeoutError('fake index timed out'),self._pool_report(['traditional_a']))
  n=self.scoped();session(self.path,[n],seed=2);rejected=dict(n,exclude_asset_ids=['modern_a','modern_b'])
  failed=session(self.path,[rejected],seed=2)
  self.assertEqual(failed['status'],'failed');self.assertTrue(failed.get('retryable',False))
  self.assertIn('TimeoutError',str(failed['errors']));self.assertEqual(session.report,original)
  self.assertEqual(session(self.path,[rejected],seed=2)['status'],'ok');self.assertEqual(len(calls),3)

 def test_success_report_missing_requested_need_is_not_cached(self):
  for fallback in (False,True):
   with self.subTest(fallback=fallback):
    original=self._pool_report(['modern_a','modern_b']);missing=self._pool_report([]);missing['needs']=[]
    responses=[original,missing,self._pool_report(['traditional_a'])] if fallback else [missing,original]
    session,calls=self._pool_sequence(*responses);n=self.scoped()
    if fallback:session(self.path,[n],seed=2);n=dict(n,exclude_asset_ids=['modern_a','modern_b'])
    failed=session(self.path,[n],seed=2)
    self.assertEqual(failed['status'],'failed',failed);self.assertIn('missing_need',str(failed['errors']))
    self.assertFalse(failed['retryable'])
    self.assertEqual(session.report,original if fallback else None)
    self.assertEqual(session(self.path,[n],seed=2)['status'],'ok')
    self.assertEqual(len(calls),len(responses))

 def test_pool_validation_failures_are_not_retryable(self):
  n=self.scoped();original=self._pool_report(['modern_a','modern_b'])
  for altered in (dict(n,max_width_m=4),dict(n,asset_id='outside_pool')):
   with self.subTest(altered=altered):
    session,calls=self._pool_sequence(original);session(self.path,[n],seed=2)
    result=session(self.path,[altered],seed=2)
    self.assertEqual(result['status'],'failed');self.assertFalse(result.get('retryable',False))
    self.assertEqual(len(calls),1)
  session,calls=self._pool_sequence(original);session(self.path,[n],seed=2)
  with patch.object(pools,'_snapshot',return_value=('changed',)):
   result=session(self.path,[n],seed=2)
  self.assertEqual(result['status'],'failed');self.assertFalse(result.get('retryable',False))
  self.assertIn('snapshot_changed',str(result['errors']));self.assertEqual(len(calls),1)


 def test_real_query_deadlines_are_retryable_without_caching(self):
  for code in ('index_io_timeout','index_query_timeout'):
   for fallback in (False,True):
    with self.subTest(code=code,fallback=fallback):
     original=self._pool_report(['modern_a','modern_b'])
     failed_report=dict(status='failed',needs=[],errors=[code+': full coverage incomplete'])
     responses=[original,failed_report,self._pool_report(['traditional_a'])] if fallback else [failed_report,original]
     session,calls=self._pool_sequence(*responses);n=self.scoped()
     if fallback:session(self.path,[n],seed=2);n=dict(n,exclude_asset_ids=['modern_a','modern_b'])
     failed=session(self.path,[n],seed=2)
     self.assertEqual(failed['status'],'failed');self.assertTrue(failed.get('retryable',False))
     self.assertEqual(failed['errors'],failed_report['errors'])
     self.assertEqual(session.report,original if fallback else None)
     self.assertEqual(session(self.path,[n],seed=2)['status'],'ok');self.assertEqual(len(calls),len(responses))

 def test_success_report_with_errors_is_failed_and_not_cached(self):
  for fallback in (False,True):
   with self.subTest(fallback=fallback):
    original=self._pool_report(['modern_a','modern_b'])
    inconsistent=self._pool_report(['traditional_a']);inconsistent['errors']=['index_query_timeout: partial result']
    responses=[original,inconsistent,self._pool_report(['traditional_a'])] if fallback else [inconsistent,original]
    session,calls=self._pool_sequence(*responses);n=self.scoped()
    if fallback:session(self.path,[n],seed=2);n=dict(n,exclude_asset_ids=['modern_a','modern_b'])
    failed=session(self.path,[n],seed=2)
    self.assertEqual(failed['status'],'failed',failed)
    self.assertEqual(failed['errors'],inconsistent['errors']);self.assertTrue(failed.get('retryable',False))
    self.assertEqual(session.report,original if fallback else None)
    self.assertEqual(session(self.path,[n],seed=2)['status'],'ok');self.assertEqual(len(calls),len(responses))


 def test_compact_saved_pool_preserves_unicode_snapshot_and_restore(self):
  n=self.scoped();session=pools.CandidatePoolSession(dynamic_retrieval.retrieve_candidates)
  session(self.path,[n],seed=2);session.report['save_note']={'说明':['中文材质','未核实'],'nested':{'a':[1,2,3]}}
  saved_report=copy.deepcopy(session.report)
  path=Path(self.tmp.name)/'compact_case'/'pool.json'
  session.save(path,case_id='compact_case',request_fingerprint='compact-request')
  text=path.read_text(encoding='utf-8')
  self.assertEqual(len(text.splitlines()),1,'Persisted candidate pools must be compact JSON')
  self.assertIn('中文材质',text)
  payload=json.loads(text)
  self.assertEqual(payload['report'],saved_report)
  self.assertEqual(payload['snapshot'],[list(row) for row in session.snapshot])
  def forbidden(*args,**kwargs):raise AssertionError('Restore or pool reuse must not requery')
  restored=pools.CandidatePoolSession.restore(path,forbidden,case_id='compact_case',
    request_fingerprint='compact-request',seed=2,index=self.path)
  self.assertEqual(restored.report,saved_report);self.assertEqual(restored.initial,session.initial)
  self.assertEqual(restored(self.path,[n],seed=2)['status'],'ok')

if __name__=='__main__':unittest.main()
