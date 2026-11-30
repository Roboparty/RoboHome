"""Cheap SQLite/controller/native tests of the explicit style policy boundary."""
import copy,hashlib,inspect,json,sqlite3,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=(Path(__file__).resolve().parents[1] / 'src')
NATIVE=ROOT/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(NATIVE),str(ROOT/'engine'),str(ROOT/'engine/tests')]
import dynamic_retrieval as retrieval
import test_dynamic_retrieval as retrieval_fixture
import test_dynamic_selection as selection_fixture
import style_candidate_pools as pools
import style_attribute_consumer as native

class StyleRetrievalPolicyTests(unittest.TestCase):
    def setUp(self):
        self.fx=retrieval_fixture.DynamicRetrievalTests();self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.path=self.fx.path;self.need=copy.deepcopy(self.fx.need)
        for aid in ['exact_reviewed','exact_inferred','family','other','unknown']:
            self.fx.add(aid,style_tags=['traditional'] if aid=='other' else ['modern'])
        with sqlite3.connect(self.path) as db:
            db.executescript('CREATE TABLE retrieval_styles(style_id TEXT PRIMARY KEY,name_zh TEXT);CREATE TABLE style_role_candidates(style_id TEXT,role TEXT,asset_id TEXT,membership_status TEXT,PRIMARY KEY(style_id,role,asset_id));')
            db.executemany('INSERT INTO retrieval_styles VALUES(?,?)',[(x,x) for x in ['modern','minimalist','traditional','coastal']])
            db.executemany('INSERT INTO style_role_candidates VALUES(?,?,?,?)',[(s,'sofa',a,status) for s,a,status in [('modern','exact_reviewed','reviewed_label_normalization'),('modern','exact_inferred','image_inferred'),('minimalist','family','reviewed'),('traditional','other','verified')]])
    def run_need(self,**changes):
        need=dict(self.need,**changes)
        result=retrieval.retrieve_candidates(self.path,[need],seed=42,batch_size=20)
        self.assertEqual(result['status'],'ok',result)
        return result['needs'][0]
    def ids(self,**changes):return [h['asset_id'] for h in self.run_need(**changes)['ranked_assets']]
    def test_default_and_explicit_hard_identical(self):
        a=self.run_need(domain_style_ids=['modern'],style={'tags':['modern']})
        b=self.run_need(domain_style_ids=['modern'],style={'tags':['modern']},style_policy='hard')
        self.assertEqual(a,b)
    def test_soft_complete_role_domain_stable_across_styles(self):
        for target in ['modern','traditional','coastal']:
            self.assertEqual(set(self.ids(style_policy='soft',domain_style_ids=[target],style={'tags':[target]})),{'exact_reviewed','exact_inferred','family','other','unknown'})
    def test_soft_tiers_and_inferred_penalty_from_membership_not_free_text(self):
        row=self.run_need(style_policy='soft',style={'tags':['modern']})
        self.assertEqual([h['asset_id'] for h in row['ranked_assets']],['exact_reviewed','exact_inferred','family','other','unknown'])
        self.assertEqual([h['style_rank']['tier'] for h in row['ranked_assets']],[0,0,1,2,3])
        self.assertFalse(row['appearance_qualified'])
        self.assertEqual(row['ranked_assets'][1]['style_rank']['memberships'][0]['membership_status'],'image_inferred')
    def test_soft_authored_nonstyle_appearance_stays_hard(self):
        self.assertEqual(self.ids(style_policy='soft',explicit_appearance={'style_tags':['modern'],'colors':['magenta']}),[])
    def test_soft_style_explicit_becomes_preference(self):
        self.assertEqual(len(self.ids(style_policy='soft',explicit_appearance={'style_tags':['modern']})),5)
    def test_soft_pins_exclusions_dimensions_and_functions_stay_hard(self):
        self.assertEqual(self.ids(style_policy='soft',asset_id='other'),['other'])
        self.assertEqual(self.ids(style_policy='soft',candidate_asset_ids=['family']),['family'])
        self.assertEqual(len(self.ids(style_policy='soft',exclude_asset_ids=['family'])),4)
        self.assertEqual(self.ids(style_policy='soft',max_width_m=1.1),[])
        self.assertEqual(self.ids(style_policy='soft',function_tags=['must_have_missing_function']),[])
    def test_invalid_policy_is_configuration_failure(self):
        for value in ['unknown',None,1,{}]:
            result=retrieval.retrieve_candidates(self.path,[dict(self.need,style_policy=value)])
            self.assertEqual(result['status'],'failed',result)
            self.assertIn('style_policy',' '.join(result['errors']))
    def test_soft_scope_retains_nonstyle_requirements(self):
        need=dict(self.need,explicit_appearance={'style_tags':['modern'],'materials':['wood']})
        scope=pools.choose_style_scope(self.path,{'style_policy':'soft','style':{'name':'modern'}},{},seed=42)
        scoped=pools.scope_needs([need],scope,self.path)[0]
        self.assertEqual(scoped['style_policy'],'soft');self.assertNotIn('domain_style_ids',scoped)
        self.assertEqual(scoped['explicit_appearance'],{'materials':['wood']})
        self.assertEqual(scoped['preferred_style_ids'],['modern'])
    def test_soft_pool_resume_policy_target_and_pin_are_bound(self):
        need=dict(self.need,style_policy='soft',style={'tags':['modern']})
        session=pools.CandidatePoolSession(retrieval.retrieve_candidates)
        first=session(self.path,[need],seed=42,batch_size=20);self.assertEqual(first['status'],'ok')
        saved=self.path.parent/'pool.json';session.save(saved,case_id='fixture',request_fingerprint='soft-modern')
        restored=pools.CandidatePoolSession.restore(saved,retrieval.retrieve_candidates,case_id='fixture',request_fingerprint='soft-modern',seed=42,index=self.path)
        self.assertEqual(restored(self.path,[need],seed=42,batch_size=20)['needs'],first['needs'])
        for change in [{'style_policy':'hard'},{'style':{'tags':['traditional']}}]:
            result=restored(self.path,[dict(need,**change)],seed=42,batch_size=20)
            self.assertEqual(result['status'],'failed');self.assertIn('requirements_changed',str(result['errors']))
        pinned=restored(self.path,[dict(need,asset_id='other')],seed=42,batch_size=20)
        self.assertEqual([h['asset_id'] for h in pinned['needs'][0]['ranked_assets']],['other'])
        with self.assertRaisesRegex(ValueError,'requirements_changed'):
            pools.CandidatePoolSession.restore(saved,retrieval.retrieve_candidates,case_id='fixture',request_fingerprint='hard-modern',seed=42,index=self.path)

    def test_functional_exemption_and_aliases_are_neutral(self):
        import style_policy
        for role in ['refrigerator','fridge','toilet','sink','kitchen_sink','bathroom_sink','stove','cooktop','hob','oven','range_hood','rangehood']:
            self.assertTrue(style_policy.style_exempt(role),role)
        for role in ['sofa','bed','table']:self.assertFalse(style_policy.style_exempt(role))
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE annotations SET category='refrigerator'")
            db.execute("UPDATE style_role_candidates SET role='refrigerator'")
        orders=[self.ids(style_policy='soft',role='refrigerator',style={'tags':[target]}) for target in ['modern','traditional','coastal']]
        self.assertEqual(orders[0],orders[1]);self.assertEqual(orders[0],orders[2])

