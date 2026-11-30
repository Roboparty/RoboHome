import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src') /
    'engine/source/scripts/internal/scene_generation/real_assets'))
from dynamic_selection import prepare_dynamic_domains, retrieval_needs


def fixture():
    request = dict(entities=[dict(entity_id='sofa', category='sofa',role='sofa',room_id='living')], furniture=[dict(entity_id='sofa')], tasks=[{'kind':'lift','subject_entity_id':'cup'}], relations=[{'kind':'faces'}], collision_admission_policy='source_solid_v1')
    spec=dict(rooms=[dict(room_id='living', bounds_m=[0,0,8.6,5.5])], style={})
    catalog={'old':dict(asset_id='old',dimensions_m=[1.3,.9,.9]), 'new':dict(asset_id='new',dimensions_m=[2.7,.9,.9])}
    return request,spec,catalog


def discovery(ids=('new',),hits=('new',),style='style_not_requested'):
    rows=[dict(asset_id=a,score=i,style_status=style,raw_record_sha256='raw_'+a) for i,a in enumerate(ids)]
    return dict(status='ok',errors=[],needs=[dict(entity_id='sofa',ranked_assets=rows,hits=[dict(asset_id=a,raw_record_json='{}') for a in hits], full_match_count=100, status='candidates_found')])


