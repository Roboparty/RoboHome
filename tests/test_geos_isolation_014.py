"""Task 014: deterministic geometry failures use candidate isolation, no Blender."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_fixes_011 as fixtures
import test_flaky_crash_013 as retry_fixtures

target = fixtures.target
GEOS_ERROR = 'shapely.errors.GEOSException: TopologyException: side location conflict at 1 2'


def traceback_log(error=GEOS_ERROR):
    return ('producer started\nTraceback (most recent call last):\n'
            '  File "producer.py", line 10, in <module>\n'
            '    union_all(polygons)\n' + error + '\n')


class GeometryFailureClassificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)
        self.log = self.output / 'producer.log'
        self.error = RuntimeError('native_process_exit_1: ' + str(self.log))

    def classify(self, error=None, output=None):
        classify = getattr(target, '_producer_candidate_geometry_failure', None)
        self.assertTrue(callable(classify), 'candidate geometry classifier is required')
        return classify(self.error if error is None else error,
                        self.output if output is None else output)

    def test_recognizes_terminal_geos_and_topology_exceptions(self):
        for terminal in (GEOS_ERROR, 'shapely.errors.GEOSException: invalid geometry',
                         'RuntimeError: TopologyException: side location conflict'):
            with self.subTest(terminal=terminal):
                self.log.write_text(traceback_log(terminal) + '\n')
                failure = self.classify()
                self.assertEqual(failure['reason'], 'candidate_geometry_invalid')
                self.assertEqual(failure['error'], str(self.error))
                self.assertEqual(failure['log_path'], str(self.log))
                self.assertEqual(failure['logs'], [str(self.log)])
                self.assertIsNone(target._producer_crash(self.error, self.output))

    def test_requires_nonzero_process_exit(self):
        self.log.write_text(traceback_log())
        for error in (RuntimeError('native_process_exit_0: ' + str(self.log)),
                      RuntimeError('native_layout_producer_failed'),
                      ValueError(str(self.error)),
                      TimeoutError('native_process_timeout: ' + str(self.log))):
            with self.subTest(error=error):
                self.assertIsNone(self.classify(error=error))

    def test_only_terminal_traceback_exception_counts(self):
        for text in (
                GEOS_ERROR + '\n',
                'Traceback (most recent call last):\n',
                'Traceback (most recent call last):\n'
                '    raise RuntimeError("TopologyException")\n',
                traceback_log('ValueError: invalid input'),
                traceback_log('ValueError: invalid input') + 'INFO: TopologyException handled earlier\n',
                traceback_log('ValueError: shapely.errors.GEOSException is unavailable'),
                'Traceback (most recent call last):\n'
                '  File "TopologyException.py", line 10, in <module>\n'
                '    raise shapely.errors.GEOSException()\n'
                'ValueError: invalid input\n',
                traceback_log() + '\nDuring handling of the above exception, '
                'another exception occurred:\n\n' + traceback_log('ValueError: invalid input')):
            with self.subTest(text=text):
                self.log.write_text(text)
                self.assertIsNone(self.classify())

    def test_final_geos_in_exception_chain_counts(self):
        self.log.write_text(traceback_log('ValueError: intermediate error') +
                            '\nThe above exception was the direct cause of the following '
                            'exception:\n\n' + traceback_log())
        self.assertEqual(self.classify()['reason'], 'candidate_geometry_invalid')

    def test_traceback_summary_is_recognized_before_shutdown_logging(self):
        self.log.write_text(traceback_log() + 'producer shutting down\n')
        self.assertEqual(self.classify()['reason'], 'candidate_geometry_invalid')

    def test_ignores_other_invocations_and_child_logs(self):
        self.log.write_text(traceback_log())
        current = self.output / 'retry_1'
        evidence = current / 'evidence'
        evidence.mkdir(parents=True)
        (evidence / 'floor.log').write_text(traceback_log())
        self.assertIsNone(self.classify(output=current))
        (current / 'producer.log').write_text(traceback_log('ValueError: invalid input'))
        self.assertIsNone(self.classify(output=current))


class GeosIsolationTests(unittest.TestCase):
    # Reuse real pool/evidence fixtures and replace only the external producer.
    setUp = retry_fixtures.FlakyCrashTests.setUp
    new_output = retry_fixtures.FlakyCrashTests.new_output
    run_policy = retry_fixtures.FlakyCrashTests.run_policy
    assert_crash_gap = fixtures.CrashIsolationTests.assert_crash_gap

    def producer(self, command, log, timeout):
        try:
            return fixtures.CrashIsolationTests.producer(self, command, log, timeout)
        except RuntimeError:
            if self.failure == 'geos':
                Path(log).write_text(traceback_log())
            raise

    def assert_geometry_attempts(self, report=None):
        attempts = target._read_producer_attempts(self.output)
        if report is not None:
            self.assertEqual(report['producer_attempts'], attempts)
        self.assertEqual(len(attempts), len(self.calls))
        for attempt, outcome, call in zip(attempts, self.outcomes, self.calls):
            self.assertEqual(attempt['output_dir'], str(call['log'].parent))
            self.assertEqual(attempt['status'], 'completed' if outcome == 'success' else 'failed')
            self.assertIs(attempt['crashed'], outcome == 'crash')
            expected = {'crash': 'blender_crash_log', 'geos': 'candidate_geometry_invalid'}
            self.assertEqual(attempt['reason'], expected.get(outcome))
        return attempts

    def test_bad_geometry_isolated_and_survivors_pass_closure(self):
        report = self.run_policy(lambda stage, keys, attempt:
                                 'geos' if 'bad' in keys else 'success')
        self.assert_crash_gap(report, ['bad'])
        self.assertEqual([call['keys'] for call in self.calls],
                         [['bad', 'good_a', 'good_b'], ['bad'], ['good_a'],
                          ['good_b'], ['good_a', 'good_b']])
        rejected = report['crashed_candidates'][0]
        self.assertEqual(rejected['reason'], 'candidate_geometry_invalid')
        self.assertEqual(Path(rejected['log_path']).parent, self.output / 'isolated/0')
        self.assertTrue(report['native_consumer_closure']['passed'])
        self.assertEqual(report['native_consumer_closure']['admitted_records'], 2)
        self.assertEqual(report['new_record_count'], 2)
        self.assertEqual(report['runtime_updates'], {})
        final = target._read(self.calls[-1]['evidence'] / 'receipt.json')['configuration']
        _, floor = target._consumer_records(dict(self.runtime, **final), self.request)
        self.assertEqual(set(floor), {'good_a', 'good_b'})
        self.assert_geometry_attempts(report)

    def test_geos_never_retries_even_with_maximum_crash_retry_budget(self):
        self.runtime['layout_cache_crash_retries'] = 5
        report = self.run_policy(lambda stage, keys, attempt:
                                 'geos' if 'bad' in keys else 'success')
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(self.outcomes, ['geos', 'geos', 'success', 'success', 'success'])
        self.assertFalse(list(self.output.rglob('retry_*')))
        self.assert_geometry_attempts(report)

    def test_single_bad_candidate_needs_only_one_attempt(self):
        self.request = dict(furniture=[dict(entity_id='bad', asset_id='asset:bad')],
                            entities=[dict(entity_id='bad')])
        report = self.run_policy(lambda stage, keys, attempt: 'geos')
        self.assert_crash_gap(report, ['bad'])
        self.assertEqual(report['crashed_candidates'][0]['reason'], 'candidate_geometry_invalid')
        self.assertEqual(len(self.calls), 1)
        self.assert_geometry_attempts(report)

    def test_geos_takes_precedence_over_child_crash_markers(self):
        original = self.producer
        def child_crash_log(command, log, timeout):
            try:
                return original(command, log, timeout)
            except RuntimeError:
                (Path(log).parent / 'evidence/floor.log').write_text(
                    'Blender 4.5\nWriting: blender.crash.txt\n')
                raise
        with patch.object(self, 'producer', side_effect=child_crash_log):
            report = self.run_policy(lambda stage, keys, attempt:
                                     'geos' if 'bad' in keys else 'success')
        self.assert_crash_gap(report, ['bad'])
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(report['crashed_candidates'][0]['reason'], 'candidate_geometry_invalid')
        self.assert_geometry_attempts(report)

    def test_plain_python_exception_propagates_without_retry_or_isolation(self):
        with self.assertRaises(RuntimeError) as caught:
            self.run_policy(lambda stage, keys, attempt: 'python')
        self.assertIs(caught.exception, self.raised[-1])
        self.assertEqual(len(self.calls), 1)
        self.assert_geometry_attempts()

    def test_plain_python_exception_during_isolation_still_propagates(self):
        with self.assertRaises(RuntimeError) as caught:
            self.run_policy(lambda stage, keys, attempt: 'geos' if stage == 'initial' else 'python')
        self.assertIs(caught.exception, self.raised[-1])
        self.assertEqual(len(self.calls), 2)
        self.assert_geometry_attempts()

    def test_survivor_geos_propagates_without_retry_or_further_isolation(self):
        with self.assertRaises(RuntimeError) as caught:
            self.run_policy(lambda stage, keys, attempt:
                            'geos' if stage == 'survivor' or 'bad' in keys else 'success')
        self.assertIs(caught.exception, self.raised[-1])
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(self.calls[-1]['log'].parent, self.output / 'surviving_candidates')
        self.assert_geometry_attempts()

    def test_geos_after_crash_uses_current_attempt_and_stops_retrying(self):
        def policy(stage, keys, attempt):
            if stage == 'initial':
                return 'crash' if attempt == 0 else 'geos'
            return 'geos' if 'bad' in keys else 'success'
        report = self.run_policy(policy)
        self.assert_crash_gap(report, ['bad'])
        self.assertEqual(len(self.calls), 6)
        self.assertEqual(self.outcomes[:3], ['crash', 'geos', 'geos'])
        self.assert_geometry_attempts(report)


if __name__ == '__main__':
    unittest.main()
