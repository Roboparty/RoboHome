"""Task 020: load-sensitive subprocess budgets and timeout-only recovery."""
import contextlib
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from engine import geometry_validation as geometry, process_control
from engine.real_test import measure_saved_scene
import task_scene_pipeline as pipeline

NATIVE = (Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(NATIVE))
import metric_layout_freeze as metric
import stage_checkpoint as checkpoint


class TimeoutSettingsTests(unittest.TestCase):
    def test_geometry_default_and_override(self):
        for env, expected in (({}, 1800), ({'RHG_GEOMETRY_VALIDATION_TIMEOUT_S': '72.5'}, 72.5),
                              ({'RHG_GEOMETRY_VALIDATION_TIMEOUT_S': '7200'}, 7200)):
            self.assertEqual(pipeline.geometry_validation_settings({'blender': 'blender'}, env)['timeout_s'], expected)

    def test_invalid_geometry_environment(self):
        for value in ('', 'bad', 'nan', 'inf', '-inf', '0', '-1', '7200.1'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                pipeline.geometry_validation_settings({'blender': 'blender'},
                    {'RHG_GEOMETRY_VALIDATION_TIMEOUT_S': value})

    def test_all_subprocess_settings_are_bounded(self):
        defaults = checkpoint.SUBPROCESS_TIMEOUT_DEFAULTS
        self.assertEqual(defaults['RHG_SUPPORT_REOPEN_TIMEOUT_S'], 600)
        for name, default in defaults.items():
            with self.subTest(name=name):
                self.assertEqual(checkpoint.subprocess_timeout(name, {}), default)
                self.assertEqual(checkpoint.subprocess_timeout(name, {name: '7200'}), 7200)
                self.assertEqual(checkpoint.subprocess_timeout(name, {name: '.25'}), .25)
                for bad in ('', 'bad', 'nan', 'inf', '-inf', '0', '-1', '7201', True, None):
                    with self.subTest(bad=bad), self.assertRaises(ValueError):
                        checkpoint.subprocess_timeout(name, {name: bad})

    def test_mainline_has_no_short_literal_run_timeouts(self):
        paths = [NATIVE/name for name in ('stable_pipeline.py', 'joint_runtime.py',
            'asset_collision_qualification.py', 'texture_derivatives.py', 'metric_layout_freeze.py')]
        paths.append((Path(__file__).resolve().parents[1] / 'src')/'engine/real_test/render_wholehouse.py')
        paths.append((Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/prepare_asset_pool.py')
        for path in paths:
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, ast.Call) or ast.unparse(node.func) not in ('subprocess.run', 'subprocess.check_output'):
                    continue
                for kw in node.keywords:
                    if kw.arg == 'timeout' and isinstance(kw.value, ast.Constant):
                        self.assertGreaterEqual(kw.value.value, 600, f'{path}:{node.lineno}')

    def test_case_environment_restores_only_declared_timeouts(self):
        from engine.real_test import run_three_houses as houses
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            root = Path(folder)
            (root/'runtime-prep.json').write_text(json.dumps({'environment': {
                'RHG_SUPPORT_REOPEN_TIMEOUT_S': '987',
                'RHG_DYNAMIC_RETRIEVAL_TIMEOUT_S': '1900',
                'RHG_RETRIEVAL_AUDIT_TIMEOUT_S': '2100',
                'RHG_FILESYSTEM_PROBE_TIMEOUT_S': '800', 'RHG_UNDECLARED': 'secret'}}))
            environment = houses.case_environment(root)
            self.assertEqual(environment.get('RHG_SUPPORT_REOPEN_TIMEOUT_S'), '987.0')
            self.assertEqual(environment.get('RHG_DYNAMIC_RETRIEVAL_TIMEOUT_S'), '1900.0')
            self.assertEqual(environment.get('RHG_RETRIEVAL_AUDIT_TIMEOUT_S'), '2100.0')
            self.assertEqual(environment.get('RHG_FILESYSTEM_PROBE_TIMEOUT_S'), '800.0')
            self.assertNotIn('RHG_UNDECLARED', environment)

    def test_native_children_receive_timeout_overrides(self):
        import stable_pipeline
        config = dict(threads=2, gpu='', library_root='/library', mdl_search_paths=[],
                      cache_root='/cache', rplan_seeds='/seeds', seed=1)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,
                {'RHG_USD_MESH_READ_TIMEOUT_S': '1234'}, clear=True):
            environment = stable_pipeline.child_environment(config, Path(folder))
        self.assertEqual(environment.get('RHG_USD_MESH_READ_TIMEOUT_S'), '1234.0')

    def test_collision_filter_outer_budget(self):
        import native_collision_filter as collision
        import native_asset_activation as activation
        for environment, expected in (({}, 1800), ({'RHG_COLLISION_FILTER_TIMEOUT_S': '2400'}, 2400)):
            with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, environment, clear=True), \
                    patch.object(activation, '_source_root', return_value=Path(folder)), \
                    patch.object(collision.subprocess, 'Popen') as launch:
                launch.return_value.communicate.return_value = ('{"status":"completed","records":{}}', '')
                launch.return_value.returncode = 0
                result = collision.filter_source_solids({'python': sys.executable}, {'fixture': {}}, ['fixture'],
                    Path(folder)/'output')
                self.assertEqual(result['status'], 'completed', result)
                self.assertEqual(launch.return_value.communicate.call_args.kwargs['timeout'], expected)

    def test_activation_source_outer_budget(self):
        import native_asset_activation as activation
        class Launched(Exception):
            pass
        for environment, expected in (({}, 1800), ({'RHG_ACTIVATION_SOURCE_TIMEOUT_S': '2400'}, 2400)):
            with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, environment, clear=True))
                stack.enter_context(patch.object(activation, '_preparation_signature', return_value='signature'))
                stack.enter_context(patch.object(activation, '_checked_pool', return_value={'source_metadata_identity': {}}))
                stack.enter_context(patch.object(activation, '_source_root', return_value=Path(folder)))
                stack.enter_context(patch.object(activation.time, 'monotonic', return_value=100.))
                run = stack.enter_context(patch.object(activation, '_run', side_effect=Launched))
                with self.assertRaises(Launched):
                    activation._prepare_one({'prepared_asset_pool': '/fixture', 'python': sys.executable},
                        {'catalog_roles': []}, {}, Path(folder)/'output', None, 10000.)
                self.assertEqual(run.call_args.args[2], expected)

    def test_activation_total_budget_allows_source_preparation(self):
        import native_asset_activation as activation
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(activation._activation_timeout({}), 3600)
            self.assertEqual(activation._activation_timeout({'activation_timeout_s': 123}), 123)
        with patch.dict(os.environ, {'RHG_ACTIVATION_SOURCE_TIMEOUT_S': '4000'}, clear=True):
            self.assertGreater(activation._activation_timeout({}), 4000)

    def test_native_metric_stage_allows_both_support_attempts(self):
        from engine.real_test import run_server_house as house
        with patch.dict(os.environ, {}, clear=True):
            budgets = house.native_stage_timeouts({})
            self.assertEqual(budgets[1:], (1800, 2400, 1800))
        with patch.dict(os.environ, {'RHG_SUPPORT_REOPEN_TIMEOUT_S': '1200'}, clear=True):
            self.assertGreater(house.native_stage_timeouts({})[2], 1200+2400)

    def test_parent_budgets_cover_nested_stages_and_geometry_retry(self):
        from engine.real_test import run_three_houses as houses, run_server_house as house
        with patch.dict(os.environ, {}, clear=True):
            required = sum(house.native_stage_timeouts({'stage_timeout_s': 3600})) + 600
            self.assertGreaterEqual(houses.GENERATION_TIMEOUT_S, required)
            self.assertGreaterEqual(houses.REPAIR_TIMEOUT_S, 2*houses.GENERATION_TIMEOUT_S+600)
            generation, repair = pipeline.scene_timeout_budgets({'stage_timeout_s': 3600}, 1800)
            self.assertGreaterEqual(generation, required)
            self.assertGreaterEqual(repair, 2*(generation+1800+3600)+600)

    def test_retrieval_filesystem_probe_and_outer_budget(self):
        import asset_retrieval_audit as audit
        with patch.dict(os.environ, {}, clear=True), patch.object(audit.subprocess, 'Popen') as launch:
            launch.return_value.communicate.return_value = ('{}', '')
            launch.return_value.returncode = 0
            audit.audit_retrieval(Path('/fixture'), {}, {})
            self.assertEqual(launch.return_value.communicate.call_args.kwargs['timeout'], 1800)
        for environment, expected in (({}, 600), ({'RHG_FILESYSTEM_PROBE_TIMEOUT_S': '900'}, 900)):
            with patch.dict(os.environ, environment, clear=True), patch.object(audit.sys, 'platform', 'darwin'), \
                    patch.object(audit.subprocess, 'run', return_value=subprocess.CompletedProcess(
                        [], 0, '/dev/disk on / (apfs, local)')) as run:
                self.assertTrue(audit._local_filesystem(Path('/fixture')))
                self.assertEqual(run.call_args.kwargs['timeout'], expected)

    def test_standalone_outer_budget_validation(self):
        import asset_retrieval_audit as audit
        import native_asset_activation as activation
        for name, call in (
            ('RHG_RETRIEVAL_AUDIT_TIMEOUT_S', lambda: audit._subprocess_timeout('RHG_RETRIEVAL_AUDIT_TIMEOUT_S', 1800)),
            ('RHG_FILESYSTEM_PROBE_TIMEOUT_S', lambda: audit._subprocess_timeout('RHG_FILESYSTEM_PROBE_TIMEOUT_S', 600)),
            ('RHG_ACTIVATION_TIMEOUT_S', lambda: activation._activation_timeout({})),
            ('RHG_ACTIVATION_SOURCE_TIMEOUT_S', lambda: activation._activation_timeout({})),
        ):
            for value in ('', 'bad', 'nan', 'inf', '0', '-1', '7201'):
                with self.subTest(name=name, value=value), patch.dict(os.environ, {name: value}, clear=True), \
                        self.assertRaises(ValueError):
                    call()

    def test_invalid_retrieval_environment_fails_before_launch(self):
        import asset_retrieval_audit as audit
        with patch.dict(os.environ, {'RHG_RETRIEVAL_AUDIT_TIMEOUT_S': 'nan'}, clear=True), \
                patch.object(audit.subprocess, 'Popen') as launch:
            result = audit.audit_retrieval(Path('/fixture'), {}, {})
        launch.assert_not_called()
        self.assertTrue(any('RHG_RETRIEVAL_AUDIT_TIMEOUT_S' in error for error in result['errors']))

    def test_dynamic_retrieval_budget_and_invalid_environment(self):
        import dynamic_retrieval as retrieval
        name = 'RHG_DYNAMIC_RETRIEVAL_TIMEOUT_S'
        for environment, expected in (({}, 1800), ({name: '2400'}, 2400)):
            with self.subTest(environment=environment), patch.dict(os.environ, environment, clear=True), \
                    patch.object(retrieval.subprocess, 'Popen') as launch:
                launch.return_value.communicate.return_value = ('{}', '')
                launch.return_value.returncode = 0
                retrieval.retrieve_candidates(Path('/fixture'), [])
                self.assertEqual(launch.return_value.communicate.call_args.kwargs['timeout'], expected)
        with patch.dict(os.environ, {name: 'nan'}, clear=True), \
                patch.object(retrieval.subprocess, 'Popen') as launch:
            result = retrieval.retrieve_candidates(Path('/fixture'), [])
        launch.assert_not_called()
        self.assertTrue(any(name in error for error in result['errors']))


