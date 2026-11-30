"""A floor-cover reconciliation failure at assembly omits the optional rug; nothing else is ever omitted this way."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

import layout_recovery as recovery
import layout_recovery_evidence as evidence_module

RUG = 'living__floor_softening__01'
SCHEMA = 'rhg.floor-cover-reconciliation-failure.v1'
SOURCE = 'actual_floor_cover_mesh_and_furniture_bottom_contacts'


def request_pair():
    """(original, selected): kitchen counter, living sofa + coffee table + optional rug + optional plant."""
    rows = [('counter', 'kitchen', None), ('sofa', 'living', None), ('coffee_table', 'living', None),
            (RUG, 'living', True), ('plant', 'living', True)]
    original = dict(entities=[], furniture=[])
    for eid, room, optional in rows:
        entity = dict(entity_id=eid, room_id=room)
        if optional:
            entity['requirements'] = dict(best_effort_furnishing=True)
        original['entities'].append(entity)
        original['furniture'].append(dict(entity_id=eid))
    selected = copy.deepcopy(original)
    for row in selected['furniture']:
        row.update(candidate_asset_ids=[row['entity_id'] + '_a'], candidate_record_ids=[row['entity_id'] + '_a_ref'])
    return original, selected


def manifest(parent=RUG, parent_role='rug', source=SOURCE, relation_parent=None):
    roles = dict(counter='cabinet', sofa='sofa', coffee_table='coffee_table', plant='plant')
    entities = [dict(entity_id=e, role=r) for e, r in roles.items()]
    entities.append(dict(entity_id=RUG, role=parent_role if parent == RUG else 'rug'))
    for item in entities:
        if item['entity_id'] == 'coffee_table':
            item['derived_support_relation'] = dict(source=source, added_support_parent_entity_id=relation_parent or parent)
    return dict(entities=entities)


def joint_report(request_sha):
    def row(eid, room):
        return dict(record_id=eid + '_a_ref', asset_id=eid + '_a',
                    pose=dict(entity_id=eid, room_id=room, asset_id=eid + '_a', dimensions_m=[1, 1, 1],
                              center_xy_m=[1, 1], yaw_deg=0, base_z_m=0))
    return dict(status='feasible', passed=True, request_sha256=request_sha,
                rooms=[dict(room_id=r, passed=True) for r in ('kitchen', 'living')],
                completed_room_assignments=dict(kitchen=dict(counter=row('counter', 'kitchen')),
                    living={e: row(e, 'living') for e in ('sofa', 'coffee_table', RUG, 'plant')}))


class Case:
    """A failed native attempt on disk, bound the way the controller expects."""

    def __init__(self, root, *, selected, original, record=None, man=None, status='feasible', command=None):
        self.root = Path(root)
        self.output = self.root / 'execution'
        self.scene = self.output / 'chain/round_01/attempt_01/generated/fullhome_asset_v16_000'
        self.scene.mkdir(parents=True)
        attempt = self.scene.parents[1]
        recovery.save(self.root / 'source_request.json', original)
        recovery.save(self.root / 'request.json', selected)
        recovery.save(attempt / 'request.json', selected)
        report = joint_report(recovery.sha(attempt / 'request.json'))
        report['status'] = status
        recovery.save(self.scene / 'joint_search_report.json', report)
        recovery.save(self.scene / 'composition_manifest.runtime.json', man or manifest())
        recovery.save(self.scene / recovery.ASSEMBLY_FAILURE_FILE, record or dict(
            schema=SCHEMA, message='Actual penetration exceeds float32 precision budget', entity_id='coffee_table',
            parent_entity_id=RUG, contact_count=1, gap_min_m=-8.79e-07, gap_max_m=-8.79e-07, repair_budget_m=1.29e-07,
            vertical_scale_m=.46, contact_height_m=.0201, contact_tolerance_m=1e-5))
        clean = command or dict(exit_code=1, timed_out=False, cleanup_passed=True, cleanup=dict(complete=True))
        for path in (self.output / 'result.json', self.output / 'chain/result.json', attempt.parent / 'result.json'):
            recovery.save(path, dict(status='generation_failed', inputs_unchanged=True, command=clean))
        recovery.save(attempt / 'native_stage_00.receipt.json', clean)


class AssemblyRecoveryTests(unittest.TestCase):
    def build(self, **kwargs):
        original, selected = request_pair()
        original = kwargs.pop('original', original)
        selected = kwargs.pop('selected', selected)
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        return Case(self._dir.name, selected=selected, original=original, **kwargs), original, selected

    # ------------------------------------------------------------------------------------------------ detection
    def test_a_clean_assembly_failure_is_found_and_bound(self):
        case, _, _ = self.build()
        found = recovery.find_assembly_failure(case.output)
        self.assertEqual(found['kind'], 'floor_cover_assembly_failure')
        self.assertEqual(found['record']['entity_id'], 'coffee_table')
        self.assertEqual(found['sha256'], recovery.sha(case.scene / recovery.ASSEMBLY_FAILURE_FILE))

    def test_no_failure_record_means_not_an_assembly_failure(self):
        case, _, _ = self.build()
        (case.scene / recovery.ASSEMBLY_FAILURE_FILE).unlink()
        self.assertIsNone(recovery.find_assembly_failure(case.output))

    def test_an_unclean_native_finish_is_never_recovered(self):
        for bad in (dict(exit_code=1, timed_out=True, cleanup_passed=True, cleanup=dict(complete=True)),
                    dict(exit_code=1, timed_out=False, cleanup_passed=False, cleanup=dict(complete=True)),
                    dict(exit_code=1, timed_out=False, cleanup_passed=True, cleanup=dict(complete=False)),
                    dict(exit_code=0, timed_out=False, cleanup_passed=True, cleanup=dict(complete=True))):
            with self.subTest(command=bad):
                case, _, _ = self.build(command=bad)
                with self.assertRaises(ValueError):
                    recovery.find_assembly_failure(case.output)

    def test_the_layout_report_must_be_feasible_and_bound_to_the_attempt_request(self):
        case, _, _ = self.build(status='search_budget_exhausted')
        with self.assertRaises(ValueError):
            recovery.find_assembly_failure(case.output)
        case, _, _ = self.build()
        attempt_request = case.scene.parents[1] / 'request.json'
        changed = recovery.read(attempt_request)
        changed['furniture'][0]['candidate_asset_ids'] = ['tampered']
        recovery.save(attempt_request, changed)
        with self.assertRaises(ValueError):
            recovery.find_assembly_failure(case.output)

    def test_a_record_with_another_schema_is_ignored(self):
        case, _, _ = self.build(record=dict(schema='something.else', entity_id='coffee_table'))
        self.assertIsNone(recovery.find_assembly_failure(case.output))

    # ------------------------------------------------------------------------------------- what may be omitted
    def target(self, original, selected, man, record=None):
        record = record or dict(entity_id='coffee_table', parent_entity_id=RUG)
        return recovery.assembly_omission_target(original, selected, man, record)

    def test_the_rug_a_failed_item_rests_on_is_the_omission_target(self):
        original, selected = request_pair()
        self.assertEqual(self.target(original, selected, manifest()), (RUG, [RUG]))

    def test_declared_dependants_of_the_rug_go_with_it(self):
        original, selected = request_pair()
        for rows in (original['entities'], selected['entities']):
            next(e for e in rows if e['entity_id'] == 'plant')['supported_by_entity_id'] = RUG
        self.assertEqual(self.target(original, selected, manifest()), (RUG, sorted([RUG, 'plant'])))

    def test_things_that_must_not_be_omitted_return_none(self):
        original, selected = request_pair()
        # a protected (non best-effort) rug
        protected_original = copy.deepcopy(original)
        next(e for e in protected_original['entities'] if e['entity_id'] == RUG).pop('requirements')
        self.assertIsNone(self.target(protected_original, selected, manifest()))
        # the parent is not a floor cover
        self.assertIsNone(self.target(original, selected, manifest(parent_role='cabinet')))
        # the support relation was not derived from floor-cover contacts
        self.assertIsNone(self.target(original, selected, manifest(source='something_else')))
        # relation points at a different parent than the failure record says
        self.assertIsNone(self.target(original, selected, manifest(relation_parent='sofa')))
        # unknown entities
        self.assertIsNone(self.target(original, selected, manifest(), dict(entity_id='ghost', parent_entity_id=RUG)))
        self.assertIsNone(self.target(original, selected, manifest(), dict(entity_id='coffee_table', parent_entity_id='ghost')))
        # a dependant that is protected keeps the whole omission from happening
        dependant_original, dependant_selected = copy.deepcopy(original), copy.deepcopy(selected)
        for rows in (dependant_original['entities'], dependant_selected['entities']):
            entity = next(e for e in rows if e['entity_id'] == 'sofa')
            entity['supported_by_entity_id'] = RUG
        self.assertIsNone(self.target(dependant_original, dependant_selected, manifest()))

    def test_the_failed_item_itself_is_never_part_of_the_omission(self):
        original, selected = request_pair()
        for rows in (original['entities'], selected['entities']):
            next(e for e in rows if e['entity_id'] == 'coffee_table').update(
                supported_by_entity_id=RUG, requirements=dict(best_effort_furnishing=True))
        self.assertIsNone(self.target(original, selected, manifest()))

    # ------------------------------------------------------------------------------------------------- the plan
    def test_the_plan_omits_only_the_rug_and_fixes_every_other_room(self):
        case, original, selected = self.build()
        feedback = recovery.find_assembly_failure(case.output)
        plan = recovery.plan_assembly_recovery(original, selected, feedback, manifest())
        self.assertEqual(plan['status'], 'retry_with_recorded_layout_gap')
        self.assertEqual((plan['changed_entity_id'], plan['layout_omitted_entity_ids']), (RUG, [RUG]))
        self.assertEqual(plan['omission_basis'], recovery.ASSEMBLY_OMISSION_BASIS)
        self.assertEqual(plan['failed_room_id'], 'living')
        self.assertEqual(plan['failed_support_entity_id'], 'coffee_table')
        self.assertFalse(plan['infeasibility_proven'])
        self.assertFalse(plan['inventory_reduction_allowed'])
        # the kitchen is fixed; the living room is searched again; the omitted rug is not fixed
        self.assertEqual(sorted(p['entity_id'] for p in plan['fixed_entities']), ['counter'])

    def test_a_forged_completed_pose_is_rejected(self):
        case, original, selected = self.build()
        feedback = recovery.find_assembly_failure(case.output)
        feedback['report']['completed_room_assignments']['kitchen']['counter']['asset_id'] = 'not_a_candidate'
        with self.assertRaises(ValueError):
            recovery.plan_assembly_recovery(original, selected, feedback, manifest())

    def test_no_plan_when_the_failure_is_not_attributable_to_a_rug(self):
        case, original, selected = self.build(man=manifest(parent_role='cabinet'))
        feedback = recovery.find_assembly_failure(case.output)
        self.assertIsNone(recovery.plan_assembly_recovery(original, selected, feedback, manifest(parent_role='cabinet')))

    # ------------------------------------------------------------------------------------------------ evidence
    def evidence(self, case):
        feedback = recovery.find_assembly_failure(case.output)
        original, selected = recovery.read(case.root / 'source_request.json'), recovery.read(case.root / 'request.json')
        plan = recovery.plan_assembly_recovery(original, selected, feedback, manifest())
        return (evidence_module.assembly_omission_evidence(case.root, case.root, feedback, plan),
                original, plan)

    def test_the_proof_validates_independently(self):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        omissions = {eid: evidence for eid in plan['layout_omitted_entity_ids']}
        evidence_module.validate_layout_omissions(original, omissions)          # must not raise
        self.assertEqual(evidence['reason'], 'floor_cover_assembly_failure')

    def tampered(self, mutate):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        mutate(case, evidence, original)
        with self.assertRaises(ValueError):
            evidence_module.validate_layout_omissions(original, {eid: evidence for eid in plan['layout_omitted_entity_ids']})

    def test_a_changed_failure_record_invalidates_the_proof(self):
        def mutate(case, evidence, original):
            path = case.scene / recovery.ASSEMBLY_FAILURE_FILE
            record = recovery.read(path)
            record['gap_min_m'] = -1.0
            recovery.save(path, record)
        self.tampered(mutate)

    def test_a_changed_manifest_or_request_invalidates_the_proof(self):
        def mutate_manifest(case, evidence, original):
            recovery.save(case.scene / 'composition_manifest.runtime.json', manifest(parent_role='cabinet'))
        self.tampered(mutate_manifest)

        def mutate_request(case, evidence, original):
            recovery.save(case.scene.parents[1] / 'request.json', dict(entities=[], furniture=[]))
        self.tampered(mutate_request)

    def test_a_different_original_request_invalidates_the_proof(self):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        other = copy.deepcopy(original)
        other['entities'].append(dict(entity_id='extra', room_id='living', requirements=dict(best_effort_furnishing=True)))
        with self.assertRaises(ValueError):
            evidence_module.validate_layout_omissions(other, {eid: evidence for eid in plan['layout_omitted_entity_ids']})

    def test_a_protected_rug_cannot_be_validated_even_with_a_genuine_proof(self):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        protected = copy.deepcopy(original)
        next(e for e in protected['entities'] if e['entity_id'] == RUG).pop('requirements')
        with self.assertRaises(ValueError):
            evidence_module.validate_layout_omissions(protected, {eid: evidence for eid in plan['layout_omitted_entity_ids']})

    def test_the_proof_cannot_cover_more_than_it_claims(self):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        with self.assertRaises(ValueError):
            evidence_module.validate_layout_omissions(original, {'plant': evidence})
        mismatched = dict(evidence, root_entity_id='sofa')
        with self.assertRaises(ValueError):
            evidence_module.validate_layout_omissions(original, {RUG: mismatched})

    def test_an_edited_proof_file_is_rejected(self):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        path = Path(evidence['proof_path'])
        proof = recovery.read(path)
        proof['failed_support_entity_id'] = 'sofa'
        path.write_text(json.dumps(proof))
        with self.assertRaises(ValueError):
            evidence_module.validate_layout_omissions(original, {RUG: evidence})

    # ------------------------------------------------- each evidence guard on its own (earlier guards all hold)
    def reissue(self, case, evidence, **changes):
        """A proof that is internally consistent and correctly hashed, but wrong in exactly the given fields."""
        proof = recovery.read(Path(evidence['proof_path']))
        proof.update(changes)
        directory = Path(evidence['proof_path']).parent
        path = directory / (evidence_module.fingerprint(proof) + '.json')
        path.write_text(json.dumps(proof, indent=2, sort_keys=True))
        reference = evidence_module.file_reference(path)
        return dict(evidence, proof_path=reference['path'], proof_sha256=reference['sha256'],
                    **{k: v for k, v in changes.items() if k in ('root_entity_id', 'omitted_entity_ids')})

    def rehash(self, case, evidence, name, new_value=None):
        """Change one bound file and update its hash inside a re-issued proof so the hash guard passes."""
        proof = recovery.read(Path(evidence['proof_path']))
        target = Path(proof[name]['path'])
        if new_value is not None:
            recovery.save(target, new_value)
        return self.reissue(case, evidence, **{name: dict(proof[name], sha256=recovery.sha(target))})

    def assert_rejected(self, original, evidence, plan, message=None):
        with self.assertRaises(ValueError) as caught:
            evidence_module.validate_layout_omissions(original, {eid: evidence for eid in plan['layout_omitted_entity_ids']})
        if message:
            self.assertIn(message, str(caught.exception))

    def test_guard_the_omission_must_follow_from_the_recorded_failure(self):
        # manifest says the failed item rests on a cabinet; the proof is re-hashed so only the derivation is wrong
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        manifest_ref = recovery.read(Path(evidence['proof_path']))['composition_manifest']
        changed = manifest(parent_role='cabinet')
        evidence = self.rehash(case, evidence, 'composition_manifest', changed)
        self.assert_rejected(original, evidence, plan, 'assembly failure does not imply this omission')

    def test_guard_the_original_request_must_be_the_one_in_the_proof(self):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        other = copy.deepcopy(original)
        other['entities'].append(dict(entity_id='extra', room_id='living',
                                      requirements=dict(best_effort_furnishing=True)))
        self.assert_rejected(other, evidence, plan, 'different original input')

    def test_guard_the_hash_recorded_in_the_proof_must_match_the_original(self):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        evidence = self.reissue(case, evidence, original_request_sha256='0' * 64)
        self.assert_rejected(original, evidence, plan, 'different original input')

    def test_guard_the_source_request_file_must_match_the_original(self):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        # the recorded source request on disk is replaced by another one, but the proof still claims the right hash
        other = copy.deepcopy(original)
        other['entities'].append(dict(entity_id='extra', room_id='living'))
        recovery.save(case.root / 'source_request.json', other)
        self.assert_rejected(original, evidence, plan, 'different original input')

    def test_guard_the_proof_must_name_the_entity_that_actually_failed(self):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        evidence = self.reissue(case, evidence, failed_support_entity_id='sofa')
        self.assert_rejected(original, evidence, plan, 'assembly proof names a different failed entity')

    def test_guard_the_claimed_omission_must_equal_the_derived_one(self):
        case, _, _ = self.build()
        evidence, original, plan = self.evidence(case)
        forged = self.reissue(case, evidence, root_entity_id='plant', omitted_entity_ids=['plant'])
        with self.assertRaises(ValueError):
            evidence_module.validate_layout_omissions(original, {'plant': forged})

    def test_existing_layout_omission_proofs_still_validate_through_the_old_path(self):
        # The new schema is dispatched on; layout proofs (schema v2) must keep their own checks.
        original, _ = request_pair()
        with self.assertRaises(ValueError):
            evidence_module.validate_layout_omissions(original, {RUG: dict(
                omitted_entity_ids=[RUG], proof_path='/nonexistent.json', proof_sha256='0' * 64,
                root_entity_id=RUG)})

    # ------------------------------------------------------------------------------------------- the main loop
    def start(self, root, original, selected, **kwargs):
        """Root files the controller reads before running; the failed attempt itself is written by the first run."""
        recovery.save(root / 'source_request.json', original)
        recovery.save(root / 'request.json', selected)
        recovery.save(root / 'dynamic_selection.json', {'excluded_by_need': {}})
        recovery.save(root / 'furnishing_fulfillment.json', {})
        return lambda: Case(root, selected=selected, original=original, **kwargs)

    def test_the_controller_recovers_by_omitting_the_rug_and_audits_the_retry(self):
        original, selected = request_pair()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_failed_attempt = self.start(root, original, selected)
            calls, audited, prepared = [], [], []

            def run(active, output):
                calls.append((active, output))
                if len(calls) == 1:
                    write_failed_attempt()                             # first attempt fails at assembly
                    return 1
                output.mkdir(parents=True, exist_ok=True)
                return 0

            def prepare(root_case, previous, next_case, plan, feedback, engine):
                prepared.append(plan)
                next_case.mkdir(parents=True)
                kept = copy.deepcopy(selected)
                kept['entities'] = [e for e in kept['entities'] if e['entity_id'] not in plan['layout_omitted_entity_ids']]
                kept['furniture'] = [r for r in kept['furniture'] if r['entity_id'] not in plan['layout_omitted_entity_ids']]
                recovery.save(next_case / 'request.json', kept)
                return next_case / 'execution'

            result = recovery.execute_with_recovery(root, root / 'execution', root / 'engine', run_attempt=run,
                retry_preparer=prepare, audit=lambda c, o: audited.append((c, o)))
            ledger = recovery.read(root / 'layout_recovery_execution.json')
            self.assertEqual(result, 0)
            self.assertTrue(ledger['passed'])
            self.assertEqual(len(prepared), 1)
            self.assertEqual(prepared[0]['layout_omitted_entity_ids'], [RUG])
            self.assertEqual(prepared[0]['omission_basis'], recovery.ASSEMBLY_OMISSION_BASIS)
            self.assertEqual(audited, [calls[-1]])
            # the evidence stored with the plan validates on its own
            evidence_module.validate_layout_omissions(original, prepared[0]['layout_omissions'])

    def test_an_unrecoverable_assembly_failure_ends_exactly_as_before(self):
        original, selected = request_pair()
        for rows in (original['entities'], selected['entities']):
            next(e for e in rows if e['entity_id'] == RUG).pop('requirements')      # protected rug
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_failed_attempt = self.start(root, original, selected)
            calls = []

            def run(active, output):
                calls.append(1)
                write_failed_attempt()
                return 1
            result = recovery.execute_with_recovery(root, root / 'execution', root / 'engine',
                run_attempt=run,
                retry_preparer=lambda *a: self.fail('must not prepare a retry for a protected rug'),
                audit=lambda *a: self.fail('must not audit a failed run'))
            ledger = recovery.read(root / 'layout_recovery_execution.json')
            self.assertEqual(result, 1)
            self.assertFalse(ledger['passed'])
            self.assertEqual(ledger['status'], 'assembly_failure_not_recoverable')
            self.assertEqual(len(calls), 1)

    def test_a_failure_with_no_record_still_ends_outside_recovery(self):
        original, selected = request_pair()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_failed_attempt = self.start(root, original, selected)

            def run(active, output):
                (write_failed_attempt().scene / recovery.ASSEMBLY_FAILURE_FILE).unlink()   # failed, but with no record
                return 1
            result = recovery.execute_with_recovery(root, root / 'execution', root / 'engine',
                run_attempt=run, retry_preparer=lambda *a: self.fail('no retry'), audit=lambda *a: self.fail('no audit'))
            self.assertEqual(result, 1)
            self.assertEqual(recovery.read(root / 'layout_recovery_execution.json')['status'],
                             'failure_outside_candidate_layout_recovery')


if __name__ == '__main__':
    unittest.main()