class DynamicSelectionTests(unittest.TestCase):
    def run_case(self, request=None, spec=None, catalog=None, retrieve=None, activate=None, **kwargs):
        req,sp,cat=fixture(); request=request or req;spec=spec or sp;catalog=catalog or cat
        calls=[]
        def binder(runtime, original):
            calls.append('bind');out=copy.deepcopy(original)
            for r in out['furniture']:
                allowed=r.get('candidate_asset_ids',[])
                refs=[k for k,c in catalog.items() if not allowed or c['asset_id'] in allowed]
                r['candidate_record_ids']=refs;r['candidate_asset_ids']=[catalog[k]['asset_id'] for k in refs]
            return out,dict(passed=True,empty_entities=[])
        def retriever(*a,**kw):calls.append('retrieve');return discovery()
        with tempfile.TemporaryDirectory() as td:
            result=prepare_dynamic_domains({'annotation_index':'full.sqlite'},request,spec,Path(td),seed=1,
                retrieve=retrieve or retriever,bind=binder,load_catalog=lambda r:catalog,
                activate=activate,qualify=lambda *a:None, **kwargs)
        return result,calls

    def test_full_query_precedes_cache_binding_and_does_not_mutate_intent(self):
        req,spec,cat=fixture();before=copy.deepcopy(req)
        (runtime,out,audit),calls=self.run_case(req,spec,cat)
        self.assertEqual(calls[:2],['retrieve','bind'])
        self.assertEqual(req,before);self.assertEqual(out['tasks'],req['tasks'])
        self.assertEqual(out['furniture'][0]['candidate_record_ids'],['new'])
        self.assertEqual(audit['status'],'ready_for_native_layout')

    def test_compact_full_rank_reuses_appropriate_cache_outside_raw_window(self):
        (rt,out,audit),_=self.run_case(retrieve=lambda *a,**kw:discovery(('new',),hits=()))
        self.assertEqual(out['furniture'][0]['candidate_asset_ids'],['new'])
        self.assertTrue(audit['passed'])

    def test_placeholder_dimension_gate_rejects_assets_outside_five_centimetres(self):
        req,spec,cat=fixture()
        req['entities'][0]['procedural_placeholder'] = dict(
            dimensions_m=[2.7,.9,.9],tolerance_m=.05)
        cat['new']['dimensions_m']=[2.76,.9,.9]
        def retrieve(*args,**kwargs):
            result=discovery(('new',),('new',))
            result['needs'][0]['ranked_assets'][0]['dimensions_m']=[2.76,.9,.9]
            return result
        (rt,out,audit),_=self.run_case(req,spec,cat,retrieve=retrieve)
        self.assertFalse(audit['passed'])
        self.assertEqual(out['furniture'][0]['candidate_record_ids'],[])
        self.assertIn('placeholder_dimension_rejections',audit['rounds'][0])

    def test_placeholder_dimension_gate_accepts_exact_five_centimetres(self):
        req,spec,cat=fixture()
        req['entities'][0]['procedural_placeholder'] = dict(
            dimensions_m=[2.7,.9,.9],tolerance_m=.05)
        cat['new']['dimensions_m']=[2.75,.9,.9]
        def retrieve(*args,**kwargs):
            result=discovery(('new',),('new',))
            result['needs'][0]['ranked_assets'][0]['dimensions_m']=[2.75,.9,.9]
            return result
        (rt,out,audit),_=self.run_case(req,spec,cat,retrieve=retrieve)
        self.assertTrue(audit['passed'])
        self.assertEqual(out['furniture'][0]['candidate_record_ids'],['new'])

    def test_inadequate_old_cache_triggers_activation_then_regeneration(self):
        req,spec,cat=fixture();cat.pop('new');before=copy.deepcopy(req);events=[]
        def activation(rt,rows,out):
            events.append([r['asset_id'] for r in rows]);cat['new']=dict(asset_id='new',dimensions_m=[2.7,.9,.9])
            return dict(status='ok',runtime_updates={'supplemental_prepared_pool':'extended.sqlite'},assets=[dict(asset_id='new',status='activated')])
        (rt,out,audit),_=self.run_case(req,spec,cat,activate=activation)
        self.assertEqual(events,[['new']]);self.assertEqual(req,before)
        self.assertEqual(rt['supplemental_prepared_pool'],'extended.sqlite')
        self.assertEqual(out['furniture'][0]['candidate_asset_ids'],['new'])
        self.assertEqual(len(audit['rounds']),2)

    def test_failed_asset_is_excluded_and_next_full_batch_is_requested(self):
        req,spec,cat=fixture();cat.pop('new');seen=[]
        def retrieve(*args,**kw):
            excluded=args[1][0].get('exclude_asset_ids',[]);seen.append(set(excluded));a='next' if 'new' in excluded else 'new'
            return discovery((a,),(a,))
        def activate(rt,rows,out):
            aid=rows[0]['asset_id']
            if aid=='new':return dict(status='failed',assets=[dict(asset_id=aid,status='failed',reason='geometry')])
            cat['next']=dict(asset_id='next',dimensions_m=[2.7,.9,.9])
            return dict(status='ok',assets=[dict(asset_id='next',status='activated')])
        (rt,out,audit),_=self.run_case(req,spec,cat,retrieve=retrieve,activate=activate,max_rounds=4)
        self.assertTrue(audit['passed']);self.assertIn('new',seen[1])
        self.assertEqual(out['furniture'][0]['candidate_asset_ids'],['next'])

    def test_budget_or_missing_preparer_never_accepts_inadequate_old_pool(self):
        req,spec,cat=fixture();cat.pop('new')
        (rt,out,audit),_=self.run_case(req,spec,cat)
        self.assertFalse(audit['passed']);self.assertNotEqual(audit['status'],'ready_for_native_layout')
        self.assertEqual(out['furniture'][0]['candidate_record_ids'],[])

    def test_explicit_pin_survives_retry_without_expanding_it(self):
        req,spec,cat=fixture();req['furniture'][0]['asset_id']='old'
        (rt,out,audit),_=self.run_case(req,spec,cat,retrieve=lambda *a,**kw:discovery(('old',),('old',)))
        self.assertTrue(audit['passed']);self.assertEqual(out['furniture'][0]['asset_id'],'old')
        self.assertNotIn('new',out['furniture'][0]['candidate_asset_ids'])

    def test_style_unknown_is_used_only_when_no_style_match_exists(self):
        # Scene style is a preference: with no style_match candidate for the
        # function, the best non-matching source is used and the relaxation recorded.
        req,spec,cat=fixture();spec['style']={'design_style':'modern'}
        (rt,out,audit),_=self.run_case(req,spec,cat,retrieve=lambda *a,**kw:discovery(style='style_unknown'))
        self.assertEqual(out['furniture'][0]['candidate_record_ids'],['new'])
        relaxed=[r for row in audit['rounds'] for r in row.get('style_relaxations',[])]
        self.assertTrue(relaxed)
        self.assertTrue(all(r['reason']=='no_style_match_candidate_for_function' and r['asset_id']=='new'
                            for r in relaxed))

    def test_style_unknown_stays_excluded_when_a_style_match_exists(self):
        req,spec,cat=fixture();spec['style']={'design_style':'modern'}
        def mixed(*a,**kw):
            report=discovery(ids=('new','old'),hits=('new','old'))
            rows=report['needs'][0]['ranked_assets']
            rows[0]['style_status']='style_unknown';rows[1]['style_status']='style_match'
            return report
        (rt,out,audit),_=self.run_case(req,spec,cat,retrieve=mixed)
        self.assertNotIn('new',out['furniture'][0]['candidate_record_ids'])
        self.assertFalse([r for row in audit['rounds'] for r in row.get('style_relaxations',[])])

    def test_kitchen_sink_without_verified_counter_component_is_deferred(self):
        from dynamic_selection import _defer_unpaired_kitchen_sinks
        request=dict(entities=[dict(entity_id='kitchen_counter',category='kitchen_counter',role='kitchen_counter',
                                    layout_slot_id='kitchen_counter',room_id='kitchen'),
                               dict(entity_id='sink',category='sink',role='sink',room_id='kitchen',
                                    supported_by_entity_id='kitchen_counter')],
                     furniture=[dict(entity_id='kitchen_counter',candidate_record_ids=['plain'],candidate_asset_ids=['plain']),
                                dict(entity_id='sink',candidate_record_ids=['basin'],candidate_asset_ids=['basin'])])
        catalog={'plain':dict(asset_id='plain'),'basin':dict(asset_id='basin')}
        deferred=_defer_unpaired_kitchen_sinks(request,catalog)
        self.assertEqual(set(deferred),{'sink'})
        self.assertEqual(deferred['sink']['reason'],'sink_counter_pair_requires_verified_component')
        self.assertEqual(request['furniture'][1]['candidate_record_ids'],[])
        self.assertEqual(request['furniture'][0]['candidate_record_ids'],['plain'])

    def test_kitchen_sink_with_verified_counter_component_is_kept(self):
        from unittest.mock import patch
        import bind_fixed_layout
        from dynamic_selection import _defer_unpaired_kitchen_sinks
        request=dict(entities=[dict(entity_id='kitchen_counter',category='kitchen_counter',role='kitchen_counter',
                                    layout_slot_id='kitchen_counter',room_id='kitchen'),
                               dict(entity_id='sink',category='sink',role='sink',room_id='kitchen',
                                    supported_by_entity_id='kitchen_counter')],
                     furniture=[dict(entity_id='kitchen_counter',candidate_record_ids=['paired']),
                                dict(entity_id='sink',candidate_record_ids=['basin'])])
        catalog={'paired':dict(asset_id='paired'),'basin':dict(asset_id='basin')}
        with patch.object(bind_fixed_layout,'_verified_counter_component',side_effect=lambda c:c['asset_id']=='paired'):
            self.assertEqual(_defer_unpaired_kitchen_sinks(request,catalog),{})
        self.assertEqual(request['furniture'][1]['candidate_record_ids'],['basin'])

    def test_layout_evidence_gap_parsing(self):
        from dynamic_selection import _layout_evidence_gaps as gaps
        worker=dict(errors=[dict(error_type='ValueError',error='native_consumer_closure_incomplete: '
                                 +json.dumps({'abc123':['surface','obstacles']}))])
        self.assertEqual(gaps(worker),{'abc123':['surface','obstacles']})
        local=dict(errors=['ValueError: native_consumer_closure_incomplete: '+json.dumps({'k':['floor_body']})])
        self.assertEqual(gaps(local),{'k':['floor_body']})
        attach=dict(errors=['ValueError: native_surface_attach_failed: '+'a'*64])
        self.assertEqual(gaps(attach),{'a'*64:['surface_attach']})
        mixed=dict(errors=[worker['errors'][0],'OSError: disk full'])
        self.assertEqual(gaps(mixed),{})
        self.assertEqual(gaps(dict(errors=['ValueError: native_layout_producer_failed'])),{})

    def test_layout_evidence_gap_advances_to_another_source(self):
        req,spec,cat=fixture()
        seen=[]
        def cache_check(rt,inventory,out):
            refs=list(inventory['furniture'][0].get('candidate_record_ids',[]))
            seen.append(refs)
            if 'new' in refs:
                raise ValueError('native_consumer_closure_incomplete: '+json.dumps({'new':['surface','obstacles']}))
            return {},dict(passed=True)
        (rt,out,audit),_=self.run_case(req,spec,cat,
            retrieve=lambda *a,**kw:discovery(ids=('new','old'),hits=('new','old')),layout_cache_check=cache_check)
        rejected=[r for row in audit['rounds'] for r in row.get('layout_evidence_rejections',[])]
        self.assertEqual([(r['record_id'],r['reason']) for r in rejected],
                         [('new','native_layout_evidence_unavailable_for_source')])
        self.assertNotIn('new',out['furniture'][0].get('candidate_record_ids',[]))
        self.assertNotEqual(audit['status'],'native_layout_cache_failed')

    def test_a_cabinet_without_a_support_plane_advances_to_another_source(self):
        # the cabinet evidence producer stops with the asset id in its own log; the closure error only names that log
        req,spec,cat=fixture()
        calls=[]
        with tempfile.TemporaryDirectory() as logs:
            log=Path(logs)/'producer.log'
            log.write_text('Traceback (most recent call last):\nValueError: No substantial support plane for '+cat['new']['asset_id']+'\n')
            def cache_check(rt,inventory,out):
                refs=list(inventory['furniture'][0].get('candidate_record_ids',[]))
                calls.append(refs)
                if 'new' in refs:
                    raise RuntimeError('native_process_exit_1: '+str(log))
                return {},dict(passed=True)
            (rt,out,audit),_=self.run_case(req,spec,cat,
                retrieve=lambda *a,**kw:discovery(ids=('new','old'),hits=('new','old')),layout_cache_check=cache_check)
        rejected=[r for row in audit['rounds'] for r in row.get('layout_evidence_rejections',[])]
        self.assertEqual([(r['record_id'],r['reason']) for r in rejected],[('new','native_layout_evidence_unavailable_for_source')])
        self.assertNotIn('new',out['furniture'][0].get('candidate_record_ids',[]))
        self.assertNotEqual(audit['status'],'native_layout_cache_failed')

    def test_a_producer_failure_for_any_other_reason_still_stops_selection(self):
        from dynamic_selection import _support_plane_gap_assets
        with tempfile.TemporaryDirectory() as logs:
            log=Path(logs)/'producer.log'
            log.write_text('ValueError: something else broke\n')
            self.assertEqual(_support_plane_gap_assets(dict(errors=['RuntimeError: native_process_exit_1: '+str(log)])),set())
            self.assertEqual(_support_plane_gap_assets(dict(errors=['RuntimeError: native_process_exit_1: /nonexistent/producer.log'])),set())
            log.write_text('x\nValueError: No substantial support plane for hssd:objects/a/b\n')
            self.assertEqual(_support_plane_gap_assets(dict(errors=['RuntimeError: native_process_exit_1: '+str(log)])),{'hssd:objects/a/b'})
            self.assertEqual(_support_plane_gap_assets(dict(errors=['No substantial support plane for hssd:objects/a/b'])),set())

    def test_qualifier_failure_is_excluded_not_promoted_by_preparation(self):
        req,spec,cat=fixture()
        with tempfile.TemporaryDirectory() as td:
            def binder(rt,r):
                out=copy.deepcopy(r);out['furniture'][0].update(candidate_record_ids=['new'],candidate_asset_ids=['new'])
                return out,{'passed':True}
            _,out,audit=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,retrieve=lambda *a,**kw:discovery(),bind=binder,load_catalog=lambda r:cat,qualify=lambda *a:'functional_front_unknown')
        self.assertFalse(audit['passed']);self.assertEqual(out['furniture'][0]['candidate_record_ids'],[])
        self.assertEqual(audit['rounds'][0]['qualification_rejections'][0]['reason'],'functional_front_unknown')

    def test_requirements_use_current_house_and_no_frozen_domains(self):
        req,spec,cat=fixture();needs=retrieval_needs(req,spec)
        self.assertEqual(needs[0]['room_dimensions_m'],[8.6,5.5,3.])
        self.assertNotIn('min_width_m',needs[0])
        self.assertAlmostEqual(needs[0]['size_preferences']['min_width_m'],4.2*.55)
        self.assertNotIn('candidate_asset_ids',needs[0])

    def test_native_component_requires_authenticated_recipe_and_is_reported_separately(self):
        req,spec,cat=fixture()
        cat['new']['native_kitchen_pair']={'certificate_path':'fake','certificate_sha256':'fake'}
        with tempfile.TemporaryDirectory() as td:
            def binder(rt,r):
                out=copy.deepcopy(r);out['furniture'][0].update(candidate_record_ids=['new'],candidate_asset_ids=['new'])
                return out,{'passed':True}
            args=dict(seed=0,retrieve=lambda *a,**kw:discovery((),()),bind=binder,load_catalog=lambda r:cat,qualify=lambda *a:None)
            _,out,audit=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td)/'rejected',component_evidence=lambda c:None,**args)
            self.assertFalse(audit['passed'])
            req['furniture'][0]['asset_id']='new'  # Derived sources require explicit selection.
            _,out,audit=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td)/'accepted',component_evidence=lambda c:{'certificate':'verified_native_recipe'},**args)
            self.assertTrue(audit['passed'])
            self.assertEqual(audit['rounds'][0]['registered_components'][0]['asset_id'],'new')

