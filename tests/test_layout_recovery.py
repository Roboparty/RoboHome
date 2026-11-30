import copy
import hashlib
import json
import tempfile
import unittest
import subprocess
import sys
import os
from unittest.mock import patch
from pathlib import Path

try:
    import layout_recovery as recovery
except ImportError:
    recovery = None


def fixture():
    request = dict(entities=[dict(entity_id=e, room_id=r) for e, r in
        [('counter', 'kitchen'), ('hood', 'kitchen'), ('sofa', 'living')]],
        furniture=[dict(entity_id=e) for e in ('counter', 'hood', 'sofa')])
    selected = copy.deepcopy(request)
    for row in selected['furniture']:
        row.update(candidate_asset_ids=[row['entity_id']+'_a'],
                   candidate_record_ids=[row['entity_id']+'_a_ref'])
    domains = {e: [e+'_a', e+'_b'] for e in ('counter', 'hood', 'sofa')}
    report = dict(status='search_budget_exhausted', passed=False,
        rooms=[dict(room_id='living', passed=True), dict(room_id='kitchen', passed=False,
            last_conflict=dict(entity_id='counter', errors=[dict(entity_id='hood')]))],
        completed_room_assignments={'living': {'sofa': dict(record_id='sofa_a_ref',
            asset_id='sofa_a', pose=dict(entity_id='sofa', room_id='living', asset_id='sofa_a',
            dimensions_m=[2, 1, 1], center_xy_m=[2, 2], yaw_deg=0, base_z_m=0))}})
    return request, selected, domains, report


def clean_failure_receipts(root, scene):
    command = dict(exit_code=1, timed_out=False, cleanup_passed=True, cleanup=dict(complete=True))
    for path in (root/'result.json', root/'chain/result.json', scene.parents[2]/'result.json'):
        recovery.save(path, dict(status='generation_failed', inputs_unchanged=True, command=command))
    recovery.save(scene.parents[1]/'native_stage_00.receipt.json', command)


class LayoutRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(recovery, 'Layout failure cannot return to candidate selection yet')

    def test_failed_role_advances_and_other_assets_and_completed_poses_stay(self):
        original, selected, domains, report = fixture()
        plan = recovery.plan_recovery(original, selected, report, domains, {})
        self.assertEqual(plan['status'], 'retry_same_style_function_pool')
        self.assertEqual(plan['changed_entity_id'], 'counter')
        self.assertEqual(plan['excluded_by_need'], {'counter': ['counter_a']})
        self.assertEqual(set(plan['retained_records']), {'hood', 'sofa'})
        self.assertEqual(plan['fixed_entities'][0]['center_xy_m'], [2, 2])
        self.assertFalse(plan['infeasibility_proven'])

    def budget_case(self, *, optional=('hood',)):
        original, selected, domains, report = fixture()
        for rows in (original['entities'], selected['entities']):
            for e in rows:
                if e['entity_id'] in optional:
                    e['requirements'] = dict(best_effort_furnishing=True)
        report['rooms'][1].update(budget_exhausted=True, conflict_evidence=[
            dict(entity_ids=['counter', 'hood'], reason='furniture_collision', count=7)])
        return original, selected, domains, report

    def test_repeated_budget_exhaustion_records_optional_gap_after_three_attempts(self):
        original, selected, domains, report = self.budget_case()
        history = [dict(recovery_plan=dict(failed_room_id='kitchen', changed_entity_id=e))
                   for e in ('counter', 'hood', 'counter')]
        plan = recovery.plan_recovery(original, selected, report, domains, {}, history=history)
        self.assertEqual(plan['status'], 'retry_with_recorded_layout_gap')
        self.assertEqual(plan['layout_omitted_entity_ids'], ['hood'])
        self.assertEqual(plan['omission_basis'], 'repeated_search_budget_exhaustion')
        self.assertEqual(plan['room_replacement_attempts'], 3)
        self.assertFalse(plan['infeasibility_proven'])
        replay = recovery.plan_recovery(original, selected, report, domains, {},
            history_counts={'kitchen': {'counter': 2, 'hood': 1}})
        self.assertEqual((replay['changed_entity_id'], replay['layout_omitted_entity_ids']),
                         (plan['changed_entity_id'], plan['layout_omitted_entity_ids']))

    def test_budget_exhaustion_keeps_replacing_before_three_attempts(self):
        original, selected, domains, report = self.budget_case()
        history = [dict(recovery_plan=dict(failed_room_id='kitchen', changed_entity_id=e))
                   for e in ('counter', 'hood')]
        plan = recovery.plan_recovery(original, selected, report, domains, {}, history=history)
        self.assertEqual(plan['status'], 'retry_same_style_function_pool')

    def test_budget_exhaustion_never_omits_protected_items(self):
        original, selected, domains, report = self.budget_case(optional=())
        history = [dict(recovery_plan=dict(failed_room_id='kitchen', changed_entity_id=e))
                   for e in ('counter', 'hood', 'counter')]
        plan = recovery.plan_recovery(original, selected, report, domains, {}, history=history)
        self.assertEqual(plan['status'], 'retry_same_style_function_pool')

    def test_omission_basis_validation(self):
        from layout_recovery_evidence import _omission_basis_valid as valid
        self.assertTrue(valid(dict(replacement_exhausted=True)))
        self.assertTrue(valid(dict(replacement_exhausted=False, omission_basis='repeated_search_budget_exhaustion',
                                   room_replacement_attempts=3)))
        for bad in (dict(replacement_exhausted=False),
                    dict(replacement_exhausted=False, omission_basis='repeated_search_budget_exhaustion',
                         room_replacement_attempts=2),
                    dict(replacement_exhausted=True, omission_basis='repeated_search_budget_exhaustion',
                         room_replacement_attempts=3),
                    dict(replacement_exhausted=False, omission_basis='other', room_replacement_attempts=3)):
            with self.subTest(evidence=bad):
                self.assertFalse(valid(bad))

    def test_original_pin_is_preserved_and_another_conflicting_role_can_advance(self):
        original, selected, domains, report = fixture()
        original['furniture'][0]['asset_id'] = 'counter_a'
        plan = recovery.plan_recovery(original, selected, report, domains, {})
        self.assertEqual(plan['changed_entity_id'], 'hood')
        self.assertIn('counter', plan['retained_records'])

    def test_repeated_conflict_rotates_related_unpinned_entities(self):
        original, selected, domains, report = fixture()
        history = [dict(recovery_plan=dict(failed_room_id='kitchen', changed_entity_id='counter'))]
        plan = recovery.plan_recovery(original, selected, report, domains, {}, history=history)
        self.assertEqual(plan['changed_entity_id'], 'hood')
        self.assertIn('counter', plan['retained_records'])
        original['furniture'][1]['asset_id'] = 'hood_a'
        plan = recovery.plan_recovery(original, selected, report, domains, {}, history=history)
        self.assertEqual(plan['changed_entity_id'], 'counter')

    def test_conflict_rotation_does_not_prioritize_unrelated_furniture(self):
        original, selected, domains, report = fixture()
        original['entities'].append(dict(entity_id='cabinet', room_id='kitchen'))
        original['furniture'].append(dict(entity_id='cabinet'))
        selected['entities'].append(dict(entity_id='cabinet', room_id='kitchen'))
        selected['furniture'].append(dict(entity_id='cabinet', candidate_asset_ids=['cabinet_a'],
                                         candidate_record_ids=['cabinet_a_ref']))
        domains['cabinet']=['cabinet_a','cabinet_b']
        history=[dict(recovery_plan=dict(failed_room_id='kitchen',changed_entity_id=eid))
                 for eid in ('counter','hood','counter')]
        plan=recovery.plan_recovery(original,selected,report,domains,{},history=history)
        self.assertEqual(plan['changed_entity_id'],'hood')
        self.assertIn('cabinet',plan['retained_records'])

    def test_search_wide_conflicts_outweigh_last_backtracked_failure(self):
        original,selected,domains,report=fixture()
        failed=report['rooms'][1]
        failed['last_conflict']={'entity_id':'counter','reason':'no_native_pose_domain'}
        failed['conflict_evidence']=[
            dict(entity_ids=['hood'],reason='no_native_pose_domain',count=62),
            dict(entity_ids=['counter'],reason='no_native_pose_domain',count=12)]
        plan=recovery.plan_recovery(original,selected,report,domains,{})
        self.assertEqual(plan['changed_entity_id'],'hood')
        self.assertEqual(plan['conflict_priority_basis'],'search_wide_conflict_counts')
        self.assertEqual(plan['conflict_counts'],{'hood':62,'counter':12})

    def test_search_wide_support_pair_rotates_and_preserves_pins(self):
        original,selected,domains,report=fixture()
        report['rooms'][1]['last_conflict']={'entity_id':'counter'}
        report['rooms'][1]['conflict_evidence']=[
            dict(entity_ids=['hood','counter'],reason='no_native_pose_domain',count=62)]
        first=recovery.plan_recovery(original,selected,report,domains,{})
        self.assertEqual(first['changed_entity_id'],'hood')
        history=[dict(recovery_plan=first)]
        second=recovery.plan_recovery(original,selected,report,domains,{},history=history)
        self.assertEqual(second['changed_entity_id'],'counter')
        original['furniture'][0]['asset_id']='counter_a'
        third=recovery.plan_recovery(original,selected,report,domains,{},history=history)
        self.assertEqual(third['changed_entity_id'],'hood')

    def test_invalid_search_wide_conflict_evidence_cannot_select_other_room(self):
        original,selected,domains,report=fixture()
        for evidence in ([dict(entity_ids=['sofa'],reason='collision',count=99)],
                         [dict(entity_ids=['hood'],reason='collision',count=-1)],
                         [dict(entity_ids=['hood'],reason='collision',count=True)]):
            with self.subTest(evidence=evidence):
                report['rooms'][1]['conflict_evidence']=evidence
                with self.assertRaisesRegex(ValueError,'conflict_evidence'):
                    recovery.plan_recovery(original,selected,report,domains,{})

    def test_rejected_ids_do_not_repeat_and_exhaustion_does_not_drop_entities(self):
        original, selected, domains, report = fixture()
        excluded = {e: [e+'_b'] for e in domains}
        plan = recovery.plan_recovery(original, selected, report, domains, excluded)
        self.assertEqual(plan['status'], 'layout_candidates_exhausted')
        self.assertFalse(plan['infeasibility_proven'])
        self.assertNotIn('omissions', plan)

    def test_configuration_failure_does_not_reject_an_asset(self):
        original, selected, domains, report = fixture()
        report.update(status='renderer_missing')
        plan = recovery.plan_recovery(original, selected, report, domains, {})
        self.assertEqual(plan['status'], 'not_a_candidate_layout_failure')
        self.assertNotIn('excluded_by_need', plan)

    def test_cross_room_forged_completed_pose_is_rejected(self):
        original, selected, domains, report = fixture()
        report['completed_room_assignments']['living']['counter'] = report['completed_room_assignments']['living']['sofa']
        with self.assertRaisesRegex(ValueError, 'completed_room'):
            recovery.plan_recovery(original, selected, report, domains, {})

    def test_feedback_is_bound_to_actual_attempt_request(self):
        _, selected, _, report = fixture()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scene = root/'chain/round_01/attempt_01/generated/fullhome_asset_v16_000'
            scene.mkdir(parents=True)
            request = scene.parents[1]/'request.json'
            request.write_text(json.dumps(selected))
            report['request_sha256'] = hashlib.sha256(request.read_bytes()).hexdigest()
            (scene/'joint_search_report.json').write_text(json.dumps(report))
            clean_failure_receipts(root, scene)
            found = recovery.find_layout_failure(root)
            self.assertEqual(found['report']['status'], 'search_budget_exhausted')
            request.write_text('{}')
            with self.assertRaisesRegex(ValueError, 'request_binding'):
                recovery.find_layout_failure(root)

    def test_timeout_or_cleanup_failure_cannot_reject_candidates(self):
        _, selected, _, report = fixture()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scene = root/'chain/round_01/attempt_01/generated/fullhome_asset_v16_000'
            scene.mkdir(parents=True)
            request = scene.parents[1]/'request.json'
            recovery.save(request, selected)
            recovery.save(scene/'joint_search_report.json', dict(report, request_sha256=recovery.sha(request)))
            clean_failure_receipts(root, scene)
            for change in [dict(timed_out=True), dict(cleanup_passed=False), dict(cleanup=dict(complete=False))]:
                clean_failure_receipts(root, scene)
                path = scene.parents[1]/'native_stage_00.receipt.json'
                receipt = recovery.read(path)
                receipt.update(change)
                recovery.save(path, receipt)
                with self.assertRaisesRegex(ValueError, 'infrastructure'):
                    recovery.find_layout_failure(root)
            clean_failure_receipts(root, scene)
            recovery.save(root/'result.json', dict(status='generation_failed', inputs_unchanged=False))
            with self.assertRaisesRegex(ValueError, 'infrastructure'):
                recovery.find_layout_failure(root)

    def test_execute_retries_in_new_directory_and_audits_the_final_request(self):
        original, selected, domains, report = fixture()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            recovery.save(root/'source_request.json', original)
            recovery.save(root/'request.json', selected)
            recovery.save(root/'dynamic_selection.json', {'excluded_by_need': {}})
            recovery.save(root/'candidate_pool.json', {'report': {'needs': [
                dict(entity_id=eid, ranked_assets=[{'asset_id': a} for a in assets])
                for eid, assets in domains.items()]}})
            calls, audited = [], []
            def run(case, output):
                calls.append((case, output))
                output.mkdir()
                if len(calls) == 2:
                    self.assertEqual(recovery.read(case/'request.json')['furniture'][0]['candidate_asset_ids'], ['counter_b'])
                    return 0
                scene = output/'chain/round_01/attempt_01/generated/fullhome_asset_v16_000'
                scene.mkdir(parents=True)
                request = scene.parents[1]/'request.json'
                recovery.save(request, selected)
                recovery.save(scene/'joint_search_report.json', dict(report, request_sha256=recovery.sha(request)))
                clean_failure_receipts(output, scene)
                return 1
            def prepare(root_case, previous, next_case, plan, feedback, engine):
                self.assertEqual(plan['changed_entity_id'], 'counter')
                next_case.mkdir(parents=True)
                updated = copy.deepcopy(selected)
                updated['furniture'][0].update(candidate_asset_ids=['counter_b'], candidate_record_ids=['counter_b_ref'])
                recovery.save(next_case/'request.json', updated)
                return next_case/'execution'
            self.assertEqual(recovery.execute_with_recovery(root, root/'execution', root/'engine',
                run_attempt=run, retry_preparer=prepare, audit=lambda c, o: audited.append((c, o))), 0)
            self.assertEqual(audited, [calls[-1]])
            self.assertEqual(recovery.read(root/'request.json'), selected)
            self.assertTrue(recovery.read(root/'layout_recovery_execution.json')['passed'])

    def test_empty_replacement_pool_preserves_that_asset_and_tries_conflict_peer(self):
        self.assertTrue(hasattr(recovery,'prepare_recovery_choice'))
        original,selected,domains,report=fixture()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            recovery.save(root/'source_request.json',original)
            recovery.save(root/'request.json',selected)
            recovery.save(root/'dynamic_selection.json',{'excluded_by_need':{}})
            recovery.save(root/'candidate_pool.json',{'report':{'needs':[
                dict(entity_id=eid,ranked_assets=[dict(asset_id=a) for a in assets])
                for eid,assets in domains.items()]}})
            calls=[]
            def prepare(root_case,previous,next_case,plan,feedback,engine):
                calls.append((next_case,copy.deepcopy(plan)))
                next_case.mkdir(parents=True)
                if len(calls)==1:
                    failed_preparation_selection(next_case,plan)
                    raise recovery.ReplacementPoolExhausted(['counter'])
                self.assertEqual(plan['changed_entity_id'],'hood')
                self.assertEqual(plan['retained_records']['counter']['asset_id'],'counter_a')
                self.assertNotIn('counter',plan['excluded_by_need'])
                return next_case/'execution'
            result=recovery.prepare_recovery_choice(root,root,dict(report=report),root/'engine',
                attempt_number=2,retry_preparer=prepare)
            self.assertEqual(result['status'],'prepared')
            self.assertEqual(len(calls),2)
            self.assertNotEqual(calls[0][0],calls[1][0])
            self.assertTrue(calls[0][0].is_dir())
            self.assertEqual(result['preparation_attempts'][0]['status'],'replacement_pool_exhausted')

    def test_infrastructure_error_never_advances_another_furniture_pool(self):
        self.assertTrue(hasattr(recovery,'prepare_recovery_choice'))
        original,selected,domains,report=fixture()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            recovery.save(root/'source_request.json',original)
            recovery.save(root/'request.json',selected)
            recovery.save(root/'dynamic_selection.json',{'excluded_by_need':{}})
            recovery.save(root/'candidate_pool.json',{'report':{'needs':[
                dict(entity_id=eid,ranked_assets=[dict(asset_id=a) for a in assets])
                for eid,assets in domains.items()]}})
            with patch.object(recovery,'prepare_retry',side_effect=RuntimeError('module configuration')) as prepare:
                with self.assertRaisesRegex(RuntimeError,'module configuration'):
                    recovery.prepare_recovery_choice(root,root,dict(report=report),root/'engine',attempt_number=2)
                self.assertEqual(prepare.call_count,1)

    def test_all_replacement_pools_exhaust_without_deleting_inventory(self):
        original,selected,domains,report=fixture()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            recovery.save(root/'source_request.json',original)
            recovery.save(root/'request.json',selected)
            recovery.save(root/'dynamic_selection.json',{'excluded_by_need':{}})
            recovery.save(root/'candidate_pool.json',{'report':{'needs':[
                dict(entity_id=eid,ranked_assets=[dict(asset_id=a) for a in assets])
                for eid,assets in domains.items()]}})
            def prepare(root_case,previous,next_case,plan,feedback,engine):
                next_case.mkdir(parents=True)
                failed_preparation_selection(next_case,plan)
                raise recovery.ReplacementPoolExhausted([plan['changed_entity_id']])
            result=recovery.prepare_recovery_choice(root,root,dict(report=report),root/'engine',
                attempt_number=2,retry_preparer=prepare)
            self.assertEqual(result['status'],'layout_candidates_exhausted')
            self.assertEqual(len(result['preparation_attempts']),2)
            self.assertEqual(recovery.read(root/'request.json'),selected)
            self.assertFalse(result['plan']['infeasibility_proven'])

    def test_retry_bootstraps_native_helpers_in_a_fresh_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code = '''from pathlib import Path
import layout_recovery
try:
 layout_recovery.prepare_retry(Path(%r), Path(%r), Path(%r), {}, {}, Path(%r))
except FileNotFoundError as error:
 assert 'source_request.json' in str(error), str(error)
''' % (str(root), str(root), str(root/'retry'), str((Path(__file__).resolve().parents[1] / 'src')/'engine'))
            result = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True,
                                    cwd=(Path(__file__).resolve().parents[1] / 'src'))
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_authored_size_preview_survives_retry_with_verified_bytes(self):
        from test_audit_furnished_case import SavedCaseAuditTests
        from audit_furnished_case import _verified_placeholder_preview
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            SavedCaseAuditTests().fixture(root, with_preview=True)
            request = recovery.read(root/'request.json')
            retry = root/'retry'
            retry.mkdir()
            self.assertTrue(hasattr(recovery, 'copy_placeholder_evidence'))
            recovery.copy_placeholder_evidence(root, retry, request)
            proof = _verified_placeholder_preview(retry.resolve(), request)
            self.assertTrue(proof)
            self.assertTrue(all(retry.resolve() in p.parents for p in proof['paths'].values()))

    def test_recovery_restores_native_case_environment_and_then_restores_caller(self):
        self.assertTrue(hasattr(recovery, '_prepare_retry'), 'Recovery does not restore case environment')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            mapping = root/'mappings.json';mapping.write_text('{}')
            material = root/'material.json';material.write_text('{}')
            recovery.save(root/'chain_config.json', dict(collision_frame_mappings=str(mapping)))
            recovery.save(root/'runtime.json', dict(material_artifact_index=str(material)))
            recovery.save(root/'runtime-prep.json', dict(environment={}))
            def observe(*args):
                self.assertEqual(os.environ.get('RHG_COLLISION_FRAME_MAPPINGS'), str(mapping))
                self.assertEqual(os.environ.get('RHG_PREPARED_MATERIAL_INDEX'), str(material))
                return 'observed'
            with patch.dict(os.environ, {'RHG_COLLISION_FRAME_MAPPINGS':'unrelated-generation'}):
                with patch.object(recovery, '_prepare_retry', side_effect=observe):
                    value = recovery.prepare_retry(root, root, root/'retry', {}, {}, (Path(__file__).resolve().parents[1] / 'src')/'engine')
                self.assertEqual(value, 'observed')
                self.assertEqual(os.environ['RHG_COLLISION_FRAME_MAPPINGS'], 'unrelated-generation')


def failed_preparation_selection(destination, plan):
    recovery.save(destination/'dynamic_selection.json',dict(passed=False,
        status='layout_recovery_candidates_exhausted',
        layout_unresolved_entities=[plan['changed_entity_id']],
        excluded_by_need=plan['excluded_by_need'],errors=[]))


if __name__ == '__main__':
    unittest.main()
