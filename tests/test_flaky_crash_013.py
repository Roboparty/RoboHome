"""Task 013 retries with real SQLite inputs and evidence consumers, no Blender."""
import ast
import copy
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_fixes_011 as fixtures

target = fixtures.target


class FlakyCrashTests(unittest.TestCase):
    producer = fixtures.CrashIsolationTests.producer
    assert_crash_gap = fixtures.CrashIsolationTests.assert_crash_gap

    def setUp(self):
        fixtures.CrashIsolationTests.setUp(self)
        self.runtime.pop('layout_cache_crash_retries', None)

    def new_output(self, name):
        self.output = self.root / name
        self.output.mkdir()
        self.calls = []

    def run_policy(self, policy):
        self.outcomes = []
        self.raised = []

        def run(command, log, timeout):
            directory = Path(log).parent
            base = directory.parent if directory.name.startswith('retry_') else directory
            attempt = int(directory.name.split('_')[1]) if base != directory else 0
            stage = ('initial' if base == self.output else
                     'survivor' if base.name == 'surviving_candidates' else 'isolated')
            pool = Path(command[command.index('--pool') + 1])
            with sqlite3.connect(pool) as db:
                keys = [row[0] for row in db.execute('SELECT candidate_key FROM candidates ORDER BY candidate_key')]
            outcome = policy(stage, keys, attempt)
            self.outcomes.append(outcome)
            self.crash_keys = set() if outcome == 'success' else set(keys)
            self.failure = 'blender_log' if outcome == 'crash' else outcome
            try:
                return self.producer(command, log, timeout)
            except Exception as exc:
                self.raised.append(exc)
                raise

        with patch.object(target, '_run', side_effect=run):
            return target._ensure(self.runtime, self.request, self.output)

    def assert_attempts(self, report=None):
        journal = self.output / 'producer_attempts.json'
        self.assertTrue(journal.is_file(), 'every finished attempt must have a durable audit')
        attempts = target._read(journal)
        if report is not None:
            self.assertIn('producer_attempts', report)
            self.assertEqual(report['producer_attempts'], attempts)
        self.assertEqual(len(attempts), len(self.calls))
        self.assertEqual([entry['output_dir'] for entry in attempts],
                         [str(call['log'].parent) for call in self.calls])
        self.assertEqual(len({entry['output_dir'] for entry in attempts}), len(attempts))
        self.assertEqual(len({call['pool'] for call in self.calls}), len(attempts))
        self.assertEqual(len({call['evidence'] for call in self.calls}), len(attempts))
        for entry, outcome in zip(attempts, self.outcomes):
            self.assertIs(entry['crashed'], outcome == 'crash')
            self.assertEqual(entry.get('reason'), 'blender_crash_log' if outcome == 'crash' else None)
        return attempts

    def test_initial_transient_crash_recovers_before_isolation(self):
        original = copy.deepcopy(self.runtime)
        report = self.run_policy(lambda stage, keys, attempt: 'crash' if attempt == 0 else 'success')
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(report['passed'])
        self.assertEqual(report.get('crashed_candidates', []), [])
        self.assertEqual([call['log'].parent for call in self.calls],
                         [self.output, self.output / 'retry_1'])
        self.assertEqual(Path(report['runtime_updates']['prepared_floor_body_geometry']).parent,
                         self.output / 'retry_1/evidence')
        self.assertEqual(self.runtime, original)
        self.assert_attempts(report)

    def test_default_two_retries_then_isolation_identifies_persistent_bad_asset(self):
        self.assertEqual(getattr(target, 'PRODUCER_CRASH_RETRIES', None), 2)
        report = self.run_policy(lambda stage, keys, attempt:
                                 'crash' if 'bad' in keys else 'success')
        self.assert_crash_gap(report, ['bad'])
        self.assertEqual([call['keys'] for call in self.calls],
                         [['bad', 'good_a', 'good_b']] * 3 + [['bad']] * 3 +
                         [['good_a'], ['good_b'], ['good_a', 'good_b']])
        self.assertEqual(Path(report['crashed_candidates'][0]['log_path']).parent,
                         self.output / 'isolated/0/retry_2')
        self.assert_attempts(report)

    def test_isolated_transient_crash_does_not_discard_candidate(self):
        def policy(stage, keys, attempt):
            return 'crash' if stage == 'initial' or (keys == ['bad'] and attempt == 0) else 'success'
        report = self.run_policy(policy)
        self.assertTrue(report['passed'])
        self.assertEqual(report.get('crashed_candidates', []), [])
        self.assertEqual(len(self.calls), 8)
        self.assertEqual(self.calls[4]['log'].parent, self.output / 'isolated/0/retry_1')
        self.assertEqual(self.calls[-1]['keys'], ['bad', 'good_a', 'good_b'])
        self.assertEqual(report['native_consumer_closure']['admitted_records'], 3)
        self.assert_attempts(report)

    def test_survivor_transient_crash_uses_retry_evidence(self):
        def policy(stage, keys, attempt):
            return 'crash' if stage == 'initial' or (stage == 'survivor' and attempt == 0) else 'success'
        report = self.run_policy(policy)
        self.assertTrue(report['passed'])
        self.assertEqual(report.get('crashed_candidates', []), [])
        self.assertEqual(len(self.calls), 8)
        self.assertEqual(Path(report['runtime_updates']['prepared_floor_body_geometry']).parent,
                         self.output / 'surviving_candidates/retry_1/evidence')
        self.assert_attempts(report)

    def test_survivor_exhaustion_propagates_original_last_runtime_error(self):
        with self.assertRaises(RuntimeError) as caught:
            self.run_policy(lambda stage, keys, attempt: 'success' if stage == 'isolated' else 'crash')
        self.assertIs(caught.exception, self.raised[-1])
        self.assertEqual(len(self.calls), 9)
        self.assertEqual(self.calls[-1]['log'].parent, self.output / 'surviving_candidates/retry_2')
        attempts = self.assert_attempts()
        self.assertEqual(target._read_producer_attempts(self.output), attempts)

    def test_runtime_override_accepts_exact_integers_zero_through_five(self):
        self.request = dict(furniture=[dict(entity_id='bad', asset_id='asset:bad')],
                            entities=[dict(entity_id='bad')])
        for retries in range(6):
            with self.subTest(retries=retries):
                self.new_output('configured_' + str(retries))
                self.runtime['layout_cache_crash_retries'] = retries
                report = self.run_policy(lambda stage, keys, attempt: 'crash')
                self.assert_crash_gap(report, ['bad'])
                self.assertEqual(len(self.calls), retries + 1)
                expected = self.output if retries == 0 else self.output / ('retry_' + str(retries))
                self.assertEqual(Path(report['crashed_candidates'][0]['log_path']).parent, expected)
                self.assert_attempts(report)

    def test_invalid_override_rejected_in_worker_and_public_before_producer(self):
        for number, value in enumerate((-1, 6, 2.0, 1.5, True, False, None, '2', 'invalid')):
            with self.subTest(value=value):
                self.new_output('invalid_' + str(number))
                self.runtime['layout_cache_crash_retries'] = value
                with patch.object(target, '_run') as run:
                    with self.assertRaisesRegex(ValueError, '^layout_cache_crash_retries_outside_bounds$'):
                        target._ensure(self.runtime, self.request, self.output)
                    run.assert_not_called()
                    updates, report = target.ensure_layout_caches(
                        self.runtime, self.request, self.root / ('invalid_public_' + str(number)))
                    run.assert_not_called()
                self.assertEqual(updates, {})
                self.assertFalse(report['passed'])
                self.assertEqual(report['errors'], [dict(error_type='ValueError',
                    error='layout_cache_crash_retries_outside_bounds')])

    def test_noncrash_failure_never_retries_in_any_phase(self):
        scenarios = [('initial', 1), ('initial_retry', 2), ('isolated', 4),
                     ('survivor', 7), ('survivor_retry', 8)]
        for phase, count in scenarios:
            for outcome, error_type in [('python', RuntimeError), ('timeout', TimeoutError)]:
                with self.subTest(phase=phase, outcome=outcome):
                    self.new_output(phase + '_' + outcome)
                    def policy(stage, keys, attempt):
                        if phase == 'initial':
                            return outcome
                        if phase == 'initial_retry':
                            return 'crash' if attempt == 0 else outcome
                        if stage == 'initial':
                            return 'crash'
                        if phase == 'isolated':
                            return outcome
                        if stage == 'isolated':
                            return 'success'
                        if phase == 'survivor_retry' and attempt == 0:
                            return 'crash'
                        return outcome
                    with self.assertRaises(error_type) as caught:
                        self.run_policy(policy)
                    self.assertIs(caught.exception, self.raised[-1])
                    self.assertEqual(len(self.calls), count)
                    self.assert_attempts()

    def test_worker_failure_report_preserves_attempt_audit(self):
        payload = self.output / 'input.json'
        target._write(payload, dict(runtime=self.runtime, request=self.request))
        tree = ast.parse(Path(target.__file__).read_text())
        main = tree.body[-1]
        self.assertIsInstance(main, ast.If)
        namespace = dict(vars(target), sys=SimpleNamespace(argv=[target.__file__, '--worker', str(payload)]))
        # Execute the actual CLI error boundary while keeping the producer local.
        original_ensure = target._ensure
        def ensure(runtime, request, output):
            return self.run_policy(lambda stage, keys, attempt:
                                   'success' if stage == 'isolated' else 'crash')
        namespace['_ensure'] = ensure
        exec(compile(ast.Module(body=main.body, type_ignores=[]), target.__file__, 'exec'), namespace)
        self.assertIs(target._ensure, original_ensure)
        report = target._read(self.output / 'report.json')
        self.assertFalse(report['passed'])
        self.assertEqual(report['runtime_updates'], {})
        self.assertEqual(report['errors'][0]['error'], str(self.raised[-1]))
        self.assertEqual(len(self.calls), 9)
        self.assert_attempts(report)

    def test_public_worker_timeout_preserves_completed_attempt_audit(self):
        def worker(command, log, timeout):
            self.output = Path(log).parent
            with self.assertRaises(RuntimeError):
                self.run_policy(lambda stage, keys, attempt:
                                'success' if stage == 'isolated' else 'crash')
            raise TimeoutError('native_process_timeout: worker')
        with patch.object(target, '_run', side_effect=worker):
            updates, report = target.ensure_layout_caches(
                self.runtime, self.request, self.root / 'public_timeout')
        self.assertEqual(updates, {})
        self.assertEqual(report['status'], 'timed_out')
        self.assertEqual(report['errors'][0]['error_type'], 'TimeoutError')
        self.assertEqual(len(self.calls), 9)
        self.assert_attempts(report)

    def test_interrupted_worker_preserves_started_attempt_for_public_timeout(self):
        def interrupted(*args):
            self.started = target._read_producer_attempts(self.output)
            self.assertEqual(len(self.started), 1)
            self.assertEqual(self.started[0]['output_dir'], str(self.output))
            self.assertEqual(self.started[0]['status'], 'started')
            self.assertIsNone(self.started[0]['crashed'])
            self.assertIsNone(self.started[0]['reason'])
            raise KeyboardInterrupt()
        def worker(command, log, timeout):
            self.output = Path(log).parent
            with patch.object(target, '_produce_evidence', side_effect=interrupted) as producer:
                with self.assertRaises(KeyboardInterrupt):
                    target._ensure(self.runtime, self.request, self.output)
                producer.assert_called_once()
            raise TimeoutError('native_process_timeout: interrupted worker')
        with patch.object(target, '_run', side_effect=worker):
            updates, report = target.ensure_layout_caches(
                self.runtime, self.request, self.root / 'public_interrupted')
        self.assertEqual(updates, {})
        self.assertEqual(report['status'], 'timed_out')
        self.assertEqual(report['producer_attempts'], self.started)
        self.assertEqual(target._read(self.output / 'report.json'), report)

    def test_successful_producer_retains_closure_and_input_integrity_checks(self):
        original = self.producer
        def changed_input(command, log, timeout):
            result = original(command, log, timeout)
            self.pool.with_suffix('.receipt.json').write_text('{"changed":true}')
            return result
        with patch.object(self, 'producer', side_effect=changed_input):
            with self.assertRaisesRegex(ValueError, 'input_changed_during_probe:'):
                self.run_policy(lambda stage, keys, attempt: 'crash' if attempt == 0 else 'success')
        self.assertEqual(len(self.calls), 2)
        self.assert_attempts()


if __name__ == '__main__':
    unittest.main()
