import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from engine.wholehouse_pipeline import run_wholehouse


class WholehousePipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.manifest = {
            'scene_id': 'synthetic_contract_only',
            'floor_plan': {'rooms': [{'room_id': 'living', 'room_type': 'living',
                                     'bounds_m': [0, 0, 5, 5]}], 'doors': []},
            'entities': [{'entity_id': 'sofa', 'role': 'sofa', 'room_id': 'living',
                          'asset_id': 'fixture', 'center_xy_m': [2, 2],
                          'dimensions_m': [2, 1, 1], 'yaw_deg': 0, 'base_z_m': 0}],
        }
        request = dict(schema='rhg.scene_request.v1', mode='pool',
                       task_kind='scene_generation', task_text='Synthetic contract only.',
                       entities=copy.deepcopy(self.manifest['entities']),
                       furniture=[dict(entity_id='sofa', candidate_asset_ids=['fixture'])])
        self.write('manifest.json', self.manifest)
        self.write('request.json', request)
        self.config = dict(schema='rhg.frontier-chain-config.v1',
                           manifest='manifest.json', request='request.json',
                           geometry_validation=dict(enabled=False))

    def write(self, name, payload):
        path = self.root / name
        path.write_text(json.dumps(payload))
        return path

    def run_case(self, execute=False):
        return run_wholehouse(self.write('config.json', self.config),
                              self.root / 'output', execute=execute)

    def test_preflight_writes_shared_plans_without_generation(self):
        result = self.run_case()
        self.assertEqual(result['status'], 'preflight_complete', result)
        self.assertFalse(result['generation_executed'])
        self.assertFalse(result['whole_task_acceptance'])
        for name in ('room_program.json', 'material_plan.json', 'visibility_plan.json'):
            self.assertTrue((self.root / 'output' / name).is_file(), name)

    def test_generated_fixture_does_not_claim_visual_or_physical_success(self):
        self.config['generation'] = dict(command=[sys.executable, '-c',
            'import shutil,sys; shutil.copyfile(sys.argv[1],sys.argv[2])',
            '{manifest}', '{attempt_dir}/generated.json'],
            manifest_output='generated.json', timeout_s=5)
        result = self.run_case(True)
        self.assertTrue(result['generation_executed'], result)
        self.assertTrue(result['output_contract_passed'], result)
        self.assertEqual(result['status'], 'generation_completed_pending_wholehouse_evidence', result)
        self.assertFalse(result['visual_qualified'])
        self.assertFalse(result['physical_qualified'])
        trace = json.loads((self.root / 'output' / 'training_trace.json').read_text())
        self.assertEqual(trace['scope'], 'evidence_export_only_no_model_training')
        self.assertFalse(trace['accepted_training_positive'])

    def test_missing_required_room_role_blocks_before_command(self):
        self.config['wholehouse'] = dict(room_policy={'required_roles': {'living': ['sofa', 'television']}})
        self.config['generation'] = dict(command=[sys.executable, '-c', 'raise SystemExit(99)'],
                                         manifest_output='generated.json', timeout_s=5)
        result = self.run_case(True)
        self.assertFalse(result['generation_executed'], result)
        self.assertEqual(result['status'], 'wholehouse_preflight_blocked', result)

    def test_output_directory_cannot_be_reused(self):
        self.run_case()
        with self.assertRaises(FileExistsError):
            self.run_case()

    def test_original_inputs_remain_byte_identical(self):
        before = {p.name: p.read_bytes() for p in self.root.glob('*.json')}
        self.run_case()
        self.assertTrue(all((self.root / name).read_bytes() == data
                            for name, data in before.items()))

    def generator(self, extra=''):
        self.config['generation'] = dict(command=[sys.executable, '-c',
            'import pathlib,shutil,sys; shutil.copyfile(sys.argv[1],sys.argv[2]); '+extra,
            '{manifest}', '{attempt_dir}/generated.json'],
            manifest_output='generated.json', timeout_s=5)

    def test_material_contradiction_blocks_before_generation(self):
        self.generator()
        with patch('engine.wholehouse_pipeline.compile_material_plan',
                   return_value=dict(issues=[dict(code='explicit_requirement_mismatch')])):
            result = self.run_case(True)
        self.assertEqual(result['status'], 'wholehouse_preflight_blocked', result)
        self.assertFalse(result['generation_executed'])

    def test_visibility_errors_are_failures_even_without_issues_key(self):
        self.generator()
        visibility = dict(passed=False, errors=['stale_source_sha256'], pending=[])
        with patch('engine.wholehouse_pipeline.audit_visibility',
                   return_value=visibility):
            # File presence only triggers the auditor; its failure must propagate.
            with patch('engine.wholehouse_pipeline._visibility_evidence',
                       return_value={}):
                result = self.run_case(True)
        self.assertEqual(result['status'], 'wholehouse_audit_failed', result)
        self.assertFalse(result['visual_qualified'])

    def test_output_under_frozen_source_is_rejected_without_creation(self):
        from engine.run_chain import BASE
        output = BASE / 'source' / 'forbidden_fixture_output'
        with self.assertRaises(ValueError):
            run_wholehouse(self.write('config.json', self.config), output)
        self.assertFalse(output.exists())

    def test_wholehouse_typo_cannot_silently_disable_checks(self):
        self.config['wholehouse'] = dict(material_polciy={})
        result = self.run_case()
        self.assertEqual(result['status'], 'wholehouse_preflight_blocked', result)
        self.assertIn('Unsupported wholehouse', result.get('error', ''))

    def test_render_command_runs_only_after_generation_and_uses_fresh_directory(self):
        self.generator()
        self.config['wholehouse'] = dict(render=dict(command=[sys.executable, '-c',
            'import pathlib,sys; p=pathlib.Path(sys.argv[1]); p.mkdir(); (p/"invoked").write_text(sys.argv[2])',
            '{evidence_dir}', '{manifest}'], timeout_s=5))
        result = self.run_case(True)
        self.assertTrue(result['generation_executed'], result)
        self.assertTrue((self.root / 'output/render/invoked').is_file())
        self.assertFalse(result['visual_qualified'])
        self.assertTrue((self.root / 'output/render_command.json').is_file())

    def test_failed_render_retains_receipt_and_prevents_completion(self):
        self.generator()
        self.config['wholehouse'] = dict(render=dict(command=[sys.executable, '-c',
            'print("fixture render failed"); raise SystemExit(7)'], timeout_s=5))
        result = self.run_case(True)
        self.assertEqual(result['status'], 'wholehouse_audit_failed', result)
        self.assertFalse(result['visual_qualified'])
        self.assertIn('fixture render failed', (self.root / 'output/render.log').read_text())

    def test_invalid_render_settings_block_before_generation(self):
        self.generator()
        self.config['wholehouse'] = dict(render=dict(command=[sys.executable, '-c', 'pass'],
                                                      timeout_s=False))
        result = self.run_case(True)
        self.assertEqual(result['status'], 'wholehouse_preflight_blocked', result)
        self.assertFalse(result['generation_executed'])

    def test_render_receipt_without_rendered_bytes_cannot_qualify(self):
        self.generator('p=pathlib.Path(sys.argv[2]).parent; (p/"wholehouse_visibility_evidence.json").write_text("{}")')
        result = self.run_case(True)
        self.assertEqual(result['status'], 'wholehouse_audit_failed', result)
        self.assertFalse(result['visual_qualified'])

    def test_opt_in_repair_executor_connects_to_wholehouse_audits(self):
        self.generator()
        self.config['repair_execution'] = dict(enabled=True, max_attempts=2, total_timeout_s=10)
        result = self.run_case(True)
        self.assertTrue(result['generation_executed'], result)
        self.assertTrue(result['output_contract_passed'], result)
        self.assertEqual(result['status'], 'generation_completed_pending_wholehouse_evidence', result)
        self.assertTrue((self.root / 'output/chain/round_01/result.json').is_file())
        self.assertTrue((self.root / 'output/wholehouse_audits.json').is_file())

    def test_render_cannot_mutate_source_bound_by_native_chain(self):
        source = self.root / 'synthetic.asset'
        source.write_text('original fixture')
        sha = hashlib.sha256(source.read_bytes()).hexdigest()
        self.manifest['entities'][0].update(canonical_path=str(source), runtime_path=str(source),
                                           asset_sha256=sha, runtime_sha256=sha)
        self.write('manifest.json', self.manifest)
        self.generator()
        self.config['wholehouse'] = dict(render=dict(command=[sys.executable, '-c',
            'import json,pathlib,sys; m=json.loads(pathlib.Path(sys.argv[1]).read_text()); pathlib.Path(m["entities"][0]["runtime_path"]).write_text("mutated")',
            '{manifest}'], timeout_s=5))
        result = self.run_case(True)
        self.assertEqual(result['status'], 'input_integrity_failed', result)
        self.assertFalse(result['output_contract_passed'])
