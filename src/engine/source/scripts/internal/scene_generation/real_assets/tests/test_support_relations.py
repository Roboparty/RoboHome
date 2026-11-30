
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
import math
from pathlib import Path
import sys
import unittest
import os
import json
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import source_support as support
import bind_fixed_layout as binding


def rectangle(width, depth):
    return [[-width/2,-depth/2],[width/2,-depth/2],[width/2,depth/2],[-width/2,depth/2]]


def parent(width=.5, depth=.4, yaw=0):
    return {'entity_id':'any_parent','role':'cabinet','dimensions_m':[width,depth,.5],
            'center_xy_m':[0,0],'yaw_deg':yaw,'uniform_scale':1,
            'source_visual_footprint_polygon_xy_m':rectangle(width,depth)}


def child(width=.2, depth=.1, role='television'):
    geometry = {'schema':support.SUPPORT_GEOMETRY_SCHEMA,'producer_sha256':support.geometry_signature(),
                'bottom_band_m':.05,'bottom_vertices_xyz_m':[[*point,0] for point in rectangle(width,depth)],
                'visual_footprint_polygon_xy_m':rectangle(2,.2)}
    return {'entity_id':'arbitrary_child','role':role,'dimensions_m':[2,.2,1],
            'supported_by_entity_id':'any_parent','center_xy_m':[0,0],'yaw_deg':0,
            'uniform_scale':1,'source_support_geometry':geometry}


