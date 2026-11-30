"""Early floor-plan rejection and opt-in optional floor-cover collision recovery."""
import copy
import json
import os
from pathlib import Path
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

import task_scene_pipeline as pipeline
import furnishing_fulfillment as fulfillment
import layout_recovery as lr
import layout_recovery_evidence as ev


class ReachedSceneParsing(AssertionError):
    pass


class FloorplanPrecheckTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.case = self.root / 'case'
        self.scene = self.case / 'layout/fullhome_asset_v16_000'
        self.scene.mkdir(parents=True)
        (self.scene / 'fullhome_asset_v16_000.blend').write_bytes(b'shell')
        self.template = self.root / 'template.json'
        self.template.write_text('{}')
        self.environment = patch.dict(os.environ, {}, clear=False)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        os.environ.pop('RHG_RUNTIME_TEMPLATE', None)
        self.plan = dict(rplan_source_id='26376', plan_id='rplan_constrained_26376', rooms=[])
        self.write_shell()

    def write_shell(self):
        pipeline.save(self.scene / 'composition_manifest.runtime.json', dict(floor_plan=self.plan))

    def prepare(self, **kwargs):
        # Stop at the first downstream prompt parsing step; no assets or native
        # runtime preparation are needed to exercise the real prepare entry.
        with patch.dict('sys.modules', {'yaml': ModuleType('yaml')}), \
                patch('generation_dependencies.validate_generation_dependencies', return_value={}), \
                patch('scene_input.parse_text_requirements', side_effect=ReachedSceneParsing), \
                patch('prepare_task_runtime.prepare_runtime') as runtime, \
                patch('dynamic_selection.prepare_dynamic_domains') as selection:
            try:
                pipeline.prepare(self.case, self.root, **kwargs)
            finally:
                runtime.assert_not_called()
                selection.assert_not_called()

    def test_excluded_plan_fails_before_asset_work_and_writes_native_record(self):
        self.template.write_text(json.dumps(dict(door_installation_policy='qualified_floorplans_v1')))
        with self.assertRaisesRegex(ValueError, '^floorplan_excluded: 26376:'):
            self.prepare(runtime_template=self.template)
        from floorplan_exclusions import exclusion
        record = json.loads((self.case / 'floorplan_rejection.json').read_text())
        self.assertEqual(record, dict(exclusion(self.plan), passed=False,
                                     source_preserved=True, stage='prepare_precheck'))

    def test_missing_template_field_uses_native_default_not_legacy(self):
        with self.assertRaisesRegex(ValueError, '^floorplan_excluded:'):
            self.prepare(runtime_template=self.template)

    def test_environment_template_is_used(self):
        os.environ['RHG_RUNTIME_TEMPLATE'] = str(self.template)
        with self.assertRaisesRegex(ValueError, '^floorplan_excluded:'):
            self.prepare()

    def test_explicit_legacy_template_overrides_environment_and_skips_rejection(self):
        environment_template = self.root / 'environment.json'
        environment_template.write_text('{}')
        os.environ['RHG_RUNTIME_TEMPLATE'] = str(environment_template)
        os.environ['RHG_DOOR_INSTALLATION_POLICY'] = 'qualified_floorplans_v1'
        self.template.write_text(json.dumps(dict(door_installation_policy='legacy')))
        with self.assertRaises(ReachedSceneParsing):
            self.prepare(runtime_template=self.template)
        self.assertFalse((self.case / 'floorplan_rejection.json').exists())

    def test_nonexcluded_plan_continues_without_rejection_file(self):
        self.plan.update(rplan_source_id='12345', plan_id='rplan_constrained_12345')
        self.write_shell()
        with self.assertRaises(ReachedSceneParsing):
            self.prepare(runtime_template=self.template)
        self.assertFalse((self.case / 'floorplan_rejection.json').exists())
        self.assertEqual({path.name for path in self.case.iterdir()},
                         {'layout', 'generation_dependency_preflight.json'})

    def test_plan_id_alias_uses_native_exclusion(self):
        self.plan.pop('rplan_source_id')
        self.plan['plan_id'] = 'rplan_graph2plan_26376_copy'
        self.write_shell()
        with self.assertRaisesRegex(ValueError, '^floorplan_excluded: 26376:'):
            self.prepare(runtime_template=self.template)


class FloorCoverCollisionRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.original = dict(entities=[dict(entity_id=eid, room_id=room, role=role,
            category=role, requirements=dict(best_effort_furnishing=optional)) for eid, room, role, optional in
            [('bed', 'bedroom', 'bed', False), ('sofa', 'living', 'sofa', False),
             ('rug', 'living', 'rug', True), ('rug2', 'living', 'rug', True)]],
            furniture=[dict(entity_id=eid) for eid in ('bed', 'sofa', 'rug', 'rug2')])
        self.selected = copy.deepcopy(self.original)
        for row in self.selected['furniture']:
            row.update(candidate_asset_ids=[row['entity_id'] + '_a'],
                       candidate_record_ids=[row['entity_id'] + '_record'])
        self.spec = dict(entities=copy.deepcopy(self.original['entities']))
        self.domains = {e['entity_id']: [e['entity_id'] + '_a', e['entity_id'] + '_b']
                        for e in self.original['entities']}
        self.save_case(self.root, self.selected)
        self.output(self.root, self.selected)
        self.feedback = lr.find_collision_failure(self.root/'execution')
        self.env = patch.dict(os.environ, {'RHG_FLOOR_COVER_COLLISION_OMISSION': '1',
            'RHG_SUPPORT_COLLISION_OMISSION_POLICY': ''})
        self.env.start()
        self.addCleanup(self.env.stop)

    def save_case(self, case, selected):
        case.mkdir(parents=True, exist_ok=True)
        _, _, ledger = fulfillment.project_available_furnishing(selected, self.spec, original=self.original)
        lr.save(case/'source_request.json', self.original)
        lr.save(case/'request.json', selected)
        lr.save(case/'qualified_goal_request.json', selected)
        lr.save(case/'furnishing_fulfillment.json', ledger)
        lr.save(case/'dynamic_selection.json', dict(passed=True, fulfillment=ledger, excluded_by_need={}))
        lr.save(case/'candidate_pool.json', dict(report=dict(needs=[dict(entity_id=eid,
            ranked_assets=[dict(asset_id=a) for a in assets]) for eid, assets in self.domains.items()])))

    def output(self, case, selected, pair=('rug', 'sofa')):
        output = case/'execution'
        attempt = output/'chain/round_01/attempt_01'
        scene = attempt/'generated/scene'
        scene.mkdir(parents=True, exist_ok=True)
        lr.save(attempt/'request.json', selected)
        lr.save(scene/'composition_manifest.runtime.json', dict(entities=selected['entities']))
        (scene/'scene.blend').write_bytes(b'saved test scene')
        mesh = attempt/'geometry/physical_meshes.json.gz'
        mesh.parent.mkdir(exist_ok=True)
        mesh.write_bytes(b'saved test meshes')
        rules = {r['entity_id']: r for r in selected['furniture']}
        assignments = {}
        for entity in selected['entities']:
            eid, room = entity['entity_id'], entity['room_id']
            assignments.setdefault(room, {})[eid] = dict(asset_id=rules[eid]['candidate_asset_ids'][0],
                record_id=rules[eid]['candidate_record_ids'][0],
                pose=dict(entity_id=eid, room_id=room, center_xy_m=[1, 1], yaw_deg=0, base_z_m=0))
        lr.save(scene/'joint_search_report.json', dict(status='feasible', passed=True,
            request_sha256=lr.sha(attempt/'request.json'), completed_room_assignments=assignments))
        worker = dict(sha256='fixture-worker')
        audit = dict(complete=True, geometry_passed=False, full_geometry_complete=True,
            full_geometry_passed=False, diagnostics=[dict(code='collision', entity_ids=list(pair), overlap_volume_m3=.00048)],
            worker_identity=worker, provenance=dict(scene_sha256=lr.sha(scene/'scene.blend'),
                mesh_path=str(mesh), mesh_sha256=lr.sha(mesh)))
        audit_path = attempt/'geometry/solid_audit.json'
        lr.save(audit_path, audit)
        inputs = [scene/'scene.blend', scene/'composition_manifest.runtime.json', mesh, audit_path]
        lr.save(attempt/'geometry/result.json', dict(audit, inputs_unchanged=True,
            input_sha256={str(p): lr.sha(p) for p in inputs}, scene_sha256=lr.sha(inputs[0]),
            manifest_sha256=lr.sha(inputs[1]), provenance=dict(audit['provenance'], scene_path=str(inputs[0]))))
        clean = dict(exit_code=0, timed_out=False, cleanup_passed=True, cleanup=dict(complete=True))
        lr.save(attempt/'geometry/solid_audit_receipt.json', dict(clean, worker_identity=worker,
            expected_worker_identity=worker, worker_identity_verified=True))
        for p in (output/'result.json', output/'chain/result.json', attempt.parent/'result.json'):
            lr.save(p, dict(inputs_unchanged=True, geometry_passed=False, command=clean))

    def plan(self, **kwargs):
        return lr.plan_collision_recovery(self.original, self.selected, self.feedback,
            self.domains, {}, **kwargs)

    def prepare(self, case=None, feedback=None, history=()):
        def project(root, previous, destination, plan, evidence, engine):
            destination.mkdir(parents=True)
            projected, selection = lr.project_optional_layout(root, previous, destination, plan, self.spec)
            lr.save(destination/'request.json', projected)
            return destination/'execution'
        return lr.prepare_collision_recovery_choice(self.root, case or self.root,
            feedback or self.feedback, Path('.'), attempt_number=2,
            retry_preparer=project, history=history)

    def test_enabled_optional_floor_cover_uses_recorded_gap(self):
        plan = self.plan()
        self.assertEqual(plan['status'], 'retry_with_recorded_layout_gap')
        self.assertEqual(plan['layout_omitted_entity_ids'], ['rug'])
        self.assertFalse(plan['infeasibility_proven'])
        self.assertFalse(plan['inventory_reduction_allowed'])
        self.assertEqual(plan['native_failure_status'], lr.COLLISION_BASIS)
        self.assertEqual(self.feedback['report']['status'], 'feasible')

    def test_default_and_non_exact_env_keep_existing_rejection(self):
        for value in ('', '0', 'true', ' 1'):
            with self.subTest(value=value), patch.dict(os.environ, RHG_FLOOR_COVER_COLLISION_OMISSION=value):
                self.assertEqual(self.plan()['status'], 'collision_not_a_support_pair')

    def test_required_pinned_core_and_non_floor_cover_are_not_omitted(self):
        edits = [lambda e: e['requirements'].update(required=True),
                 lambda e: e['requirements'].update(best_effort_furnishing=False),
                 lambda e: e.update(category='cabinet'), lambda e: e.update(role='sofa', category='sofa')]
        for edit in edits:
            original = copy.deepcopy(self.original)
            selected = copy.deepcopy(self.selected)
            edit(original['entities'][2]); edit(selected['entities'][2])
            plan = lr.plan_collision_recovery(original, selected, self.feedback, self.domains, {})
            self.assertNotEqual(plan['status'], 'retry_with_recorded_layout_gap')
        self.original['furniture'][2]['asset_id'] = 'rug_a'
        self.assertNotEqual(self.plan()['status'], 'retry_with_recorded_layout_gap')

    def test_support_pair_and_support_contact_keep_existing_path(self):
        self.original['entities'][2]['supported_by_entity_id'] = 'sofa'
        self.selected['entities'][2]['supported_by_entity_id'] = 'sofa'
        self.assertEqual(self.plan()['status'], 'retry_same_style_function_pool')
        self.feedback['kind'] = lr.SUPPORT_CONTACT_BASIS
        self.assertEqual(self.plan()['status'], 'retry_same_style_function_pool')

    def test_protected_dependent_and_fixed_cover_are_not_omitted(self):
        self.original['entities'][1]['supported_by_entity_id'] = 'rug'
        self.selected['entities'][1]['supported_by_entity_id'] = 'rug'
        self.assertNotEqual(self.plan()['status'], 'retry_with_recorded_layout_gap')
        self.original['entities'][1].pop('supported_by_entity_id')
        self.selected['entities'][1].pop('supported_by_entity_id')
        self.original['search_constraints'] = dict(fixed_entities=[dict(entity_id='rug')])
        self.assertNotEqual(self.plan()['status'], 'retry_with_recorded_layout_gap')

    def test_only_one_floor_cover_per_case_history(self):
        plan = self.plan()
        self.assertEqual(plan['status'], 'retry_with_recorded_layout_gap')
        self.feedback['pairs'] = [['rug2', 'sofa']]
        self.assertNotEqual(self.plan(history=[dict(recovery_plan=plan)])['status'], 'retry_with_recorded_layout_gap')

    def test_projection_records_gap_and_persisted_ledger_blocks_second_cover(self):
        choice = self.prepare()
        self.assertEqual(choice['status'], 'prepared')
        case = Path(choice['case'])
        ledger = lr.read(case/'furnishing_fulfillment.json')
        ev.validate_layout_omissions(self.original, ledger['layout_omissions'])
        self.assertEqual(set(ledger['omissions']), {'rug'})
        self.assertEqual(ledger['omissions']['rug']['reason'], 'optional_layout_unresolved')
        self.assertEqual(lr.read(case/'source_request.json'), self.original)
        self.assertEqual(lr.read(case/'qualified_goal_request.json'), self.selected)
        self.assertEqual(lr.read(case/'dynamic_selection.json')['activated_asset_count'], 0)
        projected = lr.read(case/'request.json')
        self.assertEqual(set(e['entity_id'] for e in projected['entities']), {'bed', 'sofa', 'rug2'})
        self.output(case, projected, pair=('rug2', 'sofa'))
        second = self.prepare(case, lr.find_collision_failure(case/'execution'))
        self.assertEqual(second['status'], 'collision_not_a_support_pair')
        # Evidence replay is independent of the current feature switch.
        with patch.dict(os.environ, RHG_FLOOR_COVER_COLLISION_OMISSION='0'):
            ev.validate_layout_omissions(self.original, ledger['layout_omissions'])

    def test_cover_and_partner_multiple_qualified_records_use_completed_selection(self):
        for rule in self.selected['furniture']:
            if rule['entity_id'] in ('rug', 'sofa'):
                rule['candidate_record_ids'].append(rule['entity_id'] + '_other_record')
        self.save_case(self.root, self.selected)
        self.output(self.root, self.selected)
        self.feedback = lr.find_collision_failure(self.root/'execution')
        choice = self.prepare()
        self.assertEqual(choice['status'], 'prepared')
        self.assertEqual(choice['plan']['layout_omitted_entity_ids'], ['rug'])
        ev.validate_layout_omissions(self.original, choice['plan']['layout_omissions'])

    def test_forged_omitted_cover_assignment_is_rejected(self):
        self.feedback['report']['completed_room_assignments']['living']['rug']['record_id'] = 'not-qualified'
        with self.assertRaises(ValueError):
            self.plan()

    def test_root_restart_cannot_repeat_floor_cover_omission(self):
        choice = self.prepare()
        self.assertEqual(choice['status'], 'prepared')
        replay = lr.prepare_collision_recovery_choice(self.root, self.root, self.feedback, Path('.'),
            attempt_number=3, history=(), retry_preparer=lambda *args: self.fail('second floor cover attempt'))
        self.assertEqual(replay['status'], 'collision_not_a_support_pair')
        ev.validate_layout_omissions(self.original, choice['plan']['layout_omissions'])

    def test_proof_rejects_changed_saved_audit(self):
        choice = self.prepare()
        self.assertEqual(choice['status'], 'prepared')
        audit = lr.read(self.feedback['path'])
        audit['diagnostics'][0]['entity_ids'] = ['rug2', 'sofa']
        lr.save(self.feedback['path'], audit)
        with self.assertRaises(ValueError):
            ev.validate_layout_omissions(self.original, choice['plan']['layout_omissions'])

    def test_proof_rejects_changed_selected_request(self):
        choice = self.prepare()
        self.assertEqual(choice['status'], 'prepared')
        request = lr.read(self.root/'request.json')
        request['furniture'][1]['candidate_asset_ids'] = ['tampered']
        lr.save(self.root/'request.json', request)
        with self.assertRaises(ValueError):
            ev.validate_layout_omissions(self.original, choice['plan']['layout_omissions'])

    def test_rug_coffee_table_collision_projects_only_optional_rug(self):
        for request in (self.original, self.selected):
            request['entities'][1].update(entity_id='coffee_table', role='coffee_table', category='coffee_table')
            request['furniture'][1]['entity_id'] = 'coffee_table'
        self.domains['coffee_table'] = self.domains.pop('sofa')
        self.save_case(self.root, self.selected)
        self.output(self.root, self.selected, pair=('rug', 'coffee_table'))
        self.feedback = lr.find_collision_failure(self.root/'execution')
        self.assertEqual(lr.read(self.feedback['path'])['diagnostics'][0]['overlap_volume_m3'], .00048)
        choice = self.prepare()
        self.assertEqual(choice['status'], 'prepared')
        self.assertEqual(choice['plan']['layout_omitted_entity_ids'], ['rug'])
        projected = lr.read(Path(choice['case'])/'request.json')
        self.assertIn('coffee_table', {e['entity_id'] for e in projected['entities']})
        ev.validate_layout_omissions(self.original, choice['plan']['layout_omissions'])

    def test_required_required_collision_keeps_existing_failure(self):
        for request in (self.original, self.selected):
            request['entities'][0]['room_id'] = 'living'
        self.output(self.root, self.selected, pair=('bed', 'sofa'))
        self.feedback = lr.find_collision_failure(self.root/'execution')
        self.assertEqual(self.plan()['status'], 'collision_not_a_support_pair')

    def test_disabled_switch_does_not_read_optional_gap_ledger(self):
        (self.root/'furnishing_fulfillment.json').write_text('malformed ledger')
        with patch.dict(os.environ, RHG_FLOOR_COVER_COLLISION_OMISSION='0'):
            self.assertEqual(self.prepare()['status'], 'collision_not_a_support_pair')

    def test_omission_preparer_exhaustion_is_not_retried(self):
        calls = []
        def prepare(root, previous, destination, plan, feedback, engine):
            calls.append(plan)
            if len(calls) > 1:
                raise RuntimeError('floor omission unexpectedly retried')
            raise lr.ReplacementPoolExhausted([plan['changed_entity_id']])
        with self.assertRaises(lr.ReplacementPoolExhausted):
            lr.prepare_collision_recovery_choice(self.root, self.root, self.feedback, Path('.'),
                attempt_number=2, retry_preparer=prepare)
        self.assertEqual(len(calls), 1)

    def test_floor_softening_taxonomy_does_not_depend_on_entity_name(self):
        eid = 'living__floor_softening__01'
        for request in (self.original, self.selected):
            request['entities'][2].update(entity_id=eid, furnishing_function='floor_softening')
            request['furniture'][2]['entity_id'] = eid
        self.domains[eid] = self.domains.pop('rug')
        self.save_case(self.root, self.selected)
        self.output(self.root, self.selected, pair=(eid, 'sofa'))
        self.feedback = lr.find_collision_failure(self.root/'execution')
        self.assertEqual(self.plan()['layout_omitted_entity_ids'], [eid])

    def test_partial_audit_cannot_authorize_gap(self):
        path = Path(self.feedback['attempt'])/'geometry/result.json'
        result = lr.read(path); result['full_geometry_complete'] = False; lr.save(path, result)
        with self.assertRaises(ValueError):
            self.prepare()


if __name__ == '__main__':
    unittest.main()
