"""CPU checks of conservative early rejection and the actual activation hook."""
import copy,hashlib,json,os,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
ROOT=(Path(__file__).resolve().parents[1] / 'src')
sys.path.insert(0,str(ROOT/'engine/source/scripts/internal/scene_generation/real_assets'))
import early_surface_precheck as target
import native_asset_activation as activation

class EarlySurfaceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name).resolve()
  self.index=self.path/'surfaces.json';self.index.write_text(json.dumps({'schema':'rhg.prepared_support_surfaces.v1','sources':[]}))
  self.entity={'entity_id':'counter','role':'cabinet'}
  self.child={'entity_id':'cooktop','supported_by_entity_id':'counter','role':'stove'}
  self.request={'entities':[self.entity,self.child],'furniture':[{'entity_id':'counter'},{'entity_id':'cooktop'}]}
  self.runtime={'layout_surface_role_precheck':True,'activation_attribute_request':self.request,
   'prepared_support_surfaces':str(self.index),'prepared_asset_pool':'mocked-pool','attribute_release':'mocked-release'}
  self.row=dict(asset_id='cabinet',asset_sha256='a'*64,runtime_sha256='b'*64,canonical_transform=[1,0,0,1],
   pool_candidate_key='key',catalog_roles=['cabinet'],activation_discovery={},source_release_record_id='record')
  self.native=SimpleNamespace(root=ROOT/'engine/source',signature='import',support_signature='support',version='Blender')
 def check(self):return target.check_before_preparation(self.runtime,self.row,self.entity,self.native)
 def evidence(self,key='key',identity=None):
  if identity is None:identity={k:self.row[k] for k in target.IDENTITY_FIELDS}
  f=self.path/'evidence.json';f.write_text(json.dumps({'schema':'rhg.layout_surface_feedback.v1','records':{key:{'identity':identity}}}))
  self.index.write_text(json.dumps({'schema':'rhg.prepared_support_surfaces.v1','sources':[{'path':str(f),'sha256':hashlib.sha256(f.read_bytes()).hexdigest()}]}));return f
 def test_required_child_rejected(self):
  self.assertEqual(self.check()['status'],'rejected')
 def test_optional_child_is_hint_only(self):
  self.child['requirements']={'best_effort_furnishing':True}
  r=self.check();self.assertEqual(r['status'],'deferred');self.assertIn('optional',r['reason'])
 def test_explicit_required_child_overrides_optional(self):
  self.child['requirements']={'best_effort_furnishing':True};self.request['required_entity_ids']=['cooktop']
  self.assertEqual(self.check()['status'],'rejected')
 def test_disabled(self):
  self.runtime['layout_surface_role_precheck']=False;self.assertIsNone(self.check())
 def test_unknown_and_malformed_roles_defer(self):
  for roles in (None,[],['unknown'],[{}],['cabinet',None],'cabinet'):
   with self.subTest(roles=roles):self.row['catalog_roles']=roles;self.assertEqual(self.check()['status'],'deferred')
 def test_supported_role_deferred(self):
  self.row['catalog_roles']=['cabinet','kitchen_counter'];self.assertEqual(self.check()['status'],'deferred')
 def test_components_preserved(self):
  for field in target.EXCEPTION_FIELDS:
   with self.subTest(field=field):
    self.row[field]={'evidence':True};self.assertEqual(self.check()['status'],'deferred');self.row.pop(field)
 def test_changed_producer_deferred(self):
  with patch.object(target,'_producer_state',return_value=None):self.assertEqual(self.check()['status'],'deferred')
 def test_existing_identity_evidence_preserved(self):
  self.evidence();self.assertEqual(self.check()['reason'],'existing_identity_checked_surface_preserved')
 def test_wrong_identity_rejected_as_integrity_error(self):
  self.evidence(identity={'asset_id':'different'})
  with self.assertRaisesRegex(ValueError,'cache_identity_changed'):self.check()
 def test_bad_evidence_hash_is_integrity_error(self):
  f=self.evidence();f.write_text('{}')
  with self.assertRaisesRegex(ValueError,'index_source_hash_changed'):self.check()
 def test_missing_surface_index_defers(self):
  self.runtime.pop('prepared_support_surfaces');self.assertEqual(self.check()['status'],'deferred')
 def test_existing_other_key_same_asset_deferred(self):
  self.evidence(key='other-key');self.assertEqual(self.check()['status'],'deferred')
 def test_inset_sink_is_not_surface_child(self):
  self.child['layout_slot_id']='kitchen_sink';self.assertIsNone(self.check())
 def test_shared_prepared_cache_preserved(self):
  self.runtime['artifact_cache_root']='mocked'
  with patch('prepared_artifact_cache.lookup_prepared_candidate',return_value={'prepared':True}):
   self.assertEqual(self.check()['reason'],'verified_prepared_artifact_preserved')
 def test_shipped_producer_version_is_registered(self):
  self.assertIsNotNone(target._producer_state(self.native.root))
 def test_optional_historical_producer_version_is_registered(self):
  source=os.environ.get('RHG_HISTORICAL_SURFACE_PRODUCER_SOURCE')
  if not source:self.skipTest('set RHG_HISTORICAL_SURFACE_PRODUCER_SOURCE to a historical engine/source archive')
  source=Path(source).expanduser().resolve()
  self.assertTrue(source.is_dir(),'configured historical producer archive is unavailable')
  self.assertIsNotNone(target._producer_state(source))
 def exercise_activation(self,*,disabled=False,stage_error=None):
  runtime=copy.deepcopy(self.runtime);runtime['layout_surface_role_precheck']=not disabled
  original=dict(self.row,entity_id='counter',activation_entity=self.entity)
  with patch.object(activation,'_native_context',return_value=self.native),\
       patch.object(activation,'_checked_pool',return_value={}),\
       patch.object(activation,'_release_records',return_value={'cabinet':[]}),\
       patch.object(activation,'_rows',return_value=[]),\
       patch.object(activation,'_stage_candidate',side_effect=stage_error,return_value=(self.row,{'delivery':'mocked'})),\
       patch.object(activation,'_prepare_one',side_effect=RuntimeError('prepare sentinel')) as prepare:
   result=activation._activate_candidates(runtime,[original],self.path/('disabled' if disabled else 'enabled'))
   return result,prepare.call_count
 def test_actual_hook_skips_preparation(self):
  result,calls=self.exercise_activation();self.assertEqual(calls,0)
  asset=result['assets'][0];self.assertEqual(asset['surface_preparation_precheck']['status'],'rejected')
  self.assertTrue(asset['error'].startswith('surface_preparation_capability_unavailable:'))
 def test_actual_disabled_path_calls_preparation(self):
  result,calls=self.exercise_activation(disabled=True);self.assertEqual(calls,1)
  self.assertEqual(result['assets'][0]['error'],'prepare sentinel')
 def test_actual_staging_integrity_failure_precedes_hook(self):
  result,calls=self.exercise_activation(stage_error=ValueError('source_release_identity_changed'))
  self.assertEqual(calls,0);self.assertNotIn('surface_preparation_precheck',result['assets'][0])
  self.assertEqual(result['assets'][0]['error'],'source_release_identity_changed')
 def test_worker_copies_guard_and_inventory_policy(self):
  dest=self.path/'worker'
  with patch.object(activation,'_run',side_effect=RuntimeError('worker sentinel')):
   activation.activate_candidates(dict(self.runtime,python=sys.executable),[self.row],dest)
  for name in ('early_surface_precheck.py','furnishing_fulfillment.py'):
   self.assertEqual((dest/name).read_bytes(),(ROOT/name).read_bytes())

if __name__=='__main__':unittest.main()