class GeometryTimeoutTests(unittest.TestCase):
    def run_validation(self, outcomes, *, budget=10, export_elapsed=4, corrupt=False, cleanup=True):
        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            root = Path(folder)
            manifest = root / 'manifest.json'; manifest.write_text('{"scene_id":"fixture","entities":[]}')
            scene = root / 'fixture.blend'; scene.write_bytes(b'blend')
            backend = root / 'backend.so'; backend.write_bytes(b'backend')
            output = root / 'audit'
            clock = [0.]
            stack.enter_context(patch.object(geometry.time, 'monotonic', side_effect=lambda: clock[0]))
            stack.enter_context(patch.object(geometry, 'solid_backend', return_value=types.SimpleNamespace(__file__=str(backend))))
            def export(*args, **kwargs):
                mesh = output / 'geometry/physical_meshes.json.gz'
                mesh.parent.mkdir(); mesh.write_bytes(b'mesh')
                clock[0] += export_elapsed
                return {'input_sha256': {}}
            stack.enter_context(patch.object(measure_saved_scene, 'measure_saved_scene', side_effect=export))
            calls = []
            def execute(command, cwd, log, timeout):
                calls.append(timeout)
                outcome = outcomes[len(calls)-1]
                # Match execute_command's exclusive log creation, catching retry collisions.
                with Path(log).open('x') as stream:
                    stream.write(outcome)
                clock[0] += timeout if outcome == 'timeout' else 2
                if outcome == 'ok':
                    payload = dict(complete=True, geometry_passed=True,
                        worker_identity=geometry.implementation_identity(), provenance=dict(
                            scene_sha256=geometry._file_sha256(scene),
                            mesh_sha256=geometry._file_sha256(output/'geometry/physical_meshes.json.gz')))
                    (output/'solid_audit.json').write_text(json.dumps(payload))
                    if corrupt:
                        scene.write_bytes(b'changed')
                return dict(exit_code=-15 if outcome in ('timeout', 'signal') else (0 if outcome == 'ok' else 1),
                            timed_out=outcome == 'timeout', cleanup_passed=cleanup)
            stack.enter_context(patch.object(process_control, 'execute_command', side_effect=execute))
            result = geometry.validate_generated_scene({'geometry_validation': {'timeout_s': budget}},
                manifest, output, timeout_s=budget)
            self.assertEqual(json.loads((output/'result.json').read_text()), result)
            retained = {p.name: p.read_text() for p in output.glob('solid_audit*')}
            return result, calls, retained

    def test_timeout_then_success_uses_fresh_double_budget(self):
        result, calls, retained = self.run_validation(['timeout', 'ok'])
        self.assertEqual(result['status'], 'measured', result)
        self.assertTrue(result['geometry_passed'])
        self.assertEqual(calls, [6, 20])
        self.assertEqual(result['timeout_retry'], dict(first_elapsed_s=6, second_elapsed_s=2, succeeded=True))
        self.assertTrue(any('timeout' in name and 'log' in name for name in retained))
        self.assertEqual(json.loads(retained['solid_audit_receipt.json'])['timeout_retry'], result['timeout_retry'])

    def test_both_timeouts_fail_after_one_retry(self):
        result, calls, _ = self.run_validation(['timeout', 'timeout'])
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(calls, [6, 20])
        self.assertEqual(result['timeout_retry'], dict(first_elapsed_s=6, second_elapsed_s=20, succeeded=False))

    def test_non_timeout_does_not_retry(self):
        result, calls, _ = self.run_validation(['error'])
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(len(calls), 1)
        self.assertNotIn('timeout_retry', result)

    def test_retry_non_timeout_failure_stops(self):
        result, calls, _ = self.run_validation(['timeout', 'error'])
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(calls, [6, 20])
        self.assertFalse(result['timeout_retry']['succeeded'])

    def test_signal_exit_without_timeout_receipt_does_not_retry(self):
        result, calls, _ = self.run_validation(['signal'])
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(len(calls), 1)
        self.assertNotIn('timeout_retry', result)

    def test_incomplete_worker_cleanup_does_not_launch_another_worker(self):
        result, calls, _ = self.run_validation(['timeout'], cleanup=False)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(len(calls), 1)

    def test_retry_does_not_bypass_input_integrity(self):
        result, calls, _ = self.run_validation(['timeout', 'ok'], corrupt=True)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(result['inputs_unchanged'])

    def test_exhausted_export_budget_does_not_retry(self):
        result, calls, _ = self.run_validation([], export_elapsed=11)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(calls, [])
        self.assertNotIn('timeout_retry', result)