if __name__=='__main__':unittest.main()

class ReviewRegressionTests(unittest.TestCase):
    def test_prepared_but_front_rejected_candidate_advances_per_need_window(self):
        req,spec,cat=fixture();cat.pop('new')
        def retrieve(path,needs,**kw):
            aid='next' if 'new' in needs[0].get('exclude_asset_ids',[]) else 'new'
            return discovery((aid,),(aid,))
        def bind(rt,r):
            out=copy.deepcopy(r);out['furniture'][0].update(candidate_record_ids=list(cat),candidate_asset_ids=[c['asset_id'] for c in cat.values()]);return out,{'passed':True}
        def activate(rt,rows,out):
            aid=rows[0]['asset_id'];cat[aid]=dict(asset_id=aid,dimensions_m=[2.7,.9,.9]);return dict(assets=[dict(asset_id=aid,status='activated')])
        with tempfile.TemporaryDirectory() as td:
            _,out,audit=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,max_rounds=5,retrieve=retrieve,bind=bind,load_catalog=lambda r:cat,activate=activate,qualify=lambda c,*a:'bad_front' if c['asset_id']=='new' else None)
        self.assertTrue(audit['passed']);self.assertEqual(out['furniture'][0]['candidate_asset_ids'],['next'])

    def test_bad_qualifier_evidence_is_a_candidate_failure_not_uncaught_exception(self):
        req,spec,cat=fixture()
        def bind(rt,r):
            out=copy.deepcopy(r);out['furniture'][0].update(candidate_record_ids=['new'],candidate_asset_ids=['new']);return out,{'passed':True}
        def bad(*a):raise ValueError('certificate_corrupted')
        with tempfile.TemporaryDirectory() as td:
            _,_,audit=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,max_rounds=1,retrieve=lambda *a,**kw:discovery(),bind=bind,load_catalog=lambda r:cat,qualify=bad)
            self.assertTrue((Path(td)/'dynamic_selection.json').is_file())
        self.assertFalse(audit['passed']);self.assertIn('certificate_corrupted',audit['rounds'][0]['qualification_rejections'][0]['reason'])

    def test_original_explicit_domain_and_actual_context_reach_activation(self):
        req,spec,cat=fixture();cat.pop('new');req['furniture'][0]['candidate_asset_ids']=['new'];contexts=[]
        def retrieve(path,needs,**kw):
            self.assertEqual(needs[0]['candidate_asset_ids'],['new']);return discovery(('outside','new'),('outside','new'))
        def bind(rt,r):
            out=copy.deepcopy(r);out['furniture'][0].update(candidate_record_ids=[],candidate_asset_ids=[]);return out,{'passed':False}
        def activate(rt,rows,out):
            contexts.append((rt,rows));return dict(assets=[dict(asset_id=rows[0]['asset_id'],status='failed')])
        with tempfile.TemporaryDirectory() as td:
            prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,max_rounds=2,retrieve=retrieve,bind=bind,load_catalog=lambda r:cat,qualify=lambda *a:None,activate=activate)
        rt,rows=contexts[0];self.assertEqual(rows[0]['asset_id'],'new')
        self.assertEqual(rt['activation_attribute_request'],req)
        self.assertEqual(rows[0]['activation_entity'],req['entities'][0])

