
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class RuntimeIdentityTests(unittest.TestCase):
    def test_effective_contract_accepts_only_the_default_collision_policy(self):
        from effective_contract import request_enrichments
        request = {'entities': []}
        runtime = {'candidate_selection_policy': 'eligible_role_pool'}
        self.assertEqual(request_enrichments(request, runtime, {})['collision_admission_policy'],
                         'disabled')
        self.assertNotIn('collision_admission_policy', request_enrichments(request, {}, {}))

    def test_native_children_keep_workspace_dependency_path(self):
        code = ROOT / 'source/scripts/internal/scene_generation/real_assets'
        sys.path.insert(0, str(code))
        from stable_pipeline import child_environment
        from runtime_configuration import DEFAULTS
        from real_test import run_three_houses as runner
        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder).resolve()
            template = dict(DEFAULTS, library_root=str(case / 'library'))
            runtime = runner.case_runtime(template, case, runner.SEEDS[0])
            runtime['joint_request'] = str(case / 'request.json')
            environment = child_environment(runtime, case)
        paths = environment.get('PYTHONPATH', '').split(os.pathsep)
        self.assertIn(str(ROOT / 'source'), paths)
        self.assertIn(str(ROOT / 'inputs/native_site'), paths)
        self.assertEqual(environment.get('RHG_COLLISION_ADMISSION_POLICY'), 'disabled')

    def test_native_timeout_covers_inline_stage_budget(self):
        from real_test.run_server_house import native_assembly_timeout, native_stage_timeouts, native_commands
        from real_test import run_three_houses as runner
        self.assertEqual(native_assembly_timeout({'stage_timeout_s': 3600}), 10800)
        budgets = native_stage_timeouts({'stage_timeout_s': runner.STAGE_TIMEOUT_S})
        self.assertEqual(len(budgets), len(native_commands(ROOT / 'source', _fixture_path('r'), _fixture_path('q'), _fixture_path('o'))))
        self.assertGreaterEqual(runner.GENERATION_TIMEOUT_S, sum(budgets)+600)
        self.assertGreaterEqual(runner.REPAIR_TIMEOUT_S, 2*runner.GENERATION_TIMEOUT_S+600)
        with self.assertRaises(ValueError):
            native_assembly_timeout({'stage_timeout_s': -1})

    def test_three_case_default_uses_current_runtime_and_consistent_budgets(self):
        from real_test import run_three_houses as runner
        args = runner.parser().parse_args(['prepare', '--output', _fixture_path('tmp/new-three-cases')])
        self.assertEqual(args.runtime_template, ROOT / 'inputs/runtime_template_v2.json')
        runtime = runner.case_runtime({}, Path(_fixture_path('tmp/new-case')), runner.SEEDS[0])
        self.assertEqual(runtime['stage_timeout_s'], 3600)
        config = runner.chain_config(Path(_fixture_path('tmp/new-case')))
        self.assertGreaterEqual(config['generation']['timeout_s'], 10800)
        self.assertGreater(config['repair_execution']['total_timeout_s'],
                           config['generation']['timeout_s'])

    def test_default_server_config_executes_only_current_workspace_scripts(self):
        from real_test import run_three_houses as runner
        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder).resolve()
            config = runner.chain_config(case)
            scene = case / 'execution/chain/attempt_01/generated/fullhome_asset_v16_000'
            scene.mkdir(parents=True)
            (scene / 'composition_manifest.runtime.json').write_text(json.dumps(dict(scene_id='synthetic')))
            (scene / 'synthetic.blend').write_bytes(b'synthetic command-building fixture; never executed')
            renders = runner.render_commands(case)
            self.assertEqual(len(renders), 1)
            commands = [config['generation']['command'], runner.execution_command(case), renders[0]['command']]
            self.assertEqual(Path(config['generation']['runtime_template']), case / 'runtime.json')
        for command in commands:
            scripts = [Path(arg).resolve() for arg in command if arg.endswith('.py')]
            self.assertTrue(scripts)
            self.assertTrue(all(ROOT in script.parents for script in scripts), scripts)
        self.assertEqual(runner.SOURCE, ROOT / 'source')

    def test_locked_request_gets_collision_gate_and_unknown_policy_is_rejected(self):
        from unittest.mock import patch
        code = ROOT / 'source/scripts/internal/scene_generation/real_assets'
        sys.path.insert(0, str(code))
        from joint_layout import load_request
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'request.json'
            request = dict(schema='rhg.scene_request.v1', mode='locked', task_text='Fixture',
                furniture=[dict(entity_id='bed', asset_id='pinned-bed')])
            path.write_text(json.dumps(request))
            with patch.dict('os.environ', {'RHG_COLLISION_ADMISSION_POLICY': 'source_solid_v1'}):
                self.assertEqual(load_request(path)['collision_admission_policy'], 'source_solid_v1')
            request['collision_admission_policy'] = 'bypass'
            path.write_text(json.dumps(request))
            with self.assertRaisesRegex(ValueError, 'collision_admission_policy'):
                load_request(path)
            request['collision_admission_policy'] = None
            path.write_text(json.dumps(request))
            with patch.dict('os.environ', {'RHG_COLLISION_ADMISSION_POLICY': 'source_solid_v1'}):
                with self.assertRaisesRegex(ValueError, 'collision_admission_policy'):
                    load_request(path)

    def test_default_entry_loads_current_validator(self):
        import run_chain
        receipt = run_chain.runtime_implementation_identity()
        self.assertEqual(receipt['validator']['revision'], 'xyz-seam-floor-cover-proof-v2.6')
        self.assertEqual(Path(receipt['validator']['module_path']), ROOT / 'geometry_validation.py')
        self.assertEqual(receipt['validator']['sha256'], hashlib.sha256(
            (ROOT / 'geometry_validation.py').read_bytes()).hexdigest())

    def test_rejects_old_validator_even_when_import_succeeds(self):
        from runtime_identity import validate_validator
        old = types.SimpleNamespace(__file__=str(ROOT / 'geometry_validation.py'))
        with self.assertRaisesRegex(ValueError, 'revision'):
            validate_validator(old, ROOT)

    def test_rejects_validator_from_another_checkout(self):
        from runtime_identity import validate_validator
        other = types.SimpleNamespace(__file__=_fixture_path('another/geometry_validation.py'),
            VALIDATOR_REVISION='xyz-seam-floor-cover-proof-v2.6')
        with self.assertRaisesRegex(ValueError, 'workspace'):
            validate_validator(other, ROOT)

    def test_release_hash_mismatch_is_rejected(self):
        from runtime_identity import validate_validator
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            code = base / 'geometry_validation.py'
            code.write_text('changed bytes\n')
            module = types.SimpleNamespace(__file__=str(code),
                VALIDATOR_REVISION='xyz-seam-floor-cover-proof-v2.6')
            with self.assertRaisesRegex(ValueError, 'hash'):
                validate_validator(module, base, expected_sha256='0' * 64)


if __name__ == '__main__':
    unittest.main()
