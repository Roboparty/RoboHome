"""Repeated weighted search failures must not starve an explicit empty-domain peer."""
import copy
import os
import unittest
from unittest.mock import patch
import layout_recovery as recovery


def fixture():
    entities = [dict(entity_id=e, room_id='bedroom', role=role, category=role,
                    requirements=dict(best_effort_furnishing=True))
                for e, role in [('bed','bed'),('wardrobe','wardrobe'),('nightstand','side_table')]]
    entities[-1]['front_target_entity_id']='bed'
    original=dict(entities=entities, furniture=[dict(entity_id=e['entity_id']) for e in entities])
    selected=copy.deepcopy(original)
    for rule in selected['furniture']:
        rule.update(candidate_asset_ids=[rule['entity_id']+'_a'], candidate_record_ids=[rule['entity_id']+'_r'])
    domains={e['entity_id']:[e['entity_id']+'_a',e['entity_id']+'_b'] for e in entities}
    report=dict(status='infeasible_on_declared_pose_grid',passed=False,rooms=[dict(room_id='bedroom',passed=False,
        conflict_evidence=[dict(entity_ids=['wardrobe','bed'],entity_id='wardrobe',reason='furniture_collision',count=10000),
                           dict(entity_ids=['nightstand','bed'],entity_id='nightstand',reason='no_native_pose_domain',count=70)])])
    return original, selected, report, domains, {}


class EmptyDomainFairness(unittest.TestCase):
    def plan(self,args,counts=None,policy='stable_group_v1'):
        with patch.dict(os.environ,{'RHG_LAYOUT_RECOVERY_POLICY':policy}):
            return recovery.plan_recovery(*args,history_counts=counts or {})

    def test_repeated_dominant_failures_give_untried_linked_empty_peer_one_turn(self):
        p=self.plan(fixture(),{'bedroom':{'wardrobe':2,'bed':1}})
        self.assertEqual(p['changed_entity_id'],'nightstand')
        self.assertEqual(p['status'],'retry_same_style_function_pool')
        self.assertEqual(set(p['required_entity_ids']),{'bed','wardrobe','nightstand'})
        self.assertNotIn('layout_omitted_entity_ids',p)
        self.assertFalse(p['infeasibility_proven'])

    def test_first_and_early_attempts_keep_original_priority(self):
        for counts in ({},{'bedroom':{'wardrobe':1,'bed':1}}):
            with self.subTest(counts=counts):
                p=self.plan(fixture(),counts)
                self.assertNotEqual(p['changed_entity_id'],'nightstand')
                self.assertNotIn('functional_starvation_retry',p)

    def test_no_second_turn_after_peer_was_tried(self):
        p=self.plan(fixture(),{'bedroom':{'wardrobe':2,'bed':1,'nightstand':1}})
        self.assertNotEqual(p['changed_entity_id'],'nightstand')
        self.assertNotIn('functional_starvation_retry',p)

    def test_other_room_history_does_not_trigger(self):
        p=self.plan(fixture(),{'other':{'wardrobe':10,'bed':10}})
        self.assertNotIn('functional_starvation_retry',p)

    def test_no_link_or_only_unrelated_replacements_do_not_trigger(self):
        for linked in (False,True):
            args=fixture()
            if not linked: args[1]['entities'][-1].pop('front_target_entity_id')
            p=self.plan(args,{'bedroom':{'wardrobe':3}})
            self.assertNotIn('functional_starvation_retry',p)

    def test_nonempty_domain_collision_does_not_trigger(self):
        args=fixture();args[2]['rooms'][0]['conflict_evidence'][1]['reason']='furniture_collision'
        self.assertNotIn('functional_starvation_retry',self.plan(args,{'bedroom':{'wardrobe':2,'bed':1}}))

    def test_structural_scope_remains_on_the_blocked_entity(self):
        args=fixture();args[2]['rooms'][0]['conflict_evidence']=[dict(entity_ids=['wardrobe'],entity_id='wardrobe',reason='retained_window',count=10000)]
        p=self.plan(args,{'bedroom':{'wardrobe':2,'bed':1}})
        self.assertEqual(p['changed_entity_id'],'wardrobe')
        self.assertEqual(p['conflict_scope'],'structural_participants_and_support_parents')
        self.assertNotIn('functional_starvation_retry',p)

    def test_source_pins_and_exclusions_still_block_peer_replacement(self):
        for mode in ('pin','excluded','no_domain'):
            args=fixture()
            if mode=='pin': args[0]['furniture'][-1]['asset_id']='nightstand_a'
            elif mode=='excluded': args[4]['nightstand']=['nightstand_b']
            else:args[3]['nightstand']=['nightstand_a']
            p=self.plan(args,{'bedroom':{'wardrobe':2,'bed':1}})
            self.assertNotEqual(p['changed_entity_id'],'nightstand')

    def test_budget_omission_decision_is_unchanged(self):
        args=fixture();args[2]['status']='search_budget_exhausted';args[2]['rooms'][0]['budget_exhausted']=True
        p=self.plan(args,{'bedroom':{'wardrobe':2,'bed':1}})
        old=self.plan(args,{'bedroom':{'wardrobe':2,'bed':1}},'conflict_weighted')
        self.assertEqual(p['status'],old['status'])
        self.assertEqual(p.get('layout_omitted_entity_ids'),old.get('layout_omitted_entity_ids'))

    def test_default_legacy_policy_is_unchanged(self):
        p=self.plan(fixture(),{'bedroom':{'wardrobe':2,'bed':1}},'conflict_weighted')
        self.assertNotIn('functional_starvation_retry',p)
        self.assertNotEqual(p['changed_entity_id'],'nightstand')

if __name__=='__main__':unittest.main()
