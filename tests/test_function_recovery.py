import copy
import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import layout_recovery as recovery
from furnishing_fulfillment import project_available_furnishing, audit_saved_coverage
from test_layout_recovery import fixture, clean_failure_receipts, failed_preparation_selection


def structural_fixture():
    original, selected, domains, report = fixture()
    for request in (original, selected):
        for e in request['entities']:
            e.update(category=e['entity_id'], requirements={'best_effort_furnishing': True})
    report.update(status='infeasible_on_declared_pose_grid')
    report['rooms'][1].update(last_conflict={'entity_id':'counter','errors':[{'reason':'retained_window'}]},
        budget_exhausted=False, conflict_evidence=[{'entity_ids':['counter'],'reason':'retained_window','count':42}])
    return original, selected, domains, report


def write_case(root, original, selected, domains, report):
    recovery.save(root/'source_request.json',original)
    recovery.save(root/'request.json',selected)
    recovery.save(root/'dynamic_selection.json',{'excluded_by_need':{}})
    recovery.save(root/'candidate_pool.json',{'report':{'needs':[
        dict(entity_id=eid,ranked_assets=[{'asset_id':a} for a in assets]) for eid,assets in domains.items()]}})
    output=root/'execution'
    scene=output/'chain/round_01/attempt_01/generated/fullhome_asset_v16_000'
    request=scene.parents[1]/'request.json'
    recovery.save(request,selected)
    recovery.save(scene/'joint_search_report.json',dict(report,request_sha256=recovery.sha(request)))
    clean_failure_receipts(output,scene)
    return recovery.find_layout_failure(output)