class SupportTimeoutTests(unittest.TestCase):
    def run_verification(self, outcomes, environment=None):
        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            scene = Path(folder)
            current = dict(scene_id='fixture', entities=[], floor_plan={},
                           support_reconciliation={'corrections': [{'fixture': True}]})
            spec = metric.numeric(current)
            manifest = dict(current)
            current['scene_manifest_v16'] = manifest
            def write(name, value):
                (scene/name).write_text(json.dumps(value))
            write('composition_manifest.runtime.json', current)
            write('SceneManifest.v16.json', manifest)
            write('metric_layout_spec.json', spec)
            write('metric_freeze_receipt.json', {'metric_layout_sha256': metric.fingerprint(spec)})
            write('support_reconciliation_input.json', current)
            write('support_reconciliation.json', current['support_reconciliation'])
            write('real_asset_import_audit.json', {'support_reconciliation': current['support_reconciliation']})
            for name in ('asset_binding_report.json', 'blender_report.json'):
                write(name, {})
            write('assembly_numeric_source.json', metric.assembly_source_policy(scene, spec))
            (scene/'fixture.blend').write_bytes(b'blend')
            memo = metric.HashMemo(); blend_hash = memo.digest(scene/'fixture.blend')
            saved = dict(passed=True, blend_sha256=blend_hash,
                import_audit_sha256=memo.digest(scene/'real_asset_import_audit.json'),
                metric_layout_readback=dict(passed=True, frozen_layout_sha256=memo.digest(scene/'metric_layout_spec.json')))
            write('saved_blend_verification.json', saved)
            names = ('support_reconciliation.json', 'support_reconciliation_input.json',
                     'composition_manifest.runtime.json', 'SceneManifest.v16.json', 'asset_binding_report.json',
                     'real_asset_import_audit.json', 'blender_report.json', 'metric_layout_spec.json',
                     'metric_freeze_receipt.json', 'assembly_numeric_source.json')
            write('support_reconciliation_seal.json', dict(schema='rhg.support_reconciliation_seal.v1',
                files={name: memo.digest(scene/name) for name in names}, metric_layout_sha256=metric.fingerprint(spec),
                scene_sha256=blend_hash, producer_code={name: memo.digest(NATIVE/name) for name in
                    ('support_reconciliation.py', 'blender_replace_render.py', 'metric_layout_freeze.py')}))
            stack.enter_context(patch.object(metric, 'validate_derivation_contract', return_value={}))
            stack.enter_context(patch.dict(os.environ, environment or {}, clear=True))
            clock = [0.]
            stack.enter_context(patch.object(metric.time, 'monotonic', side_effect=lambda: clock[0]))
            calls = []
            def execute(command, **kwargs):
                calls.append(kwargs['timeout'])
                outcome = outcomes[len(calls)-1]
                clock[0] += kwargs['timeout'] if outcome == 'timeout' else 3
                kwargs['stdout'].write(outcome+'\n')
                if outcome == 'timeout':
                    raise subprocess.TimeoutExpired(command, kwargs['timeout'])
                write('support_reconciliation_reopen.json', dict(passed=outcome == 'ok', scene_sha256=blend_hash))
                return subprocess.CompletedProcess(command, 0 if outcome == 'ok' else 1)
            stack.enter_context(patch.object(metric.subprocess, 'run', side_effect=execute))
            result = metric.verify_frozen(scene, blender='blender')
            self.assertEqual(json.loads((scene/'metric_layout_verification.json').read_text()), result)
            return result, calls, (scene/'support_reconciliation_reopen.log').read_text() if calls else ''

    def test_timeout_then_success(self):
        result, calls, log = self.run_verification(['timeout', 'ok'])
        self.assertTrue(result['passed'], result)
        self.assertEqual(calls, [600, 1200])
        self.assertEqual(result['timeout_retry'], dict(first_elapsed_s=600, second_elapsed_s=3, succeeded=True))
        self.assertIn('timeout_retry', log)

    def test_both_timeouts_fail_after_one_retry(self):
        result, calls, _ = self.run_verification(['timeout', 'timeout'], {'RHG_SUPPORT_REOPEN_TIMEOUT_S': '25'})
        self.assertFalse(result['passed'])
        self.assertEqual(calls, [25, 50])
        self.assertEqual(result['timeout_retry'], dict(first_elapsed_s=25, second_elapsed_s=50, succeeded=False))

    def test_non_timeout_does_not_retry(self):
        result, calls, _ = self.run_verification(['error'])
        self.assertFalse(result['passed'])
        self.assertEqual(calls, [600])
        self.assertNotIn('timeout_retry', result)

    def test_retry_non_timeout_failure_stops(self):
        result, calls, _ = self.run_verification(['timeout', 'error'])
        self.assertFalse(result['passed'])
        self.assertEqual(calls, [600, 1200])
        self.assertFalse(result['timeout_retry']['succeeded'])

    def test_invalid_environment_fails_before_launch(self):
        result, calls, _ = self.run_verification([], {'RHG_SUPPORT_REOPEN_TIMEOUT_S': 'nan'})
        self.assertFalse(result['passed'])
        self.assertEqual(calls, [])
        self.assertIn('RHG_SUPPORT_REOPEN_TIMEOUT_S', str(result['failures']))


if __name__ == '__main__':
    unittest.main()