class ControllerStylePolicyTests(unittest.TestCase):
    def run_case(self,**kwargs):
        fx=selection_fixture.DynamicSelectionTests();return fx.run_case(**kwargs)
    def mixed(self,*a,**kw):
        result=selection_fixture.discovery(ids=('new','old'),hits=('new','old'))
        for hit,status in zip(result['needs'][0]['ranked_assets'],['style_unknown','style_match']):hit['style_status']=status
        return result
    def test_soft_controller_keeps_original_request_and_source_precheck(self):
        request,spec,catalog=selection_fixture.fixture();request.update(style_policy='soft',style={'name':'modern'})
        before=copy.deepcopy(request);seen=[]
        def precheck(hit,original,entity):
            seen.append(original['style_policy']);return 'source_front_hard_reject' if hit['asset_id']=='old' else None
        (runtime,result,audit),_=self.run_case(request=request,spec=spec,catalog=catalog,retrieve=self.mixed,source_precheck=precheck)
        self.assertTrue(audit['passed'],audit);self.assertEqual(request,before)
        self.assertEqual(result['style_policy'],'soft');self.assertEqual(result['furniture'][0]['candidate_asset_ids'],['new'])
        self.assertTrue(seen);self.assertEqual(set(seen),{'soft'})
    def test_soft_needs_move_only_style_categories(self):
        from dynamic_selection import retrieval_needs
        request,spec,_=selection_fixture.fixture();request['style_policy']='soft'
        request['entities'][0]['requirements']={'appearance':{'style_tags':['traditional'],'materials':['wood']}}
        needs=retrieval_needs(request,spec)
        self.assertEqual(needs[0]['style_policy'],'soft')
        self.assertNotIn('style_tags',needs[0]['explicit_appearance'])
        self.assertEqual(needs[0]['explicit_appearance']['materials'],['wood'])
    def test_public_cli_and_omitted_default(self):
        import task_scene_pipeline as pipeline
        self.assertIn('style_policy',inspect.signature(pipeline.prepare).parameters)
        self.assertIsNone(inspect.signature(pipeline.prepare).parameters['style_policy'].default)
        for policy in [None,'hard','soft']:
            args=['task_scene_pipeline.py','prepare','--rootfs','/fixture']
            if policy:args+=['--style-policy',policy]
            with patch.object(sys,'argv',args),patch.object(pipeline,'prepare') as call:
                self.assertEqual(pipeline.main(),0);self.assertEqual(call.call_args.kwargs['style_policy'],policy)
        from task_scene_setup import native_request
        for policy in ['hard','soft']:
            request={'entities':[],'furniture':[],'task_text':'fixture','style_policy':policy}
            self.assertEqual(native_request(request)['style_policy'],policy)
    def test_soft_keeps_pin_hydration_single_asset(self):
        request,spec,catalog=selection_fixture.fixture();request['style_policy']='soft';request['furniture'][0]['asset_id']='old'
        (runtime,result,audit),_=self.run_case(request=request,spec=spec,catalog=catalog,retrieve=lambda *a,**k:selection_fixture.discovery(('old',),('old',)))
        self.assertTrue(audit['passed']);self.assertEqual(result['furniture'][0]['candidate_asset_ids'],['old'])

class NativeStylePolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.file=self.root/'bytes';self.file.write_bytes(b'fixture source and image')
        digest=hashlib.sha256(self.file.read_bytes()).hexdigest();matrix=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        def f(value,status='verified'):return dict(value=value,status=status,evidence=['image'])
        self.candidate=dict(pool_candidate_key='record',asset_id='asset',canonical_path=str(self.file),runtime_path=str(self.file),asset_sha256=digest,runtime_sha256=digest,canonical_transform=matrix,dimensions_m=[2,1,.8],canonical_front_axis='-Y')
        attrs=dict(geometry=f({'dimensions_xyz_m':[2,1,.8]}),functional_front=f({'axis':'-Y','axis_frame':'labelled_canonical_camera_frame','visual':{'axis':'-Y','confidence':.95}},'inferred'),support=f({}),installation=f({'type':'floor'}),quality=f({'source_import':{'status':'verified'},'material_completeness':{'status':'verified'},'appearance_review':{'appearance_readable':True}}),style=f({'labels':[{'name':'traditional','score':.9}]},'inferred'),shape=f({'description':'rectangular plain','parts':[]},'inferred'),materials=f({'appearance_status':'inferred','appearance':{'appearance':[{'material_appearance':'wood'}]}},'inferred'),colors=f({'appearance_status':'inferred','rendered_appearance':{'palette':[{'approx_hex':'#ffffff'}]}},'inferred'))
        self.row=dict(record_id='record',asset_id='asset',processing={'pool_status':'prepared'},scope=f({}),identity={'source':f({'sha256':digest}),'runtime':f({'sha256':digest}),'canonical_transform':f({'matrix_row_major':matrix,'units':'m','up_axis':'Z','handedness':'right'}),'dependencies':f([])},attributes=attrs,evidence_registry={'image':{'kind':'actual_source_material_image','uri':str(self.file),'sha256':digest}})
        self.reader=native.AttributeRelease.__new__(native.AttributeRelease)
        self.reader.source_catalog=False;self.reader.rows={'record':self.row};self.reader.by_asset={'asset':[self.row]};self.reader.used={};self.reader.scope='scope';self.reader.sha256='release';self.reader.delivery={'status':'published','release':'fixture'};self.reader.memo=native.HashMemo()
        self.entity={'entity_id':'sofa','role':'sofa','category':'sofa','room_id':'living'}
        self.request={'style_policy':'soft','style':{'name':'modern'},'functional_front_policy':'prefer_visual'}
    def consume(self,request=None,verify=True,catalog=False):
        self.reader.source_catalog=catalog
        with patch('source_attribute_consumer.source_semantic_evidence',return_value={'fixture':True}),patch('source_attribute_consumer.candidate_suitability',return_value=None):
            return self.reader.consume(self.candidate,request or self.request,self.entity,verify_files=verify)
    def test_soft_class_mismatch_passes_for_both_release_types_and_verify_modes(self):
        for catalog in [False,True]:
            for verify in [False,True]:
                result,reason=self.consume(verify=verify,catalog=catalog)
                self.assertIsNone(reason,(catalog,verify,reason));self.assertEqual(result['style_policy'],'soft')
                self.assertNotIn('target_style_compatibility',result['features'])
    def test_hard_default_and_explicit_hard_same_rejection(self):
        omitted=dict(self.request);omitted.pop('style_policy')
        a=self.consume(omitted)[1];b=self.consume(dict(omitted,style_policy='hard'))[1]
        self.assertEqual(a,b);self.assertIn('requested_style_family_not_assessed',a)
    def test_soft_missing_visual_style_does_not_forge_features(self):
        for name in ['style','shape','materials','colors']:self.row['attributes'][name].update(status='unknown',value=None)
        result,reason=self.consume();self.assertIsNone(reason,reason);self.assertEqual(result['features'],{})
        self.assertEqual(set(result['soft_appearance_missing']),{'shape','materials','colors'})
    def test_soft_explicit_material_shape_palette_remain_hard(self):
        for extras,error in [({'materials':['metal']},'material_palette_incompatible'),({'shape_terms':['ornate']},'shape_incompatible'),({'palette_hex':['#000000'],'maximum_palette_distance':.2},'color_palette_incompatible')]:
            result,reason=self.consume(dict(self.request,style=dict(name='modern',**extras)))
            self.assertIsNone(result);self.assertIn(error,reason)
    def test_soft_source_identity_and_current_bytes_remain_hard(self):
        self.candidate['asset_sha256']='x'*64
        self.assertIn('identity_mismatch',self.consume()[1])
        self.candidate['asset_sha256']=self.row['identity']['source']['value']['sha256']
        self.file.write_bytes(b'changed');self.reader.memo=native.HashMemo()
        self.assertIn('evidence_hash_mismatch',self.consume()[1])
    def test_soft_dependency_hash_remains_hard(self):
        self.row['identity']['dependencies']['value']=[{'uri':str(self.file),'sha256':'x'*64}]
        self.assertIn('dependency_identity_mismatch',self.consume()[1])
    def test_soft_front_and_dimensions_remain_hard(self):
        self.row['attributes']['functional_front']['value']['visual']['confidence']=.1
        self.assertIn('functional_front_confidence',self.consume()[1])
        self.row['attributes']['functional_front']['value']['visual']['confidence']=.95
        self.candidate['dimensions_m']=[5,1,.8]
        self.assertIn('measured_dimensions_mismatch',self.consume()[1])
    def test_soft_preparation_quality_installation_remain_hard(self):
        self.row['processing']['pool_status']='needs_confirmation';self.assertIn('not_prepared',self.consume()[1])
        self.row['processing']['pool_status']='prepared';self.row['attributes']['quality']['value']['appearance_review']['cropped']=True
        self.assertIn('quality_unqualified',self.consume()[1])
        self.row['attributes']['quality']['value']['appearance_review']['cropped']=False
        self.row['attributes']['installation']['value']['type']='wall';self.assertIn('wall_asset_requires',self.consume()[1])
    def test_soft_known_evidence_hash_error_is_not_unknown(self):
        self.row['evidence_registry']['image']['sha256']='x'*64
        self.assertIn('evidence_hash_mismatch',self.consume()[1])
    def test_source_catalog_semantic_rejection_is_preserved(self):
        self.reader.source_catalog=True
        with patch('source_attribute_consumer.source_semantic_evidence',return_value={}),patch('source_attribute_consumer.candidate_suitability',return_value='component_function_hard_reject'):
            self.assertEqual(self.reader.consume(self.candidate,self.request,self.entity,verify_files=False)[1],'component_function_hard_reject')
    def test_native_soft_combination_only_and_release_requirements(self):
        self.assertFalse(native.combination_rejected(self.request,{'features':{}},.99))
        self.assertTrue(native.combination_rejected({'style':{'maximum_combination_distance':.2}},{'features':{}},.21))
        self.assertFalse(native.requires_style_evidence(self.request))
        self.assertTrue(native.requires_style_evidence(dict(self.request,style={'name':'modern','palette_hex':['#fff000']})))
    def test_native_invalid_policy_is_not_silently_hard(self):
        for value in ['unknown',None,{},1]:
            result,reason=self.consume(dict(self.request,style_policy=value))
            self.assertIsNone(result);self.assertIn('style_policy',reason)

