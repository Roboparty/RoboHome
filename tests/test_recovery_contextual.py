"""bounded context recovery tests, no geometry or asset preparation mocks."""
import copy
import os
import unittest
from unittest.mock import patch
import layout_recovery as recovery
from test_recovery_functional_fair import fixture

class ContextualRecoveryTests(unittest.TestCase):
    def call(self,args,excluded=None,history=(),**kw):
        with patch.dict(os.environ,RHG_LAYOUT_RECOVERY_POLICY='functional_context_v2'):
            return recovery.plan_recovery(*args,excluded or {},history=history,**kw)

    def history_after_chair_swap(self):
        args=fixture()
        first=self.call(args)
        eid=first['changed_entity_id']
        self.assertTrue(eid.startswith('chair'))
        next_args=copy.deepcopy(args)
        rule=next(r for r in next_args[1]['furniture'] if r['entity_id']==eid)
        rule.update(candidate_asset_ids=[eid+'_1'],candidate_record_ids=[eid+'_1_ref'])
        return next_args,first,eid

    def test_unmodified_default_matches_explicit_default(self):
        args=fixture()
        with patch.dict(os.environ,{},clear=False):
            os.environ.pop('RHG_LAYOUT_RECOVERY_POLICY',None)
            a=recovery.plan_recovery(*args,{})
        with patch.dict(os.environ,RHG_LAYOUT_RECOVERY_POLICY='conflict_weighted'):
            b=recovery.plan_recovery(*args,{})
        self.assertEqual(a,b)
        self.assertNotIn('layout_context_state',a)

    def test_changed_table_releases_only_managed_layout_rejection(self):
        args,first,eid=self.history_after_chair_swap()
        table=next(r for r in args[1]['furniture'] if r['entity_id']=='table')
        table.update(candidate_asset_ids=['table_1'],candidate_record_ids=['table_1_ref'])
        excluded=copy.deepcopy(first['excluded_by_need']);excluded[eid].append('intrinsically_bad')
        before=copy.deepcopy((args,excluded,first))
        plan=self.call(args,excluded,history=[dict(recovery_plan=first)])
        self.assertNotIn(eid+'_0',plan['excluded_by_need'].get(eid,[]))
        self.assertIn('intrinsically_bad',plan['excluded_by_need'][eid])
        self.assertEqual(plan['context_released_exclusions'][0]['asset_id'],eid+'_0')
        self.assertEqual((args,excluded,first),before)

    def test_same_context_keeps_old_asset_blocked(self):
        args,first,eid=self.history_after_chair_swap()
        plan=self.call(args,first['excluded_by_need'],history=[dict(recovery_plan=first)])
        self.assertIn(eid+'_0',plan['excluded_by_need'][eid])
        self.assertEqual(plan['context_released_exclusions'],[])

    def test_returning_to_failed_context_reblocks_old_asset(self):
        args,first,eid=self.history_after_chair_swap()
        table=next(r for r in args[1]['furniture'] if r['entity_id']=='table')
        original_table=copy.deepcopy(table)
        table.update(candidate_asset_ids=['table_1'],candidate_record_ids=['table_1_ref'])
        excluded,state,contexts,released=recovery._contextual_layout_exclusions(
            args[0],args[1],args[3],first['excluded_by_need'],[dict(recovery_plan=first)],[eid])
        self.assertNotIn(eid+'_0',excluded.get(eid,[]))
        table.clear();table.update(original_table)
        excluded2,state2,_,_=recovery._contextual_layout_exclusions(
            args[0],args[1],args[3],excluded,
            [dict(recovery_plan=dict(layout_context_state=state))],[eid])
        self.assertIn(eid+'_0',excluded2[eid])

    def test_qualification_rejection_after_release_remains_hard(self):
        args,first,eid=self.history_after_chair_swap()
        table=next(r for r in args[1]['furniture'] if r['entity_id']=='table')
        table.update(candidate_asset_ids=['table_1'],candidate_record_ids=['table_1_ref'])
        excluded,state,_,_=recovery._contextual_layout_exclusions(
            args[0],args[1],args[3],first['excluded_by_need'],[dict(recovery_plan=first)],[eid])
        # Selection re-added this asset after a source qualification failure.
        excluded[eid]=[eid+'_0']
        table.update(candidate_asset_ids=['table_2'],candidate_record_ids=['table_2_ref'])
        next_excluded,_,_,released=recovery._contextual_layout_exclusions(
            args[0],args[1],args[3],excluded,
            [dict(recovery_plan=dict(layout_context_state=state))],[eid])
        self.assertIn(eid+'_0',next_excluded[eid])
        self.assertEqual(released,[])

    def test_legacy_exclusions_are_never_reset(self):
        args=fixture();excluded={'chair_a':['chair_a_1'],'table':['table_1']}
        plan=self.call(args,excluded)
        for eid,assets in excluded.items():self.assertTrue(set(assets)<=set(plan['excluded_by_need'][eid]))

    def test_fixed_and_pinned_entities_preserved(self):
        args=fixture()
        args[0]['furniture'][0]['asset_id']='chair_a_0'
        args[0]['search_constraints']={'fixed_entities':[dict(entity_id='table',room_id='dining',record_id='table_ref')]}
        plan=self.call(args,unavailable_replacements=['chair_b','chair_c'])
        self.assertEqual(plan['changed_entity_id'],'chair_d')
        self.assertEqual(plan['retained_records']['chair_a']['asset_id'],'chair_a_0')
        self.assertIn('table',[r['entity_id'] for r in plan['fixed_entities']])
        self.assertEqual(len(plan['required_entity_ids']),6)

    def test_room_attempt_budget_is_explicit_and_does_not_drop_inventory(self):
        args=fixture()
        history=[dict(recovery_plan=dict(failed_room_id='dining',changed_entity_id='chair_a')) for _ in range(32)]
        plan=self.call(args,history=history)
        self.assertEqual(plan['status'],'contextual_layout_attempt_budget_exhausted')
        self.assertNotIn('layout_omitted_entity_ids',plan)
        self.assertFalse(plan['infeasibility_proven'])

    def test_invalid_budget_fails_closed(self):
        for value in ['0','-1','257','many']:
            with self.subTest(value=value),patch.dict(os.environ,RHG_LAYOUT_CONTEXT_MAX_ATTEMPTS=value):
                with self.assertRaisesRegex(ValueError,'invalid_layout_context_attempt_budget'):
                    self.call(fixture())

    def test_optional_objects_are_not_dropped_by_new_policy(self):
        args=fixture();args[2]['status']='search_budget_exhausted'
        args[2]['rooms'][0]['budget_exhausted']=True
        for rows in (args[0]['entities'],args[1]['entities']):
            for e in rows:e.update(role='dining_chair',requirements={'best_effort_furnishing':True})
        history=[dict(recovery_plan=dict(failed_room_id='dining',changed_entity_id='chair_a')) for _ in range(4)]
        plan=self.call(args,history=history)
        self.assertEqual(plan['status'],'retry_same_style_function_pool')
        self.assertNotIn('layout_omitted_entity_ids',plan)

    def exhausted(self, role):
        args=fixture()
        for eid in args[3]:args[3][eid]=[eid+'_0']
        for rows in (args[0]['entities'],args[1]['entities']):
            for e in rows:e.update(role=role,requirements={'best_effort_furnishing':True})
        return self.call(args)

    # Merge decision: once every replacement is exhausted an optional item may still be dropped (recorded, replayable), as in the
    # default policy; the early budget-based omission stays off (test above). Core furniture is never dropped.
    def test_no_alternatives_drops_an_optional_item_only_after_replacements_are_exhausted(self):
        plan=self.exhausted('dining_chair')
        self.assertEqual(plan['status'],'retry_with_recorded_layout_gap')
        self.assertTrue(plan['layout_omitted_entity_ids'])

    def test_no_alternatives_never_drops_core_furniture(self):
        for role in ('bed','wardrobe','sofa','dining_table','toilet','refrigerator'):
            plan=self.exhausted(role)
            self.assertEqual(plan['status'],'layout_candidates_exhausted',role)
            self.assertNotIn('layout_omitted_entity_ids',plan,role)

    def test_structural_conflict_does_not_expand_scope(self):
        args=fixture()
        args[2]['rooms'][0]['conflict_evidence']=[dict(entity_ids=['chair_a'],reason='opening',count=1)]
        plan=self.call(args)
        self.assertEqual(plan['changed_entity_id'],'chair_a')
        self.assertNotIn('functional_neighbourhood',plan)
        self.assertEqual(plan['layout_context_state']['active'],[])

    def test_other_room_change_does_not_release_layout_rejection(self):
        args,first,eid=self.history_after_chair_swap()
        args[1]['entities'].append(dict(entity_id='other',room_id='bedroom'))
        args[1]['furniture'].append(dict(entity_id='other',candidate_asset_ids=['bed_2'],candidate_record_ids=['bed_2_ref']))
        args[0]['furniture'].append(dict(entity_id='other'))
        # Original request is part of context: use same original on both sides.
        first['layout_context_state']['active'][0]['context']=recovery._layout_context_key(args[0],args[1],args[3],eid)
        first['layout_context_state']['failures'][0]['context']=first['layout_context_state']['active'][0]['context']
        args[1]['furniture'][-1]['candidate_asset_ids']=['bed_3']
        _,_,_,released=recovery._contextual_layout_exclusions(
            args[0],args[1],args[3],first['excluded_by_need'],[dict(recovery_plan=first)],[eid])
        self.assertEqual(released,[])

    def test_same_asset_different_record_changes_context(self):
        args,first,eid=self.history_after_chair_swap()
        table=next(r for r in args[1]['furniture'] if r['entity_id']=='table')
        # A newly prepared frame/version of the same asset is not the same peer.
        table['candidate_record_ids']=['table_0_new_frame_ref']
        plan=self.call(args,first['excluded_by_need'],history=[dict(recovery_plan=first)])
        self.assertNotIn(eid+'_0',plan['excluded_by_need'].get(eid,[]))
        self.assertTrue(plan['context_released_exclusions'])
        self.assertNotIn('failed_asset_combination',plan)

    def test_malformed_context_memory_rejected(self):
        with self.assertRaisesRegex(ValueError,'invalid_layout_context_memory'):
            self.call(fixture(),history=[dict(recovery_plan=dict(layout_context_state={'schema':'broken'}))])

if __name__=='__main__':unittest.main()
