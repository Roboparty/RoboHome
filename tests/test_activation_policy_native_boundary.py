"""Controller rejection-cache policy survives retries but never reaches native config."""
import copy
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
sys.path[:0] = [str(ROOT), str(ROOT/'engine'),
    str(ROOT/'engine/source/scripts/internal/scene_generation/real_assets')]
import activation_rejection_cache as cache
import layout_recovery as recovery
import test_native_recovery_evidence as evidence
from runtime_configuration import load_configuration
from search_bridge import compile_search_runtime


class ActivationPolicyNativeBoundaryTests(unittest.TestCase):
    def roundtrip(self, policy):
        fixture = evidence.SameCaseMaterialCacheTests()
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        server = evidence.server
        template = dict(fixture.runtime, seed=7, activation_negative_cache=policy,
            door_physics_policy='disabled', native_articulation_policy='disabled',
            door_leaf_fallback_policy='open_internal_v1',
            layout_recovery_budget=dict(max_attempts=12, max_elapsed_s=3600))
        original_template = copy.deepcopy(template)
        runtime = compile_search_runtime(template, {})
        previous = fixture.case/'attempt_01'
        runtime_path = previous/'runtime.json'; server.save(runtime_path, runtime)
        original_bytes = runtime_path.read_bytes()
        request_path = previous/'request.json'; server.save(request_path, {})
        args = SimpleNamespace(source=fixture.source, runtime=runtime_path,
            request=request_path, output=previous/'generated')
        observed = []
        def invoke(argv, *args, **kwargs):
            # Follow the actual native() argv to the strict native loader.
            native_path = Path(argv[argv.index('--config')+1])
            supplied = server.load(native_path)
            self.assertNotIn('activation_negative_cache', supplied)
            loaded = load_configuration(native_path, fixture.source)
            self.assertEqual(loaded['door_leaf_fallback_policy'], 'open_internal_v1')
            observed.append(native_path)
            return dict(exit_code=1, timed_out=False, cleanup_passed=True)
        command = Mock(side_effect=invoke)
        with patch.object(server, 'ROOT', fixture.root), \
                patch.object(server, 'runtime_environment', return_value={}), \
                patch.dict(sys.modules, process_control=SimpleNamespace(execute_command=command)):
            self.assertEqual(server.native(args), 1)
        self.assertEqual(len(observed), 1)
        self.assertEqual(runtime_path.read_bytes(), original_bytes)
        self.assertEqual(template, original_template)
        proof = server.load(previous/'runtime_adapter_provenance.json')
        self.assertIn('activation_negative_cache', proof['removed_adapter_keys'])
        self.assertEqual(proof['input_runtime_sha256'], server.digest(runtime_path))
        self.assertEqual(proof['native_runtime_sha256'], server.digest(observed[0]))
        self.assertIs(server.load(runtime_path)['activation_negative_cache'], policy)

        # Enter the real recovery environment and _prepare_retry runtime reload.
        # Stop exactly at dynamic preparation, before any asset/native work.
        for name in ('source_request', 'desired_scene_spec', 'runtime-prep',
                     'robot_task_intent', 'deferred_requirements', 'input_provenance'):
            server.save(fixture.case/(name+'.json'), {})
        server.save(previous/'dynamic_selection.json', dict(case_id='case', request_fingerprint='request'))
        server.save(previous/'furnishing_fulfillment.json', {})
        captured = []
        class PreparationObserved(Exception):
            pass
        def prepare(runtime, *args, **kwargs):
            self.assertNotIn('RHG_ACTIVATION_NEGATIVE_CACHE', os.environ)
            cache.configure(runtime)
            self.assertIs(runtime['activation_negative_cache'], policy)
            self.assertIs(cache.enabled(dict(runtime, artifact_cache_root=str(fixture.root/'artifacts'))), policy)
            captured.append(runtime)
            raise PreparationObserved()
        with patch.dict(os.environ, {'RHG_ACTIVATION_NEGATIVE_CACHE': '0' if policy else '1'}), \
                patch('dynamic_selection.prepare_dynamic_domains', side_effect=prepare):
            with self.assertRaises(PreparationObserved):
                recovery.prepare_retry(fixture.case, previous, fixture.case/'attempt_02',
                    dict(status='retry_same_style_function_pool'),
                    dict(attempt=str(previous/'execution')), ROOT/'engine')
        self.assertEqual(len(captured), 1)
        self.assertEqual(runtime_path.read_bytes(), original_bytes)

    def test_enabled_policy_crosses_chain_native_and_recovery_boundaries(self):
        self.roundtrip(True)

    def test_disabled_policy_crosses_chain_native_and_recovery_boundaries(self):
        self.roundtrip(False)


if __name__ == '__main__':
    unittest.main()
