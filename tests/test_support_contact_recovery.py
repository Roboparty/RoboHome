"""Bound saved support failures replace candidates without relaxing geometry."""
import copy
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import layout_recovery as lr
import support_contact_recovery as sc
import test_collision_recovery as collision
import test_support_collision_omission as saved_fixture


DIAGNOSTICS = [dict(code='support_footprint_outside_region', entity_ids=['tv'],
                    support_entity_id='console', unsupported_area_m2=0.00015560314488105069),
               dict(code='support_contact_invalid', entity_ids=['tv'], support_entity_id='console')]


class SupportContactRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        # Persist the same canonical identity that the evidence loader verifies.
        self.root = Path(self.tmp.name).resolve()
        self.original, self.selected = collision.request_pair()
        collision.write_case(self.root, self.selected, self.original)

    def output(self, case=None, selected=None):
        case = Path(case or self.root)
        selected = selected or self.selected
        saved_fixture.SupportCollisionOmissionTests.output(self, case, selected)
        self.edit_audit(case/'execution', lambda a: a.update(diagnostics=copy.deepcopy(DIAGNOSTICS)))
        return case/'execution'

    def edit_audit(self, output, fn):
        a = Path(output)/'chain/round_01/attempt_01'
        path = a/'geometry/solid_audit.json'
        value = lr.read(path); fn(value); lr.save(path, value)
        result = lr.read(a/'geometry/result.json')
        result['diagnostics'] = value['diagnostics']
        result['input_sha256'][str(path)] = lr.sha(path)
        lr.save(a/'geometry/result.json', result)

    def edit(self, path, fn):
        value = lr.read(path); fn(value); lr.save(path, value)

    def test_complete_bound_failure_is_detected_with_original_diagnostics(self):
        feedback = sc.find_support_contact_failure(self.output())
        self.assertEqual(feedback['kind'], sc.SUPPORT_CONTACT_BASIS)
        self.assertEqual(feedback['pairs'], [['tv', 'console']])
        self.assertEqual(feedback['diagnostics'], DIAGNOSTICS)
        self.assertEqual(len(feedback['evidence_files']), 8)
        sc.verify_support_contact_feedback(feedback, self.selected)
        self.assertIsNone(lr.find_collision_failure(feedback['output']))

    def test_no_audit_does_not_authorize_recovery(self):
        self.assertIsNone(sc.find_support_contact_failure(self.root/'missing'))

    def test_incomplete_unknown_and_mixed_failures_are_not_recovered(self):
        output = self.output()
        a = output/'chain/round_01/attempt_01/geometry/solid_audit.json'
        original = lr.read(a)
        for change in [dict(complete=False), dict(geometry_passed=None), dict(geometry_passed=True),
                       dict(full_geometry_complete=False), dict(full_geometry_passed=None),
                       dict(pending_fields=['unmeasured']), dict(full_pending_fields=['unmeasured']),
                       dict(skipped_pending_fields=['unmeasured']), dict(diagnostics=[]),
                       dict(diagnostics=DIAGNOSTICS+[dict(code='collision', entity_ids=['tv','console'])])]:
            with self.subTest(change=change):
                lr.save(a, dict(original, **change))
                self.assertIsNone(sc.find_support_contact_failure(output))

    def test_malformed_pair_and_numeric_area_are_not_recovered(self):
        output = self.output()
        for change in [dict(entity_ids=[]), dict(entity_ids=['tv','console']),
                       dict(entity_ids=['console']), dict(support_entity_id=''),
                       dict(support_entity_id='ghost'), dict(support_entity_id='sofa'),
                       dict(unsupported_area_m2=0), dict(unsupported_area_m2=-1),
                       dict(unsupported_area_m2=True)]:
            with self.subTest(change=change):
                self.edit_audit(output, lambda a: a.update(diagnostics=[dict(DIAGNOSTICS[0], **change)]))
                self.assertIsNone(sc.find_support_contact_failure(output))

    def test_nonfinite_area_in_malformed_json_is_rejected(self):
        output=self.output(); path=output/'chain/round_01/attempt_01/geometry/solid_audit.json'
        original=lr.read(path)
        for value in (math.inf, math.nan):
            audit=copy.deepcopy(original);audit['diagnostics'][0]['unsupported_area_m2']=value
            path.write_text(json.dumps(audit))
            self.assertIsNone(sc.find_support_contact_failure(output))

    def test_clean_contact_invalid_without_area_is_a_valid_explicit_diagnostic(self):
        output = self.output()
        self.edit_audit(output, lambda a: a.update(diagnostics=[DIAGNOSTICS[1]]))
        self.assertIsNotNone(sc.find_support_contact_failure(output))

    def test_infrastructure_failure_never_becomes_candidate_failure(self):
        output = self.output(); path = output/'chain/round_01/result.json'
        original = lr.read(path)
        for change in [dict(exit_code=1), dict(timed_out=True), dict(cleanup_passed=False)]:
            with self.subTest(change=change):
                lr.save(path, dict(original, command=dict(original['command'], **change)))
                with self.assertRaises(ValueError): sc.find_support_contact_failure(output)

    def test_missing_or_mismatched_worker_receipt_is_rejected(self):
        output = self.output(); path = output/'chain/round_01/attempt_01/geometry/solid_audit_receipt.json'
        original = lr.read(path)
        for change in [dict(worker_identity_verified=False), dict(worker_identity={'sha256':'different'}),
                       dict(expected_worker_identity={}), dict(exit_code=1), dict(timed_out=True),
                       dict(cleanup_passed=False), dict(cleanup=dict(complete=False))]:
            with self.subTest(change=change):
                lr.save(path, dict(original, **change))
                with self.assertRaises(ValueError): sc.find_support_contact_failure(output)

    def test_changed_saved_scene_or_manifest_is_rejected(self):
        output = self.output(); scene = output/'chain/round_01/attempt_01/generated/scene'
        for name in ('scene.blend', 'composition_manifest.runtime.json'):
            with self.subTest(name=name):
                p=scene/name; old=p.read_bytes(); p.write_bytes(old+b'changed')
                with self.assertRaises(ValueError): sc.find_support_contact_failure(output)
                p.write_bytes(old)

    def test_layout_report_must_be_feasible_and_bound(self):
        output = self.output(); path = output/'chain/round_01/attempt_01/generated/scene/joint_search_report.json'
        original = lr.read(path)
        for change in [dict(passed=False),dict(status='search_budget_exhausted'),dict(request_sha256='changed')]:
            with self.subTest(change=change):
                lr.save(path, dict(original, **change))
                with self.assertRaises(ValueError): sc.find_support_contact_failure(output)

    def test_feedback_and_selected_request_are_rechecked_before_prepare(self):
        feedback = sc.find_support_contact_failure(self.output())
        changed=copy.deepcopy(feedback);changed['pairs']=[['tv','sofa']]
        with self.assertRaises(ValueError): sc.verify_support_contact_feedback(changed,self.selected)
        selected=copy.deepcopy(self.selected); selected['furniture'][0]['candidate_asset_ids']=['tampered']
        with self.assertRaises(ValueError): sc.verify_support_contact_feedback(feedback,selected)

    def plan(self, selected=None, history=(), unavailable=(), original=None):
        feedback = sc.find_support_contact_failure(self.root/'execution')
        return lr.plan_collision_recovery(original or self.original, selected or self.selected,
            feedback, collision.DOMAINS, {}, history=history, unavailable=unavailable)

    def test_child_first_then_support_after_two_distinct_children_no_omission(self):
        self.output(); first=self.plan()
        self.assertEqual(first['changed_entity_id'],'tv')
        self.assertEqual(first['native_failure_status'],sc.SUPPORT_CONTACT_BASIS)
        self.assertNotIn('collision_contexts',first)
        selected=copy.deepcopy(self.selected)
        rule=next(r for r in selected['furniture'] if r['entity_id']=='tv')
        rule.update(candidate_asset_ids=['tv_b'],candidate_record_ids=['tv_b_ref'])
        second=self.plan(selected,history=[dict(recovery_plan=first)])
        self.assertEqual(second['changed_entity_id'],'console')
        self.assertFalse(second['inventory_reduction_allowed'])
        self.assertEqual(second['required_entity_ids'],sorted(collision.DOMAINS))
        self.assertNotIn('layout_omitted_entity_ids',second)
        self.assertEqual({r['entity_id'] for r in second['fixed_entities']},{'counter'})

    def test_support_history_is_context_specific_and_not_collision_history(self):
        self.output(); first=self.plan(); selected=copy.deepcopy(self.selected)
        rule=next(r for r in selected['furniture'] if r['entity_id']=='tv')
        rule.update(candidate_asset_ids=['tv_b'],candidate_record_ids=['tv_b_ref'])
        prior=copy.deepcopy(first);prior['native_failure_status']=lr.COLLISION_BASIS
        self.assertEqual(self.plan(selected,history=[dict(recovery_plan=prior)])['changed_entity_id'],'tv')
        next(r for r in selected['furniture'] if r['entity_id']=='console')['candidate_record_ids']=['other']
        self.assertEqual(self.plan(selected,history=[dict(recovery_plan=first)])['changed_entity_id'],'tv')

    def test_pins_and_exhausted_support_alternatives_remain_respected(self):
        self.output(); pinned=copy.deepcopy(self.original)
        next(r for r in pinned['furniture'] if r['entity_id']=='tv')['asset_id']='tv_a'
        self.assertEqual(self.plan(original=pinned)['changed_entity_id'],'console')
        plan=self.plan(original=pinned,unavailable={'console'})
        self.assertEqual(plan['status'],'support_contact_candidates_exhausted')
        self.assertFalse(plan['inventory_reduction_allowed'])

    def preparer(self, log):
        return collision.CollisionRecoveryTests.preparer(self, log)

    def test_contact_failure_cannot_enter_decorative_omission_path(self):
        feedback=sc.find_support_contact_failure(self.output()); log=[]
        with patch.dict(os.environ,RHG_SUPPORT_COLLISION_OMISSION_POLICY='decorative_lamp_v1'), \
                patch('layout_recovery_evidence.support_collision_omission_plan',side_effect=AssertionError('must not omit')):
            choice=lr.prepare_collision_recovery_choice(self.root,self.root,feedback,Path('.'),
                attempt_number=2,retry_preparer=self.preparer(log),remaining_attempts=1)
        self.assertEqual(choice['status'],'prepared');self.assertEqual(log,['tv'])

    def test_controller_retries_saved_contact_failure_and_audits_success(self):
        calls=[];changes=[];audits=[]
        def run(case,output):
            calls.append(str(case))
            if len(calls)==1:
                self.output(case,lr.read(case/'request.json'));return 1
            return 0
        rc=lr.execute_with_recovery(self.root,self.root/'execution',Path('.'),run_attempt=run,
            retry_preparer=self.preparer(changes),audit=lambda c,o: audits.append(str(c)))
        self.assertEqual(rc,0);self.assertEqual(changes,['tv']);self.assertEqual(len(audits),1)
        ledger=lr.read(self.root/'layout_recovery_execution.json')
        self.assertEqual(ledger['attempts'][0]['recovery_plan']['native_failure_status'],sc.SUPPORT_CONTACT_BASIS)

    def test_controller_respects_global_attempt_budget(self):
        lr.save(self.root/'runtime.json',dict(layout_recovery_budget=dict(max_attempts=2)))
        def run(case,output):self.output(case,lr.read(case/'request.json'));return 1
        rc=lr.execute_with_recovery(self.root,self.root/'execution',Path('.'),run_attempt=run,
            retry_preparer=self.preparer([]),audit=lambda c,o:None)
        self.assertEqual(rc,1)
        self.assertEqual(lr.read(self.root/'layout_recovery_execution.json')['status'],'recovery_attempt_budget_exhausted')


if __name__=='__main__':unittest.main()
