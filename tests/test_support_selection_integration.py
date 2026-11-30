import copy
import json
import hashlib
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from dynamic_selection import prepare_dynamic_domains
from test_furnishing_support_precheck import parent, child, entities

NATIVE_ROOT=str((Path(__file__).resolve().parents[1] / 'src')/'engine/source')

class SupportSelectionIntegration(unittest.TestCase):
    def run_case(self, *, unknown=False, pinned=False, exhausted=False, missing=False, derived=False, metadata_rejected=False, source_precheck=None, max_rounds=None, optional_rejections=False):
        es=entities()
        es[0]['category']='table';es[1]['category']='lamp'
        catalog={'table':parent(.3,.3),'large':child(.6,.6,'large')}
        if metadata_rejected:catalog['metadata_bad']=child(.15,.15,'metadata_bad')
        if not exhausted:catalog['small']=child(.15,.15,'small')
        if unknown:catalog['table'].pop('source_support_plane_evidence')
        request=dict(entities=es,furniture=[dict(entity_id='table'),dict(entity_id='lamp')])
        if missing:
            request['entities'].append(dict(entity_id='missing',category='chair',role='chair',room_id='room',requirements=dict(best_effort_furnishing=True)))
            request['furniture'].append(dict(entity_id='missing'))
        if derived:request['furniture'][0].update(asset_id='table',record_id='table')
        if pinned:request['furniture'][1]['asset_id']='large'
        if optional_rejections:request['constraints']=dict(furnishing=dict(quantity_program=dict(residential_profile=dict(name='balanced_visual_v1'))))
        before=copy.deepcopy(request)
        def retrieve(*args,**kw):
            return dict(status='ok',needs=[dict(entity_id=eid,ranked_assets=[dict(asset_id=a) for a in ids],hits=[]) for eid,ids in [('table',[] if derived else ['table']),('lamp',[a for a in catalog if a!='table'])]+([('missing',['optional_1','optional_2','optional_3'] if optional_rejections else [])] if missing else [])])
        def bind(rt,req):
            out=copy.deepcopy(req)
            for rule in out['furniture']:
                refs=['table'] if rule['entity_id']=='table' else [a for a in catalog if a!='table']
                if rule['entity_id']=='missing':refs=[]
                rule.update(candidate_record_ids=refs,candidate_asset_ids=refs)
            return out,dict(passed=True)
        authenticated=[]
        def authenticate(candidate):
            authenticated.append(candidate['asset_id'])
            return dict(certificate='verified_native_recipe') if derived and candidate['asset_id']=='table' else None
        closures=[]
        def close(rt,inventory,path):
            self.assertNotIn(str(path),closures)
            closures.append(str(path))
            self.assertNotIn('missing',{e['entity_id'] for e in inventory['entities']})
            return {},dict(passed=True)
        installation_calls=[]
        def installation(req,cat):
            installation_calls.append(1)
            return req, (dict(candidate_rejections=[dict(entity_id='missing',asset_id='optional_'+str(len(installation_calls)))]) if optional_rejections else {})
        with tempfile.TemporaryDirectory() as td:
            rt,out,report=prepare_dynamic_domains(dict(annotation_index='unused',native_source_root=NATIVE_ROOT),request,dict(rooms=[dict(room_id='room',bounds_m=[0,0,5,5])],style={}),Path(td),seed=1,max_rounds=max_rounds,source_precheck=source_precheck,retrieve=retrieve,bind=bind,load_catalog=lambda rt:catalog,component_evidence=authenticate,layout_cache_check=close,activate=lambda *args:dict(status='ok'),qualify=lambda *a:None,installation_bind=installation)
        self.assertEqual(request,before)
        if report['passed'] and not missing:self.assertEqual(len(closures),len(report['rounds']))
        if derived and report['passed']:
            self.assertEqual(authenticated,['table','table'])
            self.assertEqual(out['furniture'][0]['asset_id'],'table')
            self.assertEqual(out['furniture'][0]['record_id'],'table')
            self.assertEqual(out['furniture'][0]['candidate_record_ids'],['table'])
        self.last_closures=closures
        return out,report
    def test_alternative_progress_without_source_exclusion(self):
        out,report=self.run_case()
        self.assertEqual(out['furniture'][1]['candidate_asset_ids'],['small'])
        self.assertTrue(report['passed'])
        self.assertEqual(len(report['rounds']),2)
        self.assertEqual(report['excluded_by_need'],{})
    def test_recorded_gap_still_advances_incompatible_admitted_pair(self):
        out,report=self.run_case(missing=True)
        self.assertTrue(report['passed'])
        self.assertEqual(out['furniture'][1]['candidate_asset_ids'],['small'])
        self.assertEqual(report['status'],'ready_for_native_layout_with_recorded_gaps')
        self.assertIn('missing',str(report['fulfillment']))
        self.assertEqual(len(report['rounds']),2)

    def test_unknown_partial_probe_is_rechecked_when_same_refs_gain_evidence(self):
        completed=dict(pairs=[dict(status='feasible')])
        with patch('support_selection_progress.measured_pair_blocks',side_effect=[
                ([],dict(status='unknown',reason='pending_evidence')),
                ([],completed),([],completed)]) as measured:
            out,report=self.run_case(missing=True,optional_rejections=True,max_rounds=3)
        self.assertTrue(report['passed'],report)
        self.assertEqual(measured.call_count,3)
        self.assertEqual(sum('support_probe_layout_caches' in p for p in self.last_closures),2)
        self.assertTrue(self.last_closures[-1].endswith('/layout_caches'))

    def test_prepared_support_pair_retries_before_optional_rejections_exhaust_rounds(self):
        out,report=self.run_case(missing=True,optional_rejections=True,max_rounds=3)
        self.assertTrue(report['passed'],report)
        self.assertEqual(next(r for r in out['furniture'] if r['entity_id']=='lamp')['candidate_asset_ids'],['small'])
        self.assertIn('support_pair_precheck',report['rounds'][0])
        self.assertEqual(report['rounds'][1]['selected_asset_ids']['lamp'],'small')
        self.assertNotIn('missing',{e['entity_id'] for e in out['entities']})
        self.assertEqual(len(self.last_closures),3)
        self.assertEqual(sum('support_probe_layout_caches' in p for p in self.last_closures),2)
        self.assertTrue(self.last_closures[-1].endswith('/layout_caches'))
        self.assertNotIn('layout_unresolved_entities',report)

    def test_authenticated_nonindexed_component_survives_pair_retry(self):
        out,report=self.run_case(derived=True)
        self.assertTrue(report['passed'],report)
        self.assertEqual(out['furniture'][1]['candidate_asset_ids'],['small'])
        self.assertEqual(len(report['rounds']),2)

    def test_metadata_rejected_endpoint_does_not_consume_pair_retry_round(self):
        calls=[]
        def precheck(hit,request,entity):
            calls.append((entity['entity_id'],hit['asset_id']))
            reason='functional_front_unknown' if hit['asset_id']=='metadata_bad' else None
            precheck.last_result=dict(asset_id=hit['asset_id'],entity_id=entity['entity_id'],
                status='rejected' if reason else 'metadata_precheck_passed',reason=reason,
                geometry_qualified=False,scope='source_attribute_metadata_only')
            return reason
        reference,reference_report=self.run_case()
        out,report=self.run_case(metadata_rejected=True,source_precheck=precheck,max_rounds=2)
        self.assertTrue(report['passed'],report['status'])
        self.assertEqual(len(report['rounds']),len(reference_report['rounds']))
        self.assertEqual([r['candidate_asset_ids'] for r in out['furniture']],
                         [r['candidate_asset_ids'] for r in reference['furniture']])
        self.assertEqual(out['furniture'][1]['candidate_asset_ids'],['small'])
        self.assertEqual([r['selected_asset_ids']['lamp'] for r in report['rounds']],['large','small'])
        rejections=[r for row in report['rounds'] for r in row.get('source_metadata_rejections',[])]
        self.assertEqual([(r['entity_id'],r['asset_id'],r['reason']) for r in rejections],
                         [('lamp','metadata_bad','functional_front_unknown')])
        self.assertEqual(report['excluded_by_need'],{'lamp':['metadata_bad']})
        self.assertEqual(calls.count(('lamp','metadata_bad')),1)

    def test_deferred_endpoint_metadata_preserves_original_pair_rank(self):
        def deferred(hit,request,entity):
            deferred.last_result=dict(asset_id=hit['asset_id'],entity_id=entity['entity_id'],
                status='deferred',reason='source_precheck_source_metadata_unavailable',
                geometry_qualified=False,scope='source_attribute_metadata_only')
            return None
        reference,_=self.run_case()
        out,report=self.run_case(source_precheck=deferred,max_rounds=2)
        self.assertTrue(report['passed'],report['status'])
        self.assertEqual([r['candidate_asset_ids'] for r in out['furniture']],
                         [r['candidate_asset_ids'] for r in reference['furniture']])
        self.assertEqual(report['excluded_by_need'],{})
        self.assertEqual(report['rounds'][-1]['source_metadata_prechecks']['lamp']['status'],'deferred')

    def test_pair_endpoint_precheck_exception_remains_controller_failure(self):
        def broken(hit,request,entity):
            if hit['asset_id']=='small':raise ValueError('source_metadata_unavailable')
            return None
        out,report=self.run_case(source_precheck=broken,max_rounds=2)
        self.assertFalse(report['passed'])
        self.assertEqual(report['status'],'source_metadata_precheck_failed')
        self.assertEqual(report['errors'],['ValueError: source_metadata_unavailable'])
        self.assertEqual(len(report['rounds']),2)
        self.assertEqual(report['excluded_by_need'],{})

    def test_unknown_falls_through(self):
        out,report=self.run_case(unknown=True)
        self.assertTrue(report['passed']);self.assertEqual(len(report['rounds']),1)
        self.assertEqual(out['furniture'][1]['candidate_asset_ids'],['large'])
    def test_pin_exhausts_without_replacement_or_omission(self):
        out,report=self.run_case(pinned=True)
        self.assertFalse(report['passed'])
        self.assertEqual(report['status'],'support_pair_candidates_exhausted')
        self.assertEqual(len(out['entities']),2)
    def test_all_exhausted_terminates_without_dropping_entity(self):
        out,report=self.run_case(exhausted=True)
        self.assertFalse(report['passed'])
        self.assertEqual(report['status'],'support_pair_candidates_exhausted')
        self.assertEqual(len(out['entities']),2)

