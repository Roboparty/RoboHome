import copy
import tempfile
import unittest
from pathlib import Path

from test_dynamic_selection import fixture, discovery
from dynamic_selection import prepare_dynamic_domains


class UnboundedControllerTests(unittest.TestCase):
    def run_controller(self, count=9, optional=False, **kwargs):
        req, spec, _ = fixture()
        req['tasks'] = []; req['relations'] = []
        if optional:
            req['entities'][0]['requirements'] = {'best_effort_furnishing': True}
        catalog = {}; attempts = []
        def retrieve(path, needs, **kw):
            excluded = set(needs[0].get('exclude_asset_ids', []))
            names = [str(i) for i in range(count) if str(i) not in excluded]
            return discovery(names, names)
        def bind(rt, original):
            out = copy.deepcopy(original)
            out['furniture'][0].update(candidate_record_ids=list(catalog),
                candidate_asset_ids=list(catalog))
            return out, {'passed': bool(catalog)}
        def activate(rt, rows, output):
            aid = rows[0]['asset_id']; attempts.append(aid)
            good = int(aid) == count-1
            if good:
                catalog[aid] = dict(asset_id=aid, dimensions_m=[2.7,.9,.9])
            return {'assets': [dict(asset_id=aid,status='activated' if good else 'failed')]}
        with tempfile.TemporaryDirectory() as td:
            rt, result, audit = prepare_dynamic_domains({'annotation_index':'x'}, req, spec,
                Path(td), seed=0, retrieve=retrieve, bind=bind, load_catalog=lambda rt:catalog,
                activate=activate, qualify=lambda *a:None, **kwargs)
        return result, audit, attempts

    def test_defaults_allow_more_than_six_rounds_and_six_new_sources(self):
        result, audit, attempts = self.run_controller()
        self.assertTrue(audit['passed'], audit['status'])
        self.assertEqual(attempts, [str(i) for i in range(9)])
        self.assertEqual(result['furniture'][0]['candidate_asset_ids'], ['8'])
        self.assertIsNone(audit['budgets']['max_rounds'])
        self.assertIsNone(audit['budgets']['max_new_assets'])

    def test_explicit_round_budget_prepares_its_last_round_but_stays_incomplete(self):
        _, audit, attempts = self.run_controller(max_rounds=1)
        self.assertEqual(attempts, ['0'])
        self.assertFalse(audit['passed'])
        self.assertEqual(audit['status'], 'retrieval_round_budget_reached')

    def test_exhausted_auto_role_does_not_block_all_other_available_roles(self):
        req,spec,catalog=fixture();req['tasks']=[];req['relations']=[]
        req['entities'][0]['requirements']={'best_effort_furnishing':True}
        req['entities'].append(dict(req['entities'][0],entity_id='extra'))
        req['furniture'].append({'entity_id':'extra'})
        def retrieve(path,needs,**kw):
            a=discovery()['needs'][0];b=discovery((),())['needs'][0];b['entity_id']='extra'
            return dict(status='ok',errors=[],needs=[a,b])
        def bind(rt,original):
            out=copy.deepcopy(original)
            out['furniture'][0].update(candidate_record_ids=['new'],candidate_asset_ids=['new'])
            out['furniture'][1].update(candidate_record_ids=[],candidate_asset_ids=[])
            return out,{'passed':False}
        with tempfile.TemporaryDirectory() as td:
            _,result,audit=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,
                retrieve=retrieve,bind=bind,load_catalog=lambda rt:catalog,qualify=lambda *a:None,
                activate=lambda *a:None)
            self.assertTrue(audit['passed'],audit)
            self.assertEqual(audit['status'],'ready_for_native_layout_with_recorded_gaps')
            self.assertEqual([e['entity_id'] for e in result['entities']],['sofa'])
            self.assertEqual(audit['fulfillment']['desired_entity_count'],2)
            self.assertTrue((Path(td)/'qualified_goal_request.json').is_file())

    def test_unavailable_sofa_does_not_skip_unprepared_independent_coffee_table(self):
        req,spec,_=fixture();req['tasks']=[];req['relations']=[]
        req['entities'][0]['requirements']={'best_effort_furnishing':True}
        for eid,category in [('table','coffee_table'),('storage','cabinet')]:
            req['entities'].append(dict(entity_id=eid,category=category,role=category,
                room_id='living',requirements={'best_effort_furnishing':True}))
            req['furniture'].append({'entity_id':eid})
        cat={'storage':dict(asset_id='storage',dimensions_m=[1.,.5,1.])};attempts=[]
        def retrieve(path,needs,**kw):
            rows=[]
            for eid,aid in [('sofa',None),('table','table'),('storage','storage')]:
                row=discovery((aid,) if aid else (), (aid,) if aid else ())['needs'][0]
                row['entity_id']=eid;rows.append(row)
            return dict(status='ok',errors=[],needs=rows)
        def bind(rt,original):
            out=copy.deepcopy(original)
            for rule in out['furniture']:
                refs=[rule['entity_id']] if rule['entity_id'] in cat else []
                rule.update(candidate_record_ids=refs,candidate_asset_ids=refs)
            return out,{'passed':False}
        def activate(rt,rows,out):
            attempts.extend(r['asset_id'] for r in rows)
            cat['table']=dict(asset_id='table',dimensions_m=[1.1,.6,.5])
            return dict(assets=[dict(asset_id='table',status='activated')])
        with tempfile.TemporaryDirectory() as td:
            _,result,audit=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,
                retrieve=retrieve,bind=bind,load_catalog=lambda rt:cat,qualify=lambda *a:None,activate=activate)
        self.assertTrue(audit['passed'],audit)
        self.assertEqual(attempts,['table'])
        self.assertEqual({e['entity_id'] for e in result['entities']},{'table','storage'})

    def test_attempted_source_without_binding_evidence_is_incomplete_not_exhausted(self):
        req,spec,cat=fixture();req['tasks']=[];req['relations']=[]
        req['entities'][0]['requirements']={'best_effort_furnishing':True}
        def bind(rt,original):
            result=copy.deepcopy(original)
            result['furniture'][0].update(candidate_record_ids=[],candidate_asset_ids=[])
            return result,{'entities':[dict(entity_id='sofa',record_rejections={
                'new':'native_functional_dimensions_outside_role_range'})]}
        attempts=[]
        def activate(rt,rows,out):
            attempts.extend(r['asset_id'] for r in rows)
            return {'assets':[dict(asset_id='new',status='activated')]}
        with tempfile.TemporaryDirectory() as td:
            _,_,audit=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,
                retrieve=lambda *a,**k:discovery(('new','next'),('new','next')),
                bind=bind,load_catalog=lambda rt:cat,qualify=lambda *a:None,activate=activate)
        self.assertFalse(audit['passed'])
        self.assertEqual(audit['status'],'native_prepared_source_not_bindable')
        self.assertEqual(attempts,['new'])

    def test_receipted_prepared_variant_rejection_advances_to_next_source(self):
        req,spec,cat=fixture();req['tasks']=[];req['relations']=[]
        cat['new'].update(asset_sha256='a'*64,runtime_sha256='b'*64)
        cat['next']=dict(asset_id='next',dimensions_m=[2.7,.9,.9])
        ready=False;attempts=[]
        def retrieve(path,needs,**kw):
            return discovery(('next',),('next',)) if 'new' in needs[0].get('exclude_asset_ids',[]) else discovery(('new','next'),('new','next'))
        def bind(rt,original):
            result=copy.deepcopy(original)
            result['furniture'][0].update(candidate_record_ids=['next'],candidate_asset_ids=['next'])
            return result,{'entities':[dict(entity_id='sofa',record_rejections={
                'new':'native_functional_dimensions_outside_role_range'})]}
        def activate(rt,rows,out):
            attempts.extend(r['asset_id'] for r in rows)
            return {'assets':[dict(asset_id='new',status='activated',candidate_key='new')]}
        with tempfile.TemporaryDirectory() as td:
            _,result,audit=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,
                retrieve=retrieve,bind=bind,load_catalog=lambda rt:cat,qualify=lambda *a:None,activate=activate)
        self.assertTrue(audit['passed'],audit)
        self.assertEqual(result['furniture'][0]['candidate_asset_ids'],['next'])
        self.assertEqual(attempts,['new'])

    def test_identity_bound_storage_role_rejections_advance_current_need(self):
        from dynamic_selection import _selected_binding_rejection
        req,spec,cat=fixture()
        cat['new'].update(asset_sha256='a'*64,runtime_sha256='b'*64)
        pin=dict(source_sha256='a'*64,runtime_sha256='b'*64)
        for reason in ('utility_storage_source_is_media_console',
                       'utility_storage_source_function_unqualified',
                       'utility_storage_source_function_unknown',
                       'utility_storage_source_identity_unqualified'):
            binding={'entities':[dict(entity_id='sofa',record_rejections={'new':reason})]}
            result=_selected_binding_rejection({'asset_id':'new'},pin,cat,binding,'sofa')
            self.assertIsNotNone(result,reason)
            self.assertEqual(result['record_rejections'],{'new':reason})


