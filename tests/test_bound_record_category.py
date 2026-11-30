"""Category compatibility is bound to current source semantics, not filenames."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bind_fixed_layout as binding
from room_program import _binding_transition_fields


class BoundRecordCategoryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.source=self.root/'rug.glb';self.source.write_bytes(b'source identity fixture')
        ref=self.root/'source_metadata.json';ref.write_text('{"class":"rug"}')
        digest=hashlib.sha256(self.source.read_bytes()).hexdigest()
        transform=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        self.slot=dict(entity_id='rug_slot',room_id='living',role='rug',category='rug',
            procedural_kind='rug',asset_id='request:unbound',dimensions_m=[1,1,.01],
            center_xy_m=[2,2],base_z_m=0.,yaw_deg=0.)
        self.candidate=dict(asset_id='source:verified_rug',category='retro_wool_square_rug_source',
            normalized_category='retro_wool_square_rug_source',functional_slots=['rug'],
            dimensions_m=[1,1,.01],canonical_path=str(self.source),runtime_path=str(self.source),
            asset_sha256=digest,runtime_sha256=digest,canonical_transform=transform,
            canonical_front_axis='+Y',pool_candidate_key='unchanged-key',catalog_roles=['rug'])
        self.candidate['source_semantic_evidence']=dict(schema='rhg.source_semantic_evidence.v1',
            evidence_verification='current_bytes_verified',asset_id=self.candidate['asset_id'],
            source_sha256=digest,runtime_sha256=digest,canonical_transform=transform,
            record_id='source-record',semantic_role=dict(catalog_roles=['rug'],
                contextual_category='rug',asset_granularity='single_object'),
            authored_source=dict(asset_id=self.candidate['asset_id'],source_category='rug',
                wordnet_synset='rug.n.01',has_multiple_objects=False),
            evidence_references=dict(direct_scope=dict(uri=str(ref),
                sha256=hashlib.sha256(ref.read_bytes()).hexdigest())))

    def prepared(self,candidate=None,slot=None):
        candidate=candidate or self.candidate;slot=slot or self.slot
        return binding.preparation_entity(slot,candidate,1.,candidate['dimensions_m'])

    def assert_rejected(self,candidate):
        bound=self.prepared(candidate)
        self.assertEqual(bound['category'],candidate['category'])
        self.assertNotIn('binding_category_provenance',bound)
        manifest={'fixed_layout_real_asset_binding':dict(binding_phase='final',
            final_binding_passed=True,uniform_scale_only=True,preserve_source_materials=True)}
        self.assertEqual(_binding_transition_fields(self.slot,bound,manifest),())

    def test_preparation_maps_exact_source_and_preserves_identity_and_raw_label(self):
        before=copy.deepcopy(self.candidate);bound=self.prepared()
        self.assertEqual(bound['category'],'rug')
        self.assertEqual(bound['binding_category_provenance']['raw_category'],before['category'])
        for key in ('asset_id','pool_candidate_key','asset_sha256','runtime_sha256',
                    'canonical_path','runtime_path','canonical_transform'):
            self.assertEqual(bound[key],before[key])
        self.assertEqual(self.candidate,before)
        self.assertEqual(bound['normalized_category'],'rug')

    def test_function_slots_or_filename_alone_are_insufficient(self):
        for mutation in ('missing_receipt','missing_function','wrong_function','multi_function'):
            c=copy.deepcopy(self.candidate)
            if mutation=='missing_receipt':c.pop('source_semantic_evidence')
            elif mutation=='missing_function':c.pop('functional_slots')
            elif mutation=='wrong_function':c['functional_slots']=['plant']
            else:c['functional_slots']=['rug','plant']
            with self.subTest(mutation=mutation):self.assert_rejected(c)

    def test_stale_unverified_or_wrong_source_receipts_are_rejected(self):
        for key,value in [('evidence_verification','sealed_release_metadata'),('asset_id','other'),
                          ('source_sha256','0'*64),('runtime_sha256','0'*64),
                          ('canonical_transform',[0]*16)]:
            c=copy.deepcopy(self.candidate);c['source_semantic_evidence'][key]=value
            with self.subTest(key=key):self.assert_rejected(c)

    def test_wrong_class_or_assembly_cannot_be_hidden_by_function_slots(self):
        for key,value in [('contextual_category','chair'),('catalog_roles',['chair']),
                          ('asset_granularity','assembly')]:
            c=copy.deepcopy(self.candidate);c['source_semantic_evidence']['semantic_role'][key]=value
            with self.subTest(key=key):self.assert_rejected(c)
        for key,value in [('source_category','chair'),('wordnet_synset','chair.n.01'),
                          ('has_multiple_objects',True),('asset_id','other')]:
            c=copy.deepcopy(self.candidate);c['source_semantic_evidence']['authored_source'][key]=value
            with self.subTest(authored=key):self.assert_rejected(c)

    def test_changed_reference_bytes_fail_even_with_verified_marker(self):
        ref=self.root/'source_metadata.json';ref.write_text('{"class":"chair"}')
        self.assert_rejected(self.candidate)

    def test_changed_source_bytes_fail_even_with_matching_old_candidate_hashes(self):
        self.source.write_bytes(b'different model')
        self.assert_rejected(self.candidate)

    def test_conflicting_canonical_category_and_authored_subtype_stay_unchanged(self):
        c=copy.deepcopy(self.candidate);c['category']='sofa'
        self.assert_rejected(c)
        slot=dict(self.slot,category='custom_rug_subtype')
        bound=self.prepared(slot=slot)
        self.assertEqual(bound['category'],self.candidate['category'])
        self.assertNotIn('binding_category_provenance',bound)

    def test_plant_mapping_uses_own_verified_taxonomy(self):
        slot=dict(self.slot,entity_id='plant_slot',role='plant',procedural_kind='plant',category='plant')
        c=copy.deepcopy(self.candidate);c.update(category='leafy_potted_plant_source',functional_slots=['plant'])
        e=c['source_semantic_evidence'];e['semantic_role'].update(catalog_roles=['plant'],contextual_category='plant')
        e['authored_source'].update(source_category=None,wordnet_synset='potted_plant.n.01')
        self.assertEqual(self.prepared(c,slot)['category'],'plant')

    def test_final_binding_calls_same_mapping_with_selected_evidence(self):
        baseline=self.root/'baseline';baseline.mkdir();output=self.root/'final'
        manifest=dict(scene_id='category_fixture',entities=[self.slot])
        for name in ('composition_manifest.runtime.json','SceneManifest.v16.json'):
            (baseline/name).write_text(json.dumps(manifest))
        c=copy.deepcopy(self.candidate);evidence={'source_semantic_evidence':c.pop('source_semantic_evidence')}
        before=copy.deepcopy(c)
        pose=dict(center_xy_m=[2,2],base_z_m=0.,yaw_deg=0.,wall_anchor=None)
        joint_report=dict(domain_sizes={'rug_slot':1},relations=[],effective_policies={})
        with patch.dict(os.environ,dict(RHG_PREPARED_ASSET_POOL='fixture',RHG_JOINT_REQUEST='fixture',
                RHG_ATTRIBUTE_RELEASE='',RHG_ASSET_ACTIVATION='',RHG_ASSET_SELECTION_POLICY='legacy_weighted'),clear=True), \
             patch('prepared_asset_pool.load_candidates',return_value=([c],{'prepared_pool':{'sha256':'fixture'}})), \
             patch('joint_layout.load_request',return_value={'_sha256':'fixture','task_text':'Living room','mode':'pool'}), \
             patch('joint_layout.solve',return_value=({'rug_slot':(c,pose,evidence)},joint_report)):
            binding.bind_scene(baseline,output,self.root,self.root,phase='final')
        bound=json.loads((output/'composition_manifest.runtime.json').read_text())['entities'][0]
        self.assertEqual(bound['category'],'rug')
        self.assertEqual(bound['binding_category_provenance']['raw_category'],c['category'])
        self.assertEqual(bound['pool_candidate_key'],c['pool_candidate_key'])
        self.assertEqual(c,before)


if __name__=='__main__':
    unittest.main()
