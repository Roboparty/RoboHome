"""A saved-geometry collision between a surface-supported item and its support is returned to the candidate lists."""
import copy
import tempfile
import unittest
from pathlib import Path

import layout_recovery as recovery

ROWS = [('counter', 'kitchen', None), ('sofa', 'living', None), ('console', 'living', None), ('tv', 'living', 'console')]
DOMAINS = {'counter': ['counter_a'], 'sofa': ['sofa_a'], 'console': ['console_a', 'console_b', 'console_c'],
           'tv': ['tv_a', 'tv_b', 'tv_c']}


def request_pair():
    original = dict(entities=[], furniture=[])
    for eid, room, parent in ROWS:
        entity = dict(entity_id=eid, room_id=room)
        if parent:
            entity['supported_by_entity_id'] = parent
        original['entities'].append(entity)
        original['furniture'].append(dict(entity_id=eid))
    selected = copy.deepcopy(original)
    for row in selected['furniture']:
        row.update(candidate_asset_ids=[row['entity_id'] + '_a'], candidate_record_ids=[row['entity_id'] + '_a_ref'])
    return original, selected


def joint_report(request_sha):
    def row(eid, room):
        return dict(record_id=eid + '_a_ref', asset_id=eid + '_a',
                    pose=dict(entity_id=eid, room_id=room, asset_id=eid + '_a', dimensions_m=[1, 1, 1],
                              center_xy_m=[1, 1], yaw_deg=0, base_z_m=0))
    return dict(status='feasible', passed=True, request_sha256=request_sha,
                rooms=[dict(room_id=r, passed=True) for r in ('kitchen', 'living')],
                completed_room_assignments=dict(kitchen=dict(counter=row('counter', 'kitchen')),
                    living={e: row(e, 'living') for e in ('sofa', 'console', 'tv')}))


CLEAN = dict(exit_code=0, timed_out=False, cleanup_passed=True, cleanup=dict(complete=True))
COLLISION = dict(code='collision', entity_ids=['console', 'tv'], message='Saved physical solids interpenetrate',
                 overlap_volume_m3=2.25e-06)


def write_case(root, selected, original, *, excluded=None):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    recovery.save(root / 'source_request.json', original)
    recovery.save(root / 'request.json', selected)
    recovery.save(root / 'dynamic_selection.json', dict(excluded_by_need=excluded or {}))
    recovery.save(root / 'candidate_pool.json', dict(report=dict(needs=[
        dict(entity_id=e, ranked_assets=[dict(asset_id=a) for a in assets]) for e, assets in DOMAINS.items()])))


def write_failed_output(output, selected, *, diagnostics=None, geometry_passed=False, complete=True,
                        command=None, result=None, status='feasible', passed=True):
    output = Path(output)
    attempt = output / 'chain/round_01/attempt_01'
    scene = attempt / 'generated/fullhome_asset_v16_000'
    scene.mkdir(parents=True)
    recovery.save(attempt / 'request.json', selected)
    report = joint_report(recovery.sha(attempt / 'request.json'))
    report.update(status=status, passed=passed)
    recovery.save(scene / 'joint_search_report.json', report)
    recovery.save(attempt / 'geometry/solid_audit.json', dict(
        complete=complete, geometry_passed=geometry_passed,
        diagnostics=[COLLISION] if diagnostics is None else diagnostics))
    terminal = dict(dict(inputs_unchanged=True, geometry_passed=False), **(result or {}))
    for path in (output / 'result.json', output / 'chain/result.json'):
        recovery.save(path, dict(terminal, status='wholehouse_audit_failed'))
    recovery.save(attempt.parent / 'result.json', dict(terminal, status='output_contract_failed', command=command or CLEAN))
    return attempt


