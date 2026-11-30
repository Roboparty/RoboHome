"""Opt-in dining recovery must change order only on complete verified group history."""
import copy,os,sys,unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str((Path(__file__).resolve().parents[1] / 'src')))
import layout_recovery as lr
class DiningGroupPolicy(unittest.TestCase):
 def setUp(self):
  self.ids=['seat_a','seat_b','seat_c','seat_d'];entities=[dict(entity_id='table',role='dining_table',room_id='dining')]+[dict(entity_id=i,role='dining_chair',room_id='dining',front_target_entity_id='table') for i in self.ids]
  self.original=dict(entities=copy.deepcopy(entities),furniture=[dict(entity_id=e['entity_id'],candidate_asset_ids=[]) for e in entities])
  self.selected=dict(entities=copy.deepcopy(entities),furniture=[dict(entity_id=e['entity_id'],candidate_asset_ids=['old_'+e['entity_id']],candidate_record_ids=['record_'+e['entity_id']]) for e in entities])
  self.failed=dict(room_id='dining',passed=False,budget_exhausted=False,nodes=10,backtracks=10,rejections={'furniture_collision':10},last_conflict=dict(entity_id='seat_c',other='seat_b'),conflict_evidence=[dict(reason='furniture_collision',entity_ids=['seat_c','seat_b'],entity_id='seat_c',count=10)])
  self.report=dict(status='infeasible_on_declared_pose_grid',passed=False,rooms=[self.failed],completed_room_assignments={})
  self.domains={e['entity_id']:['old_'+e['entity_id'],'new_'+e['entity_id']] for e in entities}
 def evidence(self):return lr._dining_group_failure(self.original,self.selected,self.report,self.failed)
 def history(self):return [dict(preparation_attempts=[dict(status='prepared',changed_entity_id=eid)],recovery_plan=dict(status='retry_same_style_function_pool',changed_entity_id=eid,failed_room_id='dining',dining_group_failure=self.evidence())) for eid in self.ids]
 def plan(self,policy='stable_group_v1',history=None):
  with patch.dict(os.environ,{'RHG_LAYOUT_RECOVERY_POLICY':policy}):return lr.plan_recovery(self.original,self.selected,self.report,self.domains,{},history=self.history() if history is None else history)
 def test_complete_group_round_changes_table_only(self):
  p=self.plan();self.assertEqual(p['changed_entity_id'],'table');self.assertEqual(set(p['required_entity_ids']),set(self.domains));self.assertFalse(p['inventory_reduction_allowed']);self.assertIn('stable_group_retry_reason',p)
 def test_default_remains_conflict_weighted(self):
  p=self.plan('conflict_weighted');self.assertNotEqual(p['changed_entity_id'],'table');self.assertNotIn('dining_group_failure',p)
 def test_no_history_changes_no_action(self):
  new=self.plan(history=[]);old=self.plan('conflict_weighted',history=[]);new.pop('dining_group_failure');self.assertEqual(new,old)
 def test_partial_round_does_not_activate(self):self.assertNotIn('stable_group_retry_reason',self.plan(history=self.history()[:-1]))
 def test_missing_proof_does_not_activate(self):
  history=self.history();history[1]['recovery_plan'].pop('dining_group_failure');self.assertNotIn('stable_group_retry_reason',self.plan(history=history))
 def test_current_unplanned_row_allowed(self):self.assertEqual(self.plan(history=self.history()+[{'case':'current'}])['changed_entity_id'],'table')
 def test_table_changed_before_does_not_activate(self):
  history=[dict(recovery_plan=dict(changed_entity_id='table',failed_room_id='dining'))]+self.history();self.assertNotIn('stable_group_retry_reason',self.plan(history=history))
 def test_changed_table_context_does_not_activate(self):
  history=self.history();self.selected['furniture'][0]['candidate_asset_ids']=['different'];self.assertNotIn('stable_group_retry_reason',self.plan(history=history))
 def test_changed_table_record_does_not_activate(self):
  history=self.history();self.selected['furniture'][0]['candidate_record_ids']=['changed_record'];self.assertNotIn('stable_group_retry_reason',self.plan(history=history))
 def test_preparation_failure_does_not_count_as_replacement(self):
  history=self.history();history[1]['preparation_attempts'][-1]['status']='replacement_pool_exhausted';self.assertNotIn('stable_group_retry_reason',self.plan(history=history))
 def test_missing_preparation_receipt_does_not_count(self):
  history=self.history();history[1].pop('preparation_attempts');self.assertNotIn('stable_group_retry_reason',self.plan(history=history))
 def test_prepared_other_actor_does_not_count(self):
  history=self.history();history[1]['preparation_attempts'][-1]['changed_entity_id']='table';self.assertNotIn('stable_group_retry_reason',self.plan(history=history))
 def test_corrupt_receipt_does_not_activate(self):
  history=self.history();history[-1]['recovery_plan']['dining_group_failure']['schema']='bad';self.assertNotIn('stable_group_retry_reason',self.plan(history=history))
 def test_intervening_failure_breaks_chain(self):
  history=self.history();history.insert(2,dict(recovery_plan=dict(status='retry_same_style_function_pool',changed_entity_id='seat_a',failed_room_id='dining')));self.assertNotIn('stable_group_retry_reason',self.plan(history=history))
 def test_asset_pin_refused(self):
  self.original['furniture'][0]['asset_id']='old_table';self.assertIsNone(self.evidence())
 def test_singleton_asset_allowlist_refused(self):
  self.original['furniture'][0]['candidate_asset_ids']=['old_table'];self.assertIsNone(self.evidence())
 def test_record_pin_refused(self):
  self.original['furniture'][0]['candidate_record_ids']=['record_table'];self.assertIsNone(self.evidence())
 def test_fixed_table_pose_refused(self):
  self.original['search_constraints']={'fixed_entities':[{'entity_id':'table'}]};self.assertIsNone(self.evidence())
 def test_other_room_does_not_activate(self):
  self.failed['room_id']='living'
  for req in [self.original,self.selected]:
   for e in req['entities']:e['room_id']='living'
  self.assertIsNone(self.evidence())
 def test_structural_mixed_failure_refused(self):
  self.failed['conflict_evidence'].append(dict(reason='door_frame_clearance',entity_ids=['seat_a'],count=1));self.assertIsNone(self.evidence())
 def test_single_symmetry_reason_not_enough(self):
  self.failed['conflict_evidence'][0]['reason']='chair_symmetry';self.assertIsNone(self.evidence())
 def test_budget_failure_not_eligible(self):
  self.failed['budget_exhausted']=True;self.report['status']='search_budget_exhausted';self.assertIsNone(self.evidence())
 def test_structural_rejection_missing_from_evidence_refused(self):
  self.failed['rejections']['door_frame_clearance']=1;self.assertIsNone(self.evidence())
 def test_missing_rejection_summary_refused(self):
  self.failed.pop('rejections');self.assertIsNone(self.evidence())
 def test_invalid_rejection_count_refused(self):
  self.failed['rejections']['furniture_collision']=True;self.assertIsNone(self.evidence())
 def test_wrong_parent_refused(self):
  self.selected['entities'][2]['front_target_entity_id']='other';self.assertIsNone(self.evidence())
 def test_inventory_changed_refused(self):
  self.selected['entities'].pop();self.assertIsNone(self.evidence())
 def test_nonpositive_count_refused(self):
  self.failed['conflict_evidence'][0]['count']=0;self.assertIsNone(self.evidence())
 def test_table_exhausted_still_no_inventory_drop(self):
  self.domains['table']=['old_table'];p=self.plan();self.assertNotEqual(p['changed_entity_id'],'table');self.assertFalse(p['inventory_reduction_allowed'])
 def test_budget_omission_path_preserved(self):
  self.failed['budget_exhausted']=True;self.report['status']='search_budget_exhausted'
  with patch('layout_recovery_evidence.optional_omission',return_value=('decor',['decor'])) as omitted:
   p=self.plan();self.assertEqual(p['status'],'retry_with_recorded_layout_gap');self.assertEqual(p['omission_basis'],'repeated_search_budget_exhaustion');self.assertTrue(omitted.call_args.kwargs['allow_budget_exhausted'])
if __name__=='__main__':unittest.main(verbosity=2)
