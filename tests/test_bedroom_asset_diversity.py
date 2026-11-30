"""Bedroom selection regressions, using the real dynamic controller."""
import copy
import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation/real_assets'))
from dynamic_selection import prepare_dynamic_domains


class BedroomDiversityTests(unittest.TestCase):
    def fixture(self, rooms=('master', 'guest'), assets=('a', 'b', 'c')):
        entities=[]; catalog={}; pools={}
        for room in rooms:
            for suffix, category, role, function in [('bed','bed','bed','sleeping'),
                    ('left','nightstand','side_table','bedside_surface'),
                    ('right','nightstand','side_table','bedside_surface')]:
                eid=room+'_'+suffix
                entities.append(dict(entity_id=eid,room_id=room,category=category,role=role,
                                     furnishing_function=function))
                prefix='bed_' if suffix=='bed' else 'table_'
                ids=[prefix+a for a in assets]
                pools[eid]=[dict(asset_id=a,score=0.,style_status='style_not_requested') for a in ids]
                for a in ids:catalog[a]=dict(asset_id=a,dimensions_m=[2.,1.6,.7] if suffix=='bed' else [.5,.5,.5])
        request=dict(entities=entities,furniture=[dict(entity_id=e['entity_id']) for e in entities])
        spec=dict(rooms=[dict(room_id=r,room_type='bedroom',bounds_m=[0,0,5,5]) for r in rooms],style={})
        return request,spec,catalog,pools

    def run_case(self, request,spec,catalog,pools,**kwargs):
        queries=[]
        def retrieve(*args,**kw):
            queries.append(kw)
            return dict(status='ok',needs=[dict(entity_id=eid,ranked_assets=copy.deepcopy(rows),hits=copy.deepcopy(rows))
                                          for eid,rows in pools.items()])
        def bind(rt,req):
            out=copy.deepcopy(req)
            for rule in out['furniture']:
                ids=[h['asset_id'] for h in pools[rule['entity_id']]]
                rule.update(candidate_record_ids=ids,candidate_asset_ids=ids)
            return out,dict(passed=True)
        before=copy.deepcopy(request)
        with tempfile.TemporaryDirectory() as td:
            _,out,report=prepare_dynamic_domains(dict(annotation_index='unused'),request,spec,Path(td),seed=1,
                max_rounds=3,retrieve=retrieve,bind=bind,load_catalog=lambda rt:catalog,
                qualify=lambda *a:None,installation_bind=lambda req,cat:(req,{}),**kwargs)
        self.assertEqual(request,before)
        self.assertTrue(report['passed'],report)
        return {r['entity_id']:r['candidate_asset_ids'][0] for r in out['furniture']},report,queries

    def test_support_scan_exhaustion_survives_normal_singleton(self):
        from bedroom_asset_diversity import BedroomAssetDiversity
        from support_selection_progress import ranked_assignment
        req,spec,cat,pools=self.fixture(rooms=('master',),assets=tuple(str(i) for i in range(518)))
        by_need={e:dict(ranked_assets=r) for e,r in pools.items()}
        policy=BedroomAssetDiversity(req,cat,by_need,{})
        excluded={e:set() for e in pools}
        def check(eid,hit):return None if hit['asset_id'].endswith('_0') else 'invalid'
        selected=ranked_assignment(by_need,{}, {},cat,set(),excluded,
            {('master_left','unavailable','master_right','unavailable')},
            candidate_check=check,candidate_order=policy.order,candidate_window=policy.metadata_window)
        self.assertIsNotNone(selected)
        before=copy.deepcopy(policy.metadata_windows['master_left'])
        self.assertTrue(before['scan_limit_exhausted'])
        policy.metadata_window('master_left',[{'asset_id':selected['master_left']}],check,selected)
        self.assertEqual(policy.metadata_windows['master_left'],before)

    def test_support_window_budget_and_receipt_survive_selected_pin(self):
        from bedroom_asset_diversity import BedroomAssetDiversity
        from support_selection_progress import ranked_assignment
        req,spec,cat,pools=self.fixture(rooms=('master',),assets=('a','b','c','d'))
        by_need={e:dict(ranked_assets=r) for e,r in pools.items()}
        policy=BedroomAssetDiversity(req,cat,by_need,{})
        checked=[]
        def check(eid,hit):checked.append((eid,hit['asset_id']));return None
        selected=ranked_assignment(by_need,{}, {},cat,set(),{e:set() for e in pools},
            {('master_left','table_a','master_right','table_a')},
            candidate_check=check,candidate_order=policy.order,candidate_window=policy.metadata_window)
        self.assertIsNotNone(selected)
        self.assertEqual(policy.metadata_windows['master_left']['checked_count'],3)
        policy.metadata_window('master_left',[{'asset_id':selected['master_left']}],check,selected)
        self.assertEqual(policy.metadata_windows['master_left']['checked_count'],3)
        self.assertEqual(len(policy.metadata_windows['master_left']['metadata_eligible_asset_ids']),3)

    def test_metadata_window_counts_distinct_families(self):
        from bedroom_asset_diversity import BedroomAssetDiversity
        req,spec,cat,pools=self.fixture(assets=('a','b','c','d','e'))
        for a in ('a','b','c'):cat['bed_'+a]['shape_family']={'family_id':'variants'}
        policy=BedroomAssetDiversity(req,cat,{e:dict(ranked_assets=r) for e,r in pools.items()},{})
        eligible,tail=policy.metadata_window('master_bed',pools['master_bed'],lambda *args:None)
        self.assertEqual({policy.family(h['asset_id']) for h in eligible[:3]}, {'variants','bed_d','bed_e'})
        self.assertEqual(tail,[])

    def test_distinct_metadata_candidates_beyond_old_scan_limit(self):
        assets=tuple('bad'+str(i) for i in range(240))+('a','b','c')
        selected,_,_=self.run_case(*self.fixture(rooms=('master','guest','third'),assets=assets),
            source_precheck=lambda hit,*args:'functional_front_unknown' if 'bad' in hit['asset_id'] else None)
        self.assertEqual(len({selected[r+'_left'] for r in ('master','guest','third')}),3)
        for room in ('master','guest','third'):
            self.assertEqual(selected[room+'_left'],selected[room+'_right'])

    def test_metadata_scan_receipt_exposes_unchecked_alternatives(self):
        from bedroom_asset_diversity import BedroomAssetDiversity
        req,spec,cat,pools=self.fixture(assets=tuple(str(i) for i in range(518)))
        policy=BedroomAssetDiversity(req,cat,{e:dict(ranked_assets=r) for e,r in pools.items()},{})
        eligible,unchecked=policy.metadata_window('master_bed',pools['master_bed'],lambda *args:'unknown')
        self.assertEqual(eligible,[])
        self.assertEqual(len(unchecked),6)
        self.assertTrue(policy.metadata_windows['master_bed']['scan_limit_exhausted'])
        self.assertEqual(policy.metadata_windows['master_bed']['checked_count'],512)

    def test_order_is_permutation_beyond_metadata_limit(self):
        from bedroom_asset_diversity import BedroomAssetDiversity
        req,spec,cat,pools=self.fixture(assets=tuple(str(i) for i in range(80)))
        by_need={eid:dict(ranked_assets=rows) for eid,rows in pools.items()}
        policy=BedroomAssetDiversity(req,cat,by_need,{})
        rows=pools['guest_bed']
        ordered=policy.order('guest_bed',rows,{'master_bed':'bed_0'})
        self.assertEqual(len(ordered),len(rows))
        self.assertEqual(sorted(h['asset_id'] for h in ordered),sorted(h['asset_id'] for h in rows))

    def test_rejected_head_does_not_hide_distinct_models(self):
        fixture=self.fixture(rooms=('master','guest','third'), assets=('bad1','bad2','bad3','a','b','c'))
        selected,_,_=self.run_case(*fixture,source_precheck=lambda hit,*args: 'functional_front_unknown' if 'bad' in hit['asset_id'] else None)
        self.assertEqual(len({selected[r+'_bed'] for r in ('master','guest','third')}),3)
        self.assertEqual(len({selected[r+'_left'] for r in ('master','guest','third')}),3)
        for room in ('master','guest','third'):
            self.assertEqual(selected[room+'_left'],selected[room+'_right'])

    def test_beds_differ_and_bedside_pairs_match_within_each_room(self):
        selected,report,queries=self.run_case(*self.fixture())
        self.assertNotEqual(selected['master_bed'],selected['guest_bed'])
        self.assertEqual(selected['master_left'],selected['master_right'])
        self.assertEqual(selected['guest_left'],selected['guest_right'])
        self.assertNotEqual(selected['master_left'],selected['guest_left'])
        self.assertEqual(len(queries),1)

    def test_distinct_family_beats_variant_of_an_already_used_shape(self):
        req,spec,cat,pools=self.fixture()
        for prefix in ('bed_','table_'):
            cat[prefix+'a']['shape_family']={'family_id':prefix+'shared'}
            cat[prefix+'b']['shape_family']={'family_id':prefix+'shared'}
            cat[prefix+'c']['shape_family']={'family_id':prefix+'other'}
        selected,_,_=self.run_case(req,spec,cat,pools)
        self.assertEqual(selected['guest_bed'],'bed_c')
        self.assertEqual(selected['guest_left'],'table_c')

    def test_support_pair_retry_keeps_bedside_sets_and_room_diversity(self):
        req,spec,cat,pools=self.fixture()
        for room in ('master','guest'):
            for side in ('left','right'):
                eid=room+'_'+side+'_lamp'
                req['entities'].append(dict(entity_id=eid,room_id=room,category='lamp',role='lamp',supported_by_entity_id=room+'_'+side))
                req['furniture'].append(dict(entity_id=eid));pools[eid]=[dict(asset_id='lamp')]
        cat['lamp']=dict(asset_id='lamp',dimensions_m=[.1,.1,.2])
        blocks=[(r+'_'+s,'table_a',r+'_'+s+'_lamp','lamp') for r in ('master','guest') for s in ('left','right')]
        with patch('support_selection_progress.measured_pair_blocks',side_effect=[(blocks,{}),([],{})]):
            selected,report,queries=self.run_case(req,spec,cat,pools,layout_cache_check=lambda *a:({},dict(passed=True)))
        self.assertEqual(selected['master_left'],selected['master_right'])
        self.assertEqual(selected['guest_left'],selected['guest_right'])
        self.assertNotEqual(selected['master_left'],selected['guest_left'])
        self.assertEqual(len(queries),2)

    def test_shared_bedside_alternative_survives_asymmetric_support_rejection(self):
        req,spec,cat,pools=self.fixture(rooms=('master',))
        for side in ('left','right'):
            eid='master_'+side+'_lamp'
            req['entities'].append(dict(entity_id=eid,room_id='master',category='lamp',role='lamp',supported_by_entity_id='master_'+side))
            req['furniture'].append(dict(entity_id=eid));pools[eid]=[dict(asset_id='lamp')]
        cat['lamp']=dict(asset_id='lamp',dimensions_m=[.1,.1,.2])
        blocks=[('master_right','table_a','master_right_lamp','lamp'),
                ('master_left','table_c','master_left_lamp','lamp')]
        with patch('support_selection_progress.measured_pair_blocks',side_effect=[(blocks,{}),([],{})]):
            selected,_,queries=self.run_case(req,spec,cat,pools,layout_cache_check=lambda *a:({},dict(passed=True)))
        self.assertEqual(selected['master_left'],'table_b')
        self.assertEqual(selected['master_left'],selected['master_right'])
        self.assertEqual(len(queries),2)

    def test_distinct_candidate_outside_bounded_head_does_not_extend_search(self):
        from bedroom_asset_diversity import BedroomAssetDiversity
        req,spec,cat,pools=self.fixture(assets=('a','b','c','d'))
        for a in ('a','b','c'):cat['bed_'+a]['shape_family']={'family_id':'shared'}
        policy=BedroomAssetDiversity(req,cat,{eid:dict(ranked_assets=hits) for eid,hits in pools.items()},{})
        before=copy.deepcopy(pools)
        ordered=policy.order('guest_bed',pools['guest_bed'],{'master_bed':'bed_a'})
        self.assertEqual(ordered[-1]['asset_id'],'bed_d')
        self.assertEqual(pools,before)

    def test_singleton_repetition_is_recorded_without_extra_retrieval(self):
        selected,report,queries=self.run_case(*self.fixture(assets=('a',)))
        receipt=report.get('bedroom_asset_diversity',{})
        self.assertTrue(receipt.get('repeated_across_rooms'),receipt)
        self.assertFalse(receipt['distinct_assets_guaranteed'])
        self.assertEqual(len(queries),1)

    def test_explicit_preference_pin_and_retained_selection_are_authoritative(self):
        req,spec,cat,pools=self.fixture()
        rule=next(r for r in req['furniture'] if r['entity_id']=='guest_bed')
        rule['preferred_candidate_record_ids']=['bed_a']
        selected,_,_=self.run_case(req,spec,cat,pools)
        self.assertEqual(selected['guest_bed'],'bed_a')
        rule.pop('preferred_candidate_record_ids');rule['asset_id']='bed_a'
        selected,_,_=self.run_case(req,spec,cat,pools)
        self.assertEqual(selected['guest_bed'],'bed_a')
        rule.pop('asset_id')
        from furnishing_fulfillment import fingerprint
        recovery=dict(request_fingerprint=fingerprint([req,spec]),retained_records={
            'guest_bed':dict(asset_id='bed_a',record_ids=['bed_a'])})
        selected,_,_=self.run_case(req,spec,cat,pools,recovery=recovery)
        self.assertEqual(selected['guest_bed'],'bed_a')

    def test_unmatched_bedside_set_has_explicit_bounded_domain_receipt(self):
        req,spec,cat,pools=self.fixture(rooms=('master',))
        pools['master_left']=pools['master_left'][:1]
        pools['master_right']=pools['master_right'][1:2]
        _,report,_=self.run_case(req,spec,cat,pools)
        group=next(g for g in report['bedroom_asset_diversity']['groups'] if g['role']=='nightstand')
        self.assertFalse(group['matched_within_room'])
        self.assertEqual(group.get('match_reason'),'no_shared_source_in_bounded_domains')

    def test_disabled_policy_keeps_retrieval_order(self):
        with patch.dict('os.environ',{'RHG_ASSET_DIVERSITY':'0'}):
            selected,_,_=self.run_case(*self.fixture())
        self.assertEqual(selected['master_left'],selected['guest_left'])

