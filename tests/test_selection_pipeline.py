import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from selection_pipeline import optimize_selection


class SelectionIntegrationTests(unittest.TestCase):
    def test_generated_preferences_are_not_mistaken_for_user_pins(self):
        request=dict(entities=[dict(entity_id='sofa',category='sofa',role='sofa',room_id='living')],
            furniture=[dict(entity_id='sofa',candidate_asset_ids=['a','b'],candidate_record_ids=['a','b'],
                preferred_candidate_record_ids=['a','b'],suitability_preference_generated=True)])
        spec={'rooms':[{'room_id':'living','bounds_m':[0,0,8.6,5.5]}]}
        catalog={k:dict(asset_id=k,dimensions_m=[2.7,.95,.9]) for k in ['a','b']}
        def grouping(r,c,s,seed):
            out=copy.deepcopy(r);out['furniture'][0]['preferred_candidate_record_ids']=['b','a'];return out,{}
        with patch('asset_retrieval_audit.audit_retrieval',return_value={'errors':[]}),patch('grouped_asset_preferences.group_asset_preferences',side_effect=grouping):
            out,_=optimize_selection(request,spec,catalog,index_path=Path('x'),seed=1)
        self.assertEqual(out['furniture'][0]['preferred_candidate_record_ids'],['b','a'])

    def test_domain_task_and_geometry_contract_survive_all_preference_stages(self):
        request=dict(mode='pool',entities=[dict(entity_id='sofa',category='sofa',role='sofa',room_id='living')],furniture=[dict(entity_id='sofa',candidate_asset_ids=['small','large'],candidate_record_ids=['a','b'])],tasks=[{'kind':'lift','subject_entity_id':'cup'}],relations=[{'must':'stay'}],collision_admission_policy='source_solid_v1')
        spec={'rooms':[{'room_id':'living','bounds_m':[0,0,8.6,5.5],'dimensions_m':[8.6,5.5,3]}]}
        catalog={'a':{'asset_id':'small','dimensions_m':[1.3,.9,.9],'catalog_roles':['sofa']},'b':{'asset_id':'large','dimensions_m':[2.7,.95,.9],'catalog_roles':['sofa']}}
        old=copy.deepcopy(request)
        with patch('asset_retrieval_audit.audit_retrieval',return_value={'status':'passed','errors':[]}):
            out,audits=optimize_selection(request,spec,catalog,index_path=Path('/explicit/index.sqlite3'),seed=1)
        self.assertEqual(request,old)
        self.assertEqual(out['furniture'][0]['candidate_record_ids'],old['furniture'][0]['candidate_record_ids'])
        self.assertEqual(out['furniture'][0]['preferred_candidate_record_ids'][0],'b')
        self.assertEqual(out['tasks'],old['tasks']);self.assertEqual(out['relations'],old['relations'])
        self.assertEqual(out['collision_admission_policy'],'source_solid_v1')
        self.assertTrue(out['asset_diversity']['roles'])
        self.assertIn('retrieval',audits);self.assertIn('suitability',audits);self.assertIn('diversity',audits)

    def test_missing_index_is_a_reported_failure_not_an_empty_success(self):
        request={'entities':[{'entity_id':'sofa','role':'sofa','category':'sofa','room_id':'living'}],'furniture':[{'entity_id':'sofa','candidate_asset_ids':['small'],'candidate_record_ids':['a']}]}
        spec={'rooms':[{'room_id':'living','bounds_m':[0,0,8.6,5.5]}]}
        with tempfile.TemporaryDirectory() as tmp:
            out,audits=optimize_selection(request,spec,{'a':{'asset_id':'small','dimensions_m':[2.,.9,.9]}},index_path=Path(tmp)/'missing.sqlite3',seed=1)
        self.assertNotEqual(audits['retrieval']['status'],'passed')
        self.assertTrue(audits['retrieval']['errors'])


class PersistedPoolSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.index=self.root/'index.sqlite3'
        with sqlite3.connect(self.index) as db:db.execute('create table snapshot_identity(value text)')
        self.request=dict(mode='pool',entities=[dict(entity_id='sofa',role='sofa',category='sofa',room_id='living')],
            furniture=[dict(entity_id='sofa',candidate_asset_ids=['modern_b'],candidate_record_ids=['b'])])
        self.spec=dict(rooms=[dict(room_id='living',bounds_m=[0,0,8.6,5.5])])
        self.catalog={'b':dict(asset_id='modern_b',dimensions_m=[2.7,.95,.9])}
        self.initial=dict(entity_id='sofa',role='sofa',room_id='living',domain_style_ids=['modern'],
                          style_selection_mode='combination_first',size_preferences=dict(target_width_m=2.7))
        from style_candidate_pools import CandidatePoolSession
        def retrieve(*args,**kwargs):
            return dict(status='ok',needs=[dict(entity_id='sofa',role='sofa',ranked_assets=[
                dict(asset_id='modern_a'),dict(asset_id='modern_b')])])
        created=CandidatePoolSession(retrieve);created(self.index,[self.initial],seed=7)
        path=self.root/'candidate_pool.json';created.save(path,case_id='case01',request_fingerprint='original-request-sha')
        self.retrieve=unittest.mock.Mock(side_effect=AssertionError('retrieval must not run'))
        self.pool=CandidatePoolSession.restore(path,self.retrieve,case_id='case01',request_fingerprint='original-request-sha',seed=7,index=self.index)

    def optimize(self,**kwargs):
        return optimize_selection(self.request,self.spec,self.catalog,index_path=self.index,seed=7,candidate_pool=self.pool,**kwargs)

    def test_verified_pool_membership_replaces_full_index_audit_without_rescoping(self):
        before=copy.deepcopy(self.request);initial=copy.deepcopy(self.pool.initial)
        with patch('asset_retrieval_audit.audit_retrieval',side_effect=AssertionError('full audit must not run')):
            out,audits=self.optimize()
        audit=audits['retrieval'];self.assertEqual(audit['status'],'passed')
        self.assertEqual(audit['scope'],'persisted same-case ranked pool membership, native qualification elsewhere')
        self.assertEqual(audit['seed'],7);self.assertEqual(audit['case_id'],'case01')
        self.assertEqual(audit['request_fingerprint'],'original-request-sha')
        self.assertEqual(audit['database_snapshot'],[list(v) for v in self.pool.snapshot])
        self.assertEqual(audit['entities'][0]['role'],'sofa')
        self.assertEqual(audit['entities'][0]['domain_style_ids'],['modern'])
        self.assertEqual(audit['entities'][0]['candidate_asset_ids'],['modern_b'])
        self.assertEqual(audit['entities'][0]['candidate_record_ids'],['b'])
        self.assertEqual(self.request,before);self.assertEqual(self.pool.initial,initial)
        self.retrieve.assert_not_called()
        json.dumps(audit)

    def test_asset_outside_entity_ranked_pool_is_rejected(self):
        self.request['furniture'][0]['candidate_asset_ids']=['traditional_a']
        self.catalog['b']['asset_id']='traditional_a'
        with self.assertRaisesRegex(ValueError,'outside_persisted_candidate_pool'):
            self.optimize()

    def test_catalog_ref_must_match_declared_assets(self):
        self.catalog['b']['asset_id']='modern_a'
        with self.assertRaisesRegex(ValueError,'record_asset_domain_mismatch'):
            self.optimize()

    def test_missing_catalog_ref_is_rejected(self):
        self.catalog.clear()
        with self.assertRaisesRegex(ValueError,'record_missing_from_catalog'):
            self.optimize()

    def test_changed_database_cannot_skip_full_index_audit(self):
        with sqlite3.connect(self.index) as db:db.execute('insert into snapshot_identity values(?)', ('changed' * 4096,))
        with patch('asset_retrieval_audit.audit_retrieval',side_effect=AssertionError('no fallback full scan')):
            with self.assertRaisesRegex(ValueError,'snapshot_changed'):self.optimize()

    def test_unbound_session_seed_and_index_cannot_be_reused(self):
        for field,value,error in [('_binding',None,'persisted_binding_required'),('seed',8,'seed_changed'),
                                  ('index',str(self.root/'other.sqlite3'),'snapshot_changed')]:
            with self.subTest(field=field):
                original=getattr(self.pool,field);setattr(self.pool,field,value)
                try:
                    with self.assertRaisesRegex(ValueError,error):self.optimize()
                finally:setattr(self.pool,field,original)

    def test_entity_must_exist_in_original_initial_scope(self):
        self.pool.initial={}
        with self.assertRaisesRegex(ValueError,'original_entity_missing'):self.optimize()

    def test_entity_role_or_room_cannot_change_after_restore(self):
        for field,value in [('role','armchair'),('room_id','bedroom')]:
            with self.subTest(field=field):
                original=self.request['entities'][0][field];self.request['entities'][0][field]=value
                try:
                    with self.assertRaisesRegex(ValueError,'original_entity_scope_changed'):self.optimize()
                finally:self.request['entities'][0][field]=original

    def test_local_style_pool_membership_cannot_leak_between_entities(self):
        self.pool.initial['other']=dict(self.initial,entity_id='other',domain_style_ids=['traditional'])
        self.pool.report['needs'].append(dict(entity_id='other',role='sofa',ranked_assets=[dict(asset_id='traditional_a')]))
        self.request['furniture'][0]['candidate_asset_ids']=['traditional_a'];self.catalog['b']['asset_id']='traditional_a'
        with self.assertRaisesRegex(ValueError,'outside_persisted_candidate_pool'):self.optimize()

    def test_original_hard_asset_pin_remains_authoritative(self):
        self.pool.initial['sofa']['asset_id']='modern_a'
        with self.assertRaisesRegex(ValueError,'original_asset_pin_changed'):self.optimize()


    def test_database_changed_during_preference_ranking_is_rejected(self):
        from grouped_asset_preferences import group_asset_preferences
        def changed(*args,**kwargs):
            out=group_asset_preferences(*args,**kwargs)
            with sqlite3.connect(self.index) as db:db.execute('insert into snapshot_identity values(?)', ('during-ranking' * 4096,))
            return out
        with patch('grouped_asset_preferences.group_asset_preferences',side_effect=changed):
            with self.assertRaisesRegex(ValueError,'snapshot_changed'):self.optimize()

    def test_appearance_database_change_is_checked_without_discovery(self):
        appearance=self.root/'appearance.sqlite3'
        with sqlite3.connect(appearance) as db:db.execute('create table appearance(value text)')
        from style_candidate_pools import _snapshot
        self.pool.appearance_index=str(appearance.resolve());self.pool.snapshot=_snapshot(self.index,appearance)
        with sqlite3.connect(appearance) as db:db.execute('insert into appearance values(?)', ('changed' * 4096,))
        with self.assertRaisesRegex(ValueError,'snapshot_changed'):self.optimize()

    def test_catalog_record_identity_cannot_change_behind_ref(self):
        self.catalog['b']['pool_candidate_key']='other-record'
        with self.assertRaisesRegex(ValueError,'record_identity_mismatch'):self.optimize()

