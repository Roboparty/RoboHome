
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import sys
import json
import math
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bind_fixed_layout as binding


def advance_mtime(path):
    stat = Path(path).stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))


class BindingTests(unittest.TestCase):
    def test_rejected_candidates_keep_diagnostics_without_copying_evidence(self):
        entity={'entity_id':'sofa','role':'sofa','dimensions_m':[1,1,1]}
        common={'category':'sofa','canonical_path':_fixture_path('sofa.glb'),'dimensions_m':[1,1,1],
                'annotation_overlay':{'fields':{'inventory':{'value':[{'mesh':i} for i in range(100)]}}}}
        rejected=[dict(common,asset_id='failed',probe_rejected='probe_failed'),
                  dict(common,asset_id='material',runtime_material_fidelity_unverified=True),
                  dict(common,asset_id='bed',category='bed'),
                  dict(common,asset_id='procedural:sofa'),
                  dict(common,asset_id='missing',canonical_path=None),
                  dict(common,asset_id='low',dimensions_m=[1,1,.01])]
        accepted=dict(common,asset_id='real_sofa')
        candidates=[*rejected,accepted]
        with patch.dict(os.environ,{'RHG_ASSET_SELECTION_POLICY':'legacy_weighted'}), \
                patch.object(binding.copy,'deepcopy',wraps=binding.copy.deepcopy) as copied:
            chosen,_,_,diagnostics=binding.choose_candidate(entity,candidates)
        candidate_ids={id(item) for item in candidates}
        copied_candidates=[id(call.args[0]) for call in copied.call_args_list if id(call.args[0]) in candidate_ids]
        self.assertEqual(chosen['asset_id'],'real_sofa')
        self.assertEqual([row['asset_id'] for row in diagnostics],[item['asset_id'] for item in rejected])
        self.assertEqual([row['reason'] for row in diagnostics],['probe_failed',
            'runtime_source_material_fidelity_unverified','semantic_mismatch','not_real_source',
            'missing_source_path','uniform_fit_functional_dimensions'])
        self.assertEqual(copied_candidates,[id(accepted)])

    def test_selected_candidate_evidence_and_content_identity_do_not_mutate_input(self):
        entity={'entity_id':'sofa','role':'sofa','dimensions_m':[1,1,1]}
        candidate={'asset_id':'sofa_source','category':'sofa','canonical_path':_fixture_path('sofa.glb'),
                   'dimensions_m':[1,1,1],'asset_sha256':'a'*64,
                   'annotation_overlay':{'fields':{'dimensions':{'value':{'dimensions_m':[1,1,1]}}}}}
        before=json.dumps(candidate,sort_keys=True)
        with patch.dict(os.environ,{'RHG_ASSET_SELECTION_POLICY':'content_diverse_v1'}):
            chosen,_,_,_=binding.choose_candidate(entity,[candidate],seed=20261011,reuse_penalty=.75)
        self.assertEqual(chosen['source_content_identity'],'source_sha256:'+'a'*64)
        self.assertIsNot(chosen,candidate)
        chosen['dimensions_m'][0]=9
        chosen['annotation_overlay']['fields']['dimensions']['value']['dimensions_m'][0]=9
        self.assertEqual(json.dumps(candidate,sort_keys=True),before)

    def test_confirmed_annotation_roles_control_ambiguous_category_matching(self):
        for role,other in (('upper_cabinet','kitchen_counter'),('bed','side_table'),('dining_table','coffee_table')):
            item={'asset_id':'source:unclassified','category':'furniture',
                  'annotation_role_contract':{'source_version_verified':True,'roles':[role],'conflict':False}}
            self.assertTrue(binding.semantic_match(role,item))
            self.assertFalse(binding.semantic_match(other,item))
            item['annotation_role_contract']['source_version_verified']=False
            self.assertFalse(binding.semantic_match(role,item))
        self.assertTrue(binding.semantic_match('bed',{'category':'bed'}))

    def test_annotation_role_conflicts_are_reported_without_global_source_rejection(self):
        item={'asset_id':'source:bed','category':'bed','canonical_path':_fixture_path('bed.glb'),'dimensions_m':[2,1,1],
              'annotation_role_contract':{'source_version_verified':True,'roles':['side_table'],'conflict':False}}
        with self.assertRaises(binding.CandidateSelectionError) as raised:
            binding.choose_candidate({'entity_id':'bed','role':'bed','dimensions_m':[2,1,1]},[item])
        self.assertEqual(raised.exception.rejections[0]['reason'],'annotation_role_mismatch')
        self.assertFalse(raised.exception.rejections[0]['global_source_rejection'])

    def test_final_functional_height_audit_uses_actual_bound_dimensions(self):
        low={'entity_id':'guest_desk','role':'desk','binding_semantic_key':'desk','dimensions_m':[.95,.44,.47],
             'metadata_source_dimensions_m':[1.52,.71,.76]}
        valid={'entity_id':'master_vanity','role':'desk','binding_semantic_key':'vanity','dimensions_m':[.8,.5,.70]}
        other={'entity_id':'coffee_table','role':'coffee_table','dimensions_m':[.8,.5,.40]}
        report=binding.validate_bound_functional_dimensions({'entities':[low,valid,other]})
        self.assertFalse(report['passed'])
        self.assertEqual(report['failed_count'],1)
        self.assertEqual(report['checked_count'],2)
        self.assertEqual(report['slots'][0]['actual_height_m'],.47)
        self.assertEqual(report['slots'][0]['minimum_height_m'],binding.MINIMUM_DESK_HEIGHT_M)
        self.assertTrue(report['slots'][1]['passed'])
        self.assertTrue(binding.validate_bound_functional_dimensions([valid,other])['passed'])
        self.assertTrue(binding.validate_bound_functional_dimensions([other])['passed'])

    def test_lighting_modifiers_do_not_supply_furniture_semantics(self):
        lamp = {'asset_id':'manual_v16_84:table_lamp:polyhaven_desk_lamp_arm_01',
                'category':'table lamp desk lamp bedside lamp lighting'}
        for key in ('vanity','desk','side_table','dining_table','bed'):
            self.assertFalse(binding.semantic_match(key,lamp),key)
        self.assertTrue(binding.semantic_match('lamp',lamp))
        self.assertTrue(binding.semantic_match('vanity',{'category':'bedroom desk dressing table writing table'}))
        self.assertTrue(binding.semantic_match('side_table',{'category':'side table nightstand bedside table bedroom small table'}))
        self.assertTrue(binding.semantic_match('upper_cabinet',{'category':'Locomotion / KitchenRoom','display_name':'Kitchen TopCabinet'}))
        floor_lamp = {'asset_id':'artvip:Interactive_scene/diningroom/floor_lamp_010/model_floor_lamp_010', 'category':'floor lamp'}
        self.assertEqual(binding.classified_source_category(floor_lamp), 'lamp')
        self.assertTrue(binding.semantic_match('lamp', floor_lamp))

    def test_explicit_category_overrules_incidental_source_path_words(self):
        self.assertFalse(binding.semantic_match('book',{'category':'bookshelf','asset_id':'source:book/model_bookshelf'}))
        self.assertFalse(binding.semantic_match('desk',{'category':'office chair','display_name':'Desk Chair'}))
        self.assertFalse(binding.semantic_match('vanity',{'category':'bathroom vanity washbasin sink cabinet'}))

    def test_modern_armchair_is_admitted_only_as_an_armchair(self):
        candidate = {'asset_id':'polyhaven:modern_arm_chair_01', 'category':'modern_arm_chair',
                     'normalized_category':'chair', 'dimensions_m':[.72,.70,.86]}
        self.assertEqual(binding.classified_source_category(candidate), 'armchair')
        self.assertTrue(binding.semantic_match('armchair', candidate))
        self.assertFalse(binding.semantic_match('dining_chair', candidate))
        self.assertFalse(binding.semantic_match('armchair', {'category':'office chair', 'asset_id':'office_chair_01'}))

    def test_actual_binding_semantic_audit_retains_slot_evidence(self):
        lamp = {'category':'table lamp desk lamp bedside lamp lighting','asset_id':'lamp'}
        entities = [dict(lamp,entity_id='master_vanity',role='desk',binding_semantic_key='vanity'),
                    dict(lamp,entity_id='master_high_nightstand',role='side_table',binding_semantic_key='side_table'),
                    dict(lamp,entity_id='master_lamp',role='lamp',binding_semantic_key='lamp'),
                    {'entity_id':'counter_bowl','role':'vase','binding_semantic_key':'bowl','asset_id':'bowl','category':'bowl'}]
        report = binding.validate_bound_semantics(entities)
        self.assertFalse(report['passed'])
        self.assertEqual(report['failed_count'],2)
        self.assertEqual(len(report['slots']),4)
        self.assertEqual(report['slots'][0]['semantic_key'],'vanity')
        self.assertEqual(report['slots'][0]['classified_category'],'lamp')
        self.assertEqual(report['slots'][0]['evidence']['category'],lamp['category'])

    def test_current_probe_resolves_annotation_conflict_with_explicit_evidence(self):
        from annotation_overlay import dimension_consumption_report
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/'source.usd'
            source.write_bytes(b'geometry')
            digest = binding.sha256(source)
            transform = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
            candidate = {'asset_id':'sofa','category':'sofa','canonical_path':str(source),'dimensions_m':[1,1,1],'canonical_front_axis':'+Y','canonical_transform':transform,
                'annotation_overlay':{'source_proof':{'asset_sha256':digest,'runtime_sha256':digest}},
                'annotation_dimension_consumption':{'action':'reuse','comparable':True,'conflict':False,'annotated_dimensions_m':[1,1,1],'canonical_transform':transform,'geometry_pose':{'kind':'authored_default','frame':1}}}
            record = {'key':'measurement','canonical_path':str(source),'runtime_path':str(source),'asset_sha256':digest,'runtime_sha256':digest,'canonical_transform':transform,'passed':True,'dimensions_m':[2,1,1],'probe_implementation_sha256':'current','source_dependency_sha256':{str(source):digest},'source_frame_contract':{'canonical_front_axis':'+Y','units':None,'up_axis':None}}
            updated = binding.apply_geometry_probe([candidate],{'records':[record],'probe_implementation_sha256':'current'},'current')[0]
            compact = binding.apply_geometry_probe([candidate],{'lookup':{'measurement':record},
                'records':[{'key':'measurement','passed':True}],'records_are_summaries':True,
                'probe_implementation_sha256':'current'},'current')[0]
            self.assertEqual(compact,updated)
            self.assertTrue(binding.prepared_candidate(updated))
            self.assertEqual(updated['dimensions_m'],[2,1,1])
            receipt = updated['annotation_dimension_consumption']
            self.assertTrue(receipt['conflict'])
            self.assertEqual(receipt['resolution'],'probe_retained_annotation_excluded_from_final_fit')
            self.assertEqual(receipt['resolution_evidence']['validated_current_implementation_sha256'],'current')
            self.assertEqual(receipt['resolution_evidence']['source_dependency_sha256'],record['source_dependency_sha256'])
            report = dimension_consumption_report([updated],{})
            self.assertEqual(report['selected_conflict_count'],1)
            self.assertEqual(report['selected_direct_reuse_count'],0)
    def test_proposal_emits_full_probe_entities_with_bounded_alternatives(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline,output = root/'baseline',root/'output'
            baseline.mkdir()
            (root/'base').mkdir()
            (root/'base/importer.py').write_text('def import_entity(): pass\n')
            entity = {'entity_id':'sofa','role':'sofa','room_id':'living','dimensions_m':[1,1,1],'center_xy_m':[2,3],'base_z_m':0,'yaw_deg':0}
            manifest = {'scene_id':'scene','floor_plan':{'rooms':[]},'entities':[entity]}
            for name in ('composition_manifest.runtime.json','SceneManifest.v16.json'):
                (baseline/name).write_text(json.dumps(manifest))
            candidates = []
            for index in range(12):
                source = root/('sofa'+str(index)+'.usd')
                source.write_bytes(('source'+str(index)).encode())
                candidates.append({'asset_id':str(index),'category':'sofa','canonical_path':str(source),'dimensions_m':[2,1,1],'canonical_front_axis':'+Y'})
            with patch.object(binding,'load_candidates',return_value=(candidates,{})):
                report = binding.bind_scene(baseline,output,root,root,phase='propose',preparation_alternatives=2)
            requests = json.loads((output/'source_preparation_manifest.json').read_text())
            self.assertEqual(requests['required_source_count'],1)
            self.assertEqual(requests['alternative_count'],2)
            self.assertEqual(len(requests['entities']),3)
            self.assertFalse(report['final_binding_passed'])
            for item in requests['entities']:
                self.assertEqual(item['uniform_scale'],.5)
                self.assertEqual(item['canonical_transform'][0],.5)
                self.assertEqual(item['source_dimensions_m'],[2,1,1])
                self.assertEqual(item['asset_sha256'],binding.sha256(item['canonical_path']))
                self.assertEqual(item['runtime_sha256'],item['asset_sha256'])
                self.assertEqual(item['center_xy_m'],[2,3])
            with patch.object(binding,'load_candidates',return_value=(candidates,{})):
                binding.bind_scene(baseline,output,root,root,phase='propose')
            minimal=json.loads((output/'source_preparation_manifest.json').read_text())
            self.assertEqual(minimal['alternative_budget'],0)
            self.assertEqual(minimal['alternative_count'],0)
            self.assertEqual(len(minimal['entities']),1)
            with patch.object(binding,'load_candidates',return_value=(candidates,{})):
                binding.bind_scene(baseline,output,root,root,phase='propose',preparation_alternatives=2,preparation_alternative_roles=['bed'])
            targeted=json.loads((output/'source_preparation_manifest.json').read_text())
            self.assertEqual(targeted['alternative_roles'],['bed'])
            self.assertEqual(targeted['alternative_count'],0)
    def test_prepared_selected_slot_can_request_only_its_unprepared_alternative(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline, output = root/'baseline', root/'output'
            baseline.mkdir()
            (root/'base').mkdir()
            (root/'base/importer.py').write_text('def import_entity(): pass\n')
            entity = {'entity_id':'sofa','role':'sofa','room_id':'living','dimensions_m':[1,1,1],
                      'center_xy_m':[2,3],'base_z_m':0,'yaw_deg':0}
            manifest = {'scene_id':'scene','floor_plan':{'rooms':[]},'entities':[entity]}
            for name in ('composition_manifest.runtime.json','SceneManifest.v16.json'):
                (baseline/name).write_text(json.dumps(manifest))
            candidates = []
            for index in range(2):
                source = root/('sofa'+str(index)+'.usd')
                source.write_bytes(('source'+str(index)).encode())
                candidates.append({'asset_id':str(index),'category':'sofa','canonical_path':str(source),
                                   'dimensions_m':[2,1,1],'canonical_front_axis':'+Y'})
            with patch.object(binding,'load_candidates',return_value=(candidates,{})):
                first = binding.bind_scene(baseline,output,root,root,seed=7,phase='propose')
            chosen = next(item for item in candidates if item['asset_id'] == first['entities'][0]['asset_id'])
            chosen.update(source_geometry_probe_key='qualified',probe_implementation_sha256='current',
                          source_dependency_sha256={chosen['canonical_path']:binding.sha256(chosen['canonical_path'])},
                          prepared_source_frame_contract={'canonical_front_axis':'+Y','units':None,'up_axis':None},
                          provisional_geometry_dimensions=False)
            for budget,roles,expected in ((0,[],0),(1,['bed'],0),(1,['sofa'],1)):
                with patch.object(binding,'load_candidates',return_value=(candidates,{})), \
                     patch.object(binding,'apply_geometry_probe',side_effect=lambda items,*args:items):
                    binding.bind_scene(baseline,output,root,root,seed=7,phase='propose',
                                       preparation_alternatives=budget,preparation_alternative_roles=roles)
                request = json.loads((output/'source_preparation_manifest.json').read_text())
                self.assertEqual(request['required_source_count'],0)
                self.assertEqual(request['selected_prepared_count'],1)
                self.assertEqual(request['alternative_count'],expected)
                self.assertEqual(len(request['entities']),expected)
                for item in request['entities']:
                    self.assertNotEqual(item['asset_id'],chosen['asset_id'])
                    self.assertEqual(item['binding_semantic_key'],'sofa')

    def test_final_selection_requires_preparation_and_keeps_seeded_pool_diversity(self):
        entity = {'entity_id':'sofa','role':'sofa','dimensions_m':[2,1,1]}
        first = {'asset_id':'a','category':'sofa','canonical_path':_fixture_path('a.usd'),'dimensions_m':[2,1,1],'source_geometry_probe_key':'ka','probe_implementation_sha256':'current','source_dependency_sha256':{_fixture_path('a.usd'):'hash'},'prepared_source_frame_contract':{'canonical_front_axis':'+Y','units':None,'up_axis':None},'provisional_geometry_dimensions':False}
        second = dict(first,asset_id='b',canonical_path=_fixture_path('b.usd'),source_geometry_probe_key='kb')
        provisional = dict(first,asset_id='provisional',provisional_geometry_dimensions=True)
        choices = {binding.choose_candidate(entity,[first,second,provisional],seed=seed,require_prepared=True)[0]['asset_id'] for seed in range(30)}
        self.assertEqual(choices,{'a','b'})
        for change in ({'probe_rejected':'source material failed'},{'provisional_geometry_dimensions':True},{'source_dependency_sha256':{}},{'source_geometry_probe_key':None},{'canonical_front_axis':'+X'}):
            with self.assertRaises(binding.CandidateSelectionError):
                binding.choose_candidate(entity,[dict(first,**change)],require_prepared=True)

    def test_verified_counter_component_is_prepared_without_generic_probe_fields(self):
        provenance = {'wrapper_sha256':binding.COUNTER_COMPONENT_SHA256,
                      'original_geometry_preserved':True,
                      'original_material_bindings_preserved':True,
                      'source_aperture_measurement_evidence':{'source_sha256':binding.COUNTER_COMPONENT_SHA256}}
        candidate = {'asset_id':'verified:counter', 'asset_sha256':binding.COUNTER_COMPONENT_SHA256,
                     'runtime_sha256':binding.COUNTER_COMPONENT_SHA256,
                     'source_component_provenance':provenance}
        self.assertFalse(binding.prepared_candidate(candidate))
        prepared = dict(candidate, source_geometry_probe_key='counter-probe',
                        probe_implementation_sha256='current',
                        source_dependency_sha256={_fixture_path('counter.usda'):binding.COUNTER_COMPONENT_SHA256},
                        prepared_source_frame_contract={'canonical_front_axis':'+Y','units':None,'up_axis':None},
                        provisional_geometry_dimensions=False)
        self.assertTrue(binding.prepared_candidate(prepared))
        self.assertFalse(binding._verified_counter_component(dict(prepared, runtime_sha256='changed')))
        self.assertFalse(binding._verified_counter_component(dict(prepared, source_component_provenance=dict(provenance, wrapper_sha256='changed'))))

    def test_sink_counter_pair_rejects_prepared_unverified_cabinets(self):
        counter = {'entity_id':'kitchen_counter', 'role':'kitchen_counter', 'dimensions_m':[2.4,.62,.88],
                   'center_xy_m':[4.7,1.6], 'yaw_deg':90}
        sink = {'entity_id':'kitchen_sink', 'role':'sink', 'layout_slot_id':'kitchen_sink',
                'supported_by_entity_id':'kitchen_counter', 'center_xy_m':[4.8,1.1]}
        generic = {'asset_id':'artvip:Interactive_scene/kitchen/cupboard/model_cupboard',
                   'category':'kitchen counter', 'canonical_path':_fixture_path('ArtVIP/Interactive_scene/kitchen/cupboard/model_cupboard.usd'),
                   'dimensions_m':[2.2,.8,.8], 'source_geometry_probe_key':'generic',
                   'probe_implementation_sha256':'current', 'source_dependency_sha256':{_fixture_path('generic.usd'):'hash'},
                   'prepared_source_frame_contract':{'canonical_front_axis':'+Y','units':None,'up_axis':None},
                   'provisional_geometry_dimensions':False, 'source_support_plane_offset_m':.8}
        provenance = {'wrapper_sha256':binding.COUNTER_COMPONENT_SHA256,
                      'original_geometry_preserved':True,
                      'original_material_bindings_preserved':True,
                      'source_aperture_measurement_evidence':{'source_sha256':binding.COUNTER_COMPONENT_SHA256}}
        verified = {'asset_id':'verified:counter', 'category':'kitchen counter', 'canonical_path':_fixture_path('counter.usda'),
                    'asset_sha256':binding.COUNTER_COMPONENT_SHA256, 'runtime_sha256':binding.COUNTER_COMPONENT_SHA256,
                    'dimensions_m':[2.2042,.8,.799], 'canonical_front_axis':'+Y',
                    'source_support_plane_offset_m':.799, 'source_component_provenance':provenance,
                    'source_geometry_probe_key':'counter-probe', 'probe_implementation_sha256':'current',
                    'source_dependency_sha256':{_fixture_path('counter.usda'):binding.COUNTER_COMPONENT_SHA256},
                    'prepared_source_frame_contract':{'canonical_front_axis':'+Y','units':None,'up_axis':None},
                    'provisional_geometry_dimensions':False}
        chosen, _, _, rejected = binding.choose_candidate(counter, [generic, verified], seed=20261009,
                                                          scene_id='fullhome_asset_v16_004',
                                                          support_entities=[counter, sink], require_prepared=True)
        self.assertEqual(chosen['asset_id'], 'verified:counter')
        self.assertEqual(rejected[0]['reason'], 'sink_counter_pair_requires_verified_component')

    def test_true_supported_body_excess_and_correction_still_rejected(self):
        parent = {'entity_id':'table','role':'coffee_table','dimensions_m':[.36,.36,.42],'center_xy_m':[0,0],'yaw_deg':0}
        child = {'entity_id':'book','role':'book','supported_by_entity_id':'table','dimensions_m':[.5,.2,.05],'center_xy_m':[0,0],'yaw_deg':0}
        self.assertEqual(binding.supported_prop_fit_failure(parent,parent,[child])['support_reason'],'prop_body_larger_than_support_surface')
        child.update(dimensions_m=[.1,.1,.05],center_xy_m=[.3,0])
        self.assertGreater(binding.supported_prop_fit_failure(parent,parent,[child])['required_correction_m'],.10)

    def test_supported_lamp_preselection_uses_real_scaled_dimensions_and_yaw(self):
        table = {'entity_id':'nightstand','role':'side_table','dimensions_m':[.35,.35,.48],'center_xy_m':[0,0],'yaw_deg':90}
        lamp = {'entity_id':'bedside_lamp','role':'lamp','dimensions_m':[.25,.25,.5],
                'center_xy_m':[0,0],'yaw_deg':90,'supported_by_entity_id':'nightstand'}
        candidate = {'asset_id':'real:floor_lamp','category':'floor lamp','canonical_path':_fixture_path('lamp.usd'),
                     'dimensions_m':[.79302351,.176,1.38524890],'canonical_front_axis':'+Y'}
        choices,supports,report = binding.preselect_supported_props([table,lamp],[candidate],seed=20261023,scene_id='003')
        self.assertEqual(choices[lamp['entity_id']], binding.stable_identity(candidate))
        self.assertAlmostEqual(supports[1]['dimensions_m'][1], .05548385, places=6)
        self.assertEqual(supports[1]['yaw_deg'], binding.asset_yaw(90, '+Y'))
        self.assertEqual(report[0]['entity_id'], lamp['entity_id'])
        wall = dict(lamp,wall_anchor='N',layout_relation='wall-mounted')
        floor = {key:value for key,value in lamp.items() if key != 'supported_by_entity_id'}
        choices,_,report = binding.preselect_supported_props([table,wall,floor],[],seed=1,scene_id='003')
        self.assertEqual(choices,{})
        self.assertEqual(report,[])

    def test_supported_lamp_fit_rejects_oversize_and_excess_correction(self):
        table = {'entity_id':'nightstand','dimensions_m':[.35,.29361288,.46],'center_xy_m':[0,0],'yaw_deg':90}
        lamp = {'entity_id':'bedside_lamp','role':'lamp','dimensions_m':[.4,.3,.5],
                'center_xy_m':[0,0],'yaw_deg':90,'support_entity_id':'nightstand'}
        self.assertEqual(binding.supported_prop_fit_failure(table,table,[lamp])['support_reason'],'prop_body_larger_than_support_surface')
        with self.assertRaisesRegex(ValueError,'body exceeds parent surface'):
            binding.correct_demonstrated_surface_edges([table,lamp])
        lamp.update(dimensions_m=[.1,.1,.4],center_xy_m=[.3,0])
        self.assertGreater(binding.supported_prop_fit_failure(table,table,[lamp])['required_correction_m'],.10)
        with self.assertRaisesRegex(ValueError,'exceeds authorized 0.10m'):
            binding.correct_demonstrated_surface_edges([table,lamp])
        wall = dict(lamp,wall_anchor='N',layout_relation='wall_mounted')
        self.assertIsNone(binding.supported_prop_fit_failure(table,table,[wall]))
    def test_actual_small_coffee_tables_use_real_supported_book_dimensions(self):
        table = {'entity_id':'living__coffee_table__01__real_low_coffee_table','role':'coffee_table','dimensions_m':[.85,.52,.42],'center_xy_m':[6.812,9.076],'yaw_deg':0}
        book = {'entity_id':'living__book__01__coffee_book','role':'book','dimensions_m':[.28,.2,.05],'center_xy_m':[6.652,9.106],'yaw_deg':0,'supported_by_entity_id':table['entity_id']}
        candidates = [{'asset_id':'artvip:book_2','category':'book','canonical_path':_fixture_path('book.usd'),'dimensions_m':[.443052,.185,.26]}]
        for name in ('Interactive_scene/largelivingroom','Scenes/large_living_room'):
            candidates.append({'asset_id':f'artvip:{name}/smalltable/model_smalltable','category':'coffee table','canonical_path':_fixture_path(f'{name}/smalltable.usd'),'dimensions_m':[.522,.522,.6038]})
        choices,supports,_ = binding.preselect_supported_props([table,book],candidates,seed=20261009,scene_id='fullhome_asset_v16_000')
        self.assertAlmostEqual(supports[1]['dimensions_m'][0],.0852023,places=5)
        for candidate in candidates[1:]:
            self.assertEqual(binding.choose_candidate(table,[candidate],support_entities=supports)[0]['asset_id'],candidate['asset_id'])
        selected = binding.choose_candidate(book,candidates,seed=20261009,scene_id='fullhome_asset_v16_000',preferred_identity=choices[book['entity_id']])[0]
        self.assertEqual(selected['asset_id'],'artvip:book_2')

    def test_real_low_coffee_table_still_fails_height_with_detailed_rejections(self):
        entity = {'entity_id':'coffee','role':'coffee_table','dimensions_m':[.85,.52,.42]}
        candidate = {'asset_id':'tea008','category':'coffee table','canonical_path':_fixture_path('tea008.usd'),'dimensions_m':[.9548999965,.6653882265,.2208000124]}
        with self.assertRaises(binding.CandidateSelectionError) as caught:
            binding.choose_candidate(entity,[candidate])
        self.assertEqual(caught.exception.rejections[0]['reason'],'uniform_fit_functional_dimensions')
        self.assertAlmostEqual(caught.exception.rejections[0]['dimensions_m'][2],.1725549,places=6)

    def test_actual_counter_rejects_parent_that_loses_supported_bowl(self):
        parent = {'entity_id':'kitchen__cabinet__01__real_counter_run','role':'cabinet','layout_slot_id':'kitchen_counter','dimensions_m':[2.01,.62,.88],'center_xy_m':[2.862,13.404],'yaw_deg':180,'contract_yaw_deg':180,'wall_anchor':'N'}
        child = {'entity_id':'kitchen__vase__01__counter_decor','role':'vase','procedural_kind':'small_bowl','dimensions_m':[.2,.2,.42],'center_xy_m':[2.682,13.014],'yaw_deg':180,'supported_by_entity_id':parent['entity_id']}
        narrow = {'asset_id':'interioragent:kujiale_0033/Meshes/cabinet_0009','category':'kitchen cabinet','canonical_path':_fixture_path('cabinet.usd'),'dimensions_m':[.9880129338219443,.23896960551843072,.88],
                  'source_visual_footprint_polygon_xy_m':[[-.49400647,-.11948480],[.49400647,-.11948480],[.49400647,.11948480],[-.49400647,.11948480]]}
        full = dict(narrow,asset_id='full',canonical_path=_fixture_path('full.usd'),dimensions_m=[2.01,.78,.88],source_component_provenance={'verified':True},
                    source_visual_footprint_polygon_xy_m=[[-1.005,-.39],[1.005,-.39],[1.005,.39],[-1.005,.39]])
        chosen,_,_,rejected = binding.choose_candidate(parent,[narrow,full],support_entities=[child])
        self.assertEqual(chosen['asset_id'],'full')
        self.assertEqual(rejected[0]['reason'],'required_supported_prop_outside_parent_envelope')
        self.assertGreater(rejected[0]['required_correction_m'],.10)
        self.assertEqual(binding.semantic_key(child),'bowl')

    def test_retrieval_cache_excludes_selection_but_tracks_retrieval_dependencies(self):
        source = Path(binding.__file__).read_text()
        original = binding.retrieval_implementation_fingerprint(source)
        self.assertEqual(original,binding.retrieval_implementation_fingerprint(source.replace("'cross_bedroom_assignment_applied'","'changed_selection_report'")))
        self.assertNotEqual(original,binding.retrieval_implementation_fingerprint(source.replace("'registry/asset_index.sqlite3'","'registry/changed.sqlite3'")))
        self.assertNotEqual(original,binding.retrieval_implementation_fingerprint(source.replace("'upper cabinet', 'wall cabinet'","'upper cabinet', 'changed alias'")))

    def bedroom(self,room,width=1.5):
        return {'entity_id':room+'bed','room_id':room,'role':'bed','dimensions_m':[width,2,1]}

    def bed_candidate(self,aid,dims=(1.5,2,1),content=None):
        return {'asset_id':aid,'category':'bed','canonical_path':aid+'.glb','dimensions_m':list(dims),'asset_sha256':binding.hashlib.sha256((content or aid).encode()).hexdigest()}

    def test_cross_bedroom_assignment_reserves_constrained_content(self):
        rooms = [self.bedroom('master'),self.bedroom('guest',.75)]
        candidates = [self.bed_candidate('wide',(1.5,2,1)),self.bed_candidate('narrow',(.9,2,1))]
        planned,report = binding.plan_bedroom_diversity(rooms,candidates,seed=4,scene_id='scene')
        self.assertEqual(planned['guestbed'],binding.stable_identity(candidates[1]))
        self.assertEqual(planned['masterbed'],binding.stable_identity(candidates[0]))
        self.assertEqual(report['groups'][0]['distinct_assignment_count'],2)

    def test_vanity_and_desk_share_cross_bedroom_family_without_lowering_eligibility(self):
        rooms=[{'entity_id':'master_vanity','room_id':'master','role':'desk','dimensions_m':[1,.5,.8]},
               {'entity_id':'guest_desk','room_id':'guest','role':'desk','dimensions_m':[1,.5,.8]}]
        candidates=[{'asset_id':aid,'category':category,'canonical_path':aid+'.glb','asset_sha256':aid,'dimensions_m':[1,.5,.8]}
                    for aid,category in [('shared','desk dressing table'),('desk_only','writing table')]]
        orders={entity['entity_id']:{'weighted_order':[{'identity':binding.stable_identity(candidate)} for candidate in candidates]} for entity in rooms}
        planned,report=binding.plan_bedroom_diversity(rooms,candidates,seed=4,scene_id='scene',selection_orders=orders)
        self.assertEqual(planned['master_vanity'],binding.stable_identity(candidates[0]))
        self.assertEqual(planned['guest_desk'],binding.stable_identity(candidates[1]))
        self.assertEqual(report['groups'][0]['role'],'desk')
        self.assertEqual(report['groups'][0]['member_semantic_keys'],['desk','vanity'])
        self.assertFalse(report['groups'][0]['constraint_driven_reuse'])
        planned,report=binding.plan_bedroom_diversity(rooms,candidates[:1],seed=4,scene_id='scene')
        self.assertEqual(planned['master_vanity'],planned['guest_desk'])
        self.assertTrue(report['groups'][0]['constraint_driven_reuse'])
        self.assertEqual(report['groups'][0]['distinct_assignment_count'],1)

    def test_desk_family_rejects_uniformly_scaled_low_desktop_and_reports_shortage(self):
        entities=[{'entity_id':'master_vanity','room_id':'master','role':'desk','dimensions_m':[.95,.5,.8]},
                  {'entity_id':'guest_desk','room_id':'guest','role':'desk','dimensions_m':[.95,.5,.8]}]
        candidates=[{'asset_id':aid,'category':'desk dressing table writing table','canonical_path':aid+'.usd',
                     'asset_sha256':binding.hashlib.sha256(aid.encode()).hexdigest(),'dimensions_m':dims}
                    for aid,dims in [('idanas',[1.52401,.70557,.75518]),('nordkisa',[.763922,.473917,.792432])]]
        for entity in entities:
            rejected=[]
            with self.assertRaises(binding.CandidateSelectionError) as failure:
                binding.choose_candidate(entity,candidates[:1])
            rejected=failure.exception.rejections
            self.assertEqual(rejected[0]['reason'],'uniform_fit_functional_dimensions')
            self.assertAlmostEqual(rejected[0]['dimensions_m'][2],.4707419899,places=5)
            self.assertEqual(rejected[0]['minimum_height_m'],.60)
            chosen,scale,dims,_=binding.choose_candidate(entity,candidates[1:])
            self.assertEqual(chosen['asset_id'],'nordkisa')
            self.assertGreaterEqual(dims[2],.60)
        plan,report=binding.plan_bedroom_diversity(entities,candidates,seed=4,scene_id='scene')
        self.assertEqual(plan['master_vanity'],plan['guest_desk'])
        self.assertTrue(report['groups'][0]['constraint_driven_reuse'])
        self.assertEqual(report['groups'][0]['eligible_content_count'],1)

    def test_cross_bedroom_aliases_and_unavoidable_shortage(self):
        rooms = [self.bedroom('master'),self.bedroom('guest')]
        candidates = [self.bed_candidate('alias_a',content='same'),self.bed_candidate('alias_b',content='same')]
        planned,report = binding.plan_bedroom_diversity(rooms,candidates,seed=4,scene_id='scene')
        self.assertEqual(len(planned),2)
        self.assertEqual(report['groups'][0]['distinct_assignment_count'],1)
        self.assertTrue(report['groups'][0]['constraint_driven_reuse'])
        self.assertEqual(report['groups'][0]['eligible_content_count'],1)

    def test_cross_bedroom_replay_and_matching_room_suites(self):
        rooms = [self.bedroom('master'),self.bedroom('guest')]
        candidates = [self.bed_candidate('a'),self.bed_candidate('b')]
        first,report = binding.plan_bedroom_diversity(rooms,candidates,seed=4,scene_id='scene')
        second,_ = binding.plan_bedroom_diversity(rooms,list(reversed(candidates)),seed=4,scene_id='scene')
        self.assertEqual(first,second)
        paired = dict(rooms[0],entity_id='masterbed_pair')
        plan,_ = binding.plan_bedroom_diversity([*rooms,paired],candidates,seed=4,scene_id='scene')
        self.assertEqual(plan['masterbed'],plan['masterbed_pair'])
        chairs = [{'entity_id':'dining1','room_id':'dining','role':'dining_chair','dimensions_m':[.5,.5,1]}]
        self.assertEqual(binding.plan_bedroom_diversity(chairs,[],seed=4,scene_id='scene')[0],{})

    def test_source_content_cache_reuses_verified_revision_and_rehashes_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'bed.glb'
            path.write_bytes(b'content_a')
            candidate = {'canonical_path':str(path)}
            cache = {}
            first,basis = binding.source_content_identity(candidate,cache)
            self.assertEqual(basis,'source_content_sha256')
            with patch.object(binding,'sha256',side_effect=AssertionError('unexpected source read')):
                self.assertEqual(binding.source_content_identity(candidate,cache)[0],first)
            path.write_bytes(b'content_b')
            advance_mtime(path)
            self.assertNotEqual(binding.source_content_identity(candidate,cache)[0],first)

    def test_md5_metadata_aliases_collapse_to_current_source_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'desk.usd'
            path.write_bytes(b'actual_source')
            cache={}
            identities=[binding.source_content_identity({'canonical_path':str(path),'asset_sha256':digest},cache)
                        for digest in ('md5:'+'a'*32,'md5:'+'b'*32)]
            self.assertEqual(identities[0],identities[1])
            self.assertEqual(identities[0],('source_sha256:'+binding.sha256(path),'source_content_sha256'))

    def test_verified_dependency_sha256_precedes_raw_metadata_and_valid_hashes_preserve_content(self):
        canonical='source.usd'
        digest_a=binding.hashlib.sha256(b'a').hexdigest()
        digest_b=binding.hashlib.sha256(b'b').hexdigest()
        identity=binding.source_content_identity({'canonical_path':canonical,'asset_sha256':digest_b,
                                                  'source_dependency_sha256':{canonical:digest_a}})[0]
        self.assertEqual(identity,'source_sha256:'+digest_a)
        first=binding.source_content_identity({'canonical_path':'alias_a','asset_sha256':digest_a})[0]
        alias=binding.source_content_identity({'canonical_path':'alias_b','asset_sha256':digest_a})[0]
        different=binding.source_content_identity({'canonical_path':'other','asset_sha256':digest_b})[0]
        self.assertEqual(first,alias)
        self.assertNotEqual(first,different)

    def test_diversity_hashes_bounded_prefix_and_expands_when_aliases_require_it(self):
        rooms = [self.bedroom('master'),self.bedroom('guest')]
        candidates = [self.bed_candidate(str(i)) for i in range(100)]
        with patch.object(binding,'source_content_identity',wraps=binding.source_content_identity) as identify:
            _,report = binding.plan_bedroom_diversity(rooms,candidates,seed=4,scene_id='scene')
            self.assertLessEqual(identify.call_count,8)
        self.assertEqual(report['groups'][0]['verified_pool_scope'],'quality_weighted_prefix')
        aliases = [self.bed_candidate('alias'+str(i),content='same') for i in range(5)]
        aliases.append(self.bed_candidate('different'))
        orders = {entity['entity_id']:{'weighted_order':[{'identity':binding.stable_identity(candidate)} for candidate in aliases]} for entity in rooms}
        planned,report = binding.plan_bedroom_diversity(rooms,aliases,seed=4,scene_id='scene',selection_orders=orders)
        self.assertEqual(report['groups'][0]['distinct_assignment_count'],2)
        self.assertIn(binding.stable_identity(aliases[-1]),planned.values())

    def test_semantic_aliases(self):
        self.assertEqual(binding.semantic_key({'role': 'cup', 'procedural_kind': 'dining_plate'}), 'plate')
        self.assertEqual(binding.semantic_key({'role': 'cup', 'procedural_kind': 'bath_counter_bottle'}), 'bottle')
        self.assertEqual(binding.semantic_key({'role': 'vase', 'procedural_kind': 'small_bowl'}), 'bowl')
        self.assertFalse(binding.semantic_match('upper_cabinet', {'category': 'floor kitchen cabinet'}))
        self.assertTrue(binding.semantic_match('upper_cabinet', {'category': 'kitchen wall upper cabinet'}))

    def test_missing_candidate_fails(self):
        with self.assertRaisesRegex(ValueError, 'no real candidate'):
            binding.choose_candidate({'entity_id': 'plate1', 'role': 'cup', 'procedural_kind': 'dining_plate', 'dimensions_m': [.2,.2,.02]}, [])

    def test_front_axis(self):
        self.assertEqual(binding.asset_yaw(0, '+X'), 90)
        self.assertEqual(binding.asset_yaw(90, '+Y'), 90)

    def test_fit_uses_semantic_front_frame(self):
        candidate = {'asset_id':'chair', 'category':'chair', 'canonical_path':'chair.glb', 'dimensions_m':[.5,1,1], 'canonical_front_axis':'+X'}
        _, scale, dims, _ = binding.choose_candidate({'entity_id':'chair1', 'role':'dining_chair', 'dimensions_m':[1,.5,1]}, [candidate])
        self.assertEqual(scale, 1)
        self.assertEqual(dims, [.5,1,1])

    def test_uniform_fit_does_not_stretch(self):
        scale, dims = binding.uniform_fit([2,1,1], [1,1,1])
        self.assertEqual(scale, .5)
        self.assertEqual(dims, [1,.5,.5])

    def test_support_propagation_keeps_gap(self):
        original = [{'entity_id':'table','base_z_m':0,'dimensions_m':[1,1,.8]}, {'entity_id':'cup','supported_by_entity_id':'table','base_z_m':.83,'dimensions_m':[.1,.1,.1],'support_relation':'on_surface'}]
        bound = [dict(original[0], dimensions_m=[1,1,.6]), dict(original[1])]
        binding.propagate_support_heights(original, bound)
        self.assertAlmostEqual(bound[1]['base_z_m'], .63)

    def test_counter_accessory_bbox_does_not_raise_worktop_children(self):
        original = [{'entity_id':'counter','base_z_m':0,'dimensions_m':[2,.6,.88]}, {'entity_id':'bowl','supported_by_entity_id':'counter','base_z_m':.89,'dimensions_m':[.2,.2,.1]}]
        bound = [dict(original[0], dimensions_m=[2,.6,.86748], support_plane_offset_m=.61922), dict(original[1])]
        binding.propagate_support_heights(original, bound)
        self.assertAlmostEqual(bound[1]['base_z_m'], .62922)
        self.assertEqual(bound[0]['dimensions_m'][2], .86748)
        self.assertAlmostEqual(bound[1]['parent_support_plane_offset_m'], .61922)

    def test_counter_rejects_low_functional_plane_despite_tall_accessory(self):
        entity = {'entity_id':'kitchen_counter','role':'kitchen_counter','dimensions_m':[2,.6,.88]}
        candidate = {'asset_id':'real:counter','category':'kitchen counter','canonical_path':_fixture_path('source.usd'),'dimensions_m':[2,.6,.88],'source_support_plane_offset_m':.62}
        with self.assertRaisesRegex(ValueError,'no real candidate'):
            binding.choose_candidate(entity,[candidate])

    def test_verified_plain_counter_uses_authorized_functional_envelope(self):
        entity = {'entity_id':'kitchen_counter','role':'kitchen_counter','dimensions_m':[1.74,.62,.88]}
        candidate = {'asset_id':'verified:counter','category':'kitchen counter','canonical_path':_fixture_path('wrapper.usda'),'dimensions_m':[2.2042,.8,.799],'source_component_provenance':{'kept_prim_paths':[_fixture_path('cabinet')]}, 'source_support_plane_offset_m':.799}
        _,scale,dims,_ = binding.choose_candidate(entity,[candidate])
        self.assertGreaterEqual(.799 * scale, .75)
        self.assertLessEqual(dims[0],2.14)
        self.assertLessEqual(dims[1],.78)

    def test_tableware_verified_derivative_is_eligible_without_pinning(self):
        entity = {'entity_id':'counter_bowl','role':'bowl','dimensions_m':[.1,.1,.1]}
        native = {'asset_id':'native:bowl','category':'bowl','canonical_path':_fixture_path('native.usd'),'dimensions_m':[.1,.1,.1]}
        faithful = dict(native,asset_id='gso:original',dimensions_m=[.2,.2,.1],source_derivation_provenance={'original_material_parameters_preserved':True})
        choices = {binding.choose_candidate(entity,[native,faithful],seed=seed)[0]['asset_id'] for seed in range(50)}
        self.assertEqual(choices,{'native:bowl','gso:original'})

    def test_sink_source_path_does_not_pin_selection(self):
        entity = {'entity_id':'kitchen_sink','role':'kitchen_sink','dimensions_m':[.72,.45,.5]}
        variant = {'asset_id':'a:variant','category':'kitchen sink','canonical_path':_fixture_path('Manipulation/Sink054/Sink054.usd'),'dimensions_m':[.72,.45,.5]}
        native = dict(variant,asset_id='z:verified',canonical_path=_fixture_path('Locomotion/KitchenRoom/Sink054/Sink054.usd'))
        choices = {binding.choose_candidate(entity,[variant,native],seed=seed)[0]['asset_id'] for seed in range(20)}
        self.assertEqual(choices,{'a:variant','z:verified'})

    def test_inset_sink_height_does_not_use_full_placeholder_height(self):
        entity={'entity_id':'kitchen_sink','role':'kitchen_sink','dimensions_m':[.48,.42,.82]}
        candidate={'asset_id':'real:sink','category':'kitchen sink','canonical_path':_fixture_path('Locomotion/KitchenRoom/Sink054/Sink054.usd'),'dimensions_m':[.874479,.537734,.586889]}
        _,_,dims,_=binding.choose_candidate(entity,[candidate])
        self.assertAlmostEqual(dims[0],.48)
        self.assertGreater(dims[2],.12)

    def test_counter_reflection_is_hash_bound_and_preserves_front(self):
        counter={'entity_id':'counter','role':'kitchen_counter','center_xy_m':[4.759,1.664],'dimensions_m':[2.4,.62,.88],'yaw_deg':90}
        sink={'entity_id':'sink','role':'sink','layout_slot_id':'kitchen_sink','supported_by_entity_id':'counter','center_xy_m':[4.839,1.04]}
        candidate={'asset_id':'verified:counter','canonical_path':_fixture_path('wrapper.usda'),'canonical_front_axis':'+Y','dimensions_m':[2.2042,.8,.799],'source_component_provenance':{'wrapper_sha256':binding.COUNTER_COMPONENT_SHA256,'source_aperture_center_xy_m':[.764,.065]}}
        with patch.object(binding,'sha256',return_value=binding.COUNTER_COMPONENT_SHA256):
            result=binding.prepare_counter_geometry_variants([candidate],[counter,sink])[0]
            self.assertEqual(result['canonical_transform'][0],-1)
            self.assertEqual(result['canonical_front_axis'],'+Y')
            self.assertLessEqual(result['source_geometry_variant']['predicted_aperture_correction_m'],.4)
            native_sink=dict(sink,center_xy_m=[4.839,2.409])
            native=binding.prepare_counter_geometry_variants([candidate],[counter,native_sink])[0]
            self.assertEqual(native['canonical_transform'][0],1)
        with patch.object(binding,'sha256',return_value='other'):
            self.assertNotIn('source_geometry_variant',binding.prepare_counter_geometry_variants([candidate],[counter,sink])[0])

    def test_demonstrated_counter_vase_fits_rotated_parent_edge(self):
        counter={'entity_id':'counter','center_xy_m':[4.759,1.664],'dimensions_m':[2.149,.78,.779],'yaw_deg':90}
        vase={'entity_id':'kitchen__vase__01__counter_decor','center_xy_m':[4.449,1.844],'dimensions_m':[.253918,.253918,.55],'yaw_deg':90,'supported_by_entity_id':'counter'}
        binding.correct_demonstrated_surface_edges([counter,vase])
        self.assertAlmostEqual(vase['center_xy_m'][0],4.369+.253918/2+.005)
        self.assertEqual(vase['yaw_deg'],90)
        self.assertEqual(vase['supported_by_entity_id'],'counter')

    def test_supported_lamp_uses_measured_edge_fit_and_preserves_wall_mount_exemption(self):
        parent = {'entity_id':'master__side_table__01__real_low_nightstand','center_xy_m':[3.34319356,9.902],
                  'dimensions_m':[.35,.29361288,.45926283],'yaw_deg':90}
        lamp = {'entity_id':'master__lamp__01__real_bedside_lamp1','role':'lamp','center_xy_m':[3.19,9.902],
                'dimensions_m':[.25,.05548385,.43669856],'yaw_deg':90,
                'supported_by_entity_id':parent['entity_id']}
        self.assertIsNone(binding.supported_prop_fit_failure(parent, parent, [lamp]))
        binding.correct_demonstrated_surface_edges([parent, lamp])
        self.assertAlmostEqual(lamp['center_xy_m'][0], 3.22912905, places=6)
        self.assertAlmostEqual(lamp['center_xy_m'][1], 9.902, places=6)
        self.assertLessEqual(math.dist([3.19,9.902], lamp['center_xy_m']), .10)
        self.assertEqual(lamp['supported_prop_fit_correction']['reason'], 'actual_supported_prop_body_outside_measured_parent_edge_5mm_margin')

        wall_lamp = dict(lamp, center_xy_m=[3.19,9.902], wall_anchor='N', layout_relation='wall_mounted')
        binding.correct_demonstrated_surface_edges([parent, wall_lamp])
        self.assertEqual(wall_lamp['center_xy_m'], [3.19,9.902])

    def test_current_probe_pass_keeps_verified_identity_preference(self):
        entity = {'entity_id':'bath_mirror','role':'mirror','dimensions_m':[.7,.06,.95]}
        unknown = {'asset_id':'a:unknown','category':'mirror','canonical_path':_fixture_path('unknown.usd'),'dimensions_m':[.7,.06,.95]}
        verified = dict(unknown,asset_id='z:verified',dimensions_m=[.7,.06,.7],source_geometry_probe_key='current')
        self.assertEqual(binding.choose_candidate(entity,[unknown,verified])[0]['asset_id'],'z:verified')

    def test_integrated_counter_bundle_never_replaces_verified_plain_component(self):
        entity = {'entity_id':'kitchen_counter','role':'kitchen_counter','dimensions_m':[1.74,.62,.88]}
        bundle = {'asset_id':'old:bundle','category':'kitchen counter','canonical_path':_fixture_path('ArtVIP/Scenes/kitchen/cupboard/model_cupboard.usd'),'dimensions_m':[2.204,.8,1.119],'provisional_previous_pass':True}
        plain = dict(bundle,asset_id='verified:plain',canonical_path=_fixture_path('isolated/counter.usda'),dimensions_m=[2.204,.8,.799],source_component_provenance={'kept_prim_paths':[_fixture_path('cabinet')]})
        chosen,_,_,rejections = binding.choose_candidate(entity,[bundle,plain])
        self.assertEqual(chosen['asset_id'],'verified:plain')
        self.assertIn('integrated_sink_faucet_bundle_requires_verified_cabinet_component', [x['reason'] for x in rejections])

    def test_verified_coffee_table_local_fit_preserves_topology_and_separates_props(self):
        table={'entity_id':'renamed_coffee_surface','role':'coffee_table','center_xy_m':[6.812,9.076],'dimensions_m':[.3631,.3631,.42]}
        book={'entity_id':'renamed_book','role':'book','center_xy_m':[6.652,9.106],'dimensions_m':[.131193,.113849,.05],'supported_by_entity_id':table['entity_id']}
        vase={'entity_id':'renamed_vase','role':'vase','center_xy_m':[6.832,9.216],'dimensions_m':[.193901,.193901,.42],'supported_by_entity_id':table['entity_id']}
        binding.correct_verified_tabletop_fit([table,book,vase])
        self.assertAlmostEqual(book['center_xy_m'][0],6.63045+.131193/2+.005)
        self.assertAlmostEqual(vase['center_xy_m'][0],book['center_xy_m'][0]+.131193/2+.193901/2+.005)
        self.assertAlmostEqual(vase['center_xy_m'][1],9.076+.3631/2-.193901/2-.005)
        self.assertLess(book['center_xy_m'][0]+book['dimensions_m'][0]/2,vase['center_xy_m'][0]-vase['dimensions_m'][0]/2)
        self.assertEqual(book['supported_by_entity_id'],table['entity_id'])

    def test_real_cooktop_contacts_counter_surface(self):
        original = [{'entity_id':'counter','base_z_m':0,'dimensions_m':[1,1,.88]}, {'entity_id':'cooktop','role':'oven','layout_slot_id':'kitchen_cooktop','supported_by_entity_id':'counter','base_z_m':.93,'dimensions_m':[.5,.5,.78]}]
        bound = [dict(original[0], dimensions_m=[1,1,.86]), dict(original[1], dimensions_m=[.5,.5,.03])]
        binding.propagate_support_heights(original, bound)
        self.assertAlmostEqual(bound[1]['base_z_m'], .86)

    def test_wall_fit_preserves_wall_edge(self):
        old = {'center_xy_m':[2,2], 'dimensions_m':[1,.6,1], 'yaw_deg':0, 'wall_anchor':'E'}
        new = dict(old, dimensions_m=[.8,.6,1])
        binding.correct_wall_fit(old, new)
        self.assertAlmostEqual(new['center_xy_m'][0], 2.1)

    def test_mirror_uses_room_wall_after_proxy_frame_correction(self):
        old = {'entity_id':'mirror','role':'mirror','room_id':'bath','center_xy_m':[6.01,12],'dimensions_m':[.06,.7,.95], 'yaw_deg':90, 'wall_anchor':'E'}
        new = dict(old, dimensions_m=[.66,.053,.95])
        plan = {'wall_thickness_m':.2,'rooms':[{'room_id':'bath','bounds_m':[4,11,6.54,14]}]}
        binding.correct_wall_fit(old, new, plan)
        self.assertAlmostEqual(new['center_xy_m'][0], 6.4135)

    def test_tv_stand_depth_cannot_collapse_screen(self):
        candidate = {'asset_id':'tv', 'category':'television', 'canonical_path':'tv.usd', 'dimensions_m':[1.48,.274,.89], 'canonical_front_axis':'+Y'}
        with self.assertRaisesRegex(ValueError, 'no real candidate'):
            binding.choose_candidate({'entity_id':'tv1','role':'television','dimensions_m':[1.15,.08,.68]}, [candidate])

    def test_kitchen_sink_rejects_bathroom_vanity(self):
        self.assertEqual(binding.semantic_key({'role':'sink','layout_slot_id':'kitchen_sink'}), 'kitchen_sink')
        self.assertFalse(binding.semantic_match('kitchen_sink', {'category':'bathroom sink cabinet'}))

    def test_substrings_do_not_define_object_roles(self):
        self.assertFalse(binding.semantic_match('book', {'category':'bookcase'}))
        self.assertFalse(binding.semantic_match('plate', {'category':'gold plated lamp'}))
        self.assertFalse(binding.semantic_match('bed', {'category':'bedroom wardrobe'}))
        self.assertFalse(binding.semantic_match('book', {'normalized_category':'sofa', 'category':'sofa', 'tags':['book']}))
        self.assertFalse(binding.semantic_match('dining_chair', {'category':'bar chair', 'asset_id':'model_barchair'}))

    def test_probe_matches_source_transform_and_hash(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'source.usd'
            source.write_bytes(b'geometry')
            transform = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
            candidate = {'asset_id':'a','canonical_path':str(source),'dimensions_m':[1,1,1],'canonical_transform':transform}
            probe = {'canonical_path':str(source), 'runtime_path':str(source), 'asset_sha256':binding.sha256(source), 'runtime_sha256':binding.sha256(source), 'canonical_transform':transform, 'passed':True, 'dimensions_m':[2,1,1]}
            probe['probe_implementation_sha256'] = 'current'
            probe['source_dependency_sha256'] = {str(source):binding.sha256(source)}
            report = {'records':[probe], 'probe_implementation_sha256':'current'}
            updated = binding.apply_geometry_probe([candidate], report, 'current')
            self.assertEqual(updated[0]['dimensions_m'], [2,1,1])
            recovered = binding.apply_geometry_probe([dict(candidate, probe_rejected='old unsupported shader')], report, 'current')
            self.assertNotIn('probe_rejected', recovered[0])
            probe['asset_sha256'] = 'wrong'
            self.assertEqual(binding.apply_geometry_probe([candidate], report, 'current')[0]['dimensions_m'], [1,1,1])
            probe['asset_sha256'] = binding.sha256(source)
            stale = dict(candidate, probe_rejected='stale rejection', source_geometry_probe_key='old', provisional_geometry_dimensions=False)
            for report_signature, record_signature in [('old','current'), ('current','old'), (None,None)]:
                report['probe_implementation_sha256'] = report_signature
                probe['probe_implementation_sha256'] = record_signature
                result = binding.apply_geometry_probe([stale], report, 'current')[0]
                self.assertNotIn('probe_rejected', result)
                self.assertNotIn('source_geometry_probe_key', result)
                self.assertTrue(result['provisional_geometry_dimensions'])
                self.assertEqual(result['dimensions_m'], [2,1,1])
                self.assertTrue(result['provisional_previous_pass'])

    def test_referenced_layer_change_invalidates_success_and_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            source, layer = Path(folder) / 'source.usd', Path(folder) / 'geometry.usda'
            source.write_bytes(b'references geometry.usda')
            layer.write_bytes(b'original geometry')
            candidate = {'canonical_path':str(source), 'dimensions_m':[1,1,1]}
            transform = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
            record = {'canonical_path':str(source), 'runtime_path':str(source), 'asset_sha256':binding.sha256(source), 'runtime_sha256':binding.sha256(source), 'canonical_transform':transform, 'passed':True, 'dimensions_m':[2,1,1], 'probe_implementation_sha256':'current', 'source_dependency_sha256':{str(source):binding.sha256(source),str(layer):binding.sha256(layer)}}
            report = {'records':[record], 'probe_implementation_sha256':'current'}
            current = binding.apply_geometry_probe([candidate], report, 'current')[0]
            self.assertEqual(current['source_dependency_sha256'], record['source_dependency_sha256'])
            layer.write_bytes(b'changed referenced geometry')
            for passed in (True, False):
                record['passed'] = passed
                stale = binding.apply_geometry_probe([candidate], report, 'current')[0]
                self.assertTrue(stale['provisional_geometry_dimensions'])
                self.assertNotIn('probe_rejected', stale)
                self.assertNotIn('source_dependency_sha256', stale)
                self.assertEqual(stale['dimensions_m'], [1,1,1])
            record['source_dependency_sha256'] = {}
            self.assertTrue(binding.apply_geometry_probe([candidate], report, 'current')[0]['provisional_geometry_dimensions'])

    def test_verified_source_front_override(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'bed.usd'
            source.write_bytes(b'bed')
            candidate = {'canonical_path':str(source), 'canonical_front_axis':'+Y'}
            transform = [1,0,0,0,0,0,-1,0,0,1,0,0,0,0,0,1]
            record = {'canonical_path':str(source), 'asset_sha256':binding.sha256(source), 'physical_front_axis':'-Y', 'headboard_axis':'+Y', 'canonical_transform':transform, 'evidence':'frontal_source_preview_sha256:123'}
            result = binding.apply_orientation_overrides([candidate], {'records':[record]})
            self.assertEqual(result[0]['canonical_front_axis'], '-Y')
            self.assertEqual(result[0]['source_headboard_axis'], '+Y')
            self.assertEqual(result[0]['canonical_transform'], transform)

    def test_bed_width_fit_cannot_shorten_sleeping_length(self):
        candidate = {'asset_id':'bed','category':'bed','canonical_path':'bed.usd','dimensions_m':[2.2,2.1,1.0], 'canonical_front_axis':'+Y'}
        with self.assertRaisesRegex(ValueError, 'no real candidate'):
            binding.choose_candidate({'entity_id':'singlebed','role':'bed','dimensions_m':[.95,1.8,.6]}, [candidate])

    def test_glb_safety_reads_structured_extensions(self):
        import struct
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'source.glb'
            payload = json.dumps({'asset':{'version':'2.0'},'extensionsRequired':['KHR_texture_basisu']}).encode()
            payload += b' ' * ((-len(payload)) % 4)
            path.write_bytes(struct.pack('<III',0x46546c67,2,20+len(payload)) + struct.pack('<II',len(payload),0x4e4f534a) + payload)
            self.assertFalse(binding.glb_source_metadata(path)['blender_safe'])

    def test_glb_bounds_include_node_scale_and_rotation(self):
        import struct
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'source.glb'
            data = {'asset':{'version':'2.0'}, 'nodes':[{'mesh':0,'scale':[2,2,2],'rotation':[2**-.5,0,0,2**-.5]}], 'meshes':[{'primitives':[{'attributes':{'POSITION':0}}]}], 'accessors':[{'min':[0,0,0],'max':[2,3,4]}]}
            payload = json.dumps(data).encode()
            payload += b' ' * ((-len(payload)) % 4)
            path.write_bytes(struct.pack('<III',0x46546c67,2,20+len(payload)) + struct.pack('<II',len(payload),0x4e4f534a) + payload)
            dims = binding.glb_source_metadata(path)['scene_dimensions_raw_m']
            for actual, expected in zip(dims, [4,8,6]):
                self.assertAlmostEqual(actual, expected)

    def test_unknown_runtime_material_fidelity_is_ineligible(self):
        candidate = {'asset_id':'sofa','category':'sofa','canonical_path':'sofa.glb','dimensions_m':[1,1,1], 'runtime_material_fidelity_unverified':True}
        with self.assertRaisesRegex(ValueError, 'no real candidate'):
            binding.choose_candidate({'entity_id':'sofa','role':'sofa','dimensions_m':[1,1,1]}, [candidate])

    def test_explicit_source_candidates_reject_changed_derivative(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            derived, archive, texture = root/'source.glb', root/'source.zip', root/'texture.png'
            derived.write_bytes(b'derivative')
            archive.write_bytes(b'original archive')
            texture.write_bytes(b'original texture')
            import hashlib
            archive_md5 = hashlib.md5(archive.read_bytes()).hexdigest()
            provenance = {'source_archive_path':str(archive), 'source_archive_sha256':binding.sha256(archive), 'source_archive_md5':archive_md5, 'registered_source_file':{'md5':archive_md5}, 'registered_archive_match':True, 'original_material_parameters_preserved':True, 'source_files_sha256':{str(texture):binding.sha256(texture)}, 'glb_embedded_image_sha256':[binding.sha256(texture)]}
            candidate = {'asset_id':'gso:source','canonical_path':str(derived),'runtime_path':str(derived),'asset_sha256':binding.sha256(derived),'runtime_sha256':binding.sha256(derived),'source_derivation_provenance':provenance}
            path = root/'sources.json'
            path.write_text(json.dumps([candidate]))
            self.assertEqual(len(binding.load_explicit_source_candidates(path)), 1)
            derived.write_bytes(b'changed derivative')
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                binding.load_explicit_source_candidates(path)

    def test_component_wrapper_preserves_hash_verified_source_provenance(self):
        with tempfile.TemporaryDirectory() as folder:
            source, wrapper, path = [Path(folder) / name for name in ('original.usd','wrapper.usda','candidates.json')]
            source.write_bytes(b'original geometry materials')
            wrapper.write_bytes(b'reference original deactivate sink')
            provenance = {'source_files_sha256':{str(source):binding.sha256(source)}, 'kept_prim_paths':['/Root/cabinet'], 'excluded_prim_paths':['/Root/sink'], 'original_geometry_preserved':True, 'original_material_bindings_preserved':True, 'wrapper_sha256':binding.sha256(wrapper)}
            candidate = {'asset_id':'verified:counter','canonical_path':str(wrapper),'runtime_path':str(wrapper),'asset_sha256':binding.sha256(wrapper),'runtime_sha256':binding.sha256(wrapper),'source_component_provenance':provenance}
            path.write_text(json.dumps([candidate]))
            self.assertEqual(binding.load_explicit_source_candidates(path)[0]['source_component_provenance'], provenance)
            source.write_bytes(b'changed referenced material')
            advance_mtime(source)
            with self.assertRaisesRegex(ValueError, 'component source'):
                binding.load_explicit_source_candidates(path)

    def test_binding_writes_real_manifest_without_mutating_baseline(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            baseline, output = root/'baseline', root/'output'
            baseline.mkdir()
            (root/'base').mkdir()
            (root/'base/importer.py').write_text('def import_entity(): pass\n')
            source = root/'sofa.glb'
            source.write_bytes(b'test source fingerprint')
            entity = {'entity_id':'sofa1','room_id':'living','role':'sofa','asset_id':'procedural:sofa','procedural_kind':'sofa','dimensions_m':[1,1,1],'center_xy_m':[2,3],'base_z_m':0,'yaw_deg':0}
            manifest = {'scene_id':'test', 'floor_plan':{'rooms':[]}, 'entities':[entity]}
            for name in ('composition_manifest.runtime.json','SceneManifest.v16.json'):
                (baseline/name).write_text(json.dumps(manifest))
            before = (baseline/'composition_manifest.runtime.json').read_bytes()
            candidate = {'asset_id':'real:sofa','category':'sofa','source':'library','canonical_path':str(source),'dimensions_m':[2,1,1],'canonical_front_axis':'+Y'}
            with patch.object(binding, 'load_candidates', return_value=([candidate], {})):
                report = binding.bind_scene(baseline, output, root, root,phase='propose')
            bound = json.loads((output/'composition_manifest.runtime.json').read_text())['entities'][0]
            self.assertEqual(bound['entity_id'], 'sofa1')
            self.assertEqual(bound['center_xy_m'], [2,3])
            self.assertEqual(bound['dimensions_m'], [1,.5,.5])
            self.assertEqual(bound['asset_sha256'], binding.sha256(source))
            self.assertFalse(any('procedural' in k for k in bound))
            self.assertEqual(report['required_real_asset_coverage'], 0)
            self.assertFalse(report['final_binding_passed'])
            preparation = json.loads((output/'source_preparation_manifest.json').read_text())
            self.assertEqual(preparation['required_source_count'],1)
            self.assertEqual(preparation['entities'][0]['asset_sha256'],bound['asset_sha256'])
            with patch.object(binding,'load_candidates',return_value=([candidate],{})):
                with self.assertRaises(binding.CandidateSelectionError):
                    binding.bind_scene(baseline,output,root,root)
            failure = json.loads((output/'binding_failure.json').read_text())
            self.assertEqual(failure['candidate_rejections'][0]['reason'],'current_source_geometry_material_preparation_required')
            self.assertEqual((baseline/'composition_manifest.runtime.json').read_bytes(), before)

    def test_bind_retry_freezes_initial_committed_counts(self):
        from usage_ledger import commit, read_counts
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            baseline,output = root/'baseline',root/'output'
            baseline.mkdir()
            (root/'base').mkdir()
            (root/'base/importer.py').write_text('def import_entity(): pass\n')
            source = root/'chair.glb'
            source.write_bytes(b'geometry')
            entity = {'entity_id':'chair1','room_id':'dining','role':'dining_chair','dimensions_m':[1,1,1],'center_xy_m':[2,3],'base_z_m':0,'yaw_deg':0}
            manifest = {'scene_id':'test','floor_plan':{'rooms':[]},'entities':[entity]}
            for name in ('composition_manifest.runtime.json','SceneManifest.v16.json'):
                (baseline/name).write_text(json.dumps(manifest))
            candidates = [dict(asset_id='chair'+str(i),category='chair',canonical_path=str(source),dimensions_m=[1,1,1],canonical_front_axis='+Y') for i in range(4)]
            ledger = root/'ledger.json'
            with patch.object(binding,'load_candidates',return_value=(candidates,{})):
                first = binding.bind_scene(baseline,output,root,root,seed=3,usage_ledger=ledger,phase='propose')
                self.assertEqual(read_counts(ledger),{})
                commit(ledger,'unrelated','digest',['chair0']*100)
                second = binding.bind_scene(baseline,output,root,root,seed=3,usage_ledger=ledger,phase='propose')
            self.assertEqual(first['entities'][0]['selection']['weighted_order'],second['entities'][0]['selection']['weighted_order'])
            self.assertEqual(second['selection_policy']['initial_committed_counts'],{})

    def test_content_policy_randomizes_each_dining_slot_across_independent_jobs(self):
        from usage_ledger import commit,read_counts
        with tempfile.TemporaryDirectory() as folder,patch.dict(binding.os.environ,{'RHG_ASSET_SELECTION_POLICY':'content_diverse_v1'}):
            root=Path(folder)
            baseline=root/'baseline'
            baseline.mkdir()
            (root/'base').mkdir()
            (root/'base/importer.py').write_text('def import_entity(): pass\n')
            candidates=[]
            for index in range(4):
                source=root/('chair'+str(index)+'.glb')
                source.write_bytes(('geometry'+str(index)).encode())
                candidates.append(dict(asset_id='chair'+str(index),category='dining chair',canonical_path=str(source),
                                       dimensions_m=[1,1,1],canonical_front_axis='+Y'))
            candidates.append(dict(candidates[0],asset_id='alias'))
            manifest={'scene_id':'test','floor_plan':{'rooms':[]},'entities':[
                {'entity_id':'chair'+str(i),'room_id':'dining','role':'dining_chair','dimensions_m':[1,1,1],
                 'center_xy_m':[i+2,3],'base_z_m':0,'yaw_deg':0} for i in range(2)]}
            for name in ('composition_manifest.runtime.json','SceneManifest.v16.json'):
                (baseline/name).write_text(json.dumps(manifest))
            ledger=root/'accepted.json'
            with patch.object(binding,'load_candidates',return_value=(candidates,{})):
                first=binding.bind_scene(baseline,root/'job1',root,root,seed=3,usage_ledger=ledger,phase='propose')
                self.assertEqual(read_counts(ledger),{})
                first_entities=json.loads((root/'job1/composition_manifest.runtime.json').read_text())['entities']
                first_content={e['source_content_identity'] for e in first_entities}
                self.assertEqual(len(first_content),2)
                self.assertTrue(all(row['selection']['eligible_pool_size']==4 for row in first['entities']))
                commit(ledger,'accepted_job1','digest',first_entities)
                retry=binding.bind_scene(baseline,root/'job1',root,root,seed=3,usage_ledger=ledger,phase='propose')
                self.assertEqual([e['asset_id'] for e in retry['entities']],[e['asset_id'] for e in first['entities']])
                binding.bind_scene(baseline,root/'job2',root,root,seed=3,usage_ledger=ledger,phase='propose')
                second=json.loads((root/'job2/composition_manifest.runtime.json').read_text())['entities']
                self.assertFalse(first_content & {e['source_content_identity'] for e in second})

    def test_content_policy_same_room_bed_slots_are_independent(self):
        with patch.dict(binding.os.environ,{'RHG_ASSET_SELECTION_POLICY':'content_diverse_v1'}):
            rooms=[self.bedroom('master'),dict(self.bedroom('master'),entity_id='masterbed_pair')]
            candidates=[self.bed_candidate('a'),self.bed_candidate('b')]
            plan,report=binding.plan_bedroom_diversity(rooms,candidates,seed=4,scene_id='scene')
            self.assertNotEqual(plan['masterbed'],plan['masterbed_pair'])
            self.assertEqual(report['groups'][0]['distinct_assignment_count'],2)

    def test_bedroom_matching_prefers_globally_fresh_distinct_solution(self):
        with patch.dict(binding.os.environ,{'RHG_ASSET_SELECTION_POLICY':'content_diverse_v1'}):
            rooms=[self.bedroom('guest',.95),self.bedroom('master',1.5)]
            candidates=[self.bed_candidate('A',(1.3,2,1.2)),self.bed_candidate('B',(1.3,2,1.2)),
                        self.bed_candidate('C',(1.5,2,1.2))]
            orders={}
            for entity in rooms:
                rows=[]
                binding.choose_candidate(entity,candidates,eligible_rows=rows)
                ids={r[2]['asset_id']:binding.stable_identity(r[2]) for r in rows}
                order=['A','B'] if entity['room_id']=='guest' else ['A','C','B']
                orders[entity['entity_id']]={'weighted_order':[{'identity':ids[aid]} for aid in order]}
            used='content:'+binding.source_content_identity(candidates[1])[0]
            plan,report=binding.plan_bedroom_diversity(rooms,candidates,seed=1,scene_id='s',
                                                    committed_counts={used:1},selection_orders=orders)
            self.assertEqual(json.loads(plan['guestbed'])[0],'A')
            self.assertEqual(json.loads(plan['masterbed'])[0],'C')

    def test_final_binding_preserves_generation_exclusion_in_all_manifests(self):
        import copy
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
        with tempfile.TemporaryDirectory() as folder,patch.dict(binding.os.environ,{'RHG_ASSET_SELECTION_POLICY':'content_diverse_v1'}):
            root=Path(folder)
            baseline=root/'baseline'
            baseline.mkdir()
            (root/'base').mkdir()
            (root/'base/importer.py').write_text('def import_entity(): pass\n')
            source=root/'bed.glb'
            source.write_bytes(b'geometry')
            window={'window_id':'edge','room_id':'guest','side':'N','window_interval_m':[2.6,4.1],
                    'wall_orientation':'H','wall_line_m':5}
            entity={'entity_id':'bed','role':'bed','room_id':'guest','wall_anchor':'N','dimensions_m':[1.3,2,.8],
                    'center_xy_m':[2,4],'base_z_m':0,'yaw_deg':0}
            manifest={'scene_id':'test','floor_plan':{'rooms':[],'windows':[window]},'entities':[entity],
                      'metric_layout_contract':{'windows':[{'window_id':'edge'}]},'windows':[{'window_id':'edge'}]}
            from bed_head_window_contract import (initialize_bed_window_exclusions,bed_window_candidate_allowed,
                                                 finish_bed_window_exclusions)
            initialize_bed_window_exclusions(manifest['floor_plan'],manifest['entities'])
            self.assertFalse(bed_window_candidate_allowed(manifest['floor_plan'],window))
            manifest['floor_plan']['windows']=[]
            finish_bed_window_exclusions(manifest['floor_plan'],[])
            generated_contract=copy.deepcopy(manifest['floor_plan']['bed_head_window_contract'])
            manifest['metric_layout_contract']['windows']=[]
            manifest['windows']=[]
            for name in ('composition_manifest.runtime.json','SceneManifest.v16.json'):
                (baseline/name).write_text(json.dumps(manifest))
            candidate={'asset_id':'realbed','category':'bed','canonical_path':str(source),'canonical_front_axis':'+Y',
                       'dimensions_m':[1.3,2,1.2],'source_geometry_probe_key':'k','probe_implementation_sha256':'current',
                       'source_dependency_sha256':{str(source):binding.sha256(source)},
                       'prepared_source_frame_contract':{'canonical_front_axis':'+Y','units':None,'up_axis':None},
                       'provisional_geometry_dimensions':False}
            with patch.object(binding,'load_candidates',return_value=([candidate],{})),patch.object(binding,'apply_geometry_probe',side_effect=lambda candidates,*a:candidates):
                binding.bind_scene(baseline,root/'final',root,root,phase='final')
            composition=json.loads((root/'final/composition_manifest.runtime.json').read_text())
            scene=json.loads((root/'final/SceneManifest.v16.json').read_text())
            self.assertEqual(composition['floor_plan']['windows'],[])
            self.assertEqual(composition['metric_layout_contract']['windows'],[])
            self.assertEqual(scene['windows'],[])
            self.assertEqual(scene['bed_head_window_contract'],composition['bed_head_window_contract'])
            self.assertEqual(composition['bed_head_window_contract'],generated_contract)


if __name__ == '__main__':
    unittest.main()
