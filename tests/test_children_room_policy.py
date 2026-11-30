import copy
import importlib
import unittest


def house():
    return {'rooms': [dict(room_id='master',room_type='master_bedroom',bounds_m=[0,0,4,4]),
                      dict(room_id='guest',room_type='guest_bedroom',bounds_m=[4,0,7,4]),
                      dict(room_id='guest2',room_type='bedroom',bounds_m=[7,0,10,4])], 'entities': []}


class ChildrenRoomPolicyTests(unittest.TestCase):
    def policy(self):
        try:return importlib.import_module('children_room_policy')
        except ModuleNotFoundError:self.fail('children room policy is missing')

    def test_one_secondary_room_is_children_with_physical_semantics_preserved(self):
        source=house(); before=copy.deepcopy(source)
        result=self.policy().apply_children_room_policy(source)
        self.assertEqual(source,before)
        self.assertEqual([r['room_id'] for r in result['rooms'] if r.get('room_purpose')=='children'],'guest'.split())
        self.assertEqual(result['rooms'][1]['room_type'],'guest_bedroom')
        self.assertEqual(self.policy().apply_children_room_policy(result),result)

    def test_single_bedroom_and_explicit_purposes_are_protected(self):
        source=house(); source['rooms']=source['rooms'][:1]
        self.assertEqual(self.policy().apply_children_room_policy(source),source)
        source=house();source['rooms'][1]['room_purpose']='guest';source['rooms'][2]['purpose']='study'
        self.assertEqual(self.policy().apply_children_room_policy(source),source)

    def test_existing_child_purpose_avoids_second_child_and_alias_keeps_bedroom(self):
        source=house();source['rooms'][2]['room_type']='children_room'
        result=self.policy().apply_children_room_policy(source)
        self.assertEqual(result['rooms'][2]['room_type'],'bedroom')
        self.assertEqual(result['rooms'][2]['room_purpose'],'children')
        self.assertNotIn('room_purpose',result['rooms'][1])

    def test_enrichment_and_retrieval_use_child_preferences(self):
        from full_furnishing import enrich_furnishing
        from dynamic_selection import retrieval_needs
        spec=enrich_furnishing(house());request={'entities':spec['entities'],'furniture':[],'style_policy':'soft'}
        needs=retrieval_needs(request,spec)
        child=next(n for n in needs if n['room_id']=='guest' and n['role']=='bed')
        master=next(n for n in needs if n['room_id']=='master' and n['role']=='bed')
        self.assertIn('green',child['style_preferences']['colors'])
        self.assertNotEqual(child['style_preferences'],master['style_preferences'])
        self.assertEqual(child['explicit_appearance'],{})
        self.assertEqual(child['style_policy'],'soft')
        self.assertIn('scandinavian',child['preferred_style_ids'])

    def test_native_request_carries_room_purposes_and_authored_uses_survive_alignment(self):
        from furnishing_adapter import align_to_shell,restore_furnishing_fields
        source=house();source['rooms'][1]['room_id']='bedroom_2';source['rooms'][1]['room_purpose']='guest'
        aligned=align_to_shell(source,{'floor_plan':house()})
        self.assertEqual(next(r for r in aligned['rooms'] if r['room_id']=='bedroom_2')['room_purpose'],'guest')
        request=restore_furnishing_fields({'entities':[]},aligned)
        self.assertEqual(request['room_purposes']['guest']['room_purpose'],'guest')

    def test_room_purpose_merge_does_not_mutate_frozen_shell(self):
        source=house();before=copy.deepcopy(source)
        helper=getattr(self.policy(),'material_room_plan',None)
        self.assertIsNotNone(helper,'native room-purpose merge missing')
        result=helper(source,{'guest':{'room_purpose':'guest'},'guest2':{'room_purpose':'children'}})
        self.assertEqual(source,before)
        self.assertEqual([r['room_id'] for r in result['rooms'] if r.get('room_purpose')=='children'],['guest2'])

    def test_missing_child_style_labels_fall_back_without_restricting_domain(self):
        from unittest.mock import patch
        from style_candidate_pools import scope_needs
        need={'entity_id':'bed','role':'bed','explicit_appearance':{},'style_policy':'soft',
              'children_room_style_preference':'intent','preferred_style_ids':['scandinavian','contemporary']}
        with patch('style_candidate_pools._styles',return_value=[('modern','modern',1)]):
            result=scope_needs([need],{'style_policy':'hard','style_ids':['modern'],'mode':'random'},None)[0]
        self.assertNotIn('domain_style_ids',result)
        self.assertEqual(result['style_policy'],'soft')
        self.assertEqual(result['preferred_style_ids'],['modern'])

    def test_child_palette_identity_and_global_hard_style_precedence(self):
        from style_combination import build_style_plan
        source=house()
        first=build_style_plan(source,{})
        changed=self.policy().apply_children_room_policy(source)
        second=build_style_plan(changed,{})
        self.assertNotEqual(first['style_plan_id'],second['style_plan_id'])
        need={'entity_id':'bed','style_policy':'hard','style':{'tags':['traditional']}}
        request={'style_policy':'hard','style':{'name':'traditional'}}
        self.assertEqual(self.policy().apply_children_style_need(need,{},changed['rooms'][1],request),need)

    def test_default_child_is_stable_between_public_and_native_room_ids(self):
        source=house();source['rooms'][2]['room_id']='bedroom_3'
        native=self.policy().apply_children_room_policy(source)
        source['rooms'][1]['room_id']='bedroom_2'
        public=self.policy().apply_children_room_policy(source)
        self.assertEqual(next(r['room_id'] for r in native['rooms'] if r.get('room_purpose')=='children'),'guest')
        self.assertEqual(next(r['room_id'] for r in public['rooms'] if r.get('room_purpose')=='children'),'bedroom_2')

    def test_children_room_explicit_appearance_text_targets_existing_room(self):
        from appearance_requirements import apply_appearance_requirements
        source=self.policy().apply_children_room_policy(house())
        source['entities']=[dict(entity_id='child_bed',category='bed',room_id='guest'),
                            dict(entity_id='master_bed',category='bed',room_id='master')]
        result=apply_appearance_requirements(source,'儿童房的蓝色床')
        self.assertEqual(result['entities'][0].get('requirements',{}).get('appearance',{}).get('colors'),['blue'])
        self.assertNotIn('requirements',result['entities'][1])

    def test_declared_shell_persists_purpose_without_changing_frozen_plan(self):
        import json,tempfile
        from pathlib import Path
        from furnishing_adapter import declare_shell_relations
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'source';source.mkdir()
            manifest={'entities':[],'floor_plan':house()}
            (source/'composition_manifest.runtime.json').write_text(json.dumps(manifest))
            (source/'blender_report.json').write_text(json.dumps(dict(baseline_mode='layout_shell_v1',passed=True,
                layout_entity_ids=[],input_entity_count=0,imported_count=0,failed_count=0,layout_entity_count=0)))
            request={'relations':[],'room_purposes':{'guest':{'room_purpose':'children'}}}
            declare_shell_relations(source,root/'declared',request,{})
            saved=json.loads((root/'declared/composition_manifest.runtime.json').read_text())
            self.assertEqual(saved['floor_plan'],manifest['floor_plan'])
            self.assertEqual(saved['room_purposes'],request['room_purposes'])

    def test_authored_global_material_preference_is_preserved(self):
        from style_combination import build_style_plan,needs_for_entity
        source=self.policy().apply_children_room_policy(house())
        request={'style_policy':'soft','style':{'materials':['leather']}}
        entity={'entity_id':'bed','category':'bed','room_id':'guest'}
        need=needs_for_entity(build_style_plan(source,request),entity)
        final=self.policy().apply_children_style_need(need,entity,source['rooms'][1],request)
        self.assertEqual(final['style_preferences']['materials'],['leather'])

    def test_explicit_entity_appearance_and_pins_survive(self):
        from style_combination import build_style_plan, needs_for_entity
        source=self.policy().apply_children_room_policy(house())
        entity=dict(entity_id='bed',category='bed',room_id='guest',appearance={'colors':['black']})
        source['entities']=[entity]
        need=needs_for_entity(build_style_plan(source,{}),entity)
        self.assertEqual(need['style_preferences']['colors'],['black'])
        self.assertEqual(need['explicit_appearance'],{'colors':['black']})
        need.update(asset_id='authored',max_width_m=1.2)
        result=self.policy().apply_children_style_need(need,entity,source['rooms'][1],{})
        self.assertEqual(result['asset_id'],'authored');self.assertEqual(result['max_width_m'],1.2)
        self.assertEqual(result['explicit_appearance'],{'colors':['black']})
        explicit=dict(entity,style={'name':'traditional'})
        self.assertEqual(self.policy().apply_children_style_need(need,explicit,source['rooms'][1],{}),need)


if __name__=='__main__':unittest.main()
