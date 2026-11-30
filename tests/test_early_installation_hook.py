"""Exercise the production activation hook without invoking expensive preparation."""
import copy,json,sys,tempfile,unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
ROOT=(Path(__file__).resolve().parents[1] / 'src')
sys.path.insert(0,str(ROOT/'engine/source/scripts/internal/scene_generation/real_assets'))
import native_asset_activation as activation

class EarlyInstallationHookTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)
  self.runtime={'prepared_asset_pool':'mocked-pool','attribute_release':'mocked-release'}
  self.entity={'entity_id':'mirror_entity','category':'mirror','role':'mirror'}
  self.row=dict(asset_id='mirror_asset',asset_sha256='a'*64,runtime_sha256='b'*64,canonical_transform=[1,0,0,1],
   pool_candidate_key='key',catalog_roles=['mirror'],activation_discovery={},source_release_record_id='record')
  self.release={'delivery':'staged-delivery','sha256':'c'*64,'records_sha256':'d'*64}
  self.native=SimpleNamespace(root=ROOT/'engine/source',signature='import',support_signature='support',version='Blender')
 def exercise(self,*,reason=None,checker_error=None,surface=None,stage_error=None,entity=True,two=False,helper_result=None):
  original=dict(self.row,entity_id='mirror_entity',activation_entity=self.entity if entity else None)
  rows=[original]
  if two:rows.append(dict(original,asset_id='not_evaluated_asset',entity_id='second'))
  with ExitStack() as stack:
   stack.enter_context(patch.object(activation,'_native_context',return_value=self.native))
   stack.enter_context(patch.object(activation,'_checked_pool',return_value={}))
   stack.enter_context(patch.object(activation,'_release_records',return_value={'mirror_asset':[]}))
   stack.enter_context(patch.object(activation,'_rows',return_value=[]))
   stack.enter_context(patch.object(activation,'_stage_candidate',side_effect=stage_error,return_value=(self.row,self.release)))
   stack.enter_context(patch('early_surface_precheck.check_before_preparation',return_value=surface))
   checker=stack.enter_context(patch('installation_contracts._source_installation',
    side_effect=checker_error,return_value=({'type':'wall'} if reason is None else None,{'evidence':'fixture'},reason)))
   if helper_result is not None:
    helper=stack.enter_context(patch('early_installation_precheck.check_before_preparation',return_value=helper_result))
   else:helper=None
   prepare=stack.enter_context(patch.object(activation,'_prepare_one',side_effect=RuntimeError('prepare sentinel')))
   result=activation._activate_candidates(self.runtime,rows,self.path/'run')
   return result,prepare,checker,helper
 def test_rejected_entity_never_calls_prepare(self):
  result,prepare,checker,_=self.exercise(reason='installation_type_wall_unverified_visual_mount')
  prepare.assert_not_called();checker.assert_called_once()
  asset=result['assets'][0]
  self.assertEqual(asset['entity_id'],'mirror_entity')
  self.assertEqual(asset['installation_preparation_precheck']['entity_id'],'mirror_entity')
  self.assertEqual(asset['attribute_eligibility']['reason'],'installation_type_wall_unverified_visual_mount')
  self.assertEqual(asset['activation_status'],'failed')
  self.assertEqual(result['errors'],[])
 def test_accepted_evidence_reaches_prepare(self):
  result,prepare,checker,_=self.exercise()
  prepare.assert_called_once();checker.assert_called_once()
  self.assertEqual(result['assets'][0]['error'],'prepare sentinel')
  self.assertIsNone(result['assets'][0]['installation_preparation_precheck']['reason'])
 def test_checker_exception_remains_infrastructure_and_stops_other_assets(self):
  result,prepare,checker,_=self.exercise(checker_error=ValueError('installation_release_delivery_hash_mismatch'),two=True)
  prepare.assert_not_called();checker.assert_called_once()
  self.assertEqual(result['assets'][0]['error_type'],'ActivationInfrastructureError')
  self.assertEqual(result['assets'][0]['error_scope'],'infrastructure')
  self.assertEqual(result['errors'][0]['error_scope'],'infrastructure')
  self.assertEqual(result['assets'][1]['activation_status'],'not_evaluated')
 def test_unknown_entity_context_preserves_prepare_path(self):
  result,prepare,checker,_=self.exercise(entity=False)
  checker.assert_not_called();prepare.assert_called_once()
  self.assertNotIn('installation_preparation_precheck',result['assets'][0])
 def test_surface_rejection_remains_before_installation(self):
  result,prepare,checker,_=self.exercise(surface={'status':'rejected','reason':'surface unavailable'})
  checker.assert_not_called();prepare.assert_not_called()
  self.assertIn('surface_preparation_precheck',result['assets'][0])
  self.assertNotIn('installation_preparation_precheck',result['assets'][0])
 def test_staging_failure_still_precedes_both_prechecks(self):
  result,prepare,checker,_=self.exercise(stage_error=ValueError('source_release_identity_changed'))
  checker.assert_not_called();prepare.assert_not_called()
  self.assertNotIn('installation_preparation_precheck',result['assets'][0])
  self.assertEqual(result['assets'][0]['error'],'source_release_identity_changed')
 def test_hook_uses_verified_staging_release_and_actual_entity(self):
  check={'reason':None,'scope':'fixture'}
  result,prepare,checker,helper=self.exercise(helper_result=check)
  helper.assert_called_once_with(self.row,self.release,self.entity)
  prepare.assert_called_once()
 def test_worker_ships_installation_guard_and_runtime_data(self):
  dest=self.path/'worker'
  with patch.object(activation,'_run',side_effect=RuntimeError('worker sentinel')):
   activation.activate_candidates(dict(self.runtime,python=sys.executable),[self.row],dest)
  for name in ('early_installation_precheck.py','installation_contracts.py','attachment_relations.json'):
   self.assertEqual((dest/name).read_bytes(),(ROOT/name).read_bytes())

if __name__=='__main__':unittest.main()
