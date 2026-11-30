"""Explicit internal open-connection fallback must fail closed on bad evidence."""
import copy
import os
from pathlib import Path
import sys
import unittest
from unittest import mock
A=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0,str(A))
import door_leaf_fallback as f

class DoorLeafFallbackTests(unittest.TestCase):
 def fixture(self):
  door=dict(door_id='d',room_ids=['a','b'],wall_orientation='V',door_interval_m=[1,2],wall_line_m=3)
  plan=dict(rooms=[dict(room_id='a',room_type='dining_room'),dict(room_id='b',room_type='bathroom')],doors=[door])
  evidence=dict(selected_index=None,candidates=[dict(hinge_side=side,opened_axis=[sign,0,0],passed=False,
      first_collision=dict(status='collision')) for side in ('low','high') for sign in (-1,1)])
  row=dict(door_id='d',room_ids=['a','b'],reason='four_generated_hinge_orientations_collide',
      disposition='open_internal_connection_without_leaf',installation_failure=evidence,
      original_door_record_sha256=f.signature(door),topology_and_opening_dimensions_unchanged=True,
      preserved_non_door_sha256_before='a'*64,preserved_non_door_sha256_after='a'*64,
      opening_readback=dict(passed=True,depth_slices=[dict(has_wall_jambs=True)]),
      lost_capabilities=['door_closure','door_privacy','door_actuation'])
  return plan,door,row,f.make_receipt(plan,[row],'open_internal_v1')
 def test_default_strict_and_invalid_policy(self):
  with mock.patch.dict(os.environ,{},clear=True):self.assertEqual(f.policy(),'strict')
  with self.assertRaises(ValueError):f.policy('ignore_collision')
 def test_internal_bath_is_explicit_degradation_without_topology_mutation(self):
  plan,door,row,receipt=self.fixture();before=copy.deepcopy(plan)
  self.assertTrue(f.omission_allowed(plan,door));self.assertEqual(f.retained_doors(plan,receipt),[])
  self.assertEqual(plan,before);self.assertTrue(receipt['degraded'])
 def test_actual_room_type_blocks_balcony_when_door_omits_types(self):
  plan,door,_,_=self.fixture();plan['rooms'][1]['room_type']='balcony'
  self.assertFalse(f.omission_allowed(plan,door))
 def test_unknown_actual_room_type_is_not_authorization(self):
  plan,door,_,_=self.fixture();plan['rooms'][1].pop('room_type')
  self.assertFalse(f.omission_allowed(plan,door))
 def test_exterior_and_required_leaf_not_degraded(self):
  for key in ['exterior','leaf_required','door_leaf_required','privacy_required','security_required','fire_rated']:
   plan,door,_,_=self.fixture();door[key]=True
   self.assertFalse(f.omission_allowed(plan,door),key)
  plan,door,_,_=self.fixture();door['allow_leaf_omission']=False
  self.assertFalse(f.omission_allowed(plan,door))
 def test_four_unknown_or_incomplete_candidates_rejected(self):
  _,_,row,_=self.fixture();e=row['installation_failure']
  self.assertTrue(f.proven_failure(e))
  e['candidates'][0]['first_collision']['status']='unknown';self.assertFalse(f.proven_failure(e))
  e['candidates'].pop();self.assertFalse(f.proven_failure(e))
 def test_invalid_orientation_grid_rejected(self):
  _,_,row,_=self.fixture();e=row['installation_failure']
  e['candidates'][0]['hinge_side']='invented';self.assertFalse(f.proven_failure(e))
  _,_,row,_=self.fixture();row['installation_failure']['candidates'][0]['opened_axis']=[2,0,0]
  self.assertFalse(f.proven_failure(row['installation_failure']))
 def test_missing_both_preservation_hashes_rejected(self):
  plan,_,_,receipt=self.fixture()
  row=receipt['omitted_doors'][0];row.pop('preserved_non_door_sha256_before');row.pop('preserved_non_door_sha256_after')
  with self.assertRaises(ValueError):f.retained_doors(plan,receipt)
 def test_invalid_or_different_preservation_hashes_rejected(self):
  for value in [None,'',True,'g'*64,'a'*63,'b'*64]:
   plan,_,_,receipt=self.fixture();receipt['omitted_doors'][0]['preserved_non_door_sha256_after']=value
   with self.assertRaises(ValueError):f.retained_doors(plan,receipt)
 def test_opening_requires_measured_success_and_wall_jambs(self):
  for opening in [{},{'passed':False,'depth_slices':[{'has_wall_jambs':True}]},
                  {'passed':True,'depth_slices':[]},{'passed':True,'depth_slices':[{'has_wall_jambs':False}]}]:
   plan,_,_,receipt=self.fixture();receipt['omitted_doors'][0]['opening_readback']=opening
   with self.assertRaises(ValueError):f.retained_doors(plan,receipt)
 def test_reason_disposition_room_ids_are_checked(self):
  for key,value in [('reason','skip'),('disposition','installed'),('room_ids',['a','other'])]:
   plan,_,_,receipt=self.fixture();receipt['omitted_doors'][0][key]=value
   with self.assertRaises(ValueError):f.retained_doors(plan,receipt)
 def test_changed_plan_or_denominator_rejected(self):
  plan,_,_,receipt=self.fixture();plan['doors'][0]['wall_line_m']=4
  with self.assertRaises(ValueError):f.retained_doors(plan,receipt)
  plan,_,_,receipt=self.fixture();receipt['retained_door_ids']=['d']
  with self.assertRaises(ValueError):f.retained_doors(plan,receipt)
 def test_missing_policy_cannot_inherit_environment_permission(self):
  plan,_,_,receipt=self.fixture();receipt.pop('policy')
  with mock.patch.dict(os.environ,RHG_DOOR_LEAF_FALLBACK_POLICY='open_internal_v1'):
   with self.assertRaises(ValueError):f.retained_doors(plan,receipt)
 def test_stage_proofs_may_differ_but_decision_identity_must_match(self):
  _,_,_,receipt=self.fixture();other=copy.deepcopy(receipt)
  other['omitted_doors'][0]['preserved_non_door_sha256_before']='b'*64
  other['omitted_doors'][0]['preserved_non_door_sha256_after']='b'*64
  self.assertEqual(f.decision_identity(receipt),f.decision_identity(other))
  other['omitted_doors'][0]['lost_capabilities']=[]
  self.assertNotEqual(f.decision_identity(receipt),f.decision_identity(other))
if __name__=='__main__':unittest.main(verbosity=2)
