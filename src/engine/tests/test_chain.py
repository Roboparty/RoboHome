import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sqlite3
import sys
import tempfile
import unittest

from engine.run_chain import run_chain
from engine.search_bridge import compile_search_request


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest = {
            'scene_id': 'fixture_only',
            'floor_plan': {'rooms': [{'room_id': 'living'}]},
            'entities': [{'entity_id': 'table', 'room_id': 'living',
                          'role': 'side_table', 'asset_id': 'native-table',
                          'dimensions_m': [1., 1., .7], 'center_xy_m': [0., 0.],
                          'yaw_deg': 0.}],
        }
        self.request = {
            'schema': 'rhg.scene_request.v1', 'mode': 'pool', 'task_kind': 'scene_generation',
            'task_text': 'Fixture only; not a real generated house.',
            'entities': copy.deepcopy(self.manifest['entities']),
            'furniture': [{'entity_id': 'table', 'candidate_asset_ids': ['native-table']}],
        }
        self.write('manifest.json', self.manifest)
        self.write('request.json', self.request)
        self.config = {'schema': 'rhg.frontier-chain-config.v1',
                       'manifest': 'manifest.json', 'request': 'request.json'}

    def write(self, name, payload):
        path = self.root / name
        path.write_text(json.dumps(payload))
        return path

    def run_config(self, execute=False, name='output'):
        path = self.write('config.json', self.config)
        return run_chain(path, self.root / name, execute=execute)

    def generator(self, body):
        self.config['generation'] = {
            'command': [sys.executable, '-c', body, '{manifest}', '{attempt_dir}'],
            'manifest_output': 'generated.json', 'timeout_s': 5,
        }

    def test_audit_only_does_not_claim_generation(self):
        self.generator('raise RuntimeError("must not run")')
        result = self.run_config()
        self.assertEqual(result['status'], 'preflight_complete')
        self.assertFalse(result['generation_executed'])
        self.assertFalse(result['whole_task_acceptance'])
        self.assertFalse(result['physical_qualified'])
        self.assertTrue((self.root / 'output/result.json').is_file())

    def test_real_subprocess_output_contract(self):
        self.generator('import pathlib,shutil,sys; shutil.copyfile(sys.argv[1], pathlib.Path(sys.argv[2])/"generated.json")')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'generation_completed_pending_native_validation')
        self.assertTrue(result['output_contract_passed'])
        self.assertTrue(result['generation_executed'])
        self.assertFalse(result['whole_task_acceptance'])
        frozen = json.loads((self.root / 'output/attempt_01/request.json').read_text())
        self.assertEqual(frozen, compile_search_request(self.request, self.config, self.manifest))
        self.assertIs(frozen['search']['functional_children_first'], True)
        self.assertEqual(json.loads((self.root / 'request.json').read_text()), self.request)

    def test_pending_saved_geometry_cannot_issue_a_passing_output_receipt(self):
        from unittest.mock import patch
        self.generator('import pathlib,shutil,sys; shutil.copyfile(sys.argv[1], pathlib.Path(sys.argv[2])/"generated.json")')
        self.config['geometry_validation'] = {}

        def incomplete(config, manifest_path, output, *, timeout_s):
            output.mkdir()
            receipt = dict(status='pending', complete=False, geometry_passed=False,
                diagnostics=[], pending_fields=['non_solid_mesh:fixture'], input_sha256={},
                result_path=str(output/'result.json'))
            (output/'result.json').write_text(json.dumps(receipt))
            return receipt

        with patch('engine.geometry_validation.validate_generated_scene',
                   side_effect=incomplete):
            result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'generation_completed_pending_geometry_review', result)
        self.assertFalse(result['output_contract_passed'])
        receipt = json.loads((self.root/'output/attempt_01/output_review.json').read_text())
        self.assertFalse(receipt['passed'], receipt)

    def test_success_exposes_exact_generated_manifest_for_followup_audits(self):
        self.generator('import pathlib,shutil,sys; shutil.copyfile(sys.argv[1], pathlib.Path(sys.argv[2])/"generated.json")')
        result = self.run_config(execute=True)
        path = (self.root / 'output/attempt_01/generated.json').resolve()
        self.assertEqual(result.get('generated_manifest'), str(path))
        self.assertEqual(result['output_manifest_sha256'], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_explicit_task_metadata_cannot_change_in_generated_output(self):
        self.manifest['task_kind'] = 'scene_generation'
        self.write('manifest.json', self.manifest)
        self.generator('import json,pathlib,sys; p=json.load(open(sys.argv[1])); p["task_kind"]="other"; (pathlib.Path(sys.argv[2])/"generated.json").write_text(json.dumps(p))')
        result = self.run_config(execute=True)
        self.assertFalse(result['output_contract_passed'])

    def test_source_pin_is_checked_even_for_unchanged_unpooled_asset(self):
        self.request['furniture'][0]['source_sha256'] = '0' * 64
        self.write('request.json', self.request)
        self.generator('import pathlib,shutil,sys; shutil.copyfile(sys.argv[1], pathlib.Path(sys.argv[2])/"generated.json")')
        self.assertFalse(self.run_config(execute=True)['output_contract_passed'])

    def test_runtime_geometry_index_cannot_be_replaced_during_generation(self):
        index = self.write('floor.json', dict(schema='synthetic.floor', original=True))
        self.write('template.json', dict(prepared_floor_body_geometry=str(index)))
        self.generator('import json,pathlib,shutil,sys; r=json.loads(pathlib.Path(sys.argv[3]).read_text()); pathlib.Path(r["prepared_floor_body_geometry"]).write_text("{}"); shutil.copyfile(sys.argv[1],pathlib.Path(sys.argv[2])/"generated.json")')
        self.config['generation'].update(runtime_template='template.json')
        self.config['generation']['command'].append('{runtime}')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'input_integrity_failed', result)

    def test_measured_diagnostics_require_current_manifest_hash(self):
        self.generator('import json,pathlib,shutil,sys; p=pathlib.Path(sys.argv[2]); shutil.copyfile(sys.argv[1],p/"generated.json"); (p/"diagnostics.json").write_text(json.dumps(dict(source_manifest_sha256="0"*64,diagnostics=[])))')
        self.config['generation']['diagnostics_output'] = 'diagnostics.json'
        result = self.run_config(execute=True)
        self.assertFalse(result['output_contract_passed'])

    def test_bound_measured_diagnostics_produce_entity_repair_plan(self):
        self.generator('import hashlib,json,pathlib,shutil,sys; p=pathlib.Path(sys.argv[2]); shutil.copyfile(sys.argv[1],p/"generated.json"); (p/"diagnostics.json").write_text(json.dumps(dict(source_manifest_sha256=hashlib.sha256((p/"generated.json").read_bytes()).hexdigest(),diagnostics=[dict(code="access_blocked",entity_ids=["table"],message="Measured fixture obstruction")])) )')
        self.config['generation']['diagnostics_output'] = 'diagnostics.json'
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'output_contract_failed')
        plan = json.loads((self.root / 'output/repair_plan.json').read_text())
        self.assertEqual(plan['status'], 'repair_planned')
        self.assertEqual(plan['resample_entity_ids'], ['table'])

    def test_no_overwrite(self):
        self.run_config()
        with self.assertRaises(FileExistsError):
            self.run_config()

    def test_failed_command_keeps_receipt_and_log(self):
        self.generator('print("failed fixture"); raise SystemExit(7)')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'generation_failed')
        self.assertEqual(result['command']['exit_code'], 7)
        self.assertIn('failed fixture', (self.root / 'output/attempt_01/generation.log').read_text())
        self.assertTrue((self.root / 'output/repair_plan.json').is_file())

    def test_timeout_keeps_receipt(self):
        self.generator('import time; time.sleep(10)')
        self.config['generation']['timeout_s'] = .1
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'generation_failed')
        self.assertTrue(result['command']['timed_out'])

    def test_missing_entities_are_rejected(self):
        self.generator('import json,pathlib,sys; p=json.load(open(sys.argv[1])); p["entities"]=[]; (pathlib.Path(sys.argv[2])/"generated.json").write_text(json.dumps(p))')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'output_contract_failed')
        self.assertFalse(result['output_contract_passed'])

    def test_changed_source_dimensions_are_rejected(self):
        self.generator('import json,pathlib,sys; p=json.load(open(sys.argv[1])); p["entities"][0]["dimensions_m"]=[2,2,2]; (pathlib.Path(sys.argv[2])/"generated.json").write_text(json.dumps(p))')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'output_contract_failed')

    def test_changed_floor_plan_is_rejected(self):
        self.generator('import json,pathlib,sys; p=json.load(open(sys.argv[1])); p["floor_plan"]["changed"]=True; (pathlib.Path(sys.argv[2])/"generated.json").write_text(json.dumps(p))')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'output_contract_failed')

    def test_changed_parent_support_alias_is_rejected(self):
        self.generator('import json,pathlib,sys; p=json.load(open(sys.argv[1])); p["entities"][0]["parent_entity_id"]="unexpected-support"; (pathlib.Path(sys.argv[2])/"generated.json").write_text(json.dumps(p))')
        self.assertEqual(self.run_config(execute=True)['status'], 'output_contract_failed')

    def test_pool_journal_created_during_execution_is_detected(self):
        pool = self.root / 'pool.sqlite3'
        with sqlite3.connect(pool) as db:
            db.execute('CREATE TABLE candidates (candidate_json TEXT)')
        self.write('pool.receipt.json', dict(schema='rhg.prepared_asset_pool.v2',
                   sha256=hashlib.sha256(pool.read_bytes()).hexdigest()))
        self.config['prepared_pools'] = ['pool.sqlite3']
        self.generator('import pathlib,shutil,sys; pathlib.Path(sys.argv[3]).write_text("unsealed journal"); shutil.copyfile(sys.argv[1],pathlib.Path(sys.argv[2])/"generated.json")')
        self.config['generation']['command'].append(str(pool) + '-wal')
        self.assertEqual(self.run_config(execute=True)['status'], 'input_integrity_failed')

    def test_active_task_requires_bound_evidence(self):
        self.config['task'] = {'support_entity_ids': ['table']}
        self.generator('raise RuntimeError("must not run")')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'configuration_failed')
        self.assertFalse(result['generation_executed'])

    def test_missing_geometry_blocks_command_with_structured_plan(self):
        from engine.run_chain import digest
        self.config['task'] = {'support_entity_ids': ['table'], 'target_dimensions_m': [.1, .1, .2]}
        self.config['evidence_manifest_sha256'] = digest(self.root / 'manifest.json')
        self.generator('raise RuntimeError("must not run")')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'preflight_blocked')
        self.assertFalse(result['generation_executed'])
        plan = json.loads((self.root / 'output/repair_plan.json').read_text())
        self.assertEqual(plan['status'], 'repair_planned')
        self.assertTrue((self.root / 'output/next_request.json').is_file())

    def test_feasible_motif_metadata_does_not_trigger_repair(self):
        from engine.run_chain import digest
        self.config['priors'] = {'motifs': [{
            'motif_id': 'fixture_soft_only', 'entity_ids': ['table'],
            'source_sha256': 'a' * 64, 'relative_preferences': {'weight': 1}}]}
        self.config['evidence_manifest_sha256'] = digest(self.root / 'manifest.json')
        result = self.run_config()
        self.assertEqual(result['status'], 'preflight_complete')
        plan = json.loads((self.root / 'output/repair_plan.json').read_text())
        self.assertEqual(plan['status'], 'no_repair_needed')

    def test_changed_layout_cannot_reuse_prior_measurements(self):
        from engine.run_chain import digest
        self.config['priors'] = {'motifs': [{
            'motif_id': 'fixture_soft_only', 'entity_ids': ['table'],
            'source_sha256': 'a' * 64, 'relative_preferences': {'weight': 1}}]}
        self.config['evidence_manifest_sha256'] = digest(self.root / 'manifest.json')
        self.generator('import json,pathlib,sys; p=json.load(open(sys.argv[1])); p["entities"][0]["center_xy_m"]=[1,1]; (pathlib.Path(sys.argv[2])/"generated.json").write_text(json.dumps(p))')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'generation_completed_pending_measured_review')

    def test_identical_manifest_with_new_scene_requires_fresh_measurements(self):
        from engine.run_chain import digest
        self.config['priors'] = dict(motifs=[dict(motif_id='soft', entity_ids=['table'],
            source_sha256='a' * 64, relative_preferences=dict(weight=1))])
        self.config['evidence_manifest_sha256'] = digest(self.root / 'manifest.json')
        self.generator('import pathlib,shutil,sys; p=pathlib.Path(sys.argv[2]); '
                       'shutil.copyfile(sys.argv[1],p/"generated.json"); '
                       '(p/"fixture_only.blend").write_bytes(b"new saved scene")')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'generation_completed_pending_measured_review', result)


    def test_output_symlink_cannot_borrow_old_external_result(self):
        self.generator('import pathlib,sys; (pathlib.Path(sys.argv[2])/"generated.json").symlink_to(sys.argv[1])')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'output_contract_failed')

    def test_preservation_plan_is_checked_against_actual_output(self):
        from engine.feedback import plan_repair
        plan = plan_repair(self.manifest, self.request, [])
        self.write('preservation.json', plan)
        self.config['preservation_plan'] = 'preservation.json'
        self.generator('import json,pathlib,sys; p=json.load(open(sys.argv[1])); p["entities"][0]["center_xy_m"]=[1,1]; (pathlib.Path(sys.argv[2])/"generated.json").write_text(json.dumps(p))')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'output_contract_failed')

    def test_replacement_without_native_evidence_cannot_pass(self):
        self.request['furniture'][0]['candidate_asset_ids'].append('other')
        self.write('request.json', self.request)
        self.generator('import json,pathlib,sys; p=json.load(open(sys.argv[1])); p["entities"][0].update(asset_id="other",dimensions_m=[.01,.01,.01],uniform_scale=.01); (pathlib.Path(sys.argv[2])/"generated.json").write_text(json.dumps(p))')
        self.assertEqual(self.run_config(execute=True)['status'], 'output_contract_failed')

    def test_new_canonical_transform_cannot_rescale_same_asset(self):
        self.generator('import json,pathlib,sys; p=json.load(open(sys.argv[1])); p["entities"][0]["canonical_transform"]=[.5,0,0,0,0,.5,0,0,0,0,.5,0,0,0,0,1]; (pathlib.Path(sys.argv[2])/"generated.json").write_text(json.dumps(p))')
        self.assertEqual(self.run_config(execute=True)['status'], 'output_contract_failed')

    def test_runtime_automatic_layout_remains_automatic(self):
        self.write('template.json', {'baseline_root': None})
        self.generator('import json,pathlib,shutil,sys; r=json.load(open(sys.argv[3])); assert r["baseline_root"] is None; shutil.copyfile(sys.argv[1], pathlib.Path(sys.argv[2])/"generated.json")')
        self.config['generation']['command'].append('{runtime}')
        self.config['generation']['runtime_template'] = 'template.json'
        self.assertEqual(self.run_config(execute=True)['status'], 'generation_completed_pending_native_validation')

    def test_runtime_precomputed_layout_is_copied_and_bound(self):
        scene = self.root / 'layout/fullhome_asset_v16_000'
        scene.mkdir(parents=True)
        for name in ('composition_manifest.runtime.json', 'SceneManifest.v16.json',
                     'blender_report.json', 'fullhome_asset_v16_000.blend'):
            (scene / name).write_text('fixture-only')
        self.write('template.json', {'baseline_root': str(scene.parent), 'scene_count': 1})
        self.generator('import json,pathlib,shutil,sys; r=json.load(open(sys.argv[3])); assert pathlib.Path(r["baseline_root"],"fullhome_asset_v16_000/fullhome_asset_v16_000.blend").is_file(); shutil.copyfile(sys.argv[1], pathlib.Path(sys.argv[2])/"generated.json")')
        self.config['generation']['command'].append('{runtime}')
        self.config['generation']['runtime_template'] = 'template.json'
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'generation_completed_pending_native_validation')
        self.assertIn(str((scene / 'fullhome_asset_v16_000.blend').resolve()), result['input_sha256'])

    def test_bound_replacement_uses_actual_pool_and_source_bytes(self):
        asset = self.root / 'fixture.asset'
        asset.write_text('synthetic bytes only')
        sha = hashlib.sha256(asset.read_bytes()).hexdigest()
        record = dict(asset_id='other', dimensions_m=[1,1,.7], asset_sha256=sha,
                      runtime_sha256=sha, canonical_path=str(asset), runtime_path=str(asset),
                      canonical_transform=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1])
        pool = self.root / 'pool.sqlite3'
        with sqlite3.connect(pool) as db:
            db.execute('CREATE TABLE candidates (candidate_json TEXT)')
            db.execute('INSERT INTO candidates VALUES (?)', (json.dumps(record),))
        self.write('pool.receipt.json', dict(schema='rhg.prepared_asset_pool.v2',
                   sha256=hashlib.sha256(pool.read_bytes()).hexdigest()))
        self.request['furniture'][0]['candidate_asset_ids'].append('other')
        self.write('request.json', self.request)
        self.config['prepared_pools'] = ['pool.sqlite3']
        self.generator('import json,pathlib,sys; p=json.load(open(sys.argv[1])); p["entities"][0].update(json.loads(sys.argv[3]),source_dimensions_m=[1,1,.7],uniform_scale=1); (pathlib.Path(sys.argv[2])/"generated.json").write_text(json.dumps(p))')
        self.config['generation']['command'].append(json.dumps(record))
        self.assertEqual(self.run_config(execute=True)['status'], 'generation_completed_pending_native_validation')

    def test_native_record_restriction_filters_pool_variants(self):
        from engine.run_chain import output_diagnostics
        asset = self.root / 'source.asset'
        asset.write_text('fixture')
        sha = hashlib.sha256(asset.read_bytes()).hexdigest()
        after = copy.deepcopy(self.manifest)
        actual = after['entities'][0]
        actual.update(pool_candidate_key='other-record', source_dimensions_m=[1,1,.7],
                      uniform_scale=1, canonical_path=str(asset), runtime_path=str(asset),
                      asset_sha256=sha, runtime_sha256=sha)
        record = dict(actual)
        self.request['furniture'][0]['record_id'] = 'required-record'
        self.assertTrue(output_diagnostics(self.manifest, after, self.request,
                                           {'native-table': [record]}))

    def test_unpooled_baseline_source_mutation_is_detected(self):
        asset = self.root / 'source.asset'
        asset.write_text('before')
        entity = self.manifest['entities'][0]
        entity.update(canonical_path=str(asset), runtime_path=str(asset),
                      asset_sha256=hashlib.sha256(asset.read_bytes()).hexdigest(),
                      runtime_sha256=hashlib.sha256(asset.read_bytes()).hexdigest())
        self.write('manifest.json', self.manifest)
        self.generator('import json,pathlib,shutil,sys; p=json.load(open(sys.argv[1])); pathlib.Path(p["entities"][0]["runtime_path"]).write_text("changed"); shutil.copyfile(sys.argv[1],pathlib.Path(sys.argv[2])/"generated.json")')
        self.assertEqual(self.run_config(execute=True)['status'], 'input_integrity_failed')

    def test_copied_precomputed_layout_mutation_is_detected(self):
        scene = self.root / 'layout/fullhome_asset_v16_000'
        scene.mkdir(parents=True)
        for name in ('composition_manifest.runtime.json', 'SceneManifest.v16.json',
                     'blender_report.json', 'fullhome_asset_v16_000.blend'):
            (scene / name).write_text('fixture-only')
        self.write('template.json', {'baseline_root': str(scene.parent), 'scene_count': 1})
        self.generator('import json,pathlib,shutil,sys; r=json.load(open(sys.argv[3])); pathlib.Path(r["baseline_root"],"fullhome_asset_v16_000/fullhome_asset_v16_000.blend").write_text("changed"); shutil.copyfile(sys.argv[1],pathlib.Path(sys.argv[2])/"generated.json")')
        self.config['generation']['command'].append('{runtime}')
        self.config['generation']['runtime_template'] = 'template.json'
        self.assertEqual(self.run_config(execute=True)['status'], 'input_integrity_failed')

    def test_input_mutation_is_detected(self):
        self.generator('import pathlib,shutil,sys; shutil.copyfile(sys.argv[1], pathlib.Path(sys.argv[2])/"generated.json"); pathlib.Path(sys.argv[1]).write_text("{}")')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'input_integrity_failed')
        self.assertFalse(result['inputs_unchanged'])

    def test_output_path_must_stay_in_new_attempt(self):
        self.generator('raise RuntimeError("must not run")')
        self.config['generation']['manifest_output'] = '../manifest.json'
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'configuration_failed')
        self.assertFalse(result['generation_executed'])

    def test_unknown_request_entity_is_rejected_before_command(self):
        self.request['furniture'][0]['entity_id'] = 'missing'
        self.write('request.json', self.request)
        self.generator('raise RuntimeError("must not run")')
        result = self.run_config(execute=True)
        self.assertEqual(result['status'], 'configuration_failed')
        self.assertFalse(result['generation_executed'])

    def test_cli_help_from_unrelated_directory(self):
        entry = Path(__file__).resolve().parents[1] / 'source/scripts/run_frontier_generation.py'
        result = subprocess.run([sys.executable, str(entry), '--help'], cwd=self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--execute', result.stdout)


if __name__ == '__main__':
    unittest.main()