class CollisionRecoveryTests(unittest.TestCase):
    def tmp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        return Path(d.name)

    def failed(self, **kwargs):
        original, selected = request_pair()
        root = self.tmp()
        write_case(root, selected, original)
        write_failed_output(root / 'execution', selected, **kwargs)
        return root, original, selected

    # ------------------------------------------------------------------------------------------ detection
    def test_a_clean_collision_failure_is_found_and_bound(self):
        root, _, _ = self.failed()
        found = recovery.find_collision_failure(root / 'execution')
        self.assertEqual(found['kind'], recovery.COLLISION_BASIS)
        self.assertEqual(found['pairs'], [['console', 'tv']])
        self.assertEqual(found['sha256'], recovery.sha(Path(found['path'])))

    def test_not_a_collision_only_failure_is_ignored(self):
        for kwargs in (dict(geometry_passed=True), dict(complete=False), dict(diagnostics=[]),
                       dict(diagnostics=[COLLISION, dict(code='support_gap', entity_ids=['tv'])]),
                       dict(diagnostics=[dict(code='collision', entity_ids=['tv'])]),
                       dict(diagnostics=[dict(code='collision', entity_ids=['tv', 'tv'])])):
            with self.subTest(kwargs=kwargs):
                root, _, _ = self.failed(**kwargs)
                self.assertIsNone(recovery.find_collision_failure(root / 'execution'))

    def test_no_audit_means_no_collision_failure(self):
        root = self.tmp()
        (root / 'execution').mkdir()
        self.assertIsNone(recovery.find_collision_failure(root / 'execution'))

    def test_an_unclean_finish_is_never_recovered(self):
        for kwargs in (dict(command=dict(CLEAN, timed_out=True)), dict(command=dict(CLEAN, cleanup_passed=False)),
                       dict(command=dict(CLEAN, cleanup=dict(complete=False))),
                       dict(result=dict(inputs_unchanged=False)), dict(result=dict(geometry_passed=True))):
            with self.subTest(kwargs=kwargs):
                root, _, _ = self.failed(**kwargs)
                with self.assertRaises(ValueError):
                    recovery.find_collision_failure(root / 'execution')

    def test_the_layout_report_must_be_feasible_and_bound_to_the_attempt_request(self):
        for kwargs in (dict(status='search_budget_exhausted'), dict(passed=False)):
            with self.subTest(kwargs=kwargs):
                root, _, _ = self.failed(**kwargs)
                with self.assertRaises(ValueError):
                    recovery.find_collision_failure(root / 'execution')
        root, _, selected = self.failed()
        attempt_request = root / 'execution/chain/round_01/attempt_01/request.json'
        changed = recovery.read(attempt_request)
        changed['furniture'][0]['candidate_asset_ids'] = ['tampered']
        recovery.save(attempt_request, changed)
        with self.assertRaises(ValueError):
            recovery.find_collision_failure(root / 'execution')

    # ---------------------------------------------------------------------------------------------- plan
    def plan(self, original, selected, feedback_root, **kwargs):
        feedback = recovery.find_collision_failure(feedback_root / 'execution')
        return recovery.plan_collision_recovery(original, selected, feedback, DOMAINS, kwargs.pop('excluded', {}), **kwargs)

    def test_the_supported_item_is_replaced_first_and_nothing_is_omitted(self):
        root, original, selected = self.failed()
        plan = self.plan(original, selected, root)
        self.assertEqual(plan['status'], 'retry_same_style_function_pool')
        self.assertEqual(plan['changed_entity_id'], 'tv')
        self.assertEqual(plan['excluded_by_need']['tv'], ['tv_a'])
        self.assertEqual(set(plan['retained_records']), {'counter', 'sofa', 'console'})
        self.assertEqual(plan['required_entity_ids'], sorted(e for e, _, _ in ROWS))
        self.assertEqual({p['entity_id'] for p in plan['fixed_entities']}, {'counter'})
        self.assertFalse(plan['inventory_reduction_allowed'])
        for key in ('layout_omitted_entity_ids', 'layout_omissions', 'omission_basis'):
            self.assertNotIn(key, plan)

    def test_the_support_is_tried_when_the_supported_item_has_no_replacement(self):
        root, original, selected = self.failed()
        self.assertEqual(self.plan(original, selected, root, excluded={'tv': ['tv_b', 'tv_c']})['changed_entity_id'], 'console')
        self.assertEqual(self.plan(original, selected, root, unavailable={'tv'})['changed_entity_id'], 'console')

    def test_pinned_items_are_never_replaced(self):
        root, original, selected = self.failed()
        pinned = copy.deepcopy(original)
        next(r for r in pinned['furniture'] if r['entity_id'] == 'tv')['asset_id'] = 'tv_a'
        self.assertEqual(self.plan(pinned, selected, root)['changed_entity_id'], 'console')
        for eid in ('tv', 'console'):
            next(r for r in pinned['furniture'] if r['entity_id'] == eid)['record_id'] = eid + '_a_ref'
        plan = self.plan(pinned, selected, root)
        self.assertEqual(plan['status'], 'collision_candidates_exhausted')
        self.assertEqual(sorted(plan['original_pin_blocked_entities']), ['console', 'tv'])

    def test_an_authored_fixed_pose_blocks_replacement(self):
        root, original, selected = self.failed()
        fixed = copy.deepcopy(original)
        fixed['search_constraints'] = dict(fixed_entities=[dict(entity_id='tv', room_id='living', record_id='tv_a_ref')])
        self.assertEqual(self.plan(fixed, selected, root)['changed_entity_id'], 'console')

    def test_a_collision_between_unrelated_items_is_not_handled(self):
        root, original, selected = self.failed(diagnostics=[dict(COLLISION, entity_ids=['sofa', 'tv'])])
        self.assertEqual(self.plan(original, selected, root)['status'], 'collision_not_a_support_pair')

    def test_unknown_entities_and_mixed_rooms_are_not_handled(self):
        root, original, selected = self.failed(diagnostics=[dict(COLLISION, entity_ids=['ghost', 'tv'])])
        self.assertEqual(self.plan(original, selected, root)['status'], 'collision_entities_unknown')
        root, original, selected = self.failed(diagnostics=[COLLISION, dict(COLLISION, entity_ids=['counter', 'sofa'])])
        self.assertIn(self.plan(original, selected, root)['status'], {'collision_not_a_support_pair', 'ambiguous_failed_room'})

    def test_a_retained_item_with_several_candidates_is_ambiguous(self):
        root, original, selected = self.failed()
        selected['furniture'][1]['candidate_asset_ids'] = ['sofa_a', 'sofa_b']
        self.assertEqual(self.plan(original, selected, root)['status'], 'ambiguous_retained_selection')

    # ---------------------------------------------------------------------------------- prepare / execute
    def preparer(self, log, exhausted=()):
        def prepare(root_case, previous_case, destination, plan, feedback, engine):
            log.append(plan['changed_entity_id'])
            if plan['changed_entity_id'] in exhausted:
                raise recovery.ReplacementPoolExhausted([plan['changed_entity_id']])
            selected = recovery.read(Path(previous_case) / 'request.json')
            row = next(r for r in selected['furniture'] if r['entity_id'] == plan['changed_entity_id'])
            taken = set(plan['excluded_by_need'][plan['changed_entity_id']])
            new = next(a for a in DOMAINS[row['entity_id']] if a not in taken)
            row.update(candidate_asset_ids=[new], candidate_record_ids=[new + '_ref'])
            write_case(destination, selected, recovery.read(Path(root_case) / 'source_request.json'),
                       excluded=plan['excluded_by_need'])
            return Path(destination) / 'execution'
        return prepare

    def test_the_support_is_tried_when_the_pool_of_the_supported_item_is_exhausted(self):
        root, _, _ = self.failed()
        feedback = recovery.find_collision_failure(root / 'execution')
        log = []
        choice = recovery.prepare_collision_recovery_choice(root, root, feedback, Path('.'), attempt_number=2,
            retry_preparer=self.preparer(log, exhausted={'tv'}))
        self.assertEqual((choice['status'], log), ('prepared', ['tv', 'console']))
        self.assertEqual(choice['unavailable_replacements'], ['tv'])

    def test_exhaustion_of_both_ends_stops_with_a_named_status(self):
        root, _, _ = self.failed()
        feedback = recovery.find_collision_failure(root / 'execution')
        log = []
        choice = recovery.prepare_collision_recovery_choice(root, root, feedback, Path('.'), attempt_number=2,
            retry_preparer=self.preparer(log, exhausted={'tv', 'console'}))
        self.assertEqual((choice['status'], log), ('collision_candidates_exhausted', ['tv', 'console']))

    def run_chain(self, root, *, collisions):
        """Execute with recovery; the first `collisions` attempts collide, the next one passes."""
        runs, log = [], []

        def run_attempt(case, output):
            selected = recovery.read(Path(case) / 'request.json')
            runs.append(Path(case).name)
            if len(runs) <= collisions:
                write_failed_output(output, selected)
                return 1
            return 0
        rc = recovery.execute_with_recovery(root, root / 'execution', Path('.'), run_attempt=run_attempt,
                                            retry_preparer=self.preparer(log), audit=lambda *_: None)
        return rc, runs, log, recovery.read(root / 'layout_recovery_execution.json')

    def test_a_collision_is_replaced_and_the_next_attempt_can_pass(self):
        original, selected = request_pair()
        root = self.tmp()
        write_case(root, selected, original)
        rc, runs, log, ledger = self.run_chain(root, collisions=1)
        self.assertEqual((rc, log, ledger['passed'], len(runs)), (0, ['tv'], True, 2))
        plan = ledger['attempts'][0]['recovery_plan']
        self.assertEqual(plan['native_failure_status'], recovery.COLLISION_BASIS)

    def test_replacements_accumulate_and_stay_bounded(self):
        original, selected = request_pair()
        root = self.tmp()
        write_case(root, selected, original)
        rc, runs, log, ledger = self.run_chain(root, collisions=50)
        self.assertEqual(rc, 1)
        self.assertIn(ledger['status'], {'collision_recovery_attempts_exhausted', 'collision_candidates_exhausted',
                                         'repeated_candidate_combination_blocked'})
        self.assertLessEqual(len(log), recovery.COLLISION_RECOVERY_MAX_ATTEMPTS)
        self.assertFalse(ledger['passed'])

    def test_a_two_entity_finding_that_is_not_a_collision_is_ignored(self):
        root, _, _ = self.failed(diagnostics=[dict(code='support_gap', entity_ids=['console', 'tv'])])
        self.assertIsNone(recovery.find_collision_failure(root / 'execution'))

    def test_the_attempt_cap_is_enforced_with_a_named_status(self):
        original, selected = request_pair()
        root = self.tmp()
        write_case(root, selected, original)
        saved = dict(DOMAINS)
        DOMAINS['tv'] = ['tv_%d' % i for i in range(30)]
        DOMAINS['tv'][0] = 'tv_a'
        self.addCleanup(lambda: DOMAINS.update(saved))
        original_cap = recovery.COLLISION_RECOVERY_MAX_ATTEMPTS
        recovery.COLLISION_RECOVERY_MAX_ATTEMPTS = 2
        self.addCleanup(lambda: setattr(recovery, 'COLLISION_RECOVERY_MAX_ATTEMPTS', original_cap))
        rc, runs, log, ledger = self.run_chain(root, collisions=50)
        self.assertEqual((rc, ledger['status'], len(log)), (1, 'collision_recovery_attempts_exhausted', 2))

    def test_a_non_collision_geometry_failure_still_stops(self):
        original, selected = request_pair()
        root = self.tmp()
        write_case(root, selected, original)

        def run_attempt(case, output):
            write_failed_output(output, recovery.read(Path(case) / 'request.json'),
                                diagnostics=[dict(code='support_gap', entity_ids=['tv'])])
            return 1
        rc = recovery.execute_with_recovery(root, root / 'execution', Path('.'), run_attempt=run_attempt,
                                            retry_preparer=self.preparer([]), audit=lambda *_: None)
        self.assertEqual(rc, 1)
        self.assertEqual(recovery.read(root / 'layout_recovery_execution.json')['status'],
                         'failure_outside_candidate_layout_recovery')


if __name__ == '__main__':
    unittest.main()
