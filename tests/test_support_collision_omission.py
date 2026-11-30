"""Real saved-audit fixtures; no synthetic grid failures authorize omission."""
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import layout_recovery as lr
import layout_recovery_evidence as ev

CLEAN=dict(exit_code=0,timed_out=False,cleanup_passed=True,cleanup=dict(complete=True))

class SupportCollisionOmissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        # Evidence keys use canonical paths, matching the production verifier.
        self.root=Path(self.tmp.name).resolve()
        self.original=dict(entities=[dict(entity_id=i,room_id=r,role=role,requirements=dict(best_effort_furnishing=True),
            **({'supported_by_entity_id':'table'} if i=='lamp' else {})) for i,r,role in
            [('bed','bedroom','bed'),('table','living','side_table'),('lamp','living','lamp')]],
            furniture=[dict(entity_id=i) for i in ('bed','table','lamp')])
        self.history=[]
        for n in range(1,11):
            case=self.root/f'case{n}';case.mkdir()
            selected=copy.deepcopy(self.original)
            for rule in selected['furniture']:
                asset=rule['entity_id']+('_b' if n==10 and rule['entity_id']=='lamp' else '_a')
                rule.update(candidate_asset_ids=[asset],candidate_record_ids=[asset+'_record'])
            lr.save(case/'source_request.json',self.original);lr.save(case/'request.json',selected)
            lr.save(case/'dynamic_selection.json',dict(excluded_by_need={}))
            lr.save(case/'furnishing_fulfillment.json',dict(layout_omissions={}))
            lr.save(case/'candidate_pool.json',dict(report=dict(needs=[dict(entity_id=e['entity_id'],ranked_assets=[dict(asset_id=e['entity_id']+'_c')]) for e in selected['entities']])))
            row=dict(case=str(case),output=str(case/'execution'),exit_code=1);self.history.append(row)
            if n>=9:self.output(case,selected)
        lr.save(self.root/'source_request.json',self.original)
        lr.save(self.root/'runtime.json',{})
        lr.save(self.root/'layout_recovery_execution.json',dict(case=str(self.root),attempts=self.history,budget=dict(max_attempts=12)))
        self.case=Path(self.history[-1]['case']);self.feedback=lr.find_collision_failure(self.history[-1]['output'])

    def output(self,case,selected):
        output=case/'execution';a=output/'chain/round_01/attempt_01';scene=a/'generated/scene';scene.mkdir(parents=True)
        lr.save(a/'request.json',selected); lr.save(scene/'composition_manifest.runtime.json',dict(entities=selected['entities']))
        (scene/'scene.blend').write_bytes(b'fixture saved scene')
        mesh=a/'geometry/physical_meshes.json.gz';mesh.parent.mkdir();mesh.write_bytes(b'fixture physical mesh')
        rules={r['entity_id']:r for r in selected['furniture']};assign={}
        for e in selected['entities']:
            i=e['entity_id'];r=rules[i]
            assign.setdefault(e['room_id'],{})[i]=dict(asset_id=r['candidate_asset_ids'][0],record_id=r['candidate_record_ids'][0],pose=dict(entity_id=i,room_id=e['room_id'],center_xy_m=[1,1],yaw_deg=0,base_z_m=0))
        lr.save(scene/'joint_search_report.json',dict(status='feasible',passed=True,request_sha256=lr.sha(a/'request.json'),completed_room_assignments=assign))
        worker=dict(sha256='fixture-worker')
        audit=dict(complete=True,geometry_passed=False,full_geometry_complete=True,full_geometry_passed=False,diagnostics=[dict(code='collision',entity_ids=['table','lamp'],overlap_volume_m3=1e-7)],worker_identity=worker,
            provenance=dict(scene_sha256=lr.sha(scene/'scene.blend'),mesh_path=str(mesh),mesh_sha256=lr.sha(mesh)))
        ap=a/'geometry/solid_audit.json';lr.save(ap,audit)
        paths=[scene/'scene.blend',scene/'composition_manifest.runtime.json',mesh,ap]
        result=dict(audit,inputs_unchanged=True,input_sha256={str(p):lr.sha(p) for p in paths},scene_sha256=lr.sha(paths[0]),manifest_sha256=lr.sha(paths[1]),provenance=dict(audit['provenance'],scene_path=str(paths[0])))
        lr.save(a/'geometry/result.json',result)
        lr.save(a/'geometry/solid_audit_receipt.json',dict(CLEAN,worker_identity=worker,expected_worker_identity=worker,worker_identity_verified=True))
        terminal=dict(inputs_unchanged=True,geometry_passed=False)
        for p in [output/'result.json',output/'chain/result.json']:lr.save(p,terminal)
        lr.save(a.parent/'result.json',dict(terminal,command=CLEAN))

    def plan(self,remaining=2):
        return ev.support_collision_omission_plan(self.root,self.case,self.feedback,self.history,remaining)

    def proof(self):
        plan=self.plan();ref=ev.support_collision_omission_evidence(self.root,self.case,self.feedback,plan,self.history,2)
        return plan,ref,{i:ref for i in plan['layout_omitted_entity_ids']}

    def edit_current(self,fn,original=False):
        if original:
            fn(self.original);lr.save(self.root/'source_request.json',self.original)
            for row in self.history:lr.save(Path(row['case'])/'source_request.json',self.original)
        value=lr.read(self.case/'request.json');fn(value);lr.save(self.case/'request.json',value)

    def test_two_distinct_lamps_at_same_support_allow_gap_near_limit(self):
        p=self.plan();self.assertEqual((p['changed_entity_id'],p['layout_omitted_entity_ids']),('lamp',['lamp']))
        self.assertEqual({r['entity_id'] for r in p['fixed_entities']},{'bed','table'})
        self.assertFalse(p['infeasibility_proven']);self.assertFalse(p['replacement_exhausted'])

    def test_ample_or_unknown_remaining_budget_keeps_replacement(self):
        # Lamp gaps no longer wait for the last 1-2 attempts. Invalid
        # budgets still give no plan; a remaining count that does not match the ledger is rejected.
        for v in (None,0,True):self.assertIsNone(self.plan(v))
        for v in (3,6):
            with self.assertRaises(ValueError):self.plan(v)

    def test_remaining_budget_cannot_be_forged(self):
        lr.save(self.root/'runtime.json',dict(layout_recovery_budget=dict(max_attempts=20)))
        with self.assertRaises(ValueError):self.plan()

    def test_history_must_be_executed_controller_prefix(self):
        self.history[-1]['exit_code']=0
        with self.assertRaises(ValueError):self.plan()

    def test_only_one_actual_collision_is_insufficient(self):
        (Path(self.history[-2]['output'])/'chain/round_01/attempt_01/geometry/solid_audit.json').unlink()
        self.assertIsNone(self.plan())

    def test_same_lamp_asset_twice_is_insufficient(self):
        p=Path(self.history[-2]['case']);selected=lr.read(p/'request.json');selected['furniture'][-1]=lr.read(self.case/'request.json')['furniture'][-1]
        lr.save(p/'request.json',selected)
        import shutil;shutil.rmtree(p/'execution');self.output(p,selected)
        self.assertIsNone(self.plan())

    def test_changed_support_record_does_not_count(self):
        p=Path(self.history[-2]['case']);selected=lr.read(p/'request.json');selected['furniture'][1]['candidate_record_ids']=['different']
        lr.save(p/'request.json',selected)
        import shutil;shutil.rmtree(p/'execution');self.output(p,selected)
        self.assertIsNone(self.plan())

    def test_previous_generated_fixed_lamp_still_counts_real_collision(self):
        p=Path(self.history[-2]['case']);selected=lr.read(p/'request.json');selected['search_constraints']=dict(fixed_entities=[dict(entity_id='lamp')]);lr.save(p/'request.json',selected)
        self.assertIsNotNone(self.plan())

    def test_explicit_required_pin_or_current_fixed_lamp_is_protected(self):
        for change in [lambda q:q['entities'][-1]['requirements'].update(required=True),lambda q:q['furniture'][-1].update(asset_id='lamp_b'),lambda q:q.update(search_constraints=dict(fixed_entities=[dict(entity_id='lamp')]))]:
            with self.subTest(change=change):
                old=copy.deepcopy(self.original);selected=lr.read(self.case/'request.json')
                self.edit_current(change,original=True);self.assertIsNone(self.plan())
                self.original=old;lr.save(self.root/'source_request.json',old)
                for row in self.history:lr.save(Path(row['case'])/'source_request.json',old)
                lr.save(self.case/'request.json',selected)

    def test_core_role_is_never_omitted(self):
        for role in ('bed','wardrobe','sofa','dining_table'):
            selected=lr.read(self.case/'request.json');selected['entities'][-1]['role']=role
            original=copy.deepcopy(self.original);original['entities'][-1]['role']=role
            self.assertIsNone(ev._decorative_lamp_target(original,selected,['table','lamp']))

    def test_dependent_closure_and_protected_child(self):
        original=copy.deepcopy(self.original);selected=lr.read(self.case/'request.json')
        child=dict(entity_id='shade',room_id='living',role='decor',supported_by_entity_id='lamp',requirements=dict(best_effort_furnishing=True))
        original['entities'].append(copy.deepcopy(child));selected['entities'].append(child)
        self.assertEqual(ev._decorative_lamp_target(original,selected,['table','lamp'])[2],['lamp','shade'])
        original['entities'][-1]['requirements']['required']=True
        self.assertIsNone(ev._decorative_lamp_target(original,selected,['table','lamp']))

    def test_timeout_cancel_and_worker_mismatch_never_count(self):
        path=Path(self.history[-2]['output'])/'chain/round_01/attempt_01/geometry/solid_audit_receipt.json';original=lr.read(path)
        for change in (dict(timed_out=True),dict(exit_code=-15),dict(cleanup_passed=False),dict(worker_identity_verified=False)):
            lr.save(path,dict(original,**change));self.assertIsNone(self.plan())
        lr.save(path,original)

    def test_grid_or_assembly_failure_is_not_solid_collision(self):
        path=Path(self.history[-2]['output'])/'chain/round_01/attempt_01/generated/scene/joint_search_report.json'
        q=lr.read(path);q.update(status='infeasible_on_declared_pose_grid',passed=False);lr.save(path,q)
        self.assertIsNone(self.plan())

    def test_current_scene_tampering_fails_closed(self):
        p=Path(self.feedback['report_path']).parent/'scene.blend';p.write_bytes(b'changed')
        with self.assertRaises(ValueError):self.plan()

    def test_current_native_selection_tampering_fails_closed(self):
        self.edit_current(lambda q:q['furniture'][-1].update(candidate_asset_ids=['changed']))
        with self.assertRaises(ValueError):self.plan()

    def test_proof_revalidation_and_original_preservation(self):
        plan,ref,omissions=self.proof();ev.validate_layout_omissions(self.original,omissions)
        self.assertEqual(lr.read(self.root/'source_request.json'),self.original)
        p=Path(plan['collision_samples'][1]['files'][1]['path']);q=lr.read(p);q['furniture'][-1]['candidate_asset_ids']=['tamper'];lr.save(p,q)
        with self.assertRaises(ValueError):ev.validate_layout_omissions(self.original,omissions)

    def test_proof_budget_and_root_source_tampering_rejected(self):
        plan,ref,omissions=self.proof();lr.save(self.root/'runtime.json',dict(layout_recovery_budget=dict(max_attempts=20)))
        with self.assertRaises(ValueError):ev.validate_layout_omissions(self.original,omissions)
        lr.save(self.root/'runtime.json',{});lr.save(self.root/'source_request.json',dict(self.original,seed=99))
        with self.assertRaises(ValueError):ev.validate_layout_omissions(self.original,omissions)

    def test_prepare_opt_in_projects_gap_and_retains_table(self):
        def preparer(root,previous,dest,plan,feedback,engine):
            ev.validate_layout_omissions(self.original,plan['layout_omissions'])
            self.assertEqual(plan['changed_entity_id'],'lamp');self.assertIn('table',{p['entity_id'] for p in plan['fixed_entities']})
            return dest/'execution'
        with patch.dict(os.environ,{'RHG_SUPPORT_COLLISION_OMISSION_POLICY':'decorative_lamp_v1'}):
            result=lr.prepare_collision_recovery_choice(self.root,self.case,self.feedback,Path('.'),attempt_number=11,history=self.history,remaining_attempts=2,retry_preparer=preparer)
        self.assertEqual(result['status'],'prepared');self.assertEqual(result['plan']['status'],'retry_with_recorded_layout_gap')

    def test_default_policy_keeps_original_replacement(self):
        seen=[]
        def preparer(root,previous,dest,plan,feedback,engine):seen.append(plan);return dest/'execution'
        with patch.dict(os.environ,{},clear=True):
            lr.prepare_collision_recovery_choice(self.root,self.case,self.feedback,Path('.'),attempt_number=11,history=self.history,remaining_attempts=2,retry_preparer=preparer)
        self.assertNotIn('layout_omitted_entity_ids',seen[0])


    def test_original_projection_records_gap_without_erasing_goal(self):
        from furnishing_fulfillment import project_available_furnishing
        goal=lr.read(self.case/'request.json');spec=dict(entities=copy.deepcopy(goal['entities']))
        request,_,ledger=project_available_furnishing(goal,spec,original=self.original)
        lr.save(self.case/'qualified_goal_request.json',goal)
        lr.save(self.case/'furnishing_fulfillment.json',ledger)
        lr.save(self.case/'dynamic_selection.json',dict(passed=True,fulfillment=ledger))
        plan,ref,omissions=self.proof();plan['layout_omissions']=omissions
        destination=self.root/'projection';destination.mkdir()
        projected,selection=lr.project_optional_layout(self.root,self.case,destination,plan,spec)
        self.assertEqual({e['entity_id'] for e in projected['entities']},{'bed','table'})
        self.assertEqual(lr.read(destination/'source_request.json'),self.original)
        self.assertEqual(lr.read(destination/'qualified_goal_request.json'),goal)
        self.assertEqual(selection['fulfillment']['omissions']['lamp']['reason'],'optional_layout_unresolved')
        self.assertFalse(selection['fulfillment']['function_coverage']['all_quantities_fulfilled'])
        self.assertEqual(selection['activated_asset_count'],0)

    def test_controller_passes_actual_remaining_and_runs_final_audit(self):
        import shutil
        for name in ('request.json','source_request.json','candidate_pool.json','dynamic_selection.json','furnishing_fulfillment.json'):
            shutil.copy2(self.case/name,self.root/name)
        lr.save(self.root/'runtime.json',dict(layout_recovery_budget=dict(max_attempts=3)))
        runs=[];plans=[];audits=[]
        def run(case,output):
            runs.append(str(case))
            if len(runs)==3:return 0
            self.output(case,lr.read(case/'request.json'));return 1
        def prepare(root,previous,dest,plan,feedback,engine):
            plans.append(copy.deepcopy(plan));dest.mkdir(parents=True)
            selected=lr.read(previous/'request.json')
            if plan['status']=='retry_with_recorded_layout_gap':
                ev.validate_layout_omissions(self.original,plan['layout_omissions'])
                selected['entities']=[e for e in selected['entities'] if e['entity_id']!='lamp']
                selected['furniture']=[e for e in selected['furniture'] if e['entity_id']!='lamp']
            else:
                rule=next(r for r in selected['furniture'] if r['entity_id']=='lamp')
                rule.update(candidate_asset_ids=['lamp_c'],candidate_record_ids=['lamp_c_record'])
            lr.save(dest/'request.json',selected)
            for name in ('source_request.json','candidate_pool.json','dynamic_selection.json','furnishing_fulfillment.json'):
                shutil.copy2(previous/name,dest/name)
            return dest/'execution'
        with patch.dict(os.environ,{'RHG_SUPPORT_COLLISION_OMISSION_POLICY':'decorative_lamp_v1'}):
            rc=lr.execute_with_recovery(self.root,self.root/'execution',Path('.'),run_attempt=run,retry_preparer=prepare,audit=lambda *args:audits.append(args))
        self.assertEqual(rc,0);self.assertEqual(len(runs),3);self.assertEqual(len(audits),1)
        self.assertEqual([p['status'] for p in plans],['retry_same_style_function_pool','retry_with_recorded_layout_gap'])
        self.assertEqual(plans[-1]['collision_budget']['remaining_attempts'],1)


    def test_round_cancellation_does_not_count_finished_audit(self):
        p=Path(self.history[-2]['output'])/'chain/round_01/result.json';q=lr.read(p);q['command']['exit_code']=-15;lr.save(p,q)
        self.assertIsNone(self.plan())

    def test_scoped_only_audit_cannot_authorize_omission(self):
        p=Path(self.history[-2]['output'])/'chain/round_01/attempt_01/geometry/result.json';q=lr.read(p);q['full_geometry_complete']=False;lr.save(p,q)
        self.assertIsNone(self.plan())

    def test_missing_manifest_input_binding_is_rejected(self):
        p=Path(self.history[-1]['output'])/'chain/round_01/attempt_01/geometry/result.json';q=lr.read(p)
        q['input_sha256']={k:v for k,v in q['input_sha256'].items() if not k.endswith('composition_manifest.runtime.json')};q.pop('manifest_sha256');lr.save(p,q)
        with self.assertRaises(ValueError):self.plan()

if __name__=='__main__':unittest.main()
