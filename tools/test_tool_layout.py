"""Exercise public tools after moving the generation source under src/."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


REPOSITORY = Path(__file__).resolve().parents[1]


class ToolLayoutTests(unittest.TestCase):
    def test_collection_queue_starts_from_another_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / 'config.json'
            config.write_text('{"min_free_gb":0}')
            env = dict(os.environ)
            env.pop('PYTHONPATH', None)
            result = subprocess.run([sys.executable, '-B',
                str(REPOSITORY / 'tools/collection/collection_queue.py'), '--config', str(config),
                '--dataset', str(root / 'dataset'), '--log-root', str(root / 'logs'),
                '--slots', 'one:-:-:', '--seed-base', '1', '--max-new', '0'], cwd=root, env=env,
                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_paper_validation_tools_accept_explicit_empty_input(self):
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, RHG_VALIDATION_ROOT=folder)
            env.pop('RHG_WORKSPACE_ROOT', None)
            for relative in ('paper_eval/validation/collect_validation.py',
                             'paper_eval/traversability/list_accepted.py'):
                result = subprocess.run([sys.executable, '-B', str(REPOSITORY / relative)],
                    cwd=folder, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((Path(folder) / 'accepted_scenes.json').read_text().strip(), '[]')

    def test_validation_reaudits_preferred_run_without_accepting_failed_geometry(self):
        import json
        utility = runpy.run_path(str(REPOSITORY / 'paper_eval/validation/collect_validation.py'))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, seed, status in [('x_old', 1, 'accepted_with_conventions'),
                    ('z_current', 1, 'accepted_with_conventions'), ('w_geometry', 2, 'generation_failed')]:
                run = root / name
                (run / 'run_01').mkdir(parents=True)
                (run / 'results.json').write_text(json.dumps([dict(seed=seed, status=status, elapsed_s=5)]))
                (run / 'run_01/layout_conventions.json').write_text(json.dumps({'manifest':str(run / 'manifest.json')}))

            def audit(command, **kwargs):
                manifest = Path(command[command.index('--manifest') + 1])
                passed = manifest.parent.name == 'w_geometry'
                report = dict(passed=passed, fail_count=0 if passed else 1, warn_count=0,
                    findings=[] if passed else [dict(rule='fixture_clearance', severity='fail')])
                Path(command[command.index('--out') + 1]).write_text(json.dumps(report))
                if kwargs.get('check') and not passed:
                    raise subprocess.CalledProcessError(2, command)
                return subprocess.CompletedProcess(command, 0 if passed else 2)

            with patch.dict(os.environ, RHG_VALIDATION_ROOT=folder), patch('subprocess.run', audit), patch('builtins.print'):
                utility['main']()
            rows = json.loads((root / 'final_table.json').read_text())
        self.assertEqual([row['run'] for row in rows], ['z_current', 'w_geometry'])
        self.assertEqual([row['status'] for row in rows],
            ['visibility_passed_conventions_failed', 'generation_failed'])

    def test_validation_records_real_conventions_failure(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            run = root / 'z_case'
            (run / 'run_01').mkdir(parents=True)
            (run / 'results.json').write_text(json.dumps([
                dict(seed=1, status='accepted_with_conventions', elapsed_s=1)]))
            manifest = run / 'manifest.json'
            manifest.write_text(json.dumps(dict(
                floor_plan=dict(wall_thickness_m=.2, doors=[], rooms=[dict(
                    room_id='master', room_type='master_bedroom', bounds_m=[0, 0, 4, 4])]),
                entities=[dict(entity_id='bed', role='bed', room_id='master',
                    center_xy_m=[2, 2], dimensions_m=[1.5, 2, 1], yaw_deg=90,
                    base_z_m=0, world_front_vector_xy=[1, 0])])))
            (run / 'run_01/layout_conventions.json').write_text(json.dumps({'manifest': str(manifest)}))
            result = subprocess.run([sys.executable, '-B',
                str(REPOSITORY / 'paper_eval/validation/collect_validation.py')],
                cwd=root, env={**os.environ, 'RHG_VALIDATION_ROOT': folder},
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = json.loads((root / 'final_table.json').read_text())
            self.assertEqual(rows[0]['status'], 'visibility_passed_conventions_failed')
            self.assertGreater(rows[0]['fails'], 0)

    def test_envelope_eval_help_loads_source_dependencies(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, '-B',
                str(REPOSITORY / 'paper_eval/envelope/run_envelope_eval.py'), '--help'],
                cwd=folder, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--manifest', result.stdout)

    def test_trial_runner_uses_public_stages_and_explicit_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            snapshot = root / 'checkout'
            snapshot.mkdir()
            (snapshot / 'scene_workflow.py').write_text(
                'import os,pathlib,sys\n'
                'case=pathlib.Path(sys.argv[sys.argv.index("--case")+1]).resolve()\n'
                'assert case.is_relative_to((pathlib.Path(__file__).parent/"src/engine/runs").resolve())\n'
                'with pathlib.Path(os.environ["STAGE_LOG"]).open("a") as f: f.write(sys.argv[1]+"\\n")\n')
            plans = root / 'plans'
            plans.mkdir()
            (plans / 'fixture.json').write_text('{"plans":[]}')
            env = dict(os.environ, RHG_TRIAL_HOME=str(root / 'out'),
                RHG_TRIAL_SNAPSHOT=str(snapshot), STAGE_LOG=str(root / 'stages.txt'))
            env.pop('RHG_TRIAL_DRIVER', None)
            env.pop('RHG_WORKSPACE_ROOT', None)
            result = subprocess.run(['bash', str(REPOSITORY / 'tools/rplan/run_trials.sh'),
                str(plans), 'check', 'fixture'], cwd=root, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / 'stages.txt').read_text().splitlines(),
                             ['build-shell', 'prepare', 'execute'])

    def test_screening_workers_accept_repository_and_source_directories(self):
        for directory in ('rplan', 'rplan_library'):
            with self.subTest(tool=directory), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = root / 'src'
                helpers = source / 'engine/source/scripts/internal/scene_generation'
                helpers.mkdir(parents=True)
                (source / 'build_native_shell_case.py').write_text('MARKER = "adapter"\n')
                (helpers / 'rhg_task_contract_generate_v16_1p_procedural_pure.py').write_text('MARKER = "native"\n')
                script = REPOSITORY / 'tools' / directory / 'screen_library.py'
                for requested in (root, source):
                    code = ('import runpy,sys; m=runpy.run_path(sys.argv[1]); '
                            'm["init_worker"](sys.argv[2]); '
                            'assert sys.modules["build_native_shell_case"].MARKER == "adapter"; '
                            'assert sys.modules["rhg_task_contract_generate_v16_1p_procedural_pure"].MARKER == "native"')
                    result = subprocess.run([sys.executable, '-B', '-c', code, str(script), str(requested)],
                                            cwd=root, env={**os.environ, 'TMPDIR': folder}, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_cache_prewarmer_can_load_source_helpers_from_another_directory(self):
        script = REPOSITORY / 'tools/collection/prewarm_cache.py'
        code = ('import runpy,sys; m=runpy.run_path(sys.argv[1]); '
                'assert m["_selected_pairs"]({"entities":[{"asset_id":"fixture","role":"sofa"}]}) '
                '== {("fixture","sofa")}')
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, '-B', '-c', code, str(script)],
                                    cwd=folder, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_regression_wrapper_discovers_project_and_native_tests(self):
        wrapper = runpy.run_path(str(REPOSITORY / 'tools/asset_curation/run_regression_unittest_wrapper.py'))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for relative in ('tests/test_widget.py', 'src/engine/tests/test_native.py'):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('')
            found = {relative for _, relative in wrapper['discover'](root)}
        self.assertEqual(found, {'tests/test_widget.py', 'src/engine/tests/test_native.py'})

    def test_regression_wrapper_imports_source_modules_in_project_tests(self):
        wrapper = runpy.run_path(str(REPOSITORY / 'tools/asset_curation/run_regression_unittest_wrapper.py'))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'src').mkdir()
            (root / 'tests').mkdir()
            (root / 'src/widget.py').write_text('VALUE = 42\n')
            (root / 'tests/test_widget.py').write_text(
                'import unittest, widget\n'
                'class TestWidget(unittest.TestCase):\n'
                '    def test_value(self): self.assertEqual(widget.VALUE, 42)\n')
            result = wrapper['run_one'](root, 'tests/test_widget.py', sys.executable)
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(result['ran'], 1)

    def test_shell_screening_uses_public_launcher_without_external_driver(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'src/engine').mkdir(parents=True)
            (root / 'scene_workflow.py').write_text(
                'import json,pathlib,sys\n'
                'assert sys.argv[1] == "build-shell"\n'
                'case=pathlib.Path(sys.argv[sys.argv.index("--case")+1])\n'
                'case.mkdir(parents=True)\n'
                '(case/"native_shell_result.json").write_text(json.dumps({"passed":True}))\n')
            library = root / 'library.json'
            library.write_text('{"plans":[{"plan_id":"fixture"}]}')
            report = root / 'report.json'
            env = dict(os.environ, RHG_ROOTFS='data/rootfs', RHG_BLENDER='data/blender')
            env.pop('RHG_RPLAN_DRIVER_DIR', None)
            result = subprocess.run([sys.executable, '-B', str(REPOSITORY / 'tools/rplan/shell_check.py'),
                '--tree', str(root), '--library', str(library), '--count', '0', '--workers', '1',
                '--out', str(report)], cwd=root, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            import json
            self.assertEqual(json.loads(report.read_text())['passed'], 1)
            self.assertEqual(list((root / 'src/engine/runs').iterdir()), [])


if __name__ == '__main__':
    unittest.main()
