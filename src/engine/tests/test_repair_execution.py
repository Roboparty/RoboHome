"""Real local subprocess fixtures; no native generation, GPU, or network."""

import copy
import hashlib
import importlib
import json
import math
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from engine.search_bridge import compile_search_request


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


# The first actual output moves the table. The repair must bind that output,
# not the original input. Later outputs move only the diagnosed chair.
GENERATOR = r'''
import hashlib, json, pathlib, sys, time
manifest_path, attempt, request_path = map(pathlib.Path, sys.argv[1:4])
options = json.loads(sys.argv[4])
request = json.loads(request_path.read_text())
manifest = json.loads(manifest_path.read_text())
index = request.get('repair', {}).get('next_attempt_index', 1)
print('fixture generation round', index, flush=True)
if options.get('sleep'):
    time.sleep(options['sleep'])
if options.get('exit'):
    raise SystemExit(options['exit'])
if options.get('mutate_config'):
    pathlib.Path(options['mutate_config']).write_text('{}')
if options.get('new_implementation'):
    pathlib.Path(options['new_implementation']).write_text('# unexpected implementation\n')
if options.get('move', True):
    manifest['entities'][0 if index == 1 else 1]['center_xy_m'][0] += 0.25
if index > 1 and options.get('mutate_unaffected'):
    manifest['entities'][2]['yaw_deg'] += 5
if options.get('native_failure'):
    manifest['entities'][1]['dimensions_m'] = [8, 8, 8]
generated = attempt / 'generated.json'
generated.write_text(json.dumps(manifest, separators=(',', ':')) if options.get('reformat')
                     else json.dumps(manifest))
if options.get('saved_scene'):
    (attempt / 'fixture_only.blend').write_bytes(b'synthetic scene bytes')
if options.get('effective_pool'):
    effective = json.loads(json.dumps(request))
    for row in effective['furniture']:
        row['candidate_record_ids'] = ['record-' + row['entity_id']]
    receipt = dict(schema='rhg.eligible_candidate_request.v1', passed=True,
        input_request=str(request_path),
        input_request_sha256=hashlib.sha256(request_path.read_bytes()).hexdigest(),
        effective_request_sha256=hashlib.sha256(json.dumps(effective, sort_keys=True,
            separators=(',', ':')).encode()).hexdigest(),
        prepared_pools=[dict(path=options['effective_pool'], sha256=options['pool_sha'])],
        entity_count=len(request['furniture']), entity_ids_preserved=True,
        task_and_relations_preserved=True, entities=[dict(entity_id=row['entity_id'],
            original_asset_ids=row['candidate_asset_ids'], eligible_asset_ids=row['candidate_asset_ids'],
            eligible_record_ids=['record-' + row['entity_id']]) for row in request['furniture']])
    (attempt / 'eligible_scene_request.json').write_text(json.dumps(effective))
    (attempt / 'candidate_eligibility_report.json').write_text(json.dumps(receipt))
diagnostics = []
if index == 1 or options.get('always_fail'):
    diagnostics = [dict(code=options.get('code', 'access_blocked'),
                        entity_ids=options.get('entity_ids', ['chair']),
                        message='Measured fixture obstruction only.')]
receipt = dict(source_manifest_sha256=(
    '0' * 64 if options.get('stale') else hashlib.sha256(generated.read_bytes()).hexdigest()),
    diagnostics=diagnostics)
(attempt / 'diagnostics.json').write_text(json.dumps(receipt))
if index == 1 and options.get('forge_plan'):
    # A generator-created plan must be replaced by the controller's own plan.
    (attempt.parent / 'repair_plan.json').write_text('{}')
'''