class SupportRelationTests(unittest.TestCase):
    def candidates(self):
        table=parent();table['role']='side_table'
        tv=child();tv['dimensions_m']=[2,.2,1]
        prepared={'source_geometry_probe_key':'probe','probe_implementation_sha256':'current',
                  'source_dependency_sha256':{_fixture_path('source'):'hash'},'provisional_geometry_dimensions':False,
                  'canonical_front_axis':'+Y','prepared_source_frame_contract':{'canonical_front_axis':'+Y','units':None,'up_axis':None}}
        cabinet=dict(prepared,asset_id='cabinet',category='side table',canonical_path=_fixture_path('cabinet'),
                     dimensions_m=[.5,.4,.5],source_visual_footprint_polygon_xy_m=rectangle(.5,.4))
        wide=dict(prepared,asset_id='wide_base_tv',category='television',canonical_path=_fixture_path('wide'),dimensions_m=[2,.2,1],
                  source_support_geometry=child(.8,.1)['source_support_geometry'])
        small=dict(wide,asset_id='small_base_tv',canonical_path=_fixture_path('small'),source_support_geometry=tv['source_support_geometry'])
        return table,tv,cabinet,wide,small

    def test_parent_remains_eligible_when_another_child_source_fits(self):
        table,tv,cabinet,wide,small=self.candidates()
        _,entities,_=binding.preselect_supported_props([table,tv],[cabinet,wide,small],seed=7,scene_id='renamed')
        self.assertEqual(binding.choose_candidate(table,[cabinet],support_entities=entities)[0]['asset_id'],'cabinet')
        selected=dict(table,**{k:v for k,v in cabinet.items() if k!='dimensions_m'},uniform_scale=1)
        chosen,_,_,rejected=binding.choose_candidate(tv,[wide,small],support_entities=[selected],preferred_identity=binding.stable_identity(wide))
        self.assertEqual(chosen['asset_id'],'small_base_tv')
        self.assertEqual(rejected[0]['classification'],'layout_pair_incompatible')
        self.assertFalse(rejected[0]['global_source_rejection'])
        self.assertEqual(binding.choose_candidate(tv,[wide],support_entities=[parent(1,.4)])[0]['asset_id'],'wide_base_tv')

    def test_cold_contact_cache_is_pending_in_proposal_and_required_in_final(self):
        table,tv,cabinet,wide,small=self.candidates()
        unknown={k:v for k,v in wide.items() if k!='source_support_geometry'}
        _,entities,_=binding.preselect_supported_props([table,tv],[unknown],seed=3,scene_id='cold')
        self.assertEqual(binding.choose_candidate(table,[cabinet],support_entities=entities)[0]['asset_id'],'cabinet')
        with self.assertRaises(binding.CandidateSelectionError) as caught:
            binding.choose_candidate(tv,[unknown],support_entities=[table],require_prepared=True)
        self.assertEqual(caught.exception.rejections[0]['reason'],'current_source_support_contact_preparation_required')

    def test_no_compatible_pool_reports_pair_failure_without_global_ban(self):
        table,tv,cabinet,wide,_=self.candidates()
        _,entities,_=binding.preselect_supported_props([table,tv],[wide],seed=3,scene_id='no_pair')
        with self.assertRaises(binding.CandidateSelectionError) as caught:
            binding.choose_candidate(table,[cabinet],support_entities=entities)
        diagnostic=caught.exception.rejections[0]
        self.assertEqual(diagnostic['classification'],'layout_pair_incompatible')
        self.assertFalse(diagnostic['global_source_rejection'])
        self.assertEqual(diagnostic['supported_entity_id'],tv['entity_id'])
        self.assertIn('child_candidate_failures',diagnostic)

    def test_cold_binding_emits_selected_contact_request_then_final_requires_current_cache(self):
        import source_probe_contract
        from source_probe_contract import implementation_signature
        from support_contact_cache import item_key, implementation_signature as contact_signature
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);baseline=root/'baseline';baseline.mkdir()
            code=Path(binding.__file__).parent;helpers=code.parent
            table,tv,cabinet,_,small=self.candidates()
            table['base_z_m']=0;tv['base_z_m']=.5
            entities=[tv,table]
            (baseline/'composition_manifest.runtime.json').write_text(json.dumps({'scene_id':'arbitrary_scene','entities':entities}))
            (baseline/'SceneManifest.v16.json').write_text(json.dumps({'entities':entities}))
            candidates=[cabinet,small]
            importer=implementation_signature(code,helpers)
            records=[]
            for index,candidate in enumerate(candidates):
                source=root/('source_'+str(index)+'.usd');source.write_bytes(b'unit source fixture')
                digest=binding.sha256(source)
                candidate.update(canonical_path=str(source),runtime_path=str(source),asset_sha256=digest,runtime_sha256=digest,
                                 canonical_transform=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1])
                records.append({'key':item_key(dict(candidate,uniform_scale=1)), 'canonical_path':str(source),'runtime_path':str(source),
                                'asset_sha256':digest,'runtime_sha256':digest,'canonical_transform':candidate['canonical_transform'],
                                'dimensions_m':candidate['dimensions_m'],'passed':True,'blender_version':'5.2.1 LTS',
                                'probe_implementation_sha256':importer,'source_dependency_sha256':{str(source):digest},
                                'source_frame_contract':{'canonical_front_axis':'+Y','units':None,'up_axis':None},
                                'measurement':{'visual_footprint_polygon_xy_m':rectangle(*candidate['dimensions_m'][:2])}})
            geometry=root/'geometry.json';geometry.write_text(json.dumps({'records':records,'probe_implementation_sha256':importer}))
            contacts=root/'contacts.json'
            env={'RHG_FIXED_GEOMETRY_PROBE':str(geometry),'RHG_FIXED_SUPPORT_PROBE':str(contacts),
                 'RHG_PREPARATION_BLENDER_VERSION':'5.2.1 LTS','RHG_MDL_SEARCH_PATH':'','RHG_FIXED_SOURCE_CANDIDATES':''}
            with patch.dict(os.environ,env),patch.object(source_probe_contract,'_PREPARATION_CONTEXT_CONFIGURED',False),patch.object(binding,'load_candidates',return_value=(candidates,{'cache_key':'fixture'})):
                output=root/'output'
                proposal=binding.bind_scene(baseline,output,root/'library',helpers,phase='propose')
                requests=json.loads((output/'source_support_preparation_manifest.json').read_text())['entities']
                self.assertEqual([entity['entity_id'] for entity in requests],[tv['entity_id']])
                self.assertFalse(proposal['final_binding_passed'])
                with self.assertRaises(binding.CandidateSelectionError):
                    binding.bind_scene(baseline,output,root/'library',helpers,phase='final')
                record=dict(records[1],support_implementation_sha256=contact_signature(code,importer),mdl_search_paths=[],
                            source_support_geometry=small['source_support_geometry'])
                contacts.write_text(json.dumps({'records':[record]}))
                final=binding.bind_scene(baseline,output,root/'library',helpers,phase='final')
                self.assertTrue(final['final_binding_passed'])
                self.assertEqual(final['entities'][0]['entity_id'],table['entity_id'])
                self.assertEqual(final['entities'][1]['asset_id'],'small_base_tv')
                record['blender_version']='stale'
                contacts.write_text(json.dumps({'records':[record]}))
                with self.assertRaises(binding.CandidateSelectionError):
                    binding.bind_scene(baseline,output,root/'library',helpers,phase='final')

    def test_relation_covers_cooktop_television_and_other_roles_without_ids(self):
        for role in ('lamp','television','oven','plant','unknown_future_surface_object'):
            entity=child(role=role)
            self.assertEqual(support.support_mode(entity),'surface')
            entity['entity_id']='renamed';entity['supported_by_entity_id']='renamed_parent'
            self.assertEqual(support.support_mode(entity),'surface')
        self.assertEqual(support.support_mode(dict(child(),wall_anchor='E',layout_relation='wall_mounted')),'wall')
        self.assertEqual(support.support_mode(dict(child(role='sink'),layout_slot_id='kitchen_sink')),'inset_sink')

    def test_tv_screen_overhang_does_not_reject_valid_actual_base(self):
        tv=child(); result=support.surface_fit(parent(),tv)
        self.assertTrue(result['passed'])
        self.assertEqual(result['delta_xy_m'],[0,0])
        self.assertEqual(result['child_footprint_basis'],'actual_source_contact_band')
        self.assertFalse(support.surface_fit(parent(.15,.4),tv)['passed'])
        self.assertTrue(support.surface_fit(parent(),tv)['passed'])

    def test_rotated_parent_uses_polygon_not_world_aabb(self):
        item=child(.04,.04);item['center_xy_m']=[.25,.25]
        result=support.surface_fit(parent(.4,.4,45),item)
        self.assertFalse(result['passed'])
        self.assertEqual(result['support_reason'],'support_correction_exceeds_0.10m')
        self.assertGreater(result['required_correction_m'],.10)
        item['center_xy_m']=[.18,.18]
        self.assertTrue(support.surface_fit(parent(.4,.4,45),item)['passed'])

    def test_world_contact_band_is_recomputed_after_uniform_scale(self):
        item=child(.02,.02)
        item['source_support_geometry']['bottom_vertices_xyz_m'] += [[*p,.04] for p in rectangle(.2,.2)]
        item['uniform_scale']=.1
        hull=support.contact_footprint(item)
        self.assertAlmostEqual(max(p[0] for p in hull)-min(p[0] for p in hull),.02)
        item['uniform_scale']=1
        hull=support.contact_footprint(item)
        self.assertAlmostEqual(max(p[0] for p in hull)-min(p[0] for p in hull),.02)
        item['source_support_geometry']['producer_sha256']='stale'
        self.assertFalse(support.support_geometry_prepared(item))

    def test_pair_diagnostic_contains_actual_geometry_and_local_scope(self):
        result=support.surface_fit(parent(.1,.1),child(.2,.2))
        self.assertFalse(result['passed'])
        self.assertEqual(result['classification'],'layout_pair_incompatible')
        self.assertEqual(result['parent_entity_id'],'any_parent')
        self.assertEqual(result['supported_entity_id'],'arbitrary_child')
        self.assertFalse(result['global_source_rejection'])
        self.assertIn('parent_footprint_polygon_xy_m',result)
        self.assertIn('child_contact_footprint_polygon_xy_m',result)


if __name__=='__main__':
    unittest.main()
