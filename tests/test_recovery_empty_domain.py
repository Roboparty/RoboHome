"""No geometry is mocked as success; test recovery decision boundaries only."""
import copy,os,unittest
from unittest.mock import patch
import layout_recovery as recovery

def fixture():
    entities=[dict(entity_id='table',role='dining_table',category='dining_table',room_id='dining'),
              dict(entity_id='chair',role='dining_chair',category='dining_chair',room_id='dining',front_target_entity_id='table')]
    original=dict(entities=copy.deepcopy(entities),furniture=[dict(entity_id=e['entity_id']) for e in entities])
    selected=dict(entities=copy.deepcopy(entities),furniture=[dict(entity_id=e['entity_id'],candidate_asset_ids=[e['entity_id']+'_0'],candidate_record_ids=[e['entity_id']+'_ref']) for e in entities])
    failed=dict(room_id='dining',passed=False,nodes=0,backtracks=0,budget_exhausted=False,rejections={'no_native_pose_domain':1},
                last_conflict=dict(entity_id='table',asset_id='table_0',reason='no_native_pose_domain',support_parent=None),
                conflict_evidence=[dict(entity_id='table',entity_ids=['table'],reason='no_native_pose_domain',count=1)])
    report=dict(passed=False,status='infeasible_on_declared_pose_grid',rooms=[failed],original_entities=copy.deepcopy(entities),domain_sizes={'table':1,'chair':1})
    domains={'table':['table_0','table_1','table_2'],'chair':['chair_0','chair_1']}
    history=[dict(recovery_plan=dict(failed_room_id='dining',changed_entity_id='table'))]
    return original,selected,report,domains,history

class EmptyDomainRecoveryTests(unittest.TestCase):
    def call(self,data,policy='functional_context_v3',**kwargs):
        original,selected,report,domains,history=data
        with patch.dict(os.environ,RHG_LAYOUT_RECOVERY_POLICY=policy):
            return recovery.plan_recovery(original,selected,report,domains,{},history=history,**kwargs)

    def test_only_failed_table_retried_instead_of_child_fairness(self):
        data=fixture();before=copy.deepcopy(data)
        self.assertEqual(self.call(data,'functional_context_v2')['changed_entity_id'],'chair')
        plan=self.call(data)
        self.assertEqual(plan['changed_entity_id'],'table');self.assertEqual(plan['replacement_priority'],['table'])
        self.assertEqual(plan['retained_records']['chair']['asset_id'],'chair_0')
        self.assertEqual(plan['required_entity_ids'],['chair','table']);self.assertFalse(plan['infeasibility_proven'])
        self.assertEqual(data,before)

    def test_exhausted_table_does_not_rotate_to_ineffective_chair(self):
        data=fixture();data[3]['table']=['table_0']
        plan=self.call(data)
        self.assertEqual(plan['status'],'layout_candidates_exhausted')
        self.assertNotIn('changed_entity_id',plan);self.assertNotIn('layout_omitted_entity_ids',plan)

    def test_fixed_and_explicitly_pinned_table_remain_blocked(self):
        for fixed in (False,True):
            data=fixture()
            if fixed:data[0]['search_constraints']=dict(fixed_entities=[dict(entity_id='table',room_id='dining',record_id='table_ref')])
            else:data[0]['furniture'][0]['asset_id']='table_0'
            plan=self.call(data)
            self.assertEqual(plan['status'],'layout_candidates_exhausted')
            self.assertEqual(plan['original_pin_blocked_entities'],['table'])

    def test_unavailable_failed_table_never_changes_chair(self):
        plan=self.call(fixture(),unavailable_replacements=['table'])
        self.assertEqual(plan['status'],'layout_candidates_exhausted');self.assertNotIn('changed_entity_id',plan)

    def assert_fallback(self,data):
        old=self.call(data,'functional_context_v2');new=self.call(data)
        old.pop('recovery_priority_policy',None);new.pop('recovery_priority_policy',None)
        self.assertEqual(old,new)

    def test_support_special_and_incoming_context_are_outside_guard(self):
        for key,value in [('supported_by_entity_id','parent'),('_layout_parent_id','parent'),('_layout_kind','chair'),('_layout_targets',['peer']),('front_target_entity_id','chair'),('layout_relation','special_relation')]:
            data=fixture();data[1]['entities'][0][key]=value
            with self.subTest(key=key):self.assert_fallback(data)

    def test_collision_backtrack_budget_or_multiple_domains_use_v2(self):
        for change in ('collision','backtrack','budget','nodes','records','domains','missing_native','compound_conflict'):
            data=fixture();room=data[2]['rooms'][0]
            if change=='collision':room['rejections']={'collision':1}
            if change=='backtrack':room['backtracks']=1
            if change=='budget':room['budget_exhausted']=True;data[2]['status']='search_budget_exhausted'
            if change=='nodes':room['nodes']=1
            if change=='records':data[1]['furniture'][0]['candidate_record_ids'].append('same_asset_other_frame')
            if change=='domains':data[2]['domain_sizes']['table']=2
            if change=='missing_native':data[2].pop('original_entities')
            if change=='compound_conflict':room['conflict_evidence'][0]['entity_ids'].append('chair')
            with self.subTest(change=change):self.assert_fallback(data)

    def test_attempt_budget_still_caps_new_policy(self):
        data=fixture()
        data[-1][:]=[dict(recovery_plan=dict(failed_room_id='dining',changed_entity_id='table')) for _ in range(32)]
        self.assertEqual(self.call(data)['status'],'contextual_layout_attempt_budget_exhausted')

    def test_default_remains_conflict_weighted(self):
        data=fixture()
        with patch.dict(os.environ,{},clear=False):
            os.environ.pop('RHG_LAYOUT_RECOVERY_POLICY',None)
            default=recovery.plan_recovery(*data[:4],{},history=data[4])
        self.assertEqual(default,self.call(data,'conflict_weighted'))
        self.assertNotIn('independent_empty_domain_entity_id',default)

if __name__=='__main__':unittest.main()
