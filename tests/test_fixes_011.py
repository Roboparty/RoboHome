"""Task 011 regressions using real SQLite/evidence consumers and a fake producer."""
import copy
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
CODE = ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(CODE))
import native_layout_cache_extension as target
from dynamic_selection import _layout_evidence_gaps, _support_plane_gap_assets
import layout_recovery
from task_scene_pipeline import configure_stability_runtime


class CrashIsolationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / 'out'
        self.output.mkdir()
        self.runtime = dict(python=sys.executable, native_source_root=str(ROOT / 'engine/source'),
                            artifact_cache_root=str(self.root / 'cache'),
                            layout_cache_crash_retries=0,
                            layout_surface_role_precheck=False)
        for name, value in (
                ('prepared_support_surfaces', dict(schema='rhg.prepared_support_surfaces.v1', sources=[])),
                ('prepared_floor_body_geometry', dict(schema='rhg.floor_body_mesh_index.v1', sources=[]))):
            path = self.root / (name + '.json')
            target._write(path, value)
            self.runtime[name] = str(path)
        self.rows = []
        for key in ('good_a', 'bad', 'good_b'):
            asset = self.root / (key + '.usd')
            asset.write_bytes(key.encode())
            candidate = dict(asset_id='asset:' + key, pool_candidate_key=key,
                             canonical_path=str(asset), runtime_path=str(asset),
                             asset_sha256=target._sha(asset), runtime_sha256=target._sha(asset),
                             canonical_transform={})
            self.rows.append((key, candidate['asset_id'], json.dumps(candidate), '{}', '{}'))
        self.pool = self.root / 'pool.sqlite3'
        target._subset(self.pool, {row[0]: row for row in self.rows}, [])
        self.runtime['prepared_asset_pool'] = str(self.pool)
        self.request = dict(furniture=[dict(entity_id=row[0], asset_id=row[1]) for row in self.rows],
                            entities=[dict(entity_id=row[0]) for row in self.rows])
        native = SimpleNamespace(root=ROOT / 'engine/source', code=CODE, validate_row=Mock())
        for name, value in (('_native_context', native), ('_checked_pool', {})):
            mocked = patch.object(target, name, return_value=value)
            mocked.start()
            self.addCleanup(mocked.stop)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        self.calls = []
        self.failure = 'blender_log'
        self.crash_keys = {'bad'}

    def producer(self, command, log, timeout):
        pool = Path(command[command.index('--pool') + 1])
        evidence = Path(command[command.index('--out') + 1])
        evidence.mkdir()
        with sqlite3.connect(pool) as db:
            rows = db.execute('SELECT * FROM candidates ORDER BY candidate_key').fetchall()
        keys = [row[0] for row in rows]
        self.calls.append(dict(keys=keys, pool=pool, evidence=evidence, log=Path(log)))
        Path(log).write_text('producer started\n')
        if self.crash_keys.intersection(keys):
            if self.failure == 'timeout':
                (evidence / 'floor.log').write_text('Blender\nWriting: blender.crash.txt\n')
                raise TimeoutError('native_process_timeout: ' + str(log))
            if self.failure == 'python':
                Path(log).write_text('Traceback (most recent call last):\nValueError: invalid input\n')
            elif self.failure == 'child_signal':
                Path(log).write_text("subprocess.CalledProcessError: Command ['blender'] died with <Signals.SIGSEGV: 11>.\n")
            elif self.failure == 'blender_log':
                (evidence / 'floor.log').write_text('Blender 4.5\nWriting: blender.crash.txt\n')
            code = -11 if self.failure == 'signal' else 1
            raise RuntimeError('native_process_exit_' + str(code) + ': ' + str(log))
        records = {row[0]: dict(identity=target._identity(json.loads(row[2])),
                               triangles_xyz_m=[[[0, 0, 0], [1, 0, 0], [0, 1, 0]]]) for row in rows}
        body = evidence / 'floor.json'
        target._write(body, dict(schema='rhg.floor_body_meshes.v1', records=records,
                                producer_sha256=target._sha(CODE / 'probe_floor_body_geometry.py')))
        changes = {}
        for name in ('prepared_support_surfaces', 'prepared_floor_body_geometry'):
            index = target._read(self.runtime[name])
            if name == 'prepared_floor_body_geometry':
                index['sources'].append(dict(path=str(body), sha256=target._sha(body)))
            destination = evidence / (name + '.json')
            target._write(destination, index)
            changes[name] = str(destination)
        target._write(evidence / 'receipt.json', dict(passed=True, configuration=changes))

    def run_ensure(self):
        with patch.object(target, '_run', side_effect=self.producer):
            return target._ensure(self.runtime, self.request, self.output)

    def assert_crash_gap(self, report, keys):
        self.assertFalse(report['passed'])
        self.assertEqual(_layout_evidence_gaps(report), {key: ['floor_body'] for key in keys})
        self.assertEqual(_support_plane_gap_assets(report), set())
        self.assertEqual({entry['record_key'] for entry in report['crashed_candidates']}, set(keys))
        for entry in report['crashed_candidates']:
            self.assertEqual(entry['asset_id'], 'asset:' + entry['record_key'])
            self.assertTrue(Path(entry['log_path']).is_file())
            self.assertTrue(all(Path(log).is_file() for log in entry['logs']))
        self.assertEqual(report['closure_memo']['recorded'], 0)

    def test_batch_crash_isolates_and_rebuilds_successful_candidates(self):
        original = copy.deepcopy(self.runtime)
        report = self.run_ensure()
        self.assert_crash_gap(report, ['bad'])
        self.assertEqual([call['keys'] for call in self.calls],
                         [['bad', 'good_a', 'good_b'], ['bad'], ['good_a'], ['good_b'], ['good_a', 'good_b']])
        self.assertEqual(len({call['pool'] for call in self.calls}), 5)
        self.assertEqual(len({call['evidence'] for call in self.calls}), 5)
        final = target._read(self.calls[-1]['evidence'] / 'receipt.json')['configuration']
        surfaces, floor = target._consumer_records(dict(self.runtime, **final), self.request)
        self.assertEqual(set(floor), {'good_a', 'good_b'})
        self.assertEqual(report['native_consumer_closure']['admitted_records'], 2)
        self.assertEqual(self.runtime, original)

    def test_single_candidate_crash_is_a_gap_without_redundant_probe(self):
        self.request['furniture'] = [dict(entity_id='bad', asset_id='asset:bad')]
        self.request['entities'] = [dict(entity_id='bad')]
        report = self.run_ensure()
        self.assert_crash_gap(report, ['bad'])
        self.assertEqual(len(self.calls), 1)

    def test_all_candidates_crash_skips_empty_aggregate(self):
        self.crash_keys = {'bad', 'good_a', 'good_b'}
        report = self.run_ensure()
        self.assert_crash_gap(report, self.crash_keys)
        self.assertEqual(len(self.calls), 4)

    def test_signal_termination_without_blender_log_is_a_gap(self):
        self.failure = 'signal'
        self.assert_crash_gap(self.run_ensure(), ['bad'])

    def test_child_signal_in_producer_traceback_is_a_gap(self):
        self.failure = 'child_signal'
        self.assert_crash_gap(self.run_ensure(), ['bad'])

    def test_python_failure_is_not_isolated(self):
        self.failure = 'python'
        with self.assertRaisesRegex(RuntimeError, 'native_process_exit_1:'):
            self.run_ensure()
        self.assertEqual(len(self.calls), 1)

    def test_timeout_is_not_a_gap_even_with_crash_log(self):
        self.failure = 'timeout'
        with self.assertRaisesRegex(TimeoutError, 'native_process_timeout:'):
            self.run_ensure()
        self.assertEqual(len(self.calls), 1)

    def test_noncrash_failure_during_isolation_propagates(self):
        original = self.producer
        def fail_isolation(command, log, timeout):
            if self.calls:
                self.failure = 'python'
            return original(command, log, timeout)
        with patch.object(target, '_run', side_effect=fail_isolation):
            with self.assertRaisesRegex(RuntimeError, 'native_process_exit_1:'):
                target._ensure(self.runtime, self.request, self.output)
        self.assertEqual(len(self.calls), 2)

    def test_first_success_keeps_single_producer_path(self):
        self.crash_keys = set()
        report = self.run_ensure()
        self.assertTrue(report['passed'])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(report['new_record_count'], 3)

    def test_transient_batch_crash_with_all_single_probes_successful(self):
        original = self.producer
        def transient(command, log, timeout):
            if self.calls:
                self.crash_keys = set()
            return original(command, log, timeout)
        with patch.object(target, '_run', side_effect=transient):
            report = target._ensure(self.runtime, self.request, self.output)
        self.assertTrue(report['passed'])
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(set(self.calls[-1]['keys']), {'bad', 'good_a', 'good_b'})

    def test_combined_only_crash_cannot_be_attributed_to_individual_assets(self):
        original = self.producer
        def combined_only(command, log, timeout):
            self.crash_keys = {'bad'} if len(self.calls) in (0, 4) else set()
            return original(command, log, timeout)
        with patch.object(target, '_run', side_effect=combined_only):
            with self.assertRaisesRegex(RuntimeError, 'native_process_exit_1:'):
                target._ensure(self.runtime, self.request, self.output)
        self.assertEqual(len(self.calls), 5)

    def test_survivor_aggregate_still_checks_input_integrity(self):
        original = self.producer
        def corrupt_input(command, log, timeout):
            result = original(command, log, timeout)
            if len(self.calls) == 5:
                self.pool.with_suffix('.receipt.json').write_text('{"changed":true}')
            return result
        with patch.object(target, '_run', side_effect=corrupt_input):
            with self.assertRaisesRegex(ValueError, 'input_changed_during_probe:'):
                target._ensure(self.runtime, self.request, self.output)

    def test_crash_preserves_existing_evidence_and_probes_only_missing_records(self):
        body = self.root / 'existing.json'
        candidate = json.loads(self.rows[0][2])
        target._write(body, dict(schema='rhg.floor_body_meshes.v1',
            producer_sha256=target._sha(CODE / 'probe_floor_body_geometry.py'),
            records={'good_a': dict(identity=target._identity(candidate),
                                   triangles_xyz_m=[[[0, 0, 0], [1, 0, 0], [0, 1, 0]]])}))
        ref = dict(path=str(body), sha256=target._sha(body))
        index_path = Path(self.runtime['prepared_floor_body_geometry'])
        target._write(index_path, dict(schema='rhg.floor_body_mesh_index.v1', sources=[ref]))
        report = self.run_ensure()
        self.assert_crash_gap(report, ['bad'])
        self.assertEqual([call['keys'] for call in self.calls],
                         [['bad', 'good_b'], ['bad'], ['good_b'], ['good_b']])
        index = target._read(self.calls[-1]['evidence'] / 'prepared_floor_body_geometry.json')
        self.assertEqual(index['sources'][0], ref)
        self.assertEqual(report['native_consumer_closure']['admitted_records'], 2)

    def test_classifier_requires_nonzero_exit_and_current_crash_evidence(self):
        log = self.output / 'producer.log'
        log.write_text('Blender\nWriting: blender.crash.txt\n')
        for exc in (RuntimeError('unrelated failure'), RuntimeError('native_process_exit_0: log'),
                    TimeoutError('native_process_timeout: log'), ValueError('native_process_exit_1: log')):
            with self.subTest(error=exc):
                self.assertIsNone(target._producer_crash(exc, self.output))
        log.write_text('Traceback\nValueError: could not read blender.crash.txt\n')
        self.assertIsNone(target._producer_crash(RuntimeError('native_process_exit_1: log'), self.output))

    def test_public_wrapper_preserves_crash_report_and_no_partial_runtime_updates(self):
        def worker(command, log, timeout):
            with patch.object(target, '_run', side_effect=self.producer):
                report = target._ensure(self.runtime, self.request, Path(log).parent)
            target._write(Path(log).parent / 'report.json', report)
        with patch.object(target, '_run', side_effect=worker):
            updates, report = target.ensure_layout_caches(self.runtime, self.request, self.root / 'public')
        self.assertEqual(updates, {})
        self.assert_crash_gap(report, ['bad'])
        self.assertEqual(target._read(self.root / 'public/report.json'), report)


