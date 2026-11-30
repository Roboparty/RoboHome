import copy
import importlib
import unittest

from engine.feedback import plan_repair
from engine.tests.test_feedback import inputs


class SearchFeedbackTests(unittest.TestCase):
    def test_all_localized_diagnostics_form_one_joint_cut(self):
        manifest, request, _ = inputs()
        diagnostics = [dict(code='approach_width_below_minimum', entity_ids=[eid],
                            message='Either support may satisfy the task.')
                       for eid in ('lamp', 'table_10')]
        for row in manifest['entities']:
            row['canonical_transform'] = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        following = plan_repair(manifest, request, diagnostics)['next_request']
        cuts = following['search_constraints']['nogoods']
        self.assertEqual(len(cuts), 1)
        self.assertEqual([row['entity_id'] for row in cuts[0]['entities']], ['lamp', 'table_10'])
        changed = copy.deepcopy(manifest)
        changed['entities'][5]['center_xy_m'][0] += .3
        actual = {row['entity_id']: row for row in changed['entities']}
        native = importlib.import_module('engine.source.scripts.'
            'internal.scene_generation.real_assets.repair_constraints').RepairConstraints(following, manifest)
        self.assertTrue(native.assignment_errors({row['entity_id']: row for row in manifest['entities']},
                                                complete=True))
        self.assertEqual(native.assignment_errors(actual, complete=True), [])

    def test_caller_cuts_are_retained_verbatim(self):
        manifest, request, diagnostics = inputs()
        supplied = [dict(code='authored', entities=[copy.deepcopy(manifest['entities'][5])],
                         opaque={'keep': 1.0})]
        request['search_constraints'] = dict(schema='rhg.search-constraints.v1', nogoods=supplied)
        original = copy.deepcopy(request)
        out = plan_repair(manifest, request, diagnostics)['next_request']['search_constraints']
        self.assertEqual(out['nogoods'][:-1], supplied)
        self.assertEqual(request, original)

    def test_authored_fixed_lock_cannot_be_relaxed_by_diagnostics(self):
        manifest, request, _ = inputs()
        request['search_constraints'] = dict(schema='rhg.search-constraints.v1',
            fixed_entities=[copy.deepcopy(manifest['entities'][5])])
        plan = plan_repair(manifest, request, [dict(code='access_blocked',
            entity_ids=['lamp'], message='Authored fixed pose cannot move.')])
        self.assertEqual(plan['status'], 'manual_review_required')
        self.assertIsNone(plan['next_request'])

    def test_authored_lock_on_dependency_also_blocks_repair(self):
        manifest, request, diagnostics = inputs()
        request['search_constraints'] = dict(schema='rhg.search-constraints.v1',
            fixed_entities=[copy.deepcopy(manifest['entities'][1])])
        self.assertEqual(plan_repair(manifest, request, diagnostics)['status'], 'manual_review_required')

    def test_authored_lock_conflicting_with_actual_output_is_not_rebased(self):
        manifest, request, diagnostics = inputs()
        lock = copy.deepcopy(manifest['entities'][5])
        lock['center_xy_m'][0] += 1
        request['search_constraints'] = dict(schema='rhg.search-constraints.v1', fixed_entities=[lock])
        self.assertEqual(plan_repair(manifest, request, diagnostics)['status'], 'manual_review_required')

    def test_authored_numeric_pose_does_not_conflict_only_because_of_json_number_types(self):
        manifest, request, diagnostics = inputs()
        lock = copy.deepcopy(manifest['entities'][5])
        lock.update(center_xy_m=[5.,2], yaw_deg=90, base_z_m=0)
        request['search_constraints'] = dict(schema='rhg.search-constraints.v1', fixed_entities=[lock])
        plan = plan_repair(manifest, request, diagnostics)
        self.assertEqual(plan['status'], 'repair_planned')
        fixed = {row['entity_id']: row for row in plan['next_request']['search_constraints']['fixed_entities']}
        self.assertEqual(fixed['lamp'], lock)

    def test_only_generated_locks_can_be_released_in_later_round(self):
        manifest, request, diagnostics = inputs()
        authored = copy.deepcopy(manifest['entities'][6])
        request['search_constraints'] = dict(schema='rhg.search-constraints.v1', fixed_entities=[authored])
        first = plan_repair(manifest, request, diagnostics)
        prior = first['next_request']['search_constraints']
        self.assertIn('repair_lock_provenance', prior)
        second = plan_repair(manifest, first['next_request'], [dict(code='access_blocked',
            entity_ids=['lamp'], message='Previously generated lock may be released.')], attempt_index=2)
        self.assertEqual(second['status'], 'repair_planned')
        fixed = {row['entity_id']: row for row in second['next_request']['search_constraints']['fixed_entities']}
        self.assertNotIn('lamp', fixed)
        self.assertEqual(fixed['table_10'], authored)
        blocked = plan_repair(manifest, first['next_request'], [dict(code='access_blocked',
            entity_ids=['table_10'], message='Authored lock remains authored.')], attempt_index=2)
        self.assertEqual(blocked['status'], 'manual_review_required')

    def test_tampered_generated_lock_provenance_is_rejected(self):
        manifest, request, diagnostics = inputs()
        first = plan_repair(manifest, request, diagnostics)
        following = first['next_request']
        following['search_constraints']['fixed_entities'][0]['yaw_deg'] += 1
        with self.assertRaises(ValueError):
            plan_repair(manifest, following, diagnostics, attempt_index=2)

    def test_unmarked_old_locks_remain_authored(self):
        manifest, request, diagnostics = inputs()
        following = plan_repair(manifest, request, diagnostics)['next_request']
        following['search_constraints'].pop('repair_lock_provenance')
        plan = plan_repair(manifest, following, [dict(code='access_blocked', entity_ids=['lamp'],
            message='Unmarked locks cannot be assumed temporary.')], attempt_index=2)
        self.assertEqual(plan['status'], 'manual_review_required')

    def test_orphaned_lock_provenance_is_rejected(self):
        manifest, request, diagnostics = inputs()
        following = plan_repair(manifest, request, diagnostics)['next_request']
        following.pop('repair')
        with self.assertRaises(ValueError):
            plan_repair(manifest, following, diagnostics, attempt_index=2)

    def test_feedback_locks_unaffected_and_excludes_failed_joint_assignment(self):
        manifest, request, diagnostics = inputs()
        original = copy.deepcopy((manifest, request))
        plan = plan_repair(manifest, request, diagnostics)
        constraints = plan['next_request']['search_constraints']
        self.assertEqual(constraints['schema'], 'rhg.search-constraints.v1')
        self.assertEqual([r['entity_id'] for r in constraints['fixed_entities']],
                         plan['preserved_entity_ids'])
        self.assertEqual(constraints['asset_locks'], manifest['entities'])
        self.assertEqual([r['entity_id'] for r in constraints['nogoods'][0]['entities']], ['table'])
        self.assertEqual((manifest, request), original)

    def test_joint_conflict_retains_combination_and_previous_cuts(self):
        manifest, request, diagnostics = inputs()
        diagnostics[0]['entity_ids'] = ['table', 'chair']
        first = plan_repair(manifest, request, diagnostics)
        changed = copy.deepcopy(manifest)
        changed['entities'][0]['center_xy_m'][0] += .3
        second = plan_repair(changed, first['next_request'], diagnostics, attempt_index=2)
        cuts = second['next_request']['search_constraints']['nogoods']
        self.assertEqual(len(cuts), 2)
        self.assertEqual([r['entity_id'] for r in cuts[0]['entities']], ['table', 'chair'])
        self.assertNotEqual(cuts[0]['entities'][0]['center_xy_m'], cuts[1]['entities'][0]['center_xy_m'])

    def test_invalid_search_schema_does_not_silently_drop_constraints(self):
        manifest, request, diagnostics = inputs()
        request['search_constraints'] = {'schema': 'unknown'}
        with self.assertRaises(ValueError):
            plan_repair(manifest, request, diagnostics)
