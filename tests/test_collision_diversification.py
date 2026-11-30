"""Repeated support collisions change candidate order, never audit criteria."""
import copy
import unittest
import layout_recovery as recovery
from test_collision_recovery import DOMAINS, request_pair, joint_report

class CollisionDiversificationTests(unittest.TestCase):
    def setUp(self):
        self.original, self.selected = request_pair()
        self.feedback = {'pairs': [['console', 'tv']], 'report': joint_report('test')}

    def plan(self, selected=None, history=(), **kwargs):
        return recovery.plan_collision_recovery(self.original, selected or self.selected,
            self.feedback, DOMAINS, {}, history=history, **kwargs)

    def two_failures(self):
        first = self.plan()
        selected = copy.deepcopy(self.selected)
        rule = next(r for r in selected['furniture'] if r['entity_id'] == 'tv')
        rule.update(candidate_asset_ids=['tv_b'], candidate_record_ids=['tv_b_ref'])
        return selected, [{'recovery_plan': first}]

    def test_two_children_on_identical_support_try_support_first(self):
        selected, history = self.two_failures()
        plan = self.plan(selected, history)
        self.assertEqual(plan['changed_entity_id'], 'console')
        self.assertEqual(plan['repeated_collision_supports'], ['console'])
        self.assertFalse(plan['inventory_reduction_allowed'])
        self.assertEqual(plan['required_entity_ids'], sorted(DOMAINS))
        self.assertEqual(plan['retained_records']['tv']['asset_id'], 'tv_b')

    def test_same_child_repeated_does_not_trigger(self):
        plan = self.plan(history=[{'recovery_plan': self.plan()}])
        self.assertEqual(plan['changed_entity_id'], 'tv')

    def test_changed_support_record_does_not_reuse_old_history(self):
        selected, history = self.two_failures()
        rule = next(r for r in selected['furniture'] if r['entity_id'] == 'console')
        rule['candidate_record_ids'] = ['new_geometry']
        self.assertEqual(self.plan(selected, history)['changed_entity_id'], 'tv')

    def test_noncollision_history_does_not_trigger(self):
        selected, history = self.two_failures()
        history[0]['recovery_plan']['native_failure_status'] = 'search_budget_exhausted'
        self.assertEqual(self.plan(selected, history)['changed_entity_id'], 'tv')

    def test_pinned_support_keeps_child_replacement(self):
        selected, history = self.two_failures()
        next(r for r in self.original['furniture'] if r['entity_id'] == 'console')['asset_id'] = 'console_a'
        self.assertEqual(self.plan(selected, history)['changed_entity_id'], 'tv')

    def test_unavailable_support_keeps_child_replacement(self):
        selected, history = self.two_failures()
        self.assertEqual(self.plan(selected, history, unavailable={'console'})['changed_entity_id'], 'tv')

if __name__ == '__main__':
    unittest.main()
