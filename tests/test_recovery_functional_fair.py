import copy
import os
import unittest
from unittest.mock import patch
import layout_recovery as recovery


def fixture():
    ids = ['chair_a', 'chair_b', 'chair_c', 'table', 'chair_d', 'cabinet']
    original = dict(entities=[dict(entity_id=e, room_id='dining',
        **({'front_target_entity_id': 'table'} if e.startswith('chair') else {}))
        for e in ids], furniture=[dict(entity_id=e) for e in ids])
    selected = copy.deepcopy(original)
    for row in selected['furniture']:
        row.update(candidate_asset_ids=[row['entity_id']+'_0'],
                   candidate_record_ids=[row['entity_id']+'_ref'])
    domains = {e: [e+'_0', e+'_1'] for e in ids}
    report = dict(status='infeasible_on_declared_pose_grid', passed=False,
        rooms=[dict(room_id='dining', passed=False, last_conflict=dict(entity_id='chair_c'),
            conflict_evidence=[
                dict(entity_ids=['chair_a','chair_b'], reason='furniture_collision', count=4000),
                dict(entity_ids=['chair_a','chair_c'], reason='furniture_collision', count=4000),
                dict(entity_ids=['chair_b','chair_c'], reason='furniture_collision', count=3768)])])
    return original, selected, report, domains


class FunctionalFairRecoveryTests(unittest.TestCase):
    def call(self, args, **kwargs):
        with patch.dict(os.environ, RHG_LAYOUT_RECOVERY_POLICY='functional_fair_v1'):
            return recovery.plan_recovery(*args, {}, **kwargs)

    def test_untried_functional_parent_before_repeating_chairs(self):
        args = fixture()
        history = []
        choices = []
        for _ in range(5):
            plan = self.call(args, history=history)
            choices.append(plan['changed_entity_id'])
            history.append(dict(recovery_plan=plan))
            self.assertEqual(plan['required_entity_ids'], sorted(e['entity_id'] for e in args[0]['entities']))
            self.assertNotIn('layout_omitted_entity_ids', plan)
        self.assertEqual(set(choices), {'chair_a','chair_b','chair_c','chair_d','table'})
        self.assertNotIn('cabinet', choices)
        self.assertLess(choices.index('table'), 5)

    def test_default_and_explicit_default_are_identical(self):
        args = fixture()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('RHG_LAYOUT_RECOVERY_POLICY', None)
            default = recovery.plan_recovery(*args,{})
        with patch.dict(os.environ, RHG_LAYOUT_RECOVERY_POLICY='conflict_weighted'):
            explicit = recovery.plan_recovery(*args,{})
        self.assertEqual(default,explicit)
        self.assertNotIn('recovery_priority_policy',default)

    def test_pinned_unavailable_and_exhausted_remain_skipped(self):
        args = fixture()
        args[0]['furniture'][0]['asset_id']='chair_a_0'
        args[3]['chair_b']=['chair_b_0']
        plan=self.call(args,unavailable_replacements=['chair_c'])
        self.assertIn(plan['changed_entity_id'],{'chair_d','table'})
        self.assertIn('chair_a',plan['retained_records'])

    def test_cross_room_target_is_ignored(self):
        args=fixture()
        for e in args[1]['entities']:
            if e['entity_id']=='table': e['room_id']='bedroom'
        plan=self.call(args,history_counts={'dining':{'chair_a':5,'chair_b':5,'chair_c':5}})
        self.assertNotIn('functional_neighbourhood',plan)
        self.assertIn(plan['changed_entity_id'],{'chair_a','chair_b','chair_c'})

    def test_self_link_and_cycle_terminate(self):
        args=fixture()
        args[1]['entities'][3]['front_target_entity_id']='chair_a'
        args[1]['entities'][5]['front_target_entity_id']='cabinet'
        plan=self.call(args)
        self.assertEqual(len(plan['functional_neighbourhood']),5)

    def test_completed_room_pose_is_preserved(self):
        from test_layout_recovery import fixture as legacy_fixture
        original,selected,domains,report=legacy_fixture()
        selected['entities'][1]['front_target_entity_id']='counter'
        args=(original,selected,report,domains)
        plan=self.call(args,history_counts={'kitchen':{'counter':2}})
        self.assertEqual(plan['changed_entity_id'],'hood')
        self.assertEqual(plan['fixed_entities'][0]['center_xy_m'],[2,2])
        self.assertEqual(plan['fixed_entities'][0]['record_id'],'sofa_a_ref')
        self.assertEqual(plan['retained_records']['sofa']['record_ids'],['sofa_a_ref'])

    def test_unknown_policy_fails_closed(self):
        with patch.dict(os.environ,RHG_LAYOUT_RECOVERY_POLICY='typo'):
            with self.assertRaisesRegex(ValueError,'unsupported_layout_recovery_policy'):
                recovery.plan_recovery(*fixture(),{})

    def test_structural_scope_does_not_expand_to_table(self):
        args=fixture()
        args[2]['rooms'][0]['conflict_evidence']=[dict(entity_ids=['chair_a'],reason='opening',count=1)]
        plan=self.call(args)
        self.assertEqual(plan['changed_entity_id'],'chair_a')
        self.assertNotIn('functional_neighbourhood',plan)

    def test_optional_omission_choice_preserves_baseline(self):
        args=fixture()
        args[2]['status']='search_budget_exhausted'
        args[2]['rooms'][0]['budget_exhausted']=True
        for rows in (args[0]['entities'], args[1]['entities']):
            for e in rows:
                e['requirements']=dict(best_effort_furnishing=True)
                e['role']='dining_table' if e['entity_id']=='table' else 'dining_chair'
        history=[dict(recovery_plan=dict(failed_room_id='dining',changed_entity_id=e)) for e in ['chair_a','chair_b','chair_c']]
        with patch.dict(os.environ,RHG_LAYOUT_RECOVERY_POLICY='conflict_weighted'):
            old=recovery.plan_recovery(*args,{},history=history)
        new=self.call(args,history=history)
        for key in ['status','changed_entity_id','layout_omitted_entity_ids']:
            self.assertEqual(old.get(key),new.get(key))

if __name__=='__main__':
    unittest.main()