class PairProgressTests(unittest.TestCase):
    def test_pair_local_search_can_reuse_failed_child_with_different_parent(self):
        from support_selection_progress import ranked_assignment
        pools={eid:dict(ranked_assets=[dict(asset_id=a) for a in ids]) for eid,ids in [('table',['tiny','wide']),('lamp',['large'])]}
        blocked={('table','tiny','lamp','large')}
        result=ranked_assignment(pools,{}, {},{},set(),{'table':set(),'lamp':set()},blocked)
        self.assertEqual(result,dict(table='wide',lamp='large'))
        self.assertIsNone(ranked_assignment(pools,{}, {'table':dict(asset_id='tiny')},{},set(),{'table':set(),'lamp':set()},blocked))
    def test_any_unknown_variant_prevents_asset_pair_block(self):
        from support_selection_progress import measured_pair_blocks
        catalog={'t':parent(.3,.3),'large':child(.6,.6,'lamp'),'unknown':dict(asset_id='lamp',dimensions_m=[.6,.6,.4])}
        request=dict(entities=entities(),furniture=[dict(entity_id='table',candidate_record_ids=['t']),dict(entity_id='lamp',candidate_record_ids=['large','unknown'])])
        blocks,report=measured_pair_blocks(dict(native_source_root=NATIVE_ROOT),request,catalog)
        self.assertEqual(blocks,[])
        self.assertEqual([p['status'] for p in report['pairs']],['incompatible','unknown'])

    def test_runtime_surface_index_is_loaded_and_hash_checked(self):
        from support_selection_progress import measured_pair_blocks
        from furnishing_support_precheck import _native
        candidate=parent(.3,.3)
        with _native(None) as (_,surfaces,_):
            feedback=surfaces.attach(candidate,{})['_surface_feedback']
        candidate.pop('source_support_plane_evidence')
        request=dict(entities=entities(),furniture=[dict(entity_id='table',candidate_record_ids=['t']),dict(entity_id='lamp',candidate_record_ids=['c'])])
        catalog={'t':candidate,'c':child(.6,.6)}
        with tempfile.TemporaryDirectory() as td:
            evidence=Path(td)/'evidence.json'
            evidence.write_text(json.dumps(dict(schema='rhg.layout_surface_feedback.v1',records={'t':feedback})))
            index=Path(td)/'index.json'
            index.write_text(json.dumps(dict(schema='rhg.prepared_support_surfaces.v1',sources=[dict(path=str(evidence),sha256=hashlib.sha256(evidence.read_bytes()).hexdigest())])))
            runtime=dict(prepared_support_surfaces=str(index),native_source_root=NATIVE_ROOT)
            blocks,report=measured_pair_blocks(runtime,request,catalog)
            self.assertEqual(len(blocks),1)
            evidence.write_text('{}')
            blocks,report=measured_pair_blocks(runtime,request,catalog)
            self.assertEqual(blocks,[])
            self.assertEqual(report['status'],'unknown')

    def test_invalid_runtime_native_root_is_unknown_not_local_substitution(self):
        from support_selection_progress import measured_pair_blocks
        request=dict(entities=entities(),furniture=[dict(entity_id='table',candidate_record_ids=['t']),dict(entity_id='lamp',candidate_record_ids=['c'])])
        blocks,report=measured_pair_blocks(dict(native_source_root='/nonexistent/engine'),request,{'t':parent(.3,.3),'c':child(.6,.6)})
        self.assertEqual(blocks,[])
        self.assertEqual(report['status'],'unknown')