class FunctionRecoveryTests(unittest.TestCase):
    def test_recovery_evidence_size_does_not_grow_with_candidate_metadata_or_history(self):
        sizes=[]
        for metadata_size in (1,500000):
            original,selected,domains,report=structural_fixture()
            with tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);feedback=write_case(root,original,selected,domains,report)
                pool=recovery.read(root/'candidate_pool.json')
                pool['report']['needs'][0]['ranked_assets'][0]['large_metadata']='x'*metadata_size
                recovery.save(root/'candidate_pool.json',pool)
                history=[{'recovery_plan':{'failed_room_id':'kitchen','changed_entity_id':'counter',
                    'layout_omissions':{'earlier':{'large_prior_payload':'y'*metadata_size}}}}]
                def prepare(root_case,previous,destination,plan,feedback,engine):
                    destination.mkdir(parents=True)
                    if plan['status']=='retry_same_style_function_pool':
                        failed_preparation_selection(destination,plan)
                        raise recovery.ReplacementPoolExhausted([plan['changed_entity_id']])
                    return destination/'execution'
                choice=recovery.prepare_recovery_choice(root,root,feedback,root/'engine',
                    attempt_number=2,retry_preparer=prepare,history=history)
                evidence=choice['plan']['layout_omissions']['counter']
                memory=recovery.read(root/'layout_recovery_exhaustion.json')
                receipt=recovery.read(next(iter(memory['failures'].values()))['receipt_path'])
                for record in (evidence,receipt):
                    self.assertNotIn('context',record)
                    self.assertNotIn('history',record)
                proof=recovery.read(evidence['proof_path'])
                self.assertNotIn('context',proof)
                self.assertNotIn('history',proof)
                serialized=[len(json.dumps(record)) for record in (evidence,receipt,proof)]
                self.assertLess(max(serialized),10000)
                sizes.append(serialized)
                projected,_,ledger=project_available_furnishing(selected,{},original=original,
                    stop_reason='layout_recovery_optional_gap',layout_omissions={'counter':evidence})
                self.assertTrue(audit_saved_coverage(original,projected,{e['entity_id']:{} for e in projected['entities']},ledger)['passed'])
        for small,large in zip(*sizes):self.assertLess(abs(large-small),256)

    def test_exhaustion_key_ignores_elapsed_time_and_search_diagnostics(self):
        from layout_recovery_evidence import exhaustion_key
        original,selected,domains,report=structural_fixture()
        pool={'report':{'needs':[dict(entity_id=eid,ranked_assets=[{'asset_id':a} for a in assets]) for eid,assets in domains.items()]}}
        first=exhaustion_key(original,selected,pool,report,'counter')
        changed=copy.deepcopy(report)
        failed=changed['rooms'][1]
        failed.update(elapsed_s=112.7,nodes=9000,node_count=9000,backtracks=123)
        failed['conflict_evidence'][0]['count']=123456
        failed['last_conflict']['errors'][0]['elapsed_s']=1.2
        self.assertEqual(first,exhaustion_key(original,selected,pool,changed,'counter'))
        changed['rooms'][1]['conflict_evidence'][0]['reason']='opening'
        self.assertNotEqual(first,exhaustion_key(original,selected,pool,changed,'counter'))
        changed=copy.deepcopy(selected);changed['entities'][0]['support_entity_id']='hood'
        self.assertNotEqual(first,exhaustion_key(original,changed,pool,report,'counter'))

    def test_omitted_dependents_share_one_compact_proof_reference(self):
        original,selected,domains,report=structural_fixture()
        original['entities'][1]['support_entity_id']='counter'
        selected['entities'][1]['support_entity_id']='counter'
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,domains,report)
            def prepare(root_case,previous,destination,plan,feedback,engine):
                destination.mkdir(parents=True)
                if plan['status']=='retry_same_style_function_pool':
                    failed_preparation_selection(destination,plan)
                    raise recovery.ReplacementPoolExhausted([plan['changed_entity_id']])
                return destination/'execution'
            choice=recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=2,retry_preparer=prepare)
            omissions=choice['plan']['layout_omissions']
            self.assertEqual(set(omissions),{'counter','hood'})
            self.assertEqual(omissions['counter']['proof_path'],omissions['hood']['proof_path'])
            self.assertEqual(len(list((root/'layout_recovery_evidence/omission_proofs').glob('*.json'))),1)
            self.assertLess(len(json.dumps(omissions)),2000)
            projected,_,ledger=project_available_furnishing(selected,{},original=original,
                stop_reason='layout_recovery_optional_gap',layout_omissions=omissions)
            self.assertTrue(audit_saved_coverage(original,projected,{'sofa':{}},ledger)['passed'])

    def test_exhaustion_receipts_reuse_content_addressed_input_snapshots(self):
        original,selected,domains,report=structural_fixture()
        for e in original['entities']:e['requirements']['required']=True
        report['rooms'][1]['conflict_evidence'].append(dict(entity_ids=['hood'],reason='retained_window',count=1))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,domains,report)
            def prepare(root_case,previous,destination,plan,feedback,engine):
                destination.mkdir(parents=True);failed_preparation_selection(destination,plan)
                raise recovery.ReplacementPoolExhausted([plan['changed_entity_id']])
            recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=2,retry_preparer=prepare)
            memory=recovery.read(root/'layout_recovery_exhaustion.json')
            receipts=[recovery.read(reference['receipt_path']) for reference in memory['failures'].values()]
            self.assertEqual(len(receipts),2)
            for name in ('original','selected','pool','selection','report'):
                self.assertEqual(receipts[0]['context_inputs'][name],receipts[1]['context_inputs'][name])

    def test_exhaustion_keys_identify_target_and_relevant_context(self):
        from layout_recovery_evidence import exhaustion_key
        original,selected,domains,report=structural_fixture()
        report['rooms'][1]['conflict_evidence'].append(dict(entity_ids=['hood'],reason='retained_window',count=1))
        pool={'report':{'needs':[dict(entity_id=eid,ranked_assets=[{'asset_id':a} for a in assets]) for eid,assets in domains.items()]}}
        key=exhaustion_key(original,selected,pool,report,'counter')
        self.assertNotEqual(key,exhaustion_key(original,selected,pool,report,'hood'))
        changed=copy.deepcopy(report);changed['effective_policies']={'clearance':.5}
        self.assertNotEqual(key,exhaustion_key(original,selected,pool,changed,'counter'))

    def test_clean_grid_failure_alone_cannot_authorize_omission(self):
        from layout_recovery_evidence import omission_evidence
        original,selected,domains,report=structural_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,domains,report)
            plan=recovery.plan_recovery(original,selected,report,domains,{},unavailable_replacements=['counter'])
            with self.assertRaisesRegex(ValueError,'exhaust'):
                omission_evidence(root,root,feedback,plan)
            # Old-format evidence with a true flag still fails independent audit.
            from furnishing_fulfillment import fingerprint
            forged=dict(reason='optional_function_unresolved_on_current_pose_grid',
                root_entity_id='counter',omitted_entity_ids=['counter'],
                original_request_sha256=fingerprint(original),
                source_request_path=str(root/'source_request.json'),
                report_path=feedback['path'],report_sha256=feedback['sha256'],
                infeasibility_proven=False,replacement_exhausted=True)
            with self.assertRaisesRegex(ValueError,'layout_omission_evidence'):
                project_available_furnishing(selected,{},original=original,
                    stop_reason='layout_recovery_optional_gap',layout_omissions={'counter':forged})

    def test_distinct_conflict_participant_gets_attempt_after_cached_peer_exhaustion(self):
        original,selected,domains,report=structural_fixture()
        report['rooms'][1]['conflict_evidence'].append(dict(entity_ids=['hood'],reason='retained_window',count=1))
        for e in original['entities']:e['requirements']['required']=True
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,domains,report);calls=[]
            def prepare(root_case,previous,destination,plan,feedback,engine):
                eid=plan['changed_entity_id'];calls.append(eid);destination.mkdir(parents=True)
                if eid=='counter':
                    failed_preparation_selection(destination,plan)
                    raise recovery.ReplacementPoolExhausted([eid])
                return destination/'execution'
            for n in (2,3):
                recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=n,retry_preparer=prepare)
            self.assertEqual(calls,['counter','hood','hood'])

    def test_omission_receipt_selection_pool_and_exclusions_are_tamper_evident(self):
        original,selected,domains,report=structural_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,domains,report)
            def prepare(root_case,previous,destination,plan,feedback,engine):
                destination.mkdir(parents=True)
                if plan['status']=='retry_same_style_function_pool':
                    failed_preparation_selection(destination,plan)
                    raise recovery.ReplacementPoolExhausted([plan['changed_entity_id']])
                return destination/'execution'
            choice=recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=2,retry_preparer=prepare)
            omissions=choice['plan']['layout_omissions']
            evidence=omissions['counter'];proof=recovery.read(evidence['proof_path'])
            reference=proof['exhaustion_receipts']['counter']
            receipt=recovery.read(reference['receipt_path'])
            paths=[Path(reference['receipt_path']),Path(receipt['selection_path']),
                   Path(evidence['proof_path']),Path(receipt['context_inputs']['pool']['path']),
                   root/'candidate_pool.json',root/'dynamic_selection.json',root/'request.json']
            for path in paths:
                before=path.read_bytes();path.write_text('{}')
                try:
                    with self.assertRaisesRegex(ValueError,'layout_omission_evidence'):
                        project_available_furnishing(selected,{},original=original,
                            stop_reason='layout_recovery_optional_gap',layout_omissions=omissions)
                finally:path.write_bytes(before)
            # A cached receipt is checked again before it can suppress a retry.
            path=Path(reference['receipt_path']);path.write_text('{}')
            with self.assertRaisesRegex(ValueError,'exhaustion_receipt_changed'):
                recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=3,retry_preparer=prepare)

    def test_relevant_exclusion_context_invalidates_same_target_memory(self):
        original,selected,domains,report=structural_fixture()
        original['entities'][0]['requirements']['required']=True
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,domains,report);calls=[]
            def prepare(root_case,previous,destination,plan,feedback,engine):
                calls.append(plan['changed_entity_id']);destination.mkdir(parents=True)
                failed_preparation_selection(destination,plan)
                raise recovery.ReplacementPoolExhausted([plan['changed_entity_id']])
            recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=2,retry_preparer=prepare)
            recovery.save(root/'dynamic_selection.json',{'excluded_by_need':{'counter':['irrelevant_old_asset']}})
            recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=3,retry_preparer=prepare)
            self.assertEqual(calls,['counter','counter'])

    def test_per_asset_infrastructure_failure_is_never_memoized(self):
        original,selected,domains,report=structural_fixture()
        original['entities'][0]['requirements']['required']=True
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,domains,report)
            def prepare(root_case,previous,destination,plan,feedback,engine):
                destination.mkdir(parents=True);failed_preparation_selection(destination,plan)
                selection=recovery.read(destination/'dynamic_selection.json')
                selection['rounds']=[{'activation':{'assets':[{'error_scope':'infrastructure','status':'failed'}]}}]
                recovery.save(destination/'dynamic_selection.json',selection)
                raise recovery.ReplacementPoolExhausted([plan['changed_entity_id']])
            with self.assertRaisesRegex(ValueError,'exhaustion'):
                recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=2,retry_preparer=prepare)
            self.assertFalse((root/'layout_recovery_exhaustion.json').exists())

    def test_fixed_window_conflict_never_falls_back_to_unrelated_furniture(self):
        original,selected,domains,report=structural_fixture()
        # Explicit culprit cannot be omitted, but must not cause unrelated swaps.
        original['entities'][0]['requirements']['required']=True
        plan=recovery.plan_recovery(original,selected,report,domains,{},unavailable_replacements=['counter'])
        self.assertEqual(plan['status'],'layout_candidates_exhausted')

    def test_optional_blocker_is_projected_only_after_alternatives_exhausted(self):
        original,selected,domains,report=structural_fixture()
        first=recovery.plan_recovery(original,selected,report,domains,{})
        self.assertEqual(first['changed_entity_id'],'counter')
        last=recovery.plan_recovery(original,selected,report,domains,{},unavailable_replacements=['counter'])
        self.assertEqual(last['status'],'retry_with_recorded_layout_gap')
        self.assertEqual(last['layout_omitted_entity_ids'],['counter'])
        self.assertFalse(last['infeasibility_proven'])

    def test_budget_failure_does_not_authorize_optional_omission(self):
        original,selected,domains,report=structural_fixture()
        report['status']='search_budget_exhausted'
        plan=recovery.plan_recovery(original,selected,report,domains,
            {eid:[eid+'_b'] for eid in domains})
        self.assertEqual(plan['status'],'layout_candidates_exhausted')

    def test_required_supported_child_protects_optional_parent(self):
        original,selected,domains,report=structural_fixture()
        original['entities'][1].update(support_entity_id='counter',requirements={'required':True})
        selected['entities'][1]['support_entity_id']='counter'
        plan=recovery.plan_recovery(original,selected,report,domains,
            {eid:[eid+'_b'] for eid in domains})
        self.assertEqual(plan['status'],'layout_candidates_exhausted')

    def test_same_case_exhaustion_is_reused_but_changed_candidate_pool_is_retried(self):
        original,selected,domains,report=structural_fixture()
        original['entities'][0]['requirements']['required']=True
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,domains,report);calls=[]
            def prepare(root_case,previous,destination,plan,feedback,engine):
                calls.append(plan['changed_entity_id']);destination.mkdir(parents=True)
                failed_preparation_selection(destination,plan)
                raise recovery.ReplacementPoolExhausted([plan['changed_entity_id']])
            for n in (2,3):
                recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=n,retry_preparer=prepare)
            self.assertEqual(calls,['counter'])
            # An unrelated room object cannot make this standalone counter's
            # failed source alternatives suitable for the fixed window.
            changed=copy.deepcopy(selected)
            changed['furniture'][1]['candidate_asset_ids']=['hood_b']
            recovery.save(root/'request.json',changed)
            recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=4,retry_preparer=prepare)
            self.assertEqual(calls,['counter'])
            pool=recovery.read(root/'candidate_pool.json')
            pool['report']['needs'][0]['ranked_assets'].append({'asset_id':'counter_new'})
            recovery.save(root/'candidate_pool.json',pool)
            recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=5,retry_preparer=prepare)
            self.assertEqual(calls,['counter','counter'])

    def test_projection_preserves_source_inventory_and_audits_layout_evidence(self):
        original,selected,domains,report=structural_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,domains,report)
            called=[]
            def prepare(root_case,previous,destination,plan,feedback,engine):
                called.append(plan);destination.mkdir(parents=True)
                if plan['status']=='retry_same_style_function_pool':
                    failed_preparation_selection(destination,plan)
                    raise recovery.ReplacementPoolExhausted([plan['changed_entity_id']])
                self.assertEqual(plan['status'],'retry_with_recorded_layout_gap')
                return destination/'execution'
            choice=recovery.prepare_recovery_choice(root,root,feedback,root/'engine',attempt_number=2,retry_preparer=prepare)
            self.assertEqual(choice['status'],'prepared')
            omissions=choice['plan']['layout_omissions']
            projected,_,ledger=project_available_furnishing(selected,{'entities':[]},original=original,
                stop_reason='layout_recovery_optional_gap',layout_omissions=omissions)
            self.assertEqual({e['entity_id'] for e in projected['entities']},{'hood','sofa'})
            self.assertEqual(recovery.read(root/'request.json'),selected)
            actual={e['entity_id']:{} for e in projected['entities']}
            self.assertTrue(audit_saved_coverage(original,projected,actual,ledger)['passed'])
            forged=dict(omissions,sofa=next(iter(omissions.values())))
            with self.assertRaisesRegex(ValueError,'layout.*evidence'):
                project_available_furnishing(selected,{},original=original,
                    stop_reason='layout_recovery_optional_gap',layout_omissions=forged)
            path=Path(feedback['path']);path.write_text('{}')
            with self.assertRaisesRegex(ValueError,'layout.*evidence'):
                project_available_furnishing(selected,{},original=original,
                    stop_reason='layout_recovery_optional_gap',layout_omissions=omissions)

    def test_projection_reuses_qualified_goals_without_new_selection(self):
        original,selected,domains,report=structural_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,domains,report)
            spec={'entities':copy.deepcopy(original['entities'])}
            _,_,ledger=project_available_furnishing(selected,spec,original=original,stop_reason='ready_for_native_layout')
            recovery.save(root/'qualified_goal_request.json',selected)
            recovery.save(root/'furnishing_fulfillment.json',ledger)
            recovery.save(root/'dynamic_selection.json',dict(passed=True,fulfillment=ledger,rounds=[{'round':1}],excluded_by_need={'counter':['counter_b']}))
            plan=recovery.plan_recovery(original,selected,report,domains,{},unavailable_replacements=['counter'])
            from layout_recovery_evidence import omission_evidence
            proof=omission_evidence(root,root,feedback,plan)
            plan['layout_omissions']={'counter':proof}
            destination=root/'projection';destination.mkdir()
            self.assertTrue(hasattr(recovery,'project_optional_layout'))
            result,selection=recovery.project_optional_layout(root,root,destination,plan,spec)
            self.assertEqual({e['entity_id'] for e in result['entities']},{'hood','sofa'})
            self.assertEqual(selection['rounds'],[])
            self.assertTrue(selection['passed'])
            self.assertEqual(recovery.read(destination/'source_request.json'),original)
            self.assertEqual(recovery.read(destination/'qualified_goal_request.json'),selected)

    def test_function_coverage_does_not_count_duplicate_assets_as_new_functions(self):
        original,selected,_,_=structural_fixture()
        for request in (original,selected):
            request['entities'][1].update(category='counter')
        projected,_,ledger=project_available_furnishing(selected,{},original=original,
            stop_reason='ready_for_native_layout')
        audit=audit_saved_coverage(original,projected,{e['entity_id']:{} for e in selected['entities']},ledger)
        self.assertEqual(audit.get('function_coverage',{}).get('covered_function_count'),2)

    @unittest.mock.patch('layout_recovery_evidence.CORE_LAYOUT_ROLES',frozenset())
    @unittest.mock.patch('layout_recovery_evidence.CORE_LAYOUT_CATEGORIES',frozenset())
    def test_later_selection_preserves_recorded_layout_gap(self):
        # about preserving a recorded gap; the core-furniture policy has its own tests (test_layout_rules_pass10)
        from test_dynamic_selection import fixture as selection_fixture, discovery
        from dynamic_selection import prepare_dynamic_domains
        from furnishing_fulfillment import fingerprint
        from layout_recovery_evidence import omission_evidence
        original,spec,catalog=selection_fixture()
        original.update(tasks=[],relations=[])
        original['entities'][0]['requirements']={'best_effort_furnishing':True}
        original['entities'].append(dict(original['entities'][0],entity_id='kept'))
        original['furniture'].append({'entity_id':'kept'})
        selected=copy.deepcopy(original)
        for rule in selected['furniture']:rule.update(candidate_asset_ids=['new'],candidate_record_ids=['new'])
        report=dict(status='infeasible_on_declared_pose_grid',passed=False,
            rooms=[dict(room_id='living',passed=False,budget_exhausted=False,
                conflict_evidence=[dict(entity_ids=['sofa'],reason='retained_window',count=42)],
                last_conflict=dict(entity_id='sofa',errors=[dict(reason='retained_window')]))])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);feedback=write_case(root,original,selected,{'sofa':['old','new'],'kept':['old','new']},report)
            recovery.save(root/'dynamic_selection.json',{'excluded_by_need':{'sofa':['old']}})
            proof=omission_evidence(root,root,feedback,dict(changed_entity_id='sofa',layout_omitted_entity_ids=['sofa']))
            state=dict(request_fingerprint=fingerprint([original,spec]),layout_omissions={'sofa':proof},
                retained_records={'kept':dict(asset_id='new',record_ids=['new'])},required_entity_ids=['kept'])
            def retrieve(*args,**kwargs):
                result=discovery(('old','new'),('old','new'))
                result['needs'].append(dict(copy.deepcopy(result['needs'][0]),entity_id='kept'))
                return result
            def bind(runtime,request):
                result=copy.deepcopy(request)
                for rule in result['furniture']:rule.update(candidate_asset_ids=['new'],candidate_record_ids=['new'])
                return result,{'passed':True}
            def activate(*args):self.fail('Deferred asset must not be prepared again')
            _,request,result=prepare_dynamic_domains({'annotation_index':'unused'},original,spec,root/'next',
                seed=1,recovery=state,retrieve=retrieve,bind=bind,load_catalog=lambda rt:catalog,
                qualify=lambda *args:None,activate=activate)
            self.assertTrue(result['passed'],result)
            self.assertEqual([e['entity_id'] for e in request['entities']],['kept'])
            self.assertEqual(result['fulfillment']['omissions']['sofa']['reason'],'optional_layout_unresolved')


if __name__=='__main__':unittest.main()
