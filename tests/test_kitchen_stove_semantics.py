"""Regression for source functions overridden by a catalog cooktop label."""
import sys,unittest
from pathlib import Path
ROOT=(Path(__file__).resolve().parents[1] / 'src')
sys.path.insert(0,str(ROOT/'engine/source/scripts/internal/scene_generation/real_assets'))
import semantic_eligibility as semantics
from bind_fixed_layout import semantic_match,source_semantic_match

def candidate(source_class, name=''):
 return dict(asset_id='source:a',category='cooktop',normalized_category='cooktop',catalog_schema='rhg.unified_asset_catalog.v1',catalog_roles=['cooktop'],source_semantic_evidence=dict(asset_id='source:a',authored_source=dict(wordnet_synset=source_class,source_name=name)))

class CookingSourceTests(unittest.TestCase):
 def test_dishwasher_rejected_despite_catalog_cooktop(self):
  c=candidate('dishwasher.n.01','Integrated dishwasher')
  self.assertEqual(semantics.cooktop_source_reason(c),'semantic_source_class_conflicts_with_cooktop')
  self.assertFalse(semantic_match('cooktop',c))
  self.assertFalse(source_semantic_match('cooktop',c))
 def test_oven_only_and_microwave_cannot_supply_surface_cooking(self):
  for source in ['oven.n.01','microwave.n.02','kitchen_cabinet.n.02']:
   with self.subTest(source=source): self.assertIsNotNone(semantics.cooktop_source_reason(candidate(source)))
 def test_combined_range_remains_eligible(self):
  c=candidate('stove.n.01,oven.n.01','Range oven')
  self.assertIsNone(semantics.cooktop_source_reason(c));self.assertTrue(semantic_match('cooktop',c))
 def test_hob_and_native_unknown_cooktop_remain_eligible(self):
  self.assertIsNone(semantics.cooktop_source_reason(candidate('stove.n.01','Gas hob')))
  self.assertIsNone(semantics.cooktop_source_reason({'category':'cooktop'}))
 def test_oven_and_dishwasher_source_names_override_stale_label(self):
  for name in ['Built in single oven','Microwave oven','Integrated dishwasher','Cooker hood']:
   with self.subTest(name=name): self.assertIsNotNone(semantics.cooktop_source_reason(candidate('',name)))
 def test_identity_mismatch_does_not_authorize_cooking(self):
  c=candidate('stove.n.01');c['source_semantic_evidence']['asset_id']='different'
  self.assertEqual(semantics.cooktop_source_reason(c),'semantic_source_identity_mismatch')
 def test_early_slot_category_is_checked_without_binding_metadata(self):
  self.assertIsNotNone(semantics.candidate_suitability({'role':'oven','category':'cooktop'},candidate('dishwasher.n.01'),{}))
 def test_final_entity_gate_uses_binding_key(self):
  self.assertIsNotNone(semantics.candidate_suitability({'role':'oven','binding_semantic_key':'cooktop'},candidate('dishwasher.n.01'),{}))

if __name__=='__main__':unittest.main()