class CollisionAdmissionRegression(unittest.TestCase):
    def test_layout_evidence_missing_prevents_ready_and_does_not_apply_updates(self):
        helper=DynamicSelectionTests()
        def missing(*args):return {'prepared_support_surfaces':'invalid'},dict(passed=False,errors=['missing_actual_surface'])
        (runtime,_,report),_=helper.run_case(layout_cache_check=missing)
        self.assertFalse(report['passed']);self.assertEqual(report['status'],'native_layout_cache_failed')
        self.assertNotIn('prepared_support_surfaces',runtime)

    def test_successful_native_layout_evidence_updates_runtime_before_ready(self):
        helper=DynamicSelectionTests()
        def measured(*args):return {'prepared_support_surfaces':'measured_sources.json'},dict(passed=True,new_record_count=6)
        (runtime,_,report),_=helper.run_case(layout_cache_check=measured)
        self.assertTrue(report['passed']);self.assertEqual(runtime['prepared_support_surfaces'],'measured_sources.json')
        self.assertTrue(report['layout_cache_closure']['passed'])
        self.assertFalse(report['saved_geometry_passed'])

    def test_table_size_uses_collision_qualified_sofa_not_rejected_preference(self):
        req,spec,cat=fixture()
        req['entities'].append(dict(entity_id='table',category='coffee_table',role='coffee_table',room_id='living'))
        req['furniture'].append(dict(entity_id='table'))
        cat={'bad':dict(asset_id='bad',dimensions_m=[2.5,.9,.9]),
             'good':dict(asset_id='good',dimensions_m=[3.4,.9,.9]),
             'table':dict(asset_id='table',dimensions_m=[1.8,.8,.5])}
        def bind(rt,r):
            out=copy.deepcopy(r)
            for rule in out['furniture']:
                refs=['bad','good'] if rule['entity_id']=='sofa' else ['table']
                rule.update(candidate_record_ids=refs,candidate_asset_ids=refs)
            return out,{'passed':True}
        def retrieve(*a,**kw):
            result=discovery(('bad','good'),());table=discovery(('table',),())['needs'][0];table['entity_id']='table';result['needs'].append(table);return result
        def collision(rt,catalog,refs,out):return dict(status='completed',records={ref:dict(eligible=ref!='bad') for ref in refs})
        with tempfile.TemporaryDirectory() as td:
            # v30 advances the full-index rank after rejecting the first source;
            # cached alternatives cannot be selected merely for being prepared.
            _,out,report=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,max_rounds=2,retrieve=retrieve,bind=bind,load_catalog=lambda r:cat,qualify=lambda *a:None,collision_check=collision)
        self.assertTrue(report['passed'],report['status'])
        self.assertEqual(out['furniture'][1]['candidate_record_ids'],['table'])

    def test_collision_launch_exception_finalizes_selection_report(self):
        req,spec,cat=fixture()
        def bind(rt,r):
            out=copy.deepcopy(r);out['furniture'][0].update(candidate_record_ids=['new'],candidate_asset_ids=['new']);return out,{'passed':True}
        def broken(*args):raise TypeError('invalid configured executable')
        with tempfile.TemporaryDirectory() as td:
            _,_,report=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,retrieve=lambda *a,**kw:discovery(),bind=bind,load_catalog=lambda r:cat,qualify=lambda *a:None,collision_check=broken)
            self.assertTrue((Path(td)/'dynamic_selection.json').is_file())
        self.assertFalse(report['passed']);self.assertEqual(report['status'],'native_collision_qualification_failed')

    def test_failed_unpinned_source_does_not_disable_other_entity_pinned_variant(self):
        req,spec,cat=fixture();cat.clear()
        req['entities'].append(dict(req['entities'][0],entity_id='pinned_sofa'))
        req['furniture'].append(dict(entity_id='pinned_sofa',asset_id='new',source_sha256='good_variant'))
        def retrieve(path,needs,**kw):
            rows=[]
            for need in needs:
                aid='next' if 'new' in need.get('exclude_asset_ids',[]) else 'new'
                row=discovery((aid,),(aid,))['needs'][0];row['entity_id']=need['entity_id'];rows.append(row)
            return dict(status='ok',errors=[],needs=rows)
        def bind(rt,r):
            out=copy.deepcopy(r)
            for rule in out['furniture']:
                refs=[ref for ref,c in cat.items() if (not rule.get('asset_id') or c['asset_id']==rule['asset_id'])]
                rule.update(candidate_record_ids=refs,candidate_asset_ids=[cat[ref]['asset_id'] for ref in refs])
            return out,{'passed':True}
        def activate(rt,rows,out):
            results=[]
            for hit in rows:
                good=bool(hit['explicit_source_pins']) or hit['asset_id']=='next'
                if good:cat[hit['asset_id']]=dict(asset_id=hit['asset_id'],asset_sha256='good_variant',dimensions_m=[2.7,.9,.9])
                results.append(dict(asset_id=hit['asset_id'],entity_id=hit['entity_id'],status='activated' if good else 'failed'))
            return dict(assets=results)
        with tempfile.TemporaryDirectory() as td:
            _,out,report=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,max_rounds=4,retrieve=retrieve,bind=bind,load_catalog=lambda r:cat,qualify=lambda *a:None,activate=activate)
        self.assertTrue(report['passed'],report['status'])
        self.assertEqual(out['furniture'][1]['candidate_asset_ids'],['new'])

    def test_closed_source_gate_precedes_ready_and_rejected_source_is_replaced(self):
        req,spec,cat=fixture()
        def bind(rt,r):
            out=copy.deepcopy(r);out['furniture'][0].update(candidate_record_ids=list(cat),candidate_asset_ids=[c['asset_id'] for c in cat.values()]);return out,{'passed':True}
        def retrieval(path,needs,**kw):
            return discovery(('next',),('next',)) if 'new' in needs[0].get('exclude_asset_ids',[]) else discovery()
        def collision(rt,catalog,refs,out):
            return {'status':'completed','records':{ref:{'eligible':ref!='new','reason':'open_boundary_edges' if ref=='new' else 'closed_solid'} for ref in refs}}
        def activation(rt,rows,out):
            cat['next']=dict(asset_id='next',dimensions_m=[2.7,.9,.9]);return {'assets':[{'asset_id':'next','status':'activated'}]}
        with tempfile.TemporaryDirectory() as td:
            _,out,report=prepare_dynamic_domains({'annotation_index':'x'},req,spec,Path(td),seed=0,max_rounds=4,retrieve=retrieval,bind=bind,load_catalog=lambda r:cat,qualify=lambda *a:None,activate=activation,collision_check=collision)
        self.assertTrue(report['passed']);self.assertEqual(out['furniture'][0]['candidate_asset_ids'],['next'])
        self.assertEqual(report['rounds'][0]['collision_qualification']['records']['new']['eligible'],False)