class PublicPreparePersistenceTests(unittest.TestCase):
    def test_actual_prepare_injects_after_compile_and_keeps_all_request_documents(self):
        import contextlib,importlib
        import task_scene_pipeline as pipeline
        import dynamic_selection
        from task_scene_setup import native_request
        for selected in [None,'hard','soft']:
            with tempfile.TemporaryDirectory() as td,contextlib.ExitStack() as stack:
                case=Path(td);scene=case/'layout/fullhome_asset_v16_000';scene.mkdir(parents=True)
                (scene/'fullhome_asset_v16_000.blend').write_bytes(b'shell fixture')
                shell={'floor_plan':{'rooms':[{'room_id':'living','room_type':'living','bounds_m':[0,0,8,6]}]}}
                (scene/'composition_manifest.runtime.json').write_text(json.dumps(shell))
                (case/'runtime-prep.json').write_text(json.dumps({'environment':{'RHG_COLLISION_FRAME_MAPPINGS':{}}}))
                (case/'scene_input.json').write_text(json.dumps({'description':'A fixture home'}))
                request,spec,catalog=selection_fixture.fixture();request['task_text']='A fixture home'
                request['furniture'][0]['asset_id']='new';spec.update(seed=42,entities=request['entities'],tasks=[],constraints={})
                def mock(module,name,**kwargs):return stack.enter_context(patch.object(importlib.import_module(module),name,**kwargs))
                mock('generation_dependencies','validate_generation_dependencies',return_value={})
                stack.enter_context(patch.object(pipeline,'parse_text_scene',return_value=copy.deepcopy(spec)))
                stack.enter_context(patch.object(pipeline,'compile_native_inputs',return_value={'request':copy.deepcopy(request)}))
                stack.enter_context(patch.object(pipeline,'configure_scene',side_effect=lambda s,*a:s))
                stack.enter_context(patch.object(pipeline,'preferred_task_anchors',side_effect=lambda r,*a:r))
                mock('scene_input','parse_text_requirements',return_value={});mock('scene_input','plan_matches_requirements',return_value=True)
                for module,name in [('furnishing_adapter','align_to_shell'),('furnishing_adapter','restore_furnishing_fields'),('full_furnishing','enrich_furnishing'),('appearance_requirements','apply_appearance_requirements'),('full_furnishing_layout','furnished_anchors'),('living_seating_zone','declare_seating_zone')]:mock(module,name,side_effect=lambda first,*a,**kw:first)
                mock('prepare_task_runtime','prepare_runtime',return_value={'annotation_index':'fixture','blender':'fixture'})
                mock('artifact_runtime','configure_artifact_reuse',return_value=None);mock('style_sources','resolve_appearance_index',return_value=None)
                actual_domains=dynamic_selection.prepare_dynamic_domains
                def domains(runtime,original,scene_spec,folder,**kwargs):
                    def bind(rt,intent):
                        out=copy.deepcopy(intent);out['furniture'][0].update(candidate_asset_ids=['new'],candidate_record_ids=['new']);return out,{'passed':True}
                    return actual_domains(runtime,original,scene_spec,folder,seed=42,retrieve=lambda *a,**k:selection_fixture.discovery(),bind=bind,load_catalog=lambda rt:catalog,qualify=lambda *a:None)
                mock('dynamic_selection','prepare_dynamic_domains',side_effect=domains)
                mock('task_asset_selection','prepared_catalog',return_value=(catalog,[]))
                mock('selection_pipeline','optimize_selection',side_effect=lambda r,*a,**k:(r,{'retrieval':{'errors':[]}}))
                mock('furnishing_adapter','declare_shell_relations',side_effect=lambda *a:a[-1])
                mock('requested_shell','project',return_value=scene)
                pipeline.prepare(case,case,seed=42,style_policy=selected)
                for name in ['source_request.json','request.json']:
                    saved=json.loads((case/name).read_text())
                    self.assertEqual(saved.get('style_policy'),selected)
                    self.assertEqual('style_policy' in saved,selected is not None)
                    self.assertEqual(saved['furniture'][0]['asset_id'],'new')
                saved=json.loads((case/'source_request.json').read_text());self.assertEqual(native_request(saved).get('style_policy'),selected)

