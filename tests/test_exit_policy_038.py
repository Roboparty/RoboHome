"""Final execute exit policy, using synthetic receipts without Blender."""
import copy
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

import layout_recovery as recovery
import task_scene_pipeline as pipeline
from test_layout_recovery import clean_failure_receipts, fixture


POLICY = 'geometry_verified_audit_as_warning'


def verified_result(**changes):
    return dict(dict(status='wholehouse_audit_failed', geometry_passed=True,
        output_contract_passed=True, inputs_unchanged=True,
        native_status='generation_completed_geometry_verified'), **changes)


def failed_audits():
    return dict(room=dict(passed=True, issues=[], unknowns=[]),
        material=dict(passed=False, issues=[dict(code='material_mismatch',
            location='living/wall', message='Keep the original evidence')], unknowns=[]),
        visibility=dict(passed=False, issues=[], unknowns=[
            dict(code='visibility_evidence_missing', location='view_01')]))


class ExitPolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.case = Path(temporary.name).resolve()
        self.output = self.case/'execution'

    def execute(self, run, *, strict='', output=None, dependency_error=None):
        output = output or self.output
        stderr = io.StringIO()
        with patch.dict(os.environ, {'RHG_STRICT_WHOLEHOUSE_AUDIT': strict}), \
                patch.object(sys, 'argv', ['task_scene_pipeline.py', 'execute',
                    '--case', str(self.case), '--output', str(output)]), \
                patch.object(sys, 'path', list(sys.path)), \
                patch('generation_dependencies.validate_generation_dependencies',
                    return_value={}, side_effect=dependency_error), \
                patch.object(recovery, 'execute_with_recovery', side_effect=run), \
                redirect_stderr(stderr):
            if not strict:
                os.environ.pop('RHG_STRICT_WHOLEHOUSE_AUDIT', None)
            code = pipeline.main()
        return code, stderr.getvalue()

    def summary(self):
        return recovery.read(self.case/'execution_summary.json')

    def run_receipt(self, result=None, audits=None, *, strict='', native_code=1,
                    final_output=None, output=None, root_result=None, attempt_code=None):
        result = verified_result() if result is None else result
        audits = failed_audits() if audits is None else audits
        output = output or self.output
        final_output = final_output or output
        original_audit_bytes = []
        initial_result_bytes = []

        def run(case, destination, engine):
            recovery.save(destination/'result.json', root_result or result)
            recovery.save(final_output/'result.json', result)
            recovery.save(final_output/'wholehouse_audits.json', audits)
            original_audit_bytes.append((final_output/'wholehouse_audits.json').read_bytes())
            initial_result_bytes.append((destination/'result.json').read_bytes())
            attempts = [dict(output=str(final_output),
                exit_code=native_code if attempt_code is None else attempt_code)]
            if final_output != destination:
                attempts.insert(0, dict(output=str(destination), exit_code=1))
            recovery.save(case/'layout_recovery_execution.json',
                dict(final_output=str(final_output), attempts=attempts))
            return native_code

        code, stderr = self.execute(run, strict=strict, output=output)
        self.assertEqual(recovery.read(final_output/'wholehouse_audits.json'), audits)
        self.assertEqual((final_output/'wholehouse_audits.json').read_bytes(), original_audit_bytes[0])
        if final_output != output:
            self.assertEqual((output/'result.json').read_bytes(), initial_result_bytes[0])
        saved = recovery.read(final_output/'result.json')
        self.assertEqual({key: saved[key] for key in result}, result)
        summary = self.summary()
        self.assertEqual(summary['final_output'], str(final_output))
        self.assertEqual(summary['attempt_count'], 1 if final_output == output else 2)
        self.assertEqual(summary['exit_code'], code)
        self.assertEqual(summary['exit_policy'], 'strict_wholehouse_audit' if strict == '1'
            else POLICY if code == 0 else 'failed')
        for key in ('status', 'geometry_passed', 'output_contract_passed', 'inputs_unchanged'):
            self.assertEqual(summary[key], result[key])
        self.assertIsInstance(summary['audit_warnings'], list)
        if not strict and code == 0:
            self.assertEqual(summary['audit_warnings'], saved['audit_warnings'])
        return code, saved, stderr

    def test_verified_scene_demotes_all_failed_audits_and_prints_one_warning(self):
        code, saved, stderr = self.run_receipt()
        self.assertEqual(code, 0)
        self.assertEqual(saved['exit_policy'], POLICY)
        self.assertEqual(saved['audit_warnings'], [
            dict(audit='material', issues=[dict(code='material_mismatch',
                location='living/wall')], unknowns=[]),
            dict(audit='visibility', issues=[], unknowns=[
                dict(code='visibility_evidence_missing', location='view_01')])])
        self.assertEqual(len(stderr.splitlines()), 1)
        self.assertIn('WARNING: wholehouse audit not passed (', stderr)
        for detail in ('material:', 'material_mismatch', 'living/wall',
                       'visibility:', 'visibility_evidence_missing', 'view_01'):
            self.assertIn(detail, stderr)

    def test_geometry_contract_and_inputs_must_be_literal_true(self):
        for field in ('geometry_passed', 'output_contract_passed', 'inputs_unchanged'):
            for value in (False, None, 1, 'true'):
                with self.subTest(field=field, value=value):
                    output = self.case/(field+'_'+str(value))
                    result = verified_result(**{field: value})
                    code, saved, stderr = self.run_receipt(result, output=output)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(saved, result)
                    self.assertEqual(stderr, '')

    def test_strict_one_preserves_audit_failure_and_result(self):
        code, saved, stderr = self.run_receipt(strict='1')
        self.assertNotEqual(code, 0)
        self.assertEqual(saved, verified_result())
        self.assertEqual(stderr, '')
        self.assertTrue(self.summary()['audit_warnings'])

    def test_strict_zero_keeps_default_policy(self):
        self.assertEqual(self.run_receipt(strict='0')[0], 0)

    def test_all_audits_pass_without_warnings(self):
        audits = {name: dict(passed=True, issues=[], unknowns=[])
                  for name in ('room', 'material', 'visibility')}
        for strict in ('', '1'):
            with self.subTest(strict=strict):
                code, saved, stderr = self.run_receipt(verified_result(
                    status='wholehouse_evidence_verified_pending_native_physics'), audits,
                    native_code=0, strict=strict, output=self.case/('passed_'+strict))
                self.assertEqual(code, 0)
                self.assertFalse(saved.get('audit_warnings'))
                self.assertEqual(stderr, '')

    def test_unknowns_are_warnings_even_without_audit_failed_status(self):
        audits = dict(visibility=dict(passed=False, issues=[],
            unknowns=[dict(code='visibility_evidence_missing')]))
        code, saved, stderr = self.run_receipt(verified_result(
            status='generation_completed_pending_wholehouse_evidence'), audits)
        self.assertEqual(code, 0)
        self.assertEqual(saved['audit_warnings'][0]['unknowns'],
            [dict(code='visibility_evidence_missing')])
        self.assertIn('visibility: visibility_evidence_missing', stderr)

    def test_pending_measured_review_with_verified_geometry_is_accepted(self):
        code, saved, stderr = self.run_receipt(verified_result(
            status='generation_completed_pending_wholehouse_evidence',
            native_status='generation_completed_pending_measured_review'))
        self.assertEqual(code, 0)
        self.assertTrue(saved['audit_warnings'])
        self.assertIn('WARNING:', stderr)

    def test_issues_and_unknowns_are_retained_even_if_audit_says_passed(self):
        audits = failed_audits()
        for audit in audits.values():
            audit['passed'] = True
        code, saved, _ = self.run_receipt(audits=audits, native_code=0)
        self.assertEqual(code, 0)
        self.assertEqual([warning['audit'] for warning in saved['audit_warnings']],
            ['material', 'visibility'])

    def test_audit_without_details_still_has_a_warning(self):
        code, saved, stderr = self.run_receipt(audits=dict(visibility=dict(passed=False)))
        self.assertEqual(code, 0)
        self.assertEqual(saved['audit_warnings'],
            [dict(audit='visibility', issues=[], unknowns=[])])
        self.assertIn('visibility', stderr)

    def test_layout_failure_and_exceptions_are_not_demoted(self):
        for changes in (dict(status='generation_failed'),
                        dict(native_status='generation_failed'),
                        dict(error_type='ValueError', error='Render command failed')):
            with self.subTest(changes=changes):
                output = self.case/('failure_'+str(len(list(self.case.iterdir()))))
                result = verified_result(**changes)
                code, saved, stderr = self.run_receipt(result, output=output)
                self.assertNotEqual(code, 0)
                self.assertEqual(saved, result)
                self.assertEqual(stderr, '')
        with self.assertRaisesRegex(RuntimeError, 'native exception'):
            self.execute(lambda *args: (_ for _ in ()).throw(RuntimeError('native exception')))

    def test_abnormal_native_exit_cannot_promote_an_existing_receipt(self):
        for attempt_code in (-9, -11, 2):
            with self.subTest(attempt_code=attempt_code):
                code, saved, stderr = self.run_receipt(attempt_code=attempt_code,
                    output=self.case/('abnormal_'+str(attempt_code)))
                self.assertNotEqual(code, 0)
                self.assertEqual(saved, verified_result())
                self.assertEqual(stderr, '')

    def test_retry_preserves_initial_failed_result_and_writes_case_summary(self):
        final_output = self.case/'layout_recovery/attempt_002/execution'
        initial = verified_result(status='generation_failed', geometry_passed=False,
            output_contract_passed=False)
        code, saved, stderr = self.run_receipt(final_output=final_output, root_result=initial)
        self.assertEqual(code, 0)
        self.assertEqual(recovery.read(self.output/'result.json'), initial)
        summary = self.summary()
        self.assertEqual(summary['final_output'], str(final_output))
        self.assertEqual(summary['attempt_count'], 2)
        self.assertEqual(summary['exit_code'], 0)
        self.assertTrue(summary['geometry_passed'])
        self.assertTrue(summary['output_contract_passed'])
        self.assertEqual(summary['exit_policy'], POLICY)
        self.assertEqual(summary['audit_warnings'], saved['audit_warnings'])
        self.assertIn('WARNING:', stderr)

    def test_failed_final_attempt_cannot_use_successful_initial_receipt(self):
        final_output = self.case/'layout_recovery/attempt_002/execution'
        code, saved, stderr = self.run_receipt(verified_result(geometry_passed=False),
            final_output=final_output, root_result=verified_result())
        self.assertNotEqual(code, 0)
        self.assertFalse(saved.get('audit_warnings'))
        self.assertEqual(recovery.read(self.output/'result.json'), verified_result())
        self.assertEqual(stderr, '')

    def test_execute_exception_writes_failure_summary_before_reraising(self):
        def run(case, output, engine):
            recovery.save(output/'result.json', verified_result())
            recovery.save(output/'wholehouse_audits.json', failed_audits())
            recovery.save(case/'layout_recovery_execution.json',
                dict(final_output=str(output), attempts=[dict(output=str(output), exit_code=1)]))
            raise RuntimeError('post-generation exception')

        with self.assertRaisesRegex(RuntimeError, 'post-generation exception'):
            self.execute(run)
        summary = self.summary()
        self.assertEqual(summary['exit_code'], 1)
        self.assertEqual(summary['exit_policy'], 'failed')
        self.assertEqual(summary['attempt_count'], 1)
        self.assertEqual(summary['status'], 'wholehouse_audit_failed')
        self.assertEqual(summary['error_type'], 'RuntimeError')
        self.assertEqual(recovery.read(self.output/'result.json'), verified_result())

    def test_preflight_failure_writes_summary_without_attempts(self):
        with self.assertRaisesRegex(FileNotFoundError, 'missing dependency'):
            self.execute(lambda *args: self.fail('native execution must not start'),
                dependency_error=FileNotFoundError('missing dependency'))
        summary = self.summary()
        self.assertEqual(summary['final_output'], str(self.output))
        self.assertEqual(summary['attempt_count'], 0)
        self.assertEqual(summary['exit_code'], 1)
        self.assertEqual(summary['exit_policy'], 'failed')
        self.assertIsNone(summary['status'])
        for key in ('geometry_passed', 'output_contract_passed', 'inputs_unchanged'):
            self.assertIsNone(summary[key])
        self.assertEqual(summary['audit_warnings'], [])

    def test_new_execution_failure_does_not_reuse_previous_execution_receipts(self):
        previous_output = self.case/'layout_recovery/attempt_002/execution'
        new_output = self.case/'new_execution'
        previous_result = verified_result()
        for dependency_error in (FileNotFoundError('missing dependency'), None):
            with self.subTest(preflight=dependency_error is not None):
                recovery.save(previous_output/'result.json', previous_result)
                recovery.save(self.case/'layout_recovery_execution.json', dict(
                    final_output=str(previous_output), attempts=[
                        dict(output=str(self.output), exit_code=1),
                        dict(output=str(previous_output), exit_code=1)]))
                with self.assertRaises((FileNotFoundError, RuntimeError)):
                    self.execute(lambda *args: (_ for _ in ()).throw(RuntimeError('native error')),
                        output=new_output, dependency_error=dependency_error)
                summary = self.summary()
                self.assertEqual(summary['final_output'], str(new_output))
                self.assertEqual(summary['attempt_count'], 0)
                self.assertEqual(summary['exit_code'], 1)
                self.assertEqual(summary['exit_policy'], 'failed')
                for key in ('status', 'geometry_passed', 'output_contract_passed', 'inputs_unchanged'):
                    self.assertIsNone(summary[key])
                self.assertEqual(summary['audit_warnings'], [])
                self.assertEqual(recovery.read(previous_output/'result.json'), previous_result)

    def test_same_output_rerun_does_not_count_an_unchanged_old_ledger(self):
        recovery.save(self.case/'layout_recovery_execution.json', dict(
            final_output=str(self.output), attempts=[dict(output=str(self.output), exit_code=-9)]))
        self.assertFalse(self.output.exists())
        with self.assertRaisesRegex(RuntimeError, 'before ledger update'):
            self.execute(lambda *args: (_ for _ in ()).throw(RuntimeError('before ledger update')))
        summary = self.summary()
        self.assertEqual(summary['final_output'], str(self.output))
        self.assertEqual(summary['attempt_count'], 0)
        self.assertEqual(summary['exit_code'], 1)
        self.assertIsNone(summary['status'])

    def test_missing_final_receipt_still_writes_failure_summary(self):
        def run(case, output, engine):
            recovery.save(case/'layout_recovery_execution.json',
                dict(final_output=str(output), attempts=[dict(output=str(output), exit_code=1)]))
            return 1

        code, stderr = self.execute(run)
        self.assertEqual(code, 1)
        self.assertEqual(self.summary()['attempt_count'], 1)
        self.assertEqual(self.summary()['exit_policy'], 'failed')
        self.assertEqual(stderr, '')

    def test_legacy_error_and_pending_fields_are_included(self):
        code, saved, stderr = self.run_receipt(audits=dict(material=dict(passed=False,
            errors=['material_missing'], pending=[dict(code='binding_missing',
                location='wall\nceiling')], issues=[], unknowns=[])))
        self.assertEqual(code, 0)
        self.assertEqual(saved['audit_warnings'], [dict(audit='material',
            issues=[dict(code='material_missing')],
            unknowns=[dict(code='binding_missing', location='wall\nceiling')])])
        self.assertEqual(len(stderr.splitlines()), 1)

    def test_real_recovery_keeps_required_retry_and_stops_after_verified_scene(self):
        original, selected, domains, report = fixture()
        recovery.save(self.case/'request.json', selected)
        recovery.save(self.case/'source_request.json', original)
        recovery.save(self.case/'dynamic_selection.json', dict(excluded_by_need={}))
        recovery.save(self.case/'candidate_pool.json', dict(report=dict(needs=[
            dict(entity_id=entity, ranked_assets=[dict(asset_id=asset) for asset in assets])
            for entity, assets in domains.items()])))
        calls, prepared, initial_result_bytes = [], [], []

        def run_attempt(case, output):
            calls.append(output)
            if len(calls) == 2:
                recovery.save(output/'result.json', verified_result())
                recovery.save(output/'wholehouse_audits.json', failed_audits())
                return 1
            scene = output/'chain/round_01/attempt_01/generated/scene'
            request = scene.parents[1]/'request.json'
            recovery.save(request, selected)
            recovery.save(scene/'joint_search_report.json',
                dict(report, request_sha256=recovery.sha(request)))
            clean_failure_receipts(output, scene)
            initial_result_bytes.append((output/'result.json').read_bytes())
            return 1

        def prepare(root, previous, destination, plan, feedback, engine):
            prepared.append(plan['changed_entity_id'])
            updated = copy.deepcopy(selected)
            updated['furniture'][0].update(candidate_asset_ids=['counter_b'],
                candidate_record_ids=['counter_b_ref'])
            recovery.save(destination/'request.json', updated)
            return destination/'execution'

        native_execute = recovery.execute_with_recovery

        def run(case, output, engine):
            return native_execute(case, output, engine, run_attempt=run_attempt,
                retry_preparer=prepare, audit=lambda *args: None)

        code, stderr = self.execute(run)
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(prepared, ['counter'])
        ledger = recovery.read(self.case/'layout_recovery_execution.json')
        self.assertEqual([row['exit_code'] for row in ledger['attempts']], [1, 1])
        self.assertEqual(ledger['status'], 'failure_outside_candidate_layout_recovery')
        self.assertEqual(ledger['final_output'], str(calls[-1]))
        self.assertTrue(recovery.read(calls[-1]/'result.json')['audit_warnings'])
        self.assertEqual(recovery.read(self.output/'result.json')['status'], 'generation_failed')
        self.assertEqual((self.output/'result.json').read_bytes(), initial_result_bytes[0])
        summary = self.summary()
        self.assertEqual(summary['attempt_count'], 2)
        self.assertEqual(summary['final_output'], str(calls[-1]))
        self.assertEqual(summary['exit_code'], 0)
        self.assertEqual(summary['exit_policy'], POLICY)
        self.assertTrue(summary['geometry_passed'])
        self.assertTrue(summary['audit_warnings'])
        self.assertEqual(len(stderr.splitlines()), 1)


if __name__ == '__main__':
    unittest.main()
