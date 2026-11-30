import copy
import unittest
from acceptance_layers import evaluate_evidence
from furnishing_fulfillment import project_available_furnishing
from furnishing_resolution import resolution_ledger

def evidence():
    return dict(door_degradation=dict(passed=True,all_original_doors_installed=True,door_degradations=[],lost_capabilities=[]),generation=dict(geometry_passed=True,geometry_current=True,full_geometry_complete=True,
        full_geometry_passed=True,output_contract_passed=True,inputs_unchanged=True,
        skipped_geometry_checks=[],geometry_acceptance_scope=dict(excluded_contact_entity_ids=[],excluded_support_pending_fields=[])),
        geometry=dict(complete=True,geometry_passed=True,full_geometry_complete=True,full_geometry_passed=True,inputs_unchanged=True,skipped_checks=[],full_pending_fields=[]),
        structure=dict(passed=True,failures=[],structural_mesh_count=4,opening_geometry=dict(passed=True)),
        metric=dict(passed=True,failures=[]),
        connectivity=dict(evaluated=True,saved_shell_used=True,radius_m=.175,entrance_found=True,entrance_ok=True,
            unreachable_rooms=[],unreachable_doors=[],reachable_room_fraction=1.,inventory_complete=True),
        validation=dict(passed=False,render_returncode=0,native_render_completed=True,native_source_unchanged=True,inputs_and_implementation_unchanged=True),
        render_receipt=dict(render_completed=True,source_unchanged=True),
        visibility=dict(passed=False),
        inventory=dict(passed=True,all_targets_fulfilled=False,unfilled={'automatic_mirror':{'reason':'attachment_parent_ambiguous'}}),
        conventions=dict(passed=False,findings=[dict(rule='wardrobe_front_clear',severity='fail')]),
        bindings={k:True for k in ['geometry','structure','connectivity','render','inventory','conventions']})

class AcceptanceLayersTests(unittest.TestCase):
    def test_noncritical_omission_and_visibility_do_not_forge_strict_pass(self):
        b=evidence();before=copy.deepcopy(b);r=evaluate_evidence(b)
        self.assertTrue(r['basic_success']);self.assertFalse(r['strict_quality']['passed'])
        self.assertFalse(r['strict_quality']['native_strict_passed']);self.assertEqual(b,before)
    def test_any_evidence_stage_error_blocks_basic(self):
        b=evidence();b['evidence_errors']=[{'stage':'future','error':'unverified'}]
        self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_verified_door_omission_is_basic_but_not_complete_quality(self):
        b=evidence();b['door_degradation'].update(all_original_doors_installed=False,door_degradations=[{'door_id':'d'}],lost_capabilities=['door_closure'])
        b['validation']['passed']=True;b['visibility']['passed']=True;b['conventions']=dict(passed=True,findings=[]);b['inventory']['all_targets_fulfilled']=True
        r=evaluate_evidence(b);self.assertTrue(r['basic_success']);self.assertFalse(r['strict_quality']['passed']);self.assertEqual(r['lost_capabilities'],['door_closure'])
    def test_door_degradation_requires_native_saved_reread(self):
        b=evidence();b['door_degradation']['passed']=False
        self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_missing_any_artifact_binding_fails_closed(self):
        for k in evidence()['bindings']:
            with self.subTest(k=k):
                b=evidence();del b['bindings'][k];self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_geometry_pending_or_skipped_rejected(self):
        for key,value in [('full_geometry_passed',False),('geometry_current',False),('skipped_geometry_checks',['sink'])]:
            b=evidence();b['generation'][key]=value;self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_saved_reread_failure_rejected(self):
        b=evidence();b['structure']['opening_geometry']['passed']=False
        self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_structural_meshes_required(self):
        b=evidence();b['structure']['structural_mesh_count']=0;self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_no_entrance_is_not_vacuous_pass(self):
        b=evidence();b['connectivity']['entrance_found']=False;self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_required_room_blocked_even_if_visibility_passes(self):
        b=evidence();b['visibility']['passed']=True;b['connectivity']['unreachable_rooms']=['bedroom']
        self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_required_door_blocked_rejected(self):
        b=evidence();b['connectivity']['unreachable_doors']=['d1'];self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_approximate_plan_fallback_rejected(self):
        b=evidence();b['connectivity']['saved_shell_used']=False;self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_render_timeout_not_visibility_only_failure(self):
        b=evidence();b['validation']['render_returncode']=124;self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_changed_render_source_rejected(self):
        b=evidence();b['render_receipt']['source_unchanged']=False;self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_required_inventory_loss_rejected(self):
        b=evidence();b['inventory']['passed']=False;self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_unknown_rule_never_silently_softened(self):
        b=evidence();b['conventions']['findings']=[dict(rule='new_unreviewed_rule',severity='warn')]
        r=evaluate_evidence(b);self.assertFalse(r['basic_success']);self.assertEqual(r['gates']['known_hard_layout']['status'],'not_evaluated')
    def test_missing_core_room_function_not_optional(self):
        b=evidence();b['conventions']['findings']=[dict(rule='bathroom_completeness',severity='fail',measured={'missing':'toilet'})]
        self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_conflicting_native_strict_fields_cannot_pass(self):
        b=evidence();b['validation']['passed']=True;b['inventory']['all_targets_fulfilled']=True
        self.assertFalse(evaluate_evidence(b)['strict_quality']['passed'])
    def test_native_hard_layout_failure_rejected(self):
        b=evidence();b['conventions']['findings']=[dict(rule='door_swing_clear',severity='fail')]
        self.assertFalse(evaluate_evidence(b)['basic_success'])
    def test_full_strict_success_requires_all_original_targets(self):
        b=evidence();b['validation']['passed']=True;b['visibility']['passed']=True;b['conventions']=dict(passed=True,findings=[])
        self.assertFalse(evaluate_evidence(b)['strict_quality']['passed'])
        b['inventory']['all_targets_fulfilled']=True
        self.assertTrue(evaluate_evidence(b)['strict_quality']['passed'])