if __name__=='__main__':unittest.main()


class CertifiedPinnedPoolTests(PersistedPoolSelectionTests):
    def setUp(self):
        super().setUp()
        import sys
        sys.path.insert(0,str((Path(__file__).resolve().parents[1] / 'src')/"engine/source/scripts/internal/scene_generation/real_assets"))
    def test_original_native_pin_outside_pool_keeps_separate_provenance(self):
        self.pool.initial['sofa']['candidate_asset_ids']=['native_pair']
        self.request['furniture'][0].update(asset_id='native_pair',candidate_asset_ids=['native_pair'])
        self.catalog['b'].update(asset_id='native_pair',native_kitchen_pair={'role':'parent'})
        before=copy.deepcopy(self.pool.report)
        with patch('native_kitchen_contract.certificate',return_value={'passed':True}):
            _,audits=self.optimize()
        assert self.pool.report==before
        assert audits['retrieval']['entities'][0]['certified_original_pin_record_ids']==['b']

    def test_new_pin_and_unqualified_pin_cannot_escape_pool(self):
        self.request['furniture'][0].update(asset_id='native_pair',candidate_asset_ids=['native_pair'])
        self.catalog['b'].update(asset_id='native_pair',native_kitchen_pair={'role':'parent'})
        with patch('native_kitchen_contract.certificate',return_value={'passed':True}):
            with self.assertRaisesRegex(ValueError,'outside_persisted_candidate_pool'):self.optimize()
        self.pool.initial['sofa']['candidate_asset_ids']=['native_pair']
        with patch('native_kitchen_contract.certificate',return_value=None):
            with self.assertRaisesRegex(ValueError,'outside_persisted_candidate_pool'):self.optimize()

    def test_multi_asset_original_domain_is_not_exact_pin(self):
        self.pool.initial['sofa']['candidate_asset_ids']=['native_pair','other']
        self.request['furniture'][0].update(candidate_asset_ids=['native_pair'])
        self.catalog['b'].update(asset_id='native_pair',native_kitchen_pair={'role':'parent'})
        with patch('native_kitchen_contract.certificate',return_value={'passed':True}):
            with self.assertRaisesRegex(ValueError,'outside_persisted_candidate_pool'):self.optimize()

    def test_certificate_validation_failure_propagates(self):
        self.pool.initial['sofa']['asset_id']='native_pair'
        self.request['furniture'][0].update(asset_id='native_pair',candidate_asset_ids=['native_pair'])
        self.catalog['b'].update(asset_id='native_pair',native_kitchen_pair={'role':'parent'})
        with patch('native_kitchen_contract.certificate',side_effect=ValueError('source changed')):
            with self.assertRaisesRegex(ValueError,'source changed'):self.optimize()
