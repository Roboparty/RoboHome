"""Floor fallback scheduling and evidence-bound bookcase taxonomy."""
import copy,sys
from pathlib import Path
import unittest
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from visibility_plan import build_visibility_plan,audit_visibility
from room_program import compile_room_program,evaluate_room_program,_binding_transition_fields
from test_wholehouse_policy_bridge import inputs,receipt
from test_fusion_semantics import transition_scene,codes


def two_room_visibility():
 manifest,_=inputs()
 manifest['floor_plan']['rooms'].append(dict(room_id='kitchen',room_type='kitchen',bounds_m=[5,0,9,4]))
 manifest['entities'].append(dict(entity_id='fridge',room_id='kitchen',role='refrigerator',center_xy_m=[8.,2.],dimensions_m=[.7,.7,1.8],base_z_m=0.,yaw_deg=0.))
 plan=build_visibility_plan(manifest)
 evidence=receipt(plan)
 for view in evidence['views']:
  view['room_pixels']={r:(0 if r=='living' else 12) for r in view['camera']['room_ids']}
  if 'fridge' in view['target_pixels']:view['target_pixels']['fridge']=0
 return plan,evidence


def bookcase_transition():
 baseline,request,output=transition_scene()
 slot=baseline['entities'][0]
 slot.update(role='cabinet',category='bookcase',procedural_kind='bookcase')
 definition={k:copy.deepcopy(v) for k,v in slot.items() if k not in ('asset_id','dimensions_m','base_z_m')}
 request['entities']=[definition]
 bound=output['entities'][0]
 bound.update(role='cabinet',category='shelf',binding_semantic_key='bookcase',layout_slot_id='cabinet',canonical_transform=[1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.])
 bound['source_semantic_evidence']=dict(schema='rhg.source_semantic_evidence.v1',asset_id=bound['asset_id'],source_sha256=bound['asset_sha256'],runtime_sha256=bound['runtime_sha256'],canonical_transform=copy.deepcopy(bound['canonical_transform']),evidence_verification='current_bytes_verified',semantic_role=dict(catalog_roles=['bookcase'],authored_wordnet_category='bookcase',contextual_category='shelf'),authored_source=dict(source_category='bookcase',wordnet_synset='bookcase.n.01'))
 return baseline,request,output

class FloorFallbackTests(unittest.TestCase):
 def test_missing_floor_keeps_target_fallback_eligible_while_other_room_target_is_missing(self):
  plan,evidence=two_room_visibility();before=copy.deepcopy((plan,evidence))
  audit=audit_visibility(plan,evidence)
  self.assertEqual(audit['target_coverage']['table'],'sufficient')
  self.assertEqual(audit['uncovered_room_ids'],['living'])
  self.assertIn('target_table_1',audit['alternative_camera_ids'])
  self.assertIn('target_fridge_1',audit['alternative_camera_ids'])
  self.assertEqual((plan,evidence),before)
 def test_measured_floor_threshold_and_seen_cameras_stop_unneeded_fallbacks(self):
  plan,evidence=two_room_visibility()
  camera=next(c for c in plan['cameras'] if c['camera_id']=='target_table_1')
  view=copy.deepcopy(evidence['views'][0]);view.update(camera_id=camera['camera_id'],camera=copy.deepcopy(camera),target_pixels={'table':12},room_pixels={'living':7})
  evidence['views'].append(view)
  audit=audit_visibility(plan,evidence)
  self.assertNotIn('target_table_1',audit['alternative_camera_ids'])
  self.assertIn('target_table_2',audit['alternative_camera_ids'])
  view['room_pixels']['living']=8
  audit=audit_visibility(plan,evidence)
  self.assertEqual(audit['min_room_pixels'],8)
  self.assertNotIn('target_table_2',audit['alternative_camera_ids'])
  self.assertIn('target_fridge_1',audit['alternative_camera_ids'])
 def test_sufficient_unrelated_room_is_not_selected_for_missing_entities_elsewhere(self):
  plan,evidence=two_room_visibility()
  for view in evidence['views']:
   view['room_pixels']={r:12 for r in view['camera']['room_ids']}
  audit=audit_visibility(plan,evidence)
  self.assertNotIn('target_table_1',audit['alternative_camera_ids'])
  self.assertIn('target_fridge_1',audit['alternative_camera_ids'])

class QualifiedBookcaseTaxonomyTests(unittest.TestCase):
 def test_source_bound_shelf_preserves_authored_bookcase_semantics(self):
  baseline,request,output=bookcase_transition();before=copy.deepcopy((baseline,request,output))
  report=evaluate_room_program(output,compile_room_program(baseline,request))
  self.assertNotIn('entity_semantics_changed',codes(report))
  self.assertEqual((baseline,request,output),before)
  # It must also compile an existing bound scene against its original request.
  self.assertEqual(compile_room_program(output,request)['baseline_manifest'],output)
 def test_bookcase_alias_requires_original_kind_typed_binding_and_exact_positive_source(self):
  mutations=[
   lambda b,o:o['entities'][0].pop('binding_semantic_key'),
   lambda b,o:o['entities'][0].update(binding_semantic_key='cabinet'),
   lambda b,o:b['entities'][0].update(procedural_kind='cabinet'),
   lambda b,o:o['entities'][0].update(role='bookcase'),
   lambda b,o:o['entities'][0].update(category='cabinet'),
   lambda b,o:o['entities'][0].pop('source_semantic_evidence'),
   lambda b,o:o['entities'][0]['source_semantic_evidence'].update(asset_id='unrelated'),
   lambda b,o:o['entities'][0]['source_semantic_evidence'].update(source_sha256='b'*64),
   lambda b,o:o['entities'][0]['source_semantic_evidence'].update(runtime_sha256='b'*64),
   lambda b,o:o['entities'][0]['source_semantic_evidence'].update(canonical_transform=[0.]*16),
   lambda b,o:o['entities'][0]['source_semantic_evidence'].update(schema='annotation'),
   lambda b,o:o['entities'][0]['source_semantic_evidence'].update(evidence_verification='unknown'),
   lambda b,o:o['entities'][0]['source_semantic_evidence'].update(semantic_role={},authored_source={}),
   lambda b,o:o['entities'][0]['source_semantic_evidence']['semantic_role'].update(catalog_roles=['wardrobe']),
   lambda b,o:o['entities'][0]['source_semantic_evidence']['authored_source'].update(source_category='wardrobe'),
   lambda b,o:o['fixed_layout_real_asset_binding'].update(final_binding_passed=False),
   lambda b,o:o['entities'][0].update(dimensions_m=[.1,.1,.1]),
  ]
  for i,mutation in enumerate(mutations):
   baseline,request,output=bookcase_transition();mutation(baseline,output)
   with self.subTest(case=i):
    self.assertEqual(_binding_transition_fields(baseline['entities'][0],output['entities'][0],output),())
if __name__=='__main__':unittest.main()