class ResolutionTests(unittest.TestCase):
    def fixture(self):
        original=dict(entities=[dict(entity_id=x,room_id='living',role='lamp',category='lamp',requirements={'best_effort_furnishing':True}) for x in ['a','b']],
            furniture=[dict(entity_id=x) for x in ['a','b']],relations=[])
        qualified=copy.deepcopy(original);qualified['furniture'][0]['candidate_record_ids']=['r1','r2']
        qualified['furniture'][1]['candidate_record_ids']=[]
        return original,qualified
    def test_resolution_is_reproducible_and_never_claims_selection(self):
        original,q=self.fixture();frozen=copy.deepcopy(original)
        req,spec,ledger=project_available_furnishing(q,dict(entities=original['entities']),original=original,stop_reason='no_untried_qualified_metadata_candidates')
        result=ledger['resolution'];self.assertEqual(original,frozen)
        self.assertEqual(result,resolution_ledger(original,q,ledger))
        self.assertEqual(result['additional_preparation_budget'],0)
        self.assertEqual(result['entities'][0]['qualified_candidate_record_ids'],['r1','r2'])
        self.assertIsNone(result['entities'][0]['saved_selected_asset'])
        self.assertEqual(result['entities'][1]['outcome'],'omitted_with_reason')
        self.assertEqual([e['entity_id'] for e in req['entities']],['a'])
    def test_original_input_mismatch_rejected(self):
        o,q=self.fixture();_,_,l=project_available_furnishing(q,dict(entities=o['entities']),original=o)
        o['entities'][0]['role']='table'
        with self.assertRaisesRegex(ValueError,'original request'):resolution_ledger(o,q,l)
    def test_protected_missing_item_cannot_be_recorded_as_optional(self):
        o,q=self.fixture();o['entities'][1]['requirements']['required']=True
        with self.assertRaisesRegex(ValueError,'Explicit'):project_available_furnishing(q,dict(entities=o['entities']),original=o)
    def test_partition_cannot_hide_missing_entity(self):
        o,q=self.fixture();_,_,l=project_available_furnishing(q,dict(entities=o['entities']),original=o)
        l['omissions']={}
        with self.assertRaisesRegex(ValueError,'partitioned'):resolution_ledger(o,q,l)

if __name__=='__main__':unittest.main()