class GroupedBedroomPreferenceTests(unittest.TestCase):
    def fixture(self):
        req,spec,cat,_=BedroomDiversityTests().fixture(rooms=('custom_room_1','custom_room_2'))
        for entity in req['entities']:entity.pop('furnishing_function')
        for rule in req['furniture']:
            prefix='bed_' if rule['entity_id'].endswith('_bed') else 'table_'
            rule['candidate_record_ids']=[prefix+a for a in ('a','b','c')]
            rule['candidate_asset_ids']=rule['candidate_record_ids'][:]
        return req,cat

    def test_bedside_category_groups_unknown_room_names_into_matching_sets(self):
        from grouped_asset_preferences import group_asset_preferences
        req,cat=self.fixture()
        out,receipt=group_asset_preferences(req,cat,{},seed=1)
        first={r['entity_id']:r['preferred_candidate_record_ids'][0] for r in out['furniture']}
        for room in ('custom_room_1','custom_room_2'):
            self.assertEqual(first[room+'_left'],first[room+'_right'])
        self.assertNotEqual(first['custom_room_1_left'],first['custom_room_2_left'])

    def test_grouped_preferences_preserve_fixed_record_and_report_repeats(self):
        from grouped_asset_preferences import group_asset_preferences
        req,cat=self.fixture()
        req['search_constraints']=dict(fixed_entities=[dict(entity_id='custom_room_1_left',record_id='table_a')])
        out,receipt=group_asset_preferences(req,cat,{},seed=1)
        fixed=next(r for r in out['furniture'] if r['entity_id']=='custom_room_1_left')
        self.assertNotIn('grouped_preference_generated',fixed)
        paired=next(r for r in out['furniture'] if r['entity_id']=='custom_room_1_right')
        self.assertEqual(paired['preferred_candidate_record_ids'][0],'table_a')
        for rule in req['furniture']:
            if rule['entity_id'].endswith('_bed'):
                rule.update(candidate_record_ids=['bed_a'],candidate_asset_ids=['bed_a'])
        _,receipt=group_asset_preferences(req,cat,{},seed=1)
        self.assertTrue(any(g.get('repeat_reason')=='no_distinct_family_in_suitability_cohort' for g in receipt['groups']))