class RepairExecutionTests(unittest.TestCase):
    def setUp(self):
        try:
            self.adapter = importlib.import_module('engine.repair_execution')
        except ModuleNotFoundError as error:
            if error.name != 'engine.repair_execution':
                raise
            self.fail('The repair execution adapter has not been implemented')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.output = self.root / 'output'
        self.manifest = dict(scene_id='fixture_only',
            floor_plan=dict(rooms=[dict(room_id='living', bounds_m=[0, 0, 10, 10])]),
            entities=[dict(entity_id=eid, room_id='living', role=eid, asset_id='native-' + eid,
                           dimensions_m=[1., 1., .7], center_xy_m=[float(i), 1.],
                           yaw_deg=0., base_z_m=0.)
                      for i, eid in enumerate(('table', 'chair', 'lamp'))])
        self.request = dict(schema='rhg.scene_request.v1', mode='locked',
            task_kind='scene_generation', task_text='Local fixture, retain all assets and seeds.',
            seed=19, entities=[dict(e, preferred_center_xy_m=e['center_xy_m'],
                                    preferred_yaw_deg=0.) for e in self.manifest['entities']],
            furniture=[dict(entity_id=e['entity_id'], asset_id=e['asset_id'],
                            preferred_yaw_deg=0.) for e in self.manifest['entities']])
        self.write('manifest.json', self.manifest)
        self.write('request.json', self.request)
        self.config = dict(schema='rhg.frontier-chain-config.v1',
            manifest='manifest.json', request='request.json', seed=23,
            repair_execution=dict(enabled=True, max_attempts=3, total_timeout_s=30))
        self.generator()

    def write(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value))
        return path

    def read(self, relative):
        return json.loads((self.output / relative).read_text())

    def generator(self, **options):
        self.config['generation'] = dict(command=[sys.executable, '-c', GENERATOR,
            '{manifest}', '{attempt_dir}', '{request}', json.dumps(options)],
            manifest_output='generated.json', diagnostics_output='diagnostics.json',
            cwd='.', timeout_s=10, seed=29)

    def run_case(self, *, execute=True):
        config_path = self.write('config.json', self.config)
        return self.adapter.execute_repairs(config_path, self.output, execute=execute)

    def assert_flags(self, result):
        self.assertFalse(result['physical_qualified'])
        self.assertFalse(result['whole_task_acceptance'])
        self.assertFalse(result['preservation_enforced'])
        self.assertFalse(result['automatic_seed_replacement'])

    def test_audit_is_single_round_without_generation(self):
        result = self.run_case(execute=False)
        self.assertEqual(result['status'], 'preflight_complete', result)
        self.assertEqual(result['count'], 1)
        self.assertFalse(result['generation_executed'])
        self.assertFalse(result['preservation_verified'])
        self.assert_flags(result)

    def test_retries_are_disabled_by_default_and_when_explicitly_disabled(self):
        for settings in (None, dict(enabled=False, max_attempts=3, total_timeout_s=30)):
            with self.subTest(settings=settings):
                if settings is None:
                    self.config.pop('repair_execution', None)
                else:
                    self.config['repair_execution'] = settings
                result = self.run_case()
                self.assertEqual(result['count'], 1, result)
                self.assertEqual(result['status'], 'output_contract_failed', result)
                self.assertFalse((self.output / 'round_02').exists())
                self.output = self.root / 'disabled-output'

    def test_targeted_repair_executes_against_actual_output_and_verifies(self):
        result = self.run_case()
        self.assertEqual(result['status'], 'generation_completed_pending_native_validation', result)
        self.assertEqual(result['count'], 2, result)
        self.assertEqual(len(result['history']), 2)
        self.assertGreater(result['total_elapsed_s'], 0)
        self.assertTrue(result['preservation_requested'])
        self.assertTrue(result['preservation_verified'])
        self.assertTrue(result['native_contract_passed'])
        self.assert_flags(result)
        first = self.read('round_01/attempt_01/generated.json')
        second = self.read('round_02/attempt_01/generated.json')
        plan = self.read('round_01/repair_plan.json')
        next_config = json.loads(Path(result['history'][1]['config_path']).read_text())
        next_request = json.loads(Path(next_config['request']).read_text())
        self.assertEqual(plan['source_manifest_sha256'], fingerprint(first))
        self.assertNotEqual(plan['source_manifest_sha256'], fingerprint(self.manifest))
        self.assertEqual(Path(next_config['manifest']),
                         self.output / 'round_01/attempt_01/generated.json')
        self.assertEqual(Path(next_config['preservation_plan']),
                         self.output / 'round_01/repair_plan.json')
        self.assertEqual(next_request, plan['next_request'])
        self.assertEqual(plan['resample_entity_ids'], ['chair'])
        self.assertNotIn('preferred_yaw_deg', next_request['entities'][1])
        self.assertEqual(next_request['seed'], 19)
        self.assertEqual(next_config['seed'], 23)
        self.assertEqual(next_config['generation']['seed'], 29)
        self.assertEqual(second['entities'][0], first['entities'][0])
        self.assertNotEqual(second['entities'][1], first['entities'][1])
        receipt = self.read('round_02/preservation_verification.json')
        self.assertTrue(receipt['preservation_verified'])
        self.assertEqual(receipt['changed_entity_ids'], ['chair'])
        self.assertTrue((self.output / 'round_01/attempt_01/generation.log').is_file())
        self.assertTrue((self.output / 'round_01/result.json').is_file())
        self.assertEqual(self.read('result.json')['count'], 2)

    def test_attempt_budget_is_global_and_failed_outputs_are_retained(self):
        self.generator(always_fail=True)
        result = self.run_case()
        self.assertEqual(result['status'], 'budget_exhausted', result)
        self.assertEqual(result['count'], 3)
        self.assertEqual([h['attempt_index'] for h in result['history']], [1, 2, 3])
        self.assertFalse((self.output / 'round_04').exists())
        for index in range(1, 4):
            self.assertTrue((self.output / ('round_%02d' % index) /
                             'attempt_01/generated.json').is_file())
        self.assert_flags(result)

    def test_existing_attempt_index_cannot_reset_budget(self):
        self.config['attempt_index'] = 3
        self.generator(always_fail=True)
        result = self.run_case()
        self.assertEqual(result['count'], 1, result)
        self.assertEqual(result['history'][0]['attempt_index'], 3)
        self.assertEqual(result['status'], 'budget_exhausted', result)

    def test_request_repair_metadata_requires_bound_plan_to_prevent_reset(self):
        self.request['repair'] = dict(next_attempt_index=3, max_attempts=3)
        self.write('request.json', self.request)
        result = self.run_case()
        self.assertEqual(result['count'], 0, result)
        self.assertEqual(result['status'], 'configuration_failed', result)

    def test_preexisting_plan_retains_global_attempt_index(self):
        feedback = importlib.import_module('engine.feedback')
        compiled = compile_search_request(self.request, self.config, self.manifest)
        plan = feedback.plan_repair(self.manifest, compiled,
            [dict(code='access_blocked', entity_ids=['chair'], message='Measured fixture.')],
            attempt_index=2, max_attempts=3)
        self.write('preservation.json', plan)
        self.write('request.json', plan['next_request'])
        self.config['preservation_plan'] = 'preservation.json'
        self.generator(always_fail=True)
        result = self.run_case()
        self.assertEqual(result['count'], 1, result)
        self.assertEqual(result['history'][0]['attempt_index'], 3)
        self.assertEqual(result['status'], 'budget_exhausted', result)
        self.assertIs(plan['next_request']['search']['functional_children_first'], True)

    def test_uncompiled_preexisting_plan_is_rejected_before_generation(self):
        feedback = importlib.import_module('engine.feedback')
        plan = feedback.plan_repair(self.manifest, self.request,
            [dict(code='access_blocked', entity_ids=['chair'], message='Measured fixture.')],
            attempt_index=2, max_attempts=3)
        self.assertNotIn('search', plan['next_request'])
        self.write('preservation.json', plan)
        self.write('request.json', plan['next_request'])
        self.config['preservation_plan'] = 'preservation.json'
        result = self.run_case()
        self.assertEqual(result['status'], 'configuration_failed', result)
        self.assertFalse(result['generation_executed'])
        native = result['history'][0]['result']
        self.assertEqual(native['error_type'], 'ValueError')
        self.assertEqual(native['error'], 'Request differs from the planned new attempt')

    def test_unknown_code_even_with_valid_entity_ids_is_not_retryable(self):
        self.generator(code='unrecognized_solver_exception')
        result = self.run_case()
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['status'], 'manual_review_required', result)

    def test_missing_explicit_ids_does_not_retry(self):
        self.generator(entity_ids=[])
        result = self.run_case()
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['status'], 'manual_review_required', result)

    def test_stale_measured_receipt_does_not_retry(self):
        self.generator(stale=True)
        result = self.run_case()
        self.assertEqual(result['count'], 1)
        self.assertFalse(result['output_contract_passed'])
        self.assertFalse(result['preservation_verified'])

    def test_native_contract_failure_does_not_retry(self):
        self.generator(native_failure=True)
        result = self.run_case()
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['status'], 'output_contract_failed', result)

    def test_failed_command_preserves_log_without_retry(self):
        self.generator(exit=7)
        result = self.run_case()
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['status'], 'generation_failed', result)
        self.assertIn('fixture generation round',
            (self.output / 'round_01/attempt_01/generation.log').read_text())

    def test_unaffected_pose_mutation_fails_post_output_comparison(self):
        self.generator(mutate_unaffected=True)
        result = self.run_case()
        self.assertEqual(result['count'], 2, result)
        self.assertEqual(result['status'], 'preservation_failed', result)
        self.assertFalse(result['preservation_verified'])
        self.assertIs(result.get('native_contract_passed'), False)
        receipt = self.read('round_02/preservation_verification.json')
        self.assertIn('preserved_entity_changed', [e['code'] for e in receipt['errors']])
        self.assertTrue((self.output / 'round_02/attempt_01/generated.json').is_file())

    def test_changed_layout_cannot_rebind_prior_evidence(self):
        self.config['priors'] = dict(motifs=[dict(motif_id='soft', entity_ids=['table'],
            source_sha256='a' * 64, relative_preferences=dict(weight=1))])
        self.config['evidence_manifest_sha256'] = hashlib.sha256(
            (self.root / 'manifest.json').read_bytes()).hexdigest()
        original = copy.deepcopy(self.config['priors'])
        result = self.run_case()
        self.assertEqual(result['count'], 1, result)
        self.assertEqual(result['status'], 'generation_completed_pending_measured_review', result)
        self.assertEqual(self.config['priors'], original)
        self.assertFalse((self.output / 'round_02').exists())

    def test_equal_dict_with_different_bytes_still_needs_fresh_bound_evidence(self):
        self.config['priors'] = dict(motifs=[dict(motif_id='soft', entity_ids=['table'],
            source_sha256='a' * 64, relative_preferences=dict(weight=1))])
        self.config['evidence_manifest_sha256'] = hashlib.sha256(
            (self.root / 'manifest.json').read_bytes()).hexdigest()
        self.generator(move=False, reformat=True)
        result = self.run_case()
        self.assertEqual(result['count'], 1, result)
        self.assertEqual(result['status'], 'generation_completed_pending_measured_review', result)

    def test_fresh_saved_scene_evidence_continues_repair_without_changing_requirements(self):
        self.config['priors'] = dict(motifs=[dict(motif_id='soft', entity_ids=['table'],
            source_sha256='a' * 64, relative_preferences=dict(weight=1))])
        self.config['evidence_manifest_sha256'] = hashlib.sha256(
            (self.root / 'manifest.json').read_bytes()).hexdigest()
        self.config['measurement_refresh'] = dict(command=[sys.executable, '-c',
            'import pathlib,json,hashlib,sys; m,s,o=map(pathlib.Path,sys.argv[1:]); '
            'o.write_text(json.dumps(dict(schema="rhg.measured-refresh.v1",status="measured",'
            'manifest_sha256=hashlib.sha256(m.read_bytes()).hexdigest(),'
            'scene_sha256=hashlib.sha256(s.read_bytes()).hexdigest())))',
            '{manifest}', '{scene}', '{output}'])
        self.generator(saved_scene=True)
        original = copy.deepcopy(self.config['priors'])
        result = self.run_case()
        self.assertEqual(result['count'], 2, result)
        self.assertEqual(result['status'], 'generation_completed_pending_native_validation', result)
        self.assertTrue(result['preservation_verified'], result)
        for entry in result['history']:
            refreshed = entry['result']['measurement_refresh']
            self.assertTrue(refreshed['passed'], refreshed)
            self.assertEqual(refreshed['priors'], original)
            self.assertEqual(refreshed['evidence_manifest_sha256'], entry['result']['output_manifest_sha256'])

    def test_config_mutation_is_detected_across_rounds(self):
        self.generator(mutate_config=str(self.root / 'config.json'))
        result = self.run_case()
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['status'], 'input_integrity_failed', result)
        self.assertFalse(result['inputs_unchanged'])
        self.assertIs(result.get('native_contract_passed'), False)

    def test_refreshed_rejection_can_enter_the_next_generation(self):
        region = dict(type='Polygon', coordinates=[[[0, 0], [5, 0], [5, 5], [0, 5], [0, 0]]])
        self.config['task'] = dict(support_entity_ids=['chair'], target_dimensions_m=[.2, .2, .1],
            minimum_approach_width_m=.8, measured_supports=[dict(entity_id='chair',
                surface=dict(xy_m=[1., 1.], region=region, height_m=.7),
                approach_clearance_width_m=1.)])
        self.config['evidence_manifest_sha256'] = hashlib.sha256(
            (self.root / 'manifest.json').read_bytes()).hexdigest()
        body = '''import pathlib,json,hashlib,sys
m,s,o,q=map(pathlib.Path,sys.argv[1:])
manifest=json.loads(m.read_text()); original=json.loads(q.read_text())
sha=hashlib.sha256(s.read_bytes()).hexdigest()
task=original['task']; row=task['measured_supports'][0]
row['surface']['source_sha256']=sha
row['approach_source_sha256']=sha
chair=next(e for e in manifest['entities'] if e['entity_id']=='chair')
row['approach_clearance_width_m']=.9 if chair['center_xy_m'][0]>1. else .1
o.write_text(json.dumps(dict(schema='rhg.measured-refresh.v1',status='measured',
manifest_sha256=hashlib.sha256(m.read_bytes()).hexdigest(),scene_sha256=sha,task=task)))
'''
        self.config['measurement_refresh'] = dict(command=[sys.executable, '-c', body,
            '{manifest}', '{scene}', '{output}', '{requirements}'])
        self.generator(saved_scene=True)
        result = self.run_case()
        self.assertEqual(result['count'], 2, result)
        self.assertEqual(result['status'], 'generation_completed_pending_native_validation', result)
        first = self.read('round_01/attempt_01/measured_review.json')
        self.assertEqual(first['task']['status'], 'geometry_rejected')
        self.assertTrue(self.read('round_02/attempt_01/measured_review.json')['passed'])

    def test_new_implementation_between_rounds_blocks_before_second_launch(self):
        # Copy controller modules into a disposable install; never edit shared code.
        original = self.adapter.BASE
        install = self.root / 'installation'
        install.mkdir()
        for path in original.glob('*.py'):
            shutil.copyfile(path, install / path.name)
        shutil.copyfile(original / 'BASE_SHA256SUMS', install / 'BASE_SHA256SUMS')
        (install / 'source').symlink_to(original / 'source', target_is_directory=True)
        self.generator(new_implementation=str(install / 'unexpected.py'))
        with patch.object(self.adapter, 'BASE', install):
            result = self.run_case()
        self.assertEqual(result['count'], 1, result)
        self.assertEqual(result['status'], 'input_integrity_failed', result)
        self.assertFalse(result['native_contract_passed'])

    def test_total_deadline_stops_real_subprocess_and_retains_partial_round(self):
        self.generator(sleep=10)
        self.config['repair_execution']['total_timeout_s'] = 2
        started = time.monotonic()
        result = self.run_case()
        self.assertEqual(result['status'], 'total_timeout', result)
        self.assertEqual(result['count'], 1)
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue((self.output / 'round_01/attempt_01/generation.log').is_file())
        self.assertTrue(result['history'][0]['command']['cleanup_passed'])
        self.assertFalse((self.output / 'round_02').exists())

    def test_generation_timeout_is_terminal_even_with_remaining_global_budget(self):
        self.generator(sleep=10)
        self.config['generation']['timeout_s'] = .1
        result = self.run_case()
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['status'], 'generation_failed', result)
        self.assertTrue(result['history'][0]['result']['command']['timed_out'])

    def test_total_deadline_is_shared_across_multiple_repair_rounds(self):
        self.generator(sleep=.65, always_fail=True)
        self.config['repair_execution'].update(total_timeout_s=1.8, max_attempts=10)
        result = self.run_case()
        self.assertEqual(result['status'], 'total_timeout', result)
        self.assertGreater(result['count'], 1)
        self.assertLess(result['count'], 10)
        self.assertLess(result['total_elapsed_s'], 4)
        self.assertEqual([h['attempt_index'] for h in result['history']],
                         list(range(1, result['count'] + 1)))

    def test_relative_paths_are_rebased_before_copying_round_config(self):
        self.write('runtime.json', dict(baseline_root=None))
        self.config['generation']['runtime_template'] = 'runtime.json'
        result = self.run_case()
        self.assertEqual(result['count'], 2, result)
        for item in result['history']:
            config = json.loads(Path(item['config_path']).read_text())
            self.assertTrue(Path(config['manifest']).is_absolute())
            self.assertTrue(Path(config['request']).is_absolute())
            self.assertEqual(config['generation']['cwd'], str(self.root))
            self.assertEqual(config['generation']['runtime_template'], str(self.root / 'runtime.json'))

    def test_repair_uses_controller_sealed_effective_request(self):
        asset = self.root / 'fixture.asset'
        asset.write_text('local synthetic source')
        sha = hashlib.sha256(asset.read_bytes()).hexdigest()
        pool = self.root / 'pool.sqlite3'
        with sqlite3.connect(pool) as db:
            db.execute('CREATE TABLE candidates (candidate_json TEXT)')
            for row in self.manifest['entities']:
                row.update(source_dimensions_m=row['dimensions_m'],
                    canonical_path=str(asset), runtime_path=str(asset),
                    asset_sha256=sha, runtime_sha256=sha)
                db.execute('INSERT INTO candidates VALUES (?)', (json.dumps(dict(row,
                    pool_candidate_key='record-' + row['entity_id'])),))
        self.write('manifest.json', self.manifest)
        self.request['mode'] = 'pool'
        self.request['furniture'] = [dict(entity_id=e['entity_id'],
            candidate_asset_ids=[e['asset_id']]) for e in self.manifest['entities']]
        self.write('request.json', self.request)
        pool_sha = hashlib.sha256(pool.read_bytes()).hexdigest()
        self.write('pool.receipt.json', dict(schema='rhg.prepared_asset_pool.v2', sha256=pool_sha))
        self.config['prepared_pools'] = ['pool.sqlite3']
        self.generator(effective_pool=str(pool), pool_sha=pool_sha)
        result = self.run_case()
        self.assertEqual(result['count'], 2, result)
        self.assertTrue(result['preservation_verified'], result)
        plan = self.read('round_01/repair_plan.json')
        effective = self.read('round_01/attempt_01/eligible_scene_request.json')
        self.assertEqual(plan['source_request_sha256'], fingerprint(effective))
        next_config = json.loads(Path(result['history'][1]['config_path']).read_text())
        next_request = json.loads(Path(next_config['request']).read_text())
        self.assertEqual(next_request['furniture'][1]['candidate_record_ids'], ['record-chair'])
        self.assertEqual(next_config['prepared_pools'], [str(pool)])

    def test_output_cannot_be_reused_or_placed_inside_saved_source(self):
        self.run_case(execute=False)
        with self.assertRaises(FileExistsError):
            self.adapter.execute_repairs(self.root / 'config.json', self.output)
        source = Path(self.adapter.__file__).parent / 'source'
        with self.assertRaises(ValueError):
            self.adapter.execute_repairs(self.root / 'config.json', source / 'forbidden-repair-test')
        self.assertFalse((source / 'forbidden-repair-test').exists())

    def test_invalid_retry_settings_never_launch(self):
        invalid = [dict(enabled=True, max_attempts=n, total_timeout_s=30)
                   for n in (0, 11, True, 2.5)]
        invalid += [dict(enabled=True, max_attempts=3, total_timeout_s=n)
                    for n in (0, -1, True, math.inf, math.nan)]
        invalid += [dict(enabled='yes', max_attempts=3, total_timeout_s=30),
                    dict(enabled=True), ['not-an-object']]
        for index, settings in enumerate(invalid):
            with self.subTest(settings=settings):
                self.config['repair_execution'] = settings
                self.output = self.root / ('invalid-%02d' % index)
                # Nonfinite JSON is deliberately supplied to exercise rejection.
                result = self.run_case()
                self.assertEqual(result['status'], 'configuration_failed', result)
                self.assertEqual(result['count'], 0)
                self.assertFalse(result['generation_executed'])

    def test_output_symlink_escape_cannot_supply_diagnostics(self):
        self.config['generation']['diagnostics_output'] = '../borrowed.json'
        result = self.run_case()
        self.assertEqual(result['count'], 1)
        self.assertFalse(result['output_contract_passed'])
        self.assertFalse((self.output / 'round_02').exists())


if __name__ == '__main__':
    unittest.main()
