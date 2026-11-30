"""Fresh-case boundaries without server generation or Blender dependencies."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from engine.real_test import run_three_houses as runner


class ThreeCaseRunnerTests(unittest.TestCase):
    def prepared_fixture(self, root):
        cases = []
        for seed in runner.SEEDS:
            case = root / ('case_' + str(seed))
            case.mkdir()
            runner.adapter.save(case / 'runtime.json', dict(seed=seed))
            runner.adapter.save(case / 'chain_config.json', runner.chain_config(case))
            cases.append(dict(seed=seed, path=str(case), prepared=True,
                input_sha256={str(case / name): runner.adapter.digest(case / name)
                              for name in ('runtime.json', 'chain_config.json')}))
        runner.adapter.save(root / 'three_cases.json', dict(schema=runner.SCHEMA,
            root=str(root), cases=cases))
        return Path(cases[0]['path'])

    def test_pending_geometry_keeps_saved_scene_and_independent_render_commands(self):
        import run_chain
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            case = self.prepared_fixture(root)
            program = '\n'.join([
                'import json,pathlib,sys', 'case=pathlib.Path(sys.argv[1])',
                'scene=case/"execution/chain/round_01/attempt_01/generated/fullhome_asset_v16_000"',
                'scene.mkdir(parents=True)',
                '(scene/"composition_manifest.runtime.json").write_text(json.dumps(dict(scene_id="fixture",entities=[],floor_plan=dict(rooms=[]))))',
                '(scene/"fixture.blend").write_bytes(b"fresh fixture only")',
                '(case/"execution/result.json").write_text(json.dumps(dict(status="generation_completed_pending_geometry_review",geometry_current=False,geometry_passed=False,output_contract_passed=False)))',
                'raise SystemExit(1)',
            ])
            with patch.object(run_chain, 'base_identity', return_value=dict(passed=True)), patch.object(
                    runner, 'execution_command', return_value=[sys.executable, '-c', program, str(case)]), redirect_stdout(io.StringIO()):
                code = runner.main(['execute', '--prepared', str(root), '--case', str(runner.SEEDS[0]), '--execute'])
            self.assertEqual(code, 1)
            result = runner.adapter.load(case / 'execute_result.json')
            self.assertEqual(result['command']['exit_code'], 1)
            self.assertEqual(len(result['scenes']), 1)
            self.assertEqual(len(result['render_commands']), 1)
            self.assertFalse(result['geometry_passed'])
            self.assertFalse(result['whole_task_acceptance'])
            self.assertFalse((case / 'diagnostic_render').exists())
            with self.assertRaises(FileExistsError):
                runner.main(['execute', '--prepared', str(root), '--case', str(runner.SEEDS[0]), '--execute'])

    def test_render_runs_without_geometry_acceptance_and_validates_saved_artifacts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            case = self.prepared_fixture(root)
            scene = case / 'execution/chain/round_01/attempt_01/generated/fullhome_asset_v16_000'
            scene.mkdir(parents=True)
            runner.adapter.save(scene / 'composition_manifest.runtime.json', dict(scene_id='fixture'))
            (scene / 'fixture.blend').write_bytes(b'fresh fixture only')
            commands = runner.render_commands(case)
            program = '\n'.join([
                'import hashlib,json,pathlib,sys',
                'scene,out=map(pathlib.Path,sys.argv[1:])', 'out.mkdir(parents=True)',
                '(out/"image.png").write_bytes(b"fixture output only")',
                'sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()',
                'receipt=dict(render_completed=True,source_unchanged=True,passed=False,source_manifest_sha256=sha(scene/"composition_manifest.runtime.json"),source_sha256=sha(scene/"fixture.blend"),files_sha256={"image.png":sha(out/"image.png")})',
                '(out/"wholehouse_visibility_evidence.json").write_text(json.dumps(receipt))',
            ])
            commands[0]['command'] = [sys.executable, '-c', program, str(scene), commands[0]['output']]
            with patch.object(runner, 'render_commands', return_value=commands), redirect_stdout(io.StringIO()):
                code = runner.main(['render', '--prepared', str(root), '--case', str(runner.SEEDS[0]), '--execute'])
            self.assertEqual(code, 0)
            result = runner.adapter.load(case / 'render_result.json')
            self.assertTrue(result['passed'])
            self.assertFalse(result['commands'][0]['visibility_passed'])
            self.assertFalse(result['whole_task_acceptance'])
            self.assertFalse(result['physical_qualified'])

    def test_preparation_uses_pidfd_supervisor_and_preserves_native_venv_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            case = Path(temporary)
            venv = case / 'venv-python'
            venv.symlink_to(sys.executable)
            command = runner.prepare_command(case)
            self.assertEqual(command[0], runner.SUPERVISOR)
            self.assertIn('_prepare-case', command)
            self.assertEqual(runner.generation_interpreter(venv), str(venv.absolute()))
            self.assertNotEqual(runner.generation_interpreter(venv), str(venv.resolve()))
            env = runner.case_environment(case)
            self.assertIn(str(runner.ROOT / 'supervisor_site'), env['PYTHONPATH'])
            self.assertIn(str(runner.ROOT / 'inputs/native_site'),
                          runner.case_environment(case, native=True)['PYTHONPATH'])

    def test_fixed_seeds_and_isolated_cpu_runtime(self):
        self.assertEqual(runner.SEEDS, (2026102401, 2026102402, 2026102403))
        original = dict(seed=99, baseline_root=_fixture_path('old/scene'), cache_root=_fixture_path('old/cache'),
                        joint_request=_fixture_path('old/request.json'), material_seed=99)
        before = copy.deepcopy(original)
        runtimes = [runner.case_runtime(original, Path(_fixture_path('new')) / str(seed), seed)
                    for seed in runner.SEEDS]
        self.assertEqual(original, before)
        for seed, runtime in zip(runner.SEEDS, runtimes):
            self.assertEqual(runtime['seed'], seed)
            self.assertEqual(runtime['material_seed'], seed)
            self.assertEqual(runtime['rplan_sampling'], 'qualified_random')
            self.assertIsNone(runtime['rplan_index'])
            self.assertIsNone(runtime['joint_request'])
            self.assertEqual(runtime['render_device'], 'CPU')
            self.assertEqual(runtime['gpu'], '')
            self.assertTrue(runtime['baseline_root'].startswith(str(Path(_fixture_path('new')) / str(seed))))
        self.assertEqual(len({r['cache_root'] for r in runtimes}), 3)

    def test_projection_uses_fresh_semantics_and_full_inventory(self):
        manifest = dict(floor_plan=dict(rooms=[dict(room_id='kitchen')]), entities=[dict(
            entity_id='fresh_bowl', room_id='kitchen', role='vase',
            procedural_kind='small_bowl', center_xy_m=[1., 2.], yaw_deg=45.,
            dimensions_m=[.2, .2, .1])])
        request, receipt = runner.project_request(manifest,
            {'bowl': ['asset-b', 'asset-a']},
            semantic_key=lambda e: 'bowl' if e.get('procedural_kind') == 'small_bowl' else e['role'])
        self.assertEqual(request['furniture'], [dict(entity_id='fresh_bowl',
            candidate_asset_ids=['asset-a', 'asset-b'])])
        self.assertEqual(request['entities'][0]['procedural_kind'], 'small_bowl')
        self.assertNotIn('dimensions_m', request['entities'][0])
        self.assertEqual(request['entities'][0]['preferred_center_xy_m'], [1., 2.])
        self.assertTrue(receipt['passed'])
        self.assertEqual(receipt['source_semantic_keys'], {'fresh_bowl': 'bowl'})
        with self.assertRaisesRegex(ValueError, 'same-semantic'):
            runner.project_request(manifest, {'vase': ['wrong']},
                semantic_key=lambda e: 'bowl')

    def test_projection_rejects_missing_relations_and_nonfinite_poses(self):
        entity = dict(entity_id='fresh', room_id='room', role='table',
                      center_xy_m=[0., 0.], yaw_deg=0.)
        for extra in (dict(support_entity_id='old'), dict(center_xy_m=[float('nan'), 0.]),
                      dict(room_id='missing')):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                runner.project_request(dict(floor_plan=dict(rooms=[dict(room_id='room')]),
                    entities=[dict(entity, **extra)]), {'table': ['asset']},
                    semantic_key=lambda e: e['role'])

    def test_chain_uses_native_adapter_and_bounded_same_seed_repair(self):
        config = runner.chain_config(Path(_fixture_path('case')))
        command = config['generation']['command']
        self.assertIn('native', command)
        self.assertIn('{runtime}', command)
        self.assertIn('{source_root}', command)
        self.assertEqual(config['max_attempts'], 2)
        self.assertEqual(config['repair_execution'], dict(enabled=True, max_attempts=2,
                                                        total_timeout_s=runner.REPAIR_TIMEOUT_S))
        self.assertTrue(config['geometry_validation']['enabled'])
        self.assertNotIn('render', config['wholehouse'])

    def test_native_commands_retain_assembly_75_contract(self):
        commands = runner.adapter.native_commands(runner.ROOT / 'source', _fixture_path('r'), _fixture_path('q'), _fixture_path('o'))
        self.assertEqual(commands[0][-2:], ['--stop-after', 'assemble'])
        self.assertIn('verify_saved_blend.py', ' '.join(commands[1]))
        self.assertIn('verify_metric_layout.py', ' '.join(commands[2]))
        self.assertIn('verify_scene_geometry.py', ' '.join(commands[3]))
        self.assertTrue(runner.adapter.scope_passed(dict(exit_code=75, timed_out=False,
                                                        cleanup_passed=True), (75,)))

    def test_environment_isolated_and_restored(self):
        before = dict(os.environ)
        with tempfile.TemporaryDirectory() as temporary:
            temporary = str(Path(temporary).resolve())
            env = runner.case_environment(Path(temporary), gpu='GPU-test')
            self.assertEqual(env['CUDA_VISIBLE_DEVICES'], 'GPU-test')
            self.assertTrue(env['XDG_CACHE_HOME'].startswith(temporary))
            self.assertTrue(env['BLENDER_USER_CONFIG'].startswith(temporary))
            self.assertIn(str(runner.ROOT / 'source'), env['PYTHONPATH'])
            with runner.environment_scope(env):
                self.assertEqual(os.environ['CUDA_VISIBLE_DEVICES'], 'GPU-test')
            self.assertEqual(dict(os.environ), before)

    def test_stage_keeps_nonzero_receipt_and_log(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = runner.stage(root, 'failed', [sys.executable, '-c',
                'print("fresh diagnostic"); raise SystemExit(7)'], 5,
                runner.case_environment(root))
            self.assertFalse(result['scope_passed'])
            self.assertEqual(result['exit_code'], 7)
            self.assertIn('fresh diagnostic', (root / 'failed.log').read_text())
            self.assertEqual(json.loads((root / 'failed.receipt.json').read_text())['exit_code'], 7)

    def test_fresh_root_rejects_reuse_and_source_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'fresh'
            runner.fresh_directory(root)
            with self.assertRaises(FileExistsError):
                runner.fresh_directory(root)
        with self.assertRaises(ValueError):
            runner.fresh_directory(runner.ROOT / 'source' / 'forbidden_three_cases')

    def test_scene_discovery_excludes_shells_and_preserves_failed_generation(self):
        with tempfile.TemporaryDirectory() as temporary:
            case = Path(temporary)
            for path in (case / 'layout/fullhome_asset_v16_000',
                         case / 'execution/chain/attempt_01/generated/fullhome_asset_v16_000',
                         case / 'execution/chain/round_02/attempt_01/generated/fullhome_asset_v16_000'):
                path.mkdir(parents=True)
                (path / 'composition_manifest.runtime.json').write_text(json.dumps(dict(scene_id='house')))
                (path / 'house.blend').write_bytes(b'fixture')
            self.assertEqual(runner.generated_scenes(case),
                [case / 'execution/chain/attempt_01/generated/fullhome_asset_v16_000',
                 case / 'execution/chain/round_02/attempt_01/generated/fullhome_asset_v16_000'])

    def test_render_plan_is_available_for_pending_geometry_and_explicit_gpu_uuid(self):
        with tempfile.TemporaryDirectory() as temporary:
            case = Path(temporary)
            scene = case / 'execution/chain/round_01/attempt_01/generated/fullhome_asset_v16_000'
            scene.mkdir(parents=True)
            (scene / 'composition_manifest.runtime.json').write_text('{"scene_id":"house"}')
            (scene / 'house.blend').write_bytes(b'fixture')
            # No strict geometry result or accepted output contract exists.
            plan = runner.render_commands(case, gpu_uuid='GPU-01234567-89ab-cdef-0123-456789abcdef')
            self.assertEqual(len(plan), 1)
            self.assertIn('--device', plan[0]['command'])
            self.assertEqual(plan[0]['command'][plan[0]['command'].index('--device') + 1], 'GPU')
            self.assertEqual(plan[0]['scene'], str(scene))
            self.assertFalse(plan[0]['physical_qualified'])

    def test_render_deadline_contains_renderer_budget_and_startup(self):
        args = runner.parser().parse_args(['render', '--prepared', _fixture_path('fresh')])
        with patch.object(runner, 'generated_scenes', return_value=[Path(_fixture_path('fresh/scene'))]):
            command = runner.render_commands(Path(_fixture_path('fresh')))[0]['command']
        budget = float(command[command.index('--time-budget-s') + 1])
        self.assertGreaterEqual(args.timeout_s, budget + 120.)

    def test_render_gpu_rejects_numeric_or_ambiguous_device(self):
        for value in ('0', '1,2', 'all', 'GPU-'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                runner.validate_gpu_uuid(value)

    def test_execution_config_enables_repairs_without_rewriting_prepared_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            case = Path(temporary)
            config = runner.chain_config(case)
            config.update(max_attempts=1, repair_execution=dict(enabled=False))
            path = case / 'chain_config.json'
            runner.adapter.save(path, config)
            before = path.read_bytes()
            effective = runner.write_execution_config(case)
            self.assertEqual(path.read_bytes(), before)
            current = runner.adapter.load(effective)
            self.assertEqual(current['max_attempts'], 2)
            self.assertEqual(current['repair_execution']['total_timeout_s'], runner.REPAIR_TIMEOUT_S)
            self.assertIn(str(effective), runner.execution_command(case))

    def test_render_evidence_requires_actual_bound_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            artifact = output / 'image.png'
            artifact.write_bytes(b'fixture image bytes')
            evidence = dict(files_sha256={'image.png': runner.adapter.digest(artifact)})
            runner.verify_render_files(output, evidence)
            artifact.write_bytes(b'changed')
            with self.assertRaises(ValueError):
                runner.verify_render_files(output, evidence)
            with self.assertRaises(ValueError):
                runner.verify_render_files(output, dict(files_sha256={'../escape.png': '0' * 64}))

    def test_native_wrapper_uses_isolated_cache_paths_without_weakening_adapter(self):
        with tempfile.TemporaryDirectory() as temporary:
            case = Path(temporary)
            previous = runner.adapter.runtime_environment
            def native(args):
                environment = runner.adapter.runtime_environment(runner.ROOT, native=True)
                self.assertTrue(environment['XDG_CONFIG_HOME'].startswith(str(case.resolve())))
                self.assertEqual(environment['CUDA_VISIBLE_DEVICES'], '')
                return 0
            with patch.object(runner.adapter, 'native', side_effect=native):
                self.assertEqual(runner.main(['native', '--source', str(runner.SOURCE),
                    '--runtime', _fixture_path('runtime.json'), '--request', _fixture_path('request.json'),
                    '--output', _fixture_path('generated'), '--isolation', str(case)]), 0)
            self.assertIs(runner.adapter.runtime_environment, previous)

    def test_prepared_hash_verification_rejects_changed_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'request.json'
            source.write_text('{}')
            record = {str(source): runner.adapter.digest(source)}
            runner.verify_hashes(record)
            source.write_text('{"changed":true}')
            with self.assertRaisesRegex(ValueError, 'changed'):
                runner.verify_hashes(record)

    def test_dry_run_execute_does_not_create_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = dict(schema=runner.SCHEMA, root=str(root), cases=[])
            for seed in runner.SEEDS:
                case = root / str(seed)
                case.mkdir()
                manifest['cases'].append(dict(seed=seed, path=str(case), prepared=True,
                                             input_sha256={}))
            runner.adapter.save(root / 'three_cases.json', manifest)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(runner.main(['execute', '--prepared', str(root)]), 0)
            self.assertFalse(any(root.rglob('execution')))


if __name__ == '__main__':
    unittest.main()
