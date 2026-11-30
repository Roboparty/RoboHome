"""Same-shell search followup contracts; no server generation is launched."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engine.real_test import run_search_followup as followup


class SearchFollowupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.case = self.root / 'prepared/case_2026102401'
        self.case.mkdir(parents=True)
        self.output = self.root / 'followups/seed01/execution_followup_01'
        self.blender = self.root / 'original-blender'
        self.cached = self.root / 'cached-blender'
        self.blender.write_bytes(b'identical Blender fixture')
        self.cached.write_bytes(self.blender.read_bytes())
        self.runtime = dict(seed=2026102401, material_seed=987, rplan_index=17,
            rplan_sampling='indexed_quality', rplan_seeds=_fixture_path('original/floorplan.json'), scene_count=1,
            baseline_root=str(self.case / 'layout'), blender=str(self.blender),
            python=_fixture_path('original/venv/bin/python'), usage_ledger=str(self.case / 'usage.json'),
            out_root=_fixture_path('old/generated'), cache_root=_fixture_path('old/cache'), jobs_root=_fixture_path('old/jobs'),
            mdl_bake_cache=_fixture_path('old/mdl'), cuda_kernel_cache_root=_fixture_path('old/cuda'),
            joint_request=str(self.case / 'request.json'), threads=12,
            custom_policy=dict(keep=True), render_device='CPU', gpu='')
        self.entities = [dict(entity_id='entity_%02d' % i, room_id='room_%d' % (i % 7),
            role='chair', procedural_kind='chair', preferred_center_xy_m=[float(i), 1.],
            preferred_yaw_deg=90., installation_height_m=0.) for i in range(55)]
        self.request = dict(schema='rhg.scene_request.v1', mode='pool', task_kind='scene_generation',
            task_text='Keep exact task text', floor_plan_sha256='a' * 64,
            entities=self.entities, furniture=[dict(entity_id=e['entity_id'],
                candidate_asset_ids=['asset-a', 'asset-b']) for e in self.entities],
            search=dict(max_nodes_per_room=30000, max_seconds_per_room=120, grid_step_m=.4),
            custom_field=dict(untouched=[1, 2]))
        self.shell = self.case / 'layout/fullhome_asset_v16_000'
        self.shell.mkdir(parents=True)
        manifest = dict(scene_id='fullhome_asset_v16_000', entities=self.entities,
            floor_plan=dict(rooms=[dict(room_id='room_%d' % i) for i in range(7)]))
        for name in ('composition_manifest.runtime.json', 'SceneManifest.v16.json'):
            self.save(self.shell / name, manifest)
        self.save(self.shell / 'blender_report.json', dict(passed=True))
        (self.shell / 'fullhome_asset_v16_000.blend').write_bytes(b'original shell fixture')
        self.save(self.case / 'runtime.json', self.runtime)
        self.save(self.case / 'request.json', self.request)
        self.save(self.case / 'usage.json', dict(counts={'asset-a': 3}, scenes={}))
        self.save(self.case / 'request_semantic_audit.json', dict(passed=True, checked_count=55))
        self.save(self.case / 'chain_config.json', followup.three.chain_config(self.case))
        (self.case / 'execution').mkdir()
        self.save(self.case / 'execution/result.json', dict(status='generation_failed'))
        self.pin_case()
        self.original = self.inventory(self.case)
        self.root_patch = patch.object(followup, 'ROOT', self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)

    def save(self, path, value):
        followup.adapter.save(path, value)

    def inventory(self, root):
        return {str(path): followup.adapter.digest(path) for path in root.rglob('*') if path.is_file()}

    def pin_case(self):
        pins = self.inventory(self.case)
        pins.pop(str(self.case / 'prepared.json'), None)
        self.save(self.case / 'prepared.json', dict(prepared=True, seed=2026102401,
                                                  input_sha256=pins))

    def args(self, execute=False):
        return SimpleNamespace(prepared_case=self.case, output=self.output,
                               blender=self.cached, execute=execute)

    def test_request_changes_only_functional_children_flag(self):
        original = copy.deepcopy(self.request)
        request, audit = followup.derive_request(self.request)
        self.assertEqual(self.request, original)
        self.assertTrue(request['search'].pop('functional_children_first'))
        self.assertEqual(request, original)
        self.assertEqual(audit['changed_fields'], ['search.functional_children_first'])
        self.assertEqual(request['furniture'], original['furniture'])

    def test_missing_search_is_added_without_mutating_original(self):
        request = copy.deepcopy(self.request)
        request.pop('search')
        derived, _ = followup.derive_request(request)
        self.assertEqual(derived.pop('search'), dict(functional_children_first=True))
        self.assertEqual(derived, request)

    def test_runtime_keeps_seed_rplan_baseline_and_all_nonpath_settings(self):
        runtime = followup.derive_runtime(self.runtime, self.output, self.cached)
        for key in ('seed', 'material_seed', 'rplan_index', 'rplan_sampling', 'rplan_seeds',
                    'baseline_root', 'custom_policy', 'python', 'threads'):
            self.assertEqual(runtime[key], self.runtime[key])
        for key in followup.WRITABLE_RUNTIME_KEYS:
            self.assertTrue(runtime[key].startswith(str(self.output)))
        self.assertEqual(runtime['blender'], str(self.cached))
        self.assertEqual(runtime['joint_request'], str(self.output / 'request.json'))

    def test_prepared_hash_or_seed_tampering_blocks_before_output_creation(self):
        self.save(self.case / 'runtime.json', dict(self.runtime, seed=2026102402))
        with self.assertRaises(ValueError):
            followup.run(self.args(True))
        self.assertFalse(self.output.exists())
        self.pin_case()
        with self.assertRaisesRegex(ValueError, 'seed'):
            followup.run(self.args(True))
        self.assertFalse(self.output.exists())

    def test_shell_count_and_baseline_mismatch_are_rejected(self):
        self.save(self.case / 'runtime.json', dict(self.runtime, baseline_root=_fixture_path('old/other-shell')))
        self.pin_case()
        with self.assertRaisesRegex(ValueError, 'baseline'):
            followup.run(self.args(True))

    def test_blender_override_requires_identical_bytes(self):
        value = followup.verify_blender(self.runtime, self.cached)
        self.assertTrue(value['same_sha256'])
        self.cached.write_bytes(b'different version')
        with self.assertRaisesRegex(ValueError, 'Blender'):
            followup.verify_blender(self.runtime, self.cached)

    def test_config_retains_strict_geometry_and_bounded_native_repairs(self):
        bundle = followup.build_plan(self.args())
        config = bundle['config']
        self.assertEqual(config['generation']['timeout_s'], 2700)
        self.assertEqual(config['repair_execution'], dict(enabled=True, max_attempts=2, total_timeout_s=7200))
        self.assertTrue(config['geometry_validation']['enabled'])
        self.assertEqual(config['geometry_validation']['blender'], str(self.cached))
        self.assertEqual(config['manifest'], str(self.shell / 'composition_manifest.runtime.json'))
        self.assertIn('native', config['generation']['command'])
        self.assertNotIn('run_three_houses.py', ' '.join(config['generation']['command']))
        self.assertEqual(bundle['room_count'], 7)
        self.assertEqual(bundle['entity_count'], 55)

    def test_dry_run_does_not_launch_or_write_anything(self):
        with patch.object(followup.three, 'stage', side_effect=AssertionError('no launches')), redirect_stdout(io.StringIO()):
            self.assertEqual(followup.run(self.args()), 0)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.inventory(self.case), self.original)

    def test_output_inside_prepared_case_and_existing_output_are_refused(self):
        for output in (self.case / 'new-followup', self.case):
            args = self.args()
            args.output = output
            with self.subTest(output=output), self.assertRaises(ValueError):
                followup.run(args)
        self.output.mkdir(parents=True)
        with self.assertRaises(FileExistsError):
            followup.run(self.args(True))

    def test_execute_keeps_old_case_and_copies_usage_with_outer_timeout_evidence(self):
        calls = []
        def stage(root, name, command, timeout, environment):
            calls.append((root, name, command, timeout, environment))
            self.save(Path(root) / 'execution/result.json', dict(
                status='generation_completed_pending_geometry_review', geometry_passed=False))
            return dict(exit_code=1, timed_out=False, cleanup_passed=True, scope_passed=False)
        with patch.object(followup.three, 'stage', side_effect=stage), redirect_stdout(io.StringIO()):
            self.assertEqual(followup.run(self.args(True)), 1)
        self.assertEqual(calls[0][3], 8000)
        self.assertIn(str(self.output / 'execution'), calls[0][2])
        self.assertEqual((self.output / 'usage.json').read_bytes(), (self.case / 'usage.json').read_bytes())
        self.assertEqual(self.inventory(self.case), self.original)
        result = followup.adapter.load(self.output / 'followup_result.json')
        self.assertTrue(result['prepared_inputs_unchanged'])
        self.assertFalse(result['shell_regenerated'])
        self.assertFalse(result['whole_task_acceptance'])
        self.assertEqual(result['pipeline_result']['status'], 'generation_completed_pending_geometry_review')

    def test_native_wrapper_patches_only_process_local_adapter_and_restores_it(self):
        runtime_path = self.root / 'native-runtime.json'
        self.save(runtime_path, dict(blender=str(self.cached)))
        args = SimpleNamespace(source=followup.three.SOURCE, runtime=runtime_path,
            request=self.case / 'request.json', output=self.root / 'native/generated',
            isolation=self.root / 'native/runtime', blender=self.cached,
            blender_sha256=followup.adapter.digest(self.cached))
        original_blender = followup.adapter.BLENDER
        original_environment = followup.adapter.runtime_environment
        before_environment = dict(os.environ)
        def native(args):
            self.assertEqual(followup.adapter.BLENDER, self.cached)
            environment = followup.adapter.runtime_environment(followup.ROOT, native=True)
            self.assertTrue(environment['XDG_CACHE_HOME'].startswith(str(args.isolation)))
            commands = followup.adapter.native_commands(args.source, args.runtime, args.request, args.output)
            self.assertEqual(commands[0][-2:], ['--stop-after', 'assemble'])
            self.assertEqual(commands[1][0], str(self.cached))
            return 0
        with patch.object(followup.adapter, 'native', side_effect=native):
            self.assertEqual(followup.native(args), 0)
        self.assertEqual(followup.adapter.BLENDER, original_blender)
        self.assertIs(followup.adapter.runtime_environment, original_environment)
        self.assertEqual(dict(os.environ), before_environment)

    def test_direct_cli_help(self):
        result = subprocess.run([sys.executable, '-B', followup.__file__, '--help'],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--prepared-case', result.stdout)
        self.assertIn('--blender', result.stdout)


if __name__ == '__main__':
    unittest.main()
