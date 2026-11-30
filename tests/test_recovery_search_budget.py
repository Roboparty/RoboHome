"""Budget coordination regressions: real controller/planner with simulated work."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import layout_recovery as recovery
import recovery_search_budget as budget
from test_layout_recovery import fixture, clean_failure_receipts


ACTIVE={'layout_recovery_budget':{'search_policy':budget.POLICY}}


class SearchBudgetTests(unittest.TestCase):
    def request(self, seconds=1800):
        return dict(task_text='retain all furniture', entities=[
            dict(entity_id='sofa',role='sofa',room_id='living',requirements={'required':True})],
            furniture=[dict(entity_id='sofa',asset_id='authored_source')],
            search=dict(max_seconds_total=seconds,max_nodes_per_room=80000,grid_step_m=.4),
            search_constraints={'schema':'rhg.search-constraints.v1','fixed_entities':[]})

    def test_opt_in_reserves_replacements_and_final_simplified_solve_without_changing_inventory(self):
        request=self.request();before=copy.deepcopy(request)
        receipt=budget.configure(request,ACTIVE)
        self.assertEqual(request['search']['max_seconds_total'],540)
        self.assertEqual(receipt['solve_slots'],5)
        self.assertTrue(receipt['optional_retry_slot_reserved'])
        self.assertEqual(receipt['non_search_reserve_s'],900)
        before['search']['max_seconds_total']=540
        self.assertEqual(request,before)
        self.assertEqual(receipt['input_search']['max_seconds_total'],1800)

    def test_native_request_preserves_an_explicit_smaller_caller_budget(self):
        from task_scene_setup import native_request
        request=self.request(17.5)
        with patch('task_scene_setup.layout_rules_profile',return_value=None):
            result=native_request(request)
        self.assertEqual(result['search']['max_seconds_total'],17.5)
        receipt=budget.configure(result,ACTIVE)
        self.assertEqual(receipt['effective_search']['max_seconds_total'],17.5)
        self.assertEqual(request['search']['max_seconds_total'],17.5)

    def test_invalid_explicit_budgets_are_not_silently_replaced(self):
        from task_scene_setup import native_request
        for value in [True,0,-1,float('nan'),float('inf'),'20']:
            with self.subTest(value=value),self.assertRaises(ValueError):
                native_request(self.request(value))

    def test_default_policy_preserves_full_existing_search_budget(self):
        request=self.request();before=copy.deepcopy(request)
        from task_scene_pipeline import configure_stability_runtime
        runtime=configure_stability_runtime({}, {})
        self.assertIsNone(budget.configure(request,runtime))
        self.assertEqual(request,before)
        self.assertEqual(runtime['layout_recovery_budget'],{'max_attempts':12,'max_elapsed_s':3600})

    def test_invalid_policy_is_rejected_before_native_configuration(self):
        from task_scene_pipeline import configure_stability_runtime
        with self.assertRaises(ValueError):
            configure_stability_runtime({}, {'RHG_RECOVERY_SEARCH_BUDGET_POLICY':'typo'})

    def test_native_request_also_preserves_smaller_room_time_and_node_limits(self):
        from task_scene_setup import native_request
        request=self.request()
        request['search'].update(max_seconds_per_room=7,max_nodes_per_room=19)
        with patch('task_scene_setup.layout_rules_profile',return_value=None):
            result=native_request(request)
        budget.configure(result,ACTIVE)
        self.assertEqual(result['search']['max_seconds_per_room'],7)
        self.assertEqual(result['search']['max_nodes_per_room'],19)

    def test_invalid_explicit_room_and_node_limits_are_rejected(self):
        from task_scene_setup import native_request
        for key,value in [('max_seconds_per_room',True),('max_seconds_per_room',0),
                          ('max_nodes_per_room',False),('max_nodes_per_room',3.5),('max_nodes_per_room',0)]:
            request=self.request();request['search'][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                native_request(request)

    def test_user_smaller_total_and_attempt_limit_remain_authoritative(self):
        request=self.request()
        receipt=budget.configure(request,{'layout_recovery_budget':{'max_attempts':2,'max_elapsed_s':100,'search_policy':budget.POLICY}})
        self.assertEqual(request['search']['max_seconds_total'],37.5)
        self.assertEqual(receipt['solve_slots'],2)
        self.assertFalse(receipt['optional_retry_slot_reserved'])
        self.assertEqual(receipt['controller_limits'],{'max_attempts':2,'max_elapsed_s':100,'search_policy':budget.POLICY})

    def write_case(self,root):
        request=self.request()
        runtime={'layout_recovery_budget':{'max_attempts':12,'max_elapsed_s':3600,'search_policy':budget.POLICY}}
        receipt=budget.configure(request,runtime)
        for name,value in [('source_request.json',request),('request.json',request),
                           ('runtime.json',runtime),('recovery_search_budget.json',receipt)]:
            recovery.save(root/name,value)
        return request,runtime,receipt

    def test_receipt_is_bound_to_original_content_and_preserved_for_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);request,runtime,receipt=self.write_case(root)
            retry=root/'retry';retry.mkdir()
            for name in ('source_request.json','request.json','runtime.json'):
                recovery.save(retry/name,recovery.read(root/name))
            budget.copy_to_retry(root,retry)
            self.assertEqual(budget.validate(retry),receipt)
            self.assertEqual((retry/'source_request.json').read_bytes(),(root/'source_request.json').read_bytes())

    def test_receipt_tampering_or_selected_budget_increase_is_rejected(self):
        for field in ['receipt','request','source']:
            with self.subTest(field=field),tempfile.TemporaryDirectory() as temp:
                root=Path(temp);request,runtime,receipt=self.write_case(root)
                if field=='receipt':
                    receipt['solve_slots']=4;recovery.save(root/'recovery_search_budget.json',receipt)
                elif field=='request':
                    request['search']['max_seconds_total']=1800;recovery.save(root/'request.json',request)
                else:
                    request['furniture']=[];recovery.save(root/'source_request.json',request)
                with self.assertRaises(ValueError):budget.validate(root)

    def test_native_adapter_strips_controller_budget_but_keeps_request_deadline_and_door_policy(self):
        from test_native_recovery_evidence import SameCaseMaterialCacheTests,server
        from task_scene_pipeline import configure_stability_runtime
        from runtime_configuration import load_configuration
        from joint_layout import SearchDeadline
        fixture=SameCaseMaterialCacheTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        runtime=fixture.runtime
        configure_stability_runtime(runtime,{'RHG_DOOR_LEAF_FALLBACK_POLICY':'open_internal_v1', 'RHG_RECOVERY_SEARCH_BUDGET_POLICY':budget.POLICY})
        runtime.update(door_physics_policy='disabled',native_articulation_policy='disabled')
        request=self.request();budget.configure(request,runtime)
        p=fixture.root/'runtime.json';server.save(p,runtime)
        request_path=fixture.root/'request.json';server.save(request_path,request)
        old_runtime=p.read_bytes();old_request=request_path.read_bytes()
        output=fixture.root/'out';output.mkdir()
        native,proof=server.prepare_native_runtime(p,runtime,output,server.digest(p))
        loaded=load_configuration(native,fixture.source)
        self.assertNotIn('layout_recovery_budget',loaded)
        self.assertEqual(loaded['door_leaf_fallback_policy'],'open_internal_v1')
        deadline=SearchDeadline(server.load(request_path)['search'],100)
        self.assertFalse(deadline.expired(639.9));self.assertTrue(deadline.expired(640))
        self.assertEqual(p.read_bytes(),old_runtime);self.assertEqual(request_path.read_bytes(),old_request)
        self.assertIn('layout_recovery_budget',proof['removed_adapter_keys'])


class ControllerBudgetIntegrationTests(unittest.TestCase):
    def run_controller(self, *, coordinate=True, protect_all=False, preparation_s=60,
                       max_attempts=12, explicit_seconds=1800):
        original,selected,domains,report=fixture()
        for entity in original['entities']:
            if entity['entity_id']=='hood' and not protect_all:
                entity['requirements']={'best_effort_furnishing':True}
        selected['entities']=copy.deepcopy(original['entities'])
        original['search']=dict(max_seconds_total=explicit_seconds,max_nodes_per_room=80000)
        runtime={'layout_recovery_budget':dict(max_attempts=max_attempts,max_elapsed_s=3600,search_policy=budget.POLICY)}
        receipt=budget.configure(original,runtime) if coordinate else None
        selected['search']=copy.deepcopy(original['search'])
        domains={eid:[eid+'_'+str(i) for i in range(10)] for eid in ('counter','hood','sofa')}
        for row in selected['furniture']:
            eid=row['entity_id'];row.update(candidate_asset_ids=[eid+'_0'],candidate_record_ids=[eid+'_0_ref'])
        report['completed_room_assignments']['living']['sofa'].update(asset_id='sofa_0',record_id='sofa_0_ref')
        report['completed_room_assignments']['living']['sofa']['pose']['asset_id']='sofa_0'
        report['rooms'][1].update(budget_exhausted=True,conflict_evidence=[
            dict(entity_ids=['counter','hood'],reason='furniture_collision',count=7)])
        state={'now':0.,'calls':0,'plans':[],'audits':0}
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for name,value in [('source_request.json',original),('request.json',selected),('runtime.json',runtime)]:
                recovery.save(root/name,value)
            if receipt:recovery.save(root/'recovery_search_budget.json',receipt)
            original_bytes=(root/'source_request.json').read_bytes()
            def run(case,output):
                request=recovery.read(case/'request.json')
                state['calls']+=1
                state['now']+=request['search']['max_seconds_total']+30
                output.mkdir()
                if not any(e['entity_id']=='hood' for e in request['entities']):
                    state['now']+=200
                    return 0
                scene=output/'chain/round_01/attempt_01/generated/fullhome_asset_v16_000';scene.mkdir(parents=True)
                native_request=scene.parents[1]/'request.json';recovery.save(native_request,request)
                recovery.save(scene/'joint_search_report.json',dict(report,request_sha256=recovery.sha(native_request)))
                clean_failure_receipts(output,scene)
                return 1
            def choose(root_case,previous,feedback,engine,*,attempt_number,history,retry_preparer):
                current=recovery.read(previous/'request.json')
                plan=recovery.plan_recovery(original,current,feedback['report'],domains,{},history=history)
                state['plans'].append(copy.deepcopy(plan))
                if plan['status'] not in {'retry_same_style_function_pool','retry_with_recorded_layout_gap'}:
                    return dict(status=plan['status'],plan=plan,preparation_attempts=[])
                next_case=root/'layout_recovery'/('attempt_%03d'%attempt_number)
                next_case.mkdir(parents=True)
                updated=copy.deepcopy(current)
                if plan['status']=='retry_with_recorded_layout_gap':
                    omitted=set(plan['layout_omitted_entity_ids'])
                    updated['entities']=[e for e in updated['entities'] if e['entity_id'] not in omitted]
                    updated['furniture']=[e for e in updated['furniture'] if e['entity_id'] not in omitted]
                else:
                    eid=plan['changed_entity_id']
                    for row in updated['furniture']:
                        if row['entity_id']==eid:
                            row.update(candidate_asset_ids=[eid+'_'+str(attempt_number)],
                                       candidate_record_ids=[eid+'_'+str(attempt_number)+'_ref'])
                for name,value in [('source_request.json',original),('request.json',updated),('runtime.json',runtime)]:
                    recovery.save(next_case/name,value)
                if receipt:budget.copy_to_retry(root,next_case)
                state['now']+=preparation_s
                return dict(status='prepared',plan=plan,preparation_attempts=[],
                            case=str(next_case),output=str(next_case/'execution'))
            def audit(case,output):state['audits']+=1
            with patch.object(recovery.time,'monotonic',side_effect=lambda:state['now']), \
                 patch.object(recovery,'prepare_recovery_choice',side_effect=choose), \
                 patch.dict('os.environ',{'RHG_LAYOUT_RECOVERY_POLICY':'conflict_weighted'}):
                code=recovery.execute_with_recovery(root,root/'execution',root/'engine',
                    run_attempt=run,audit=audit)
            ledger=recovery.read(root/'layout_recovery_execution.json')
            self.assertEqual((root/'source_request.json').read_bytes(),original_bytes)
            state.update(code=code,ledger=ledger)
            return state

    def test_previous_full_solve_budget_exhausts_controller_before_omission(self):
        state=self.run_controller(coordinate=False)
        self.assertEqual(state['code'],1)
        self.assertEqual(state['ledger']['status'],'recovery_time_budget_exhausted')
        self.assertEqual(state['calls'],2)
        self.assertFalse(any(p['status']=='retry_with_recorded_layout_gap' for p in state['plans']))

    def test_coordinated_budget_reaches_three_recorded_replacements_then_optional_retry(self):
        state=self.run_controller()
        self.assertEqual(state['code'],0);self.assertEqual(state['calls'],5)
        self.assertLess(state['now'],3600);self.assertEqual(state['audits'],1)
        self.assertEqual([p['status'] for p in state['plans']],
                         ['retry_same_style_function_pool']*3+['retry_with_recorded_layout_gap'])
        final=state['plans'][-1]
        self.assertEqual(final['room_replacement_attempts'],3)
        self.assertEqual(final['layout_omitted_entity_ids'],['hood'])
        self.assertEqual(final['omission_basis'],'repeated_search_budget_exhaustion')

    def test_core_protection_is_not_relaxed_by_more_available_budget(self):
        state=self.run_controller(protect_all=True)
        self.assertEqual(state['code'],1)
        self.assertFalse(any(p['status']=='retry_with_recorded_layout_gap' for p in state['plans']))

    def test_slow_preparation_still_stops_at_original_controller_limit(self):
        state=self.run_controller(preparation_s=1000)
        self.assertEqual(state['code'],1)
        self.assertEqual(state['ledger']['status'],'recovery_time_budget_exhausted')
        self.assertEqual(state['audits'],0)

    def test_user_attempt_limit_is_not_increased_to_force_optional_retry(self):
        state=self.run_controller(max_attempts=2)
        self.assertEqual(state['code'],1);self.assertEqual(state['calls'],2)
        self.assertEqual(state['ledger']['status'],'recovery_attempt_budget_exhausted')
        self.assertFalse(any(p['status']=='retry_with_recorded_layout_gap' for p in state['plans']))

    def test_explicit_short_search_limit_survives_all_retries(self):
        state=self.run_controller(explicit_seconds=20)
        self.assertEqual(state['code'],0);self.assertEqual(state['calls'],5)
        self.assertEqual(state['now'],690)


if __name__=='__main__':
    unittest.main()