class FulfillmentTests(unittest.TestCase):
    def original(self, request):
        result=copy.deepcopy(request)
        for rule in result['furniture']:
            rule.pop('candidate_record_ids',None)
        return result

    def fixture(self):
        def entity(eid, parent=None):
            row = dict(entity_id=eid,room_id='living',category='sofa',role='sofa',
                requirements={'best_effort_furnishing':True})
            if parent: row['supported_by_entity_id'] = parent
            return row
        entities = [entity('seat'), entity('table'), entity('lamp','table'), entity('extra')]
        request = dict(entities=entities, furniture=[dict(entity_id=e['entity_id'],
            candidate_record_ids=[] if e['entity_id']=='table' else [e['entity_id']]) for e in entities],
            tasks=[], relations=[], constraints={'furnishing':{'quantity_program':{
                'target_entity_count':4,'requirements':[{'entity_ids':['seat','table','lamp','extra'],
                'required_count':4}]}}}, furnishing_zones=[dict(entity_ids=['seat','table'])])
        spec = dict(entities=copy.deepcopy(entities), constraints=copy.deepcopy(request['constraints']))
        return request, spec

    def test_keeps_all_available_independent_assets_and_records_support_closure(self):
        from furnishing_fulfillment import project_available_furnishing
        req, spec = self.fixture(); before=copy.deepcopy(req)
        result, effective, ledger = project_available_furnishing(req,spec,original=self.original(req))
        self.assertEqual(req,before)
        self.assertEqual([r['entity_id'] for r in result['entities']], ['seat','extra'])
        self.assertEqual([r['entity_id'] for r in effective['entities']], ['seat','extra'])
        self.assertEqual(result['furnishing_zones'][0]['entity_ids'], ['seat'])
        self.assertEqual(ledger['desired_entity_count'],4)
        self.assertEqual(ledger['admitted_entity_count'],2)
        self.assertEqual(ledger['omissions']['lamp']['reason'],'support_parent_unavailable')
        self.assertEqual(effective['constraints']['furnishing']['quantity_program']['target_entity_count'],4)

    def test_explicit_entity_pin_task_and_relation_are_never_silently_removed(self):
        from furnishing_fulfillment import project_available_furnishing
        for mode in ('entity','pin','task','relation','reservation','appearance'):
            req,spec = self.fixture()
            if mode=='entity':req['entities'][1].pop('requirements')
            if mode=='pin':req['furniture'][1]['asset_id']='pinned'
            if mode=='task':req['tasks']=[{'subject_entity_id':'lamp'}]
            if mode=='relation':req['relations']=[{'subject':'seat','object':'table'}]
            if mode=='reservation':req['reservations']=[{'support_entity_id':'table'}]
            if mode=='appearance':req['entities'][1]['requirements']['appearance']={'colors':['red']}
            with self.subTest(mode=mode),self.assertRaisesRegex(ValueError,'Explicit furnishing requirement unavailable'):
                project_available_furnishing(req,spec,original=self.original(req))

    def test_missing_facing_target_does_not_discard_independent_auto_furniture(self):
        from furnishing_fulfillment import project_available_furnishing
        from furnishing_fulfillment import set_automatic_front_target
        req,spec=self.fixture();set_automatic_front_target(req['entities'][0],'table')
        result,_,ledger=project_available_furnishing(req,spec,original=self.original(req))
        self.assertEqual(len(result['entities']),2)
        self.assertNotIn('front_target_entity_id',result['entities'][0])
        self.assertTrue(ledger['relaxed_automatic_references'])

    def test_empty_zones_are_removed_before_native_validation(self):
        from furnishing_fulfillment import project_available_furnishing
        from joint_layout import validate_furnishing_zones
        req,spec=self.fixture();req['furnishing_zones']=[{'entity_ids':['table']}]
        result,_,_=project_available_furnishing(req,spec,original=self.original(req))
        self.assertEqual(result['furnishing_zones'],[])
        validate_furnishing_zones(result['entities'],result)

    def test_explicit_sofa_does_not_require_automatically_facing_tv(self):
        from task_scene_setup import preferred_task_anchors
        from furnishing_fulfillment import project_available_furnishing
        req,spec=self.fixture()
        req['entities'][0].update(entity_id='sofa',requirements={})
        req['furniture'][0]['entity_id']='sofa'
        req['entities'][1]['entity_id']='television';req['furniture'][1]['entity_id']='television'
        req['entities'][2].pop('supported_by_entity_id')
        req['furnishing_zones']=[]
        req=preferred_task_anchors(req)
        result,_,_=project_available_furnishing(req,spec,original=self.original(req))
        self.assertIn('sofa',[e['entity_id'] for e in result['entities']])
        self.assertNotIn('front_target_entity_id',result['entities'][0])

    def test_parser_automatic_targets_are_soft_and_explicit_mentions_are_hard(self):
        from engine.scene_spec import parse_text_scene
        spec=parse_text_scene('complete home living room with sofa')
        rows={e['category']:e for e in spec['entities']}
        self.assertFalse(rows['sofa'].get('requirements',{}).get('best_effort_furnishing',False))
        self.assertTrue(rows['coffee_table']['requirements']['best_effort_furnishing'])

    def test_budget_stop_cannot_be_converted_into_candidate_exhaustion(self):
        from furnishing_fulfillment import finalize_exhausted_furnishing
        req,spec=self.fixture()
        result,effective,ledger=finalize_exhausted_furnishing(req,spec,'retrieval_round_budget_reached')
        self.assertIsNone(ledger)
        self.assertEqual(result,req)


if __name__ == '__main__': unittest.main()