class RecoveryBudgetTests(unittest.TestCase):
    def test_explicit_environment_value_is_persisted(self):
        for value in ('1', '24', '64'):
            with self.subTest(value=value):
                runtime = configure_stability_runtime({}, {'RHG_RECOVERY_MAX_ATTEMPTS': value})
                self.assertEqual(runtime['layout_recovery_budget']['max_attempts'], int(value))
                self.assertEqual(runtime['layout_recovery_budget']['max_elapsed_s'], 3600)

    def test_os_environment_is_used_when_no_environment_is_given(self):
        with patch.dict(os.environ, {'RHG_RECOVERY_MAX_ATTEMPTS': '32'}, clear=True):
            runtime = configure_stability_runtime({})
        self.assertEqual(runtime['layout_recovery_budget']['max_attempts'], 32)

    def test_invalid_values_fail(self):
        for value in ('', '0', '-1', '65', 'abc', '1.5', '1e1', '1_2', True, 3, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                configure_stability_runtime({}, {'RHG_RECOVERY_MAX_ATTEMPTS': value})

    def test_absent_environment_preserves_default_and_template(self):
        self.assertEqual(configure_stability_runtime({}, {})['layout_recovery_budget'],
                         {'max_attempts': 12, 'max_elapsed_s': 3600})
        budget = {'max_attempts': 18, 'max_elapsed_s': 1800, 'search_policy': 'per_solve'}
        self.assertEqual(configure_stability_runtime({'layout_recovery_budget': copy.deepcopy(budget)}, {})['layout_recovery_budget'], budget)

    def test_environment_overrides_only_attempts_and_uses_shared_validator(self):
        budget = {'max_attempts': 12, 'max_elapsed_s': 100, 'search_policy': 'per_solve'}
        runtime = {'layout_recovery_budget': budget}
        with patch.object(layout_recovery, 'recovery_limits', wraps=layout_recovery.recovery_limits) as check:
            configure_stability_runtime(runtime, {'RHG_RECOVERY_MAX_ATTEMPTS': '24'})
        check.assert_called_once_with(runtime)
        self.assertEqual(runtime['layout_recovery_budget'], dict(budget, max_attempts=24))



class RetryBudgetPersistenceTests(unittest.TestCase):
    def test_saved_budget_survives_two_retry_case_copies(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runtime = configure_stability_runtime(
                {'seed': 7, 'retrieval_index': 'unused'}, {'RHG_RECOVERY_MAX_ATTEMPTS': '24'})
            budget = copy.deepcopy(runtime['layout_recovery_budget'])
            request = {'entities': [], 'furniture': []}
            selection = {'passed': True, 'case_id': 'case', 'request_fingerprint': 'request', 'fulfillment': {}}
            for name in ('desired_scene_spec.json', 'runtime-prep.json', 'robot_task_intent.json',
                         'deferred_requirements.json', 'input_provenance.json'):
                layout_recovery.save(root / name, {})
            layout_recovery.save(root / 'source_request.json', request)
            layout_recovery.save(root / 'runtime.json', runtime)
            layout_recovery.save(root / 'dynamic_selection.json', selection)
            layout_recovery.save(root / 'furnishing_fulfillment.json', {})
            layout_recovery.save(root / 'chain_config.json', {'generation': {'command': ['run', '--isolation', str(root)]}})

            def select(rt, original, spec, next_case, **kwargs):
                self.assertEqual(rt['layout_recovery_budget'], budget)
                layout_recovery.save(next_case / 'dynamic_selection.json', selection)
                layout_recovery.save(next_case / 'furnishing_fulfillment.json', {})
                return rt, copy.deepcopy(original), copy.deepcopy(selection)

            shell = ModuleType('requested_shell')
            shell.project = lambda source, target, request: target
            with patch.dict(sys.modules, {'requested_shell': shell}), \
                 patch.dict('os.environ', {}, clear=True), \
                 patch('dynamic_selection.prepare_dynamic_domains', side_effect=select), \
                 patch('furnishing_fulfillment.effective_scene_spec', return_value={}), \
                 patch('task_asset_selection.prepared_catalog', return_value=({}, {})), \
                 patch('style_candidate_pools.CandidatePoolSession.restore'), \
                 patch('selection_pipeline.optimize_selection', return_value=(request, {'retrieval': {}})), \
                 patch.object(layout_recovery, 'copy_placeholder_evidence'), \
                 patch('furnishing_adapter.declare_shell_relations', side_effect=lambda s, d, req, rt: copy.deepcopy(rt)):
                previous = root
                for number in (2, 3):
                    next_case = root / ('attempt_%03d' % number)
                    layout_recovery._prepare_retry(root, previous, next_case,
                        {'status': 'retry_same_style_function_pool', 'fixed_entities': []},
                        {'attempt': str(previous / 'native_attempt')}, root / 'engine')
                    self.assertEqual(layout_recovery.read(next_case / 'runtime.json')['layout_recovery_budget'], budget)
                    self.assertEqual(layout_recovery.read(next_case / 'chain_config.json')['generation']['runtime_template'],
                                     str(next_case / 'runtime.json'))
                    previous = next_case


if __name__ == '__main__':
    unittest.main()