class NativeSolverStylePolicyTests(unittest.TestCase):
    def fixture(self):
        import importlib
        module=importlib.import_module('test_locked_collision_admission_v25')
        fx=module.LockedCollisionAdmissionTests();fx.setUp();self.addCleanup(fx.doCleanups)
        return module,fx
    def solve_combination(self,policy):
        module,fx=self.fixture();joint=module.joint
        a=fx.candidate('pinned');b=fx.candidate('second')
        request,environment=fx.request_and_environment(a)
        request.update(style_policy=policy,style={'name':'modern','maximum_combination_distance':.2})
        entity=copy.deepcopy(fx.entity);entity.update(entity_id='second_lamp',asset_id='second',center_xy_m=[4.,4.])
        manifest=copy.deepcopy(fx.manifest);manifest['entities'].append(entity)
        request['furniture'].append(dict(entity_id='second_lamp',asset_id='second',record_id=b['pool_candidate_key'],source_sha256=b['asset_sha256']))
        calls=[]
        class Reader:
            def consume(self,candidate,original,entity,*,verify_files=True):
                calls.append((original['style_policy'],verify_files))
                key=candidate['asset_id'];features={'materials':{'appearance':[{'material_appearance':'wood' if key=='pinned' else 'metal'}]},'colors':{'palette':[{'approx_hex':'#ffffff' if key=='pinned' else '#000000'}]},'shape':{'description':'rounded' if key=='pinned' else 'angular'}}
                return {'cost':0.,'features':features,'functional_front_resolution':{}},None
            def placement_errors(self,*a):return []
        with patch.dict(__import__('os').environ,environment,clear=True),patch.object(joint,'source_semantic_evidence',return_value={}):
            if policy=='hard':
                with self.assertRaises(joint.JointLayoutFailure):joint.solve(manifest,[a,b],request,fx.folder,attribute_reader=Reader())
                report=fx.saved_report();self.assertIn('combination_material_color_shape_incompatible',str(report))
            else:
                chosen,report=joint.solve(manifest,[a,b],request,fx.folder,attribute_reader=Reader())
                self.assertTrue(report['passed']);self.assertEqual(set(chosen),{'lamp','second_lamp'})
                self.assertTrue(any(verify for _,verify in calls));self.assertTrue(any(not verify for _,verify in calls));self.assertEqual(set(p for p,_ in calls),{'soft'})
    def test_actual_native_combination_threshold_soft_and_hard(self):
        for policy in ['hard','soft']:self.solve_combination(policy)
    def test_soft_explicit_strict_collision_still_rejects_open_pin(self):
        module,fx=self.fixture();pinned=fx.candidate('pinned',open_mesh=True)
        request,environment=fx.request_and_environment(pinned);request.update(style_policy='soft',style={'name':'modern'})
        with patch.dict(__import__('os').environ,environment,clear=True),patch.object(module.joint,'positions') as positions:
            with self.assertRaises(module.joint.JointLayoutFailure):module.joint.solve(fx.manifest,[pinned],request,fx.folder,attribute_reader=None)
        positions.assert_not_called();self.assertIn('collision_representation_unqualified',str(fx.saved_report()))

if __name__=='__main__':unittest.main()
