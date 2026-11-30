import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bind_fixed_layout import semantic_match, validate_bound_semantics


def asset(name, synset='bed.n.01', category='bed'):
    return {'asset_id': 'test:'+name, 'category':'bed', 'normalized_category':'bed',
            'display_name':'bed', 'catalog_schema':'rhg.unified_asset_catalog.v1',
            'catalog_roles':['bed'], 'source_semantic_evidence':{
                'authored_source':{'source_name':name, 'wordnet_synset':synset,
                                   'source_category':category},
                'semantic_role':{'physical_function_verified':False}}}


MASTER = {'entity_id':'master__bed', 'role':'bed', 'room_id':'master'}


class BindingReproduction(unittest.TestCase):
    def test_false_catalog_alias_does_not_admit_lounger(self):
        self.assertFalse(semantic_match('bed', asset('Loris Outdoor Lounger', 'chaise_longue.n.01', 'chair')))

    def test_binding_backstop_rejects_toddler_master(self):
        entity = dict(MASTER, **asset('Toddler Bed'), binding_semantic_key='bed')
        self.assertFalse(validate_bound_semantics([entity])['passed'])


class BindingQualificationTransfer(unittest.TestCase):
    def bind_replacement(self, root, with_verdict):
        import bind_fixed_layout as binding
        baseline, output = root/'baseline', root/'output'
        baseline.mkdir()
        source = root/'source_B.glb'
        source.write_bytes(b'source B identity fixture; geometry verification is upstream')
        transform = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        old = dict(MASTER, asset_id='source:A', dimensions_m=[2,2,1],
                   center_xy_m=[2,3], base_z_m=0, yaw_deg=0,
                   collision_qualification={'asset_id':'source:A', 'qualification_key':'old-A'})
        manifest = {'scene_id':'replacement', 'entities':[old]}
        for name in ('composition_manifest.runtime.json','SceneManifest.v16.json'):
            (baseline/name).write_text(json.dumps(manifest))
        candidate = dict(asset('Adult Queen Bed'), asset_id='source:B',
                         canonical_path=str(source), runtime_path=str(source),
                         asset_sha256=binding.sha256(source), runtime_sha256=binding.sha256(source),
                         dimensions_m=[2,2,1], canonical_transform=transform,
                         canonical_front_axis='+Y', pool_candidate_key='prepared:B')
        verdict = {'schema':'rhg.asset_collision_qualification.v1', 'asset_id':'source:B',
                   'record_id':'prepared:B', 'asset_sha256':candidate['asset_sha256'],
                   'runtime_sha256':candidate['runtime_sha256'],
                   'qualification_key':'fresh-final-B', 'representation':'source_meshes',
                   'policy':'exact_imported_source_solids.v1', 'eligible':True,
                   'status':'qualified', 'scope':'pre_layout_asset_solid_eligibility_only',
                   'physical_proof_complete':False,
                   'identity':{'canonical_transform':transform,
                               'runtime_sha256':candidate['runtime_sha256']},
                   'helper_identity':{'sha256':'final-helper-identity'}}
        if with_verdict:
            candidate['collision_qualification'] = copy.deepcopy(verdict)
        before = copy.deepcopy(candidate)
        pose = {'center_xy_m':[2,3], 'base_z_m':0, 'yaw_deg':0, 'wall_anchor':None}
        request = {'_sha256':'request', 'task_text':'Adult bedroom', 'mode':'pool'}
        joint_report = {'domain_sizes':{old['entity_id']:1}, 'relations':[], 'effective_policies':{}}
        with patch.dict(os.environ, {'RHG_PREPARED_ASSET_POOL':'fixture-pool',
                                    'RHG_JOINT_REQUEST':'fixture-request',
                                    'RHG_ATTRIBUTE_RELEASE':'', 'RHG_ASSET_ACTIVATION':'',
                                    'RHG_ASSET_SELECTION_POLICY':'legacy_weighted'}, clear=True), \
             patch('prepared_asset_pool.load_candidates', return_value=(
                 [candidate], {'prepared_pool':{'sha256':'fixture-pool-sha'}})), \
             patch('joint_layout.load_request', return_value=request), \
             patch('joint_layout.solve', return_value=(
                 {old['entity_id']:(candidate,pose,{})}, joint_report)):
            report = binding.bind_scene(baseline,output,root,root,phase='final')
        self.assertEqual(candidate,before)
        self.assertEqual(json.loads((baseline/'composition_manifest.runtime.json').read_text()),manifest)
        return output,report,verdict

    def test_final_source_b_verdict_replaces_source_a_in_both_manifests_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            output,report,verdict = self.bind_replacement(Path(tmp),True)
            for name in ('composition_manifest.runtime.json','SceneManifest.v16.json','asset_binding_report.json'):
                saved = json.loads((output/name).read_text())
                self.assertEqual(saved['entities'][0]['asset_id'],'source:B')
                self.assertEqual(saved['entities'][0]['collision_qualification'],verdict)
                self.assertFalse(saved['entities'][0]['collision_qualification']['physical_proof_complete'])
                self.assertFalse(saved.get('physical_proof_complete',False))
                self.assertFalse(saved.get('physics_qualified',False))
            self.assertEqual(report['entities'][0]['collision_qualification'],verdict)

    def test_missing_new_verdict_clears_old_verdict_without_inventing_qualification(self):
        with tempfile.TemporaryDirectory() as tmp:
            output,report,_ = self.bind_replacement(Path(tmp),False)
            for name in ('composition_manifest.runtime.json','SceneManifest.v16.json','asset_binding_report.json'):
                saved = json.loads((output/name).read_text())
                self.assertNotIn('collision_qualification',saved['entities'][0])
            self.assertNotIn('collision_qualification',report['entities'][0])


class SuitabilityTests(unittest.TestCase):
    def reason(self, candidate, entity=None, request=None, evidence=None):
        from semantic_eligibility import candidate_suitability
        return candidate_suitability(entity or MASTER, candidate, request or {}, evidence)

    def test_original_class_beats_false_bed_alias(self):
        self.assertEqual(self.reason(asset('Bedroom recliner', 'chaise_longue.n.01', 'chair')),
                         'semantic_source_class_conflicts_with_bed')

    def test_other_original_classes_cannot_be_promoted_by_bed_alias(self):
        for category,synset in (('lamp','lamp.n.01'),('cabinet','cabinet.n.01'),('mattress','mattress.n.01')):
            self.assertEqual(self.reason(asset('Wrongly labelled Bed',synset,category)),
                             'semantic_source_class_conflicts_with_bed')

    def test_pet_bed_is_not_a_human_sleeping_bed(self):
        self.assertEqual(self.reason(asset('Large Dog Bed')),'semantic_non_sleeping_bed_subtype')

    def test_lounger_name_beats_false_bed_class(self):
        self.assertEqual(self.reason(asset('Loris Outdoor Lounger')),
                         'semantic_non_sleeping_bed_subtype')

    def test_frozen_registry_metadata_name_survives_bed_alias(self):
        candidate=asset('Unused')
        candidate.pop('source_semantic_evidence')
        candidate['source_record_metadata']={'metadata':{'canonical_role':'bed',
            'primary_role':'bed','display_name':'Loris Outdoor Lounger'}}
        self.assertEqual(self.reason(candidate),'semantic_non_sleeping_bed_subtype')
        candidate['source_record_metadata']['metadata']['display_name']='Toddler Bed'
        self.assertEqual(self.reason(candidate),'semantic_child_bed_requires_child_request')

    def test_toddler_and_crib_excluded_by_default(self):
        for name in ('Toddler Bed', 'Infant Crib', 'Baby Cot', 'Children Bed'):
            with self.subTest(name=name):
                self.assertEqual(self.reason(asset(name)), 'semantic_child_bed_requires_child_request')

    def test_explicit_child_room_exception_is_local(self):
        request={'entities':[{'entity_id':'kids__bed', 'room_id':'kids', 'sleeping_population':'child'},
                             {'entity_id':'master__bed', 'room_id':'master'}]}
        self.assertIsNone(self.reason(asset('Toddler Bed'), {'entity_id':'kids__bed','role':'bed','room_id':'kids'}, request))
        self.assertIsNotNone(self.reason(asset('Toddler Bed'), MASTER, request))

    def test_child_request_never_allows_lounger(self):
        self.assertIsNotNone(self.reason(asset('Outdoor Lounger'), dict(MASTER, sleeping_population='child')))

    def test_adult_bed_and_mixed_room_tags_survive_unverified_physics(self):
        candidate=asset('Fresno Single Bed')
        candidate['source_semantic_evidence']['authored_source'].update(room_annotations='bedroom,kids room',has_multiple_objects=True)
        candidate['source_semantic_evidence']['import_scope']={'kind':'whole_imported_runtime_file','asset_granularity':'compound_set','separate_member_placement_qualified':False}
        self.assertIsNone(self.reason(candidate))
        self.assertIsNone(self.reason(asset('Allegro Bedstead 135x190cm')))

    def test_bed_with_headboard_is_not_a_detached_headboard(self):
        candidate=asset('Min Bed w/ Plexi Headboard-Full - White.Clear',synset=None,category=None)
        self.assertIsNone(self.reason(candidate))
        self.assertEqual(self.reason(asset('Oak Headboard',synset=None,category=None)),
                         'semantic_bed_component_or_accessory')

    def test_detached_member_scope_not_promoted(self):
        candidate=asset('Allegro Bedstead 135x190cm')
        candidate['source_semantic_evidence']['import_scope']={'kind':'component','separate_member_placement_qualified':False}
        self.assertEqual(self.reason(candidate), 'semantic_unqualified_component_scope')

    def test_legacy_string_import_scope_remains_supported(self):
        candidate=asset('Allegro Bedstead 135x190cm')
        candidate['source_semantic_evidence']['import_scope']='whole_object'
        self.assertIsNone(self.reason(candidate))

    def test_exhausted_domain_stays_empty(self):
        candidates=[asset('Outdoor Lounger'),asset('Toddler Bed')]
        self.assertEqual([c for c in candidates if self.reason(c) is None], [])

    def test_remaining_domain_natural_fallback_and_no_mutation(self):
        candidates=[asset('Outdoor Lounger'),asset('Toddler Bed'),asset('Allegro Bedstead 135x190cm')]
        before=copy.deepcopy(candidates)
        self.assertEqual([c['asset_id'] for c in candidates if self.reason(c) is None], [candidates[-1]['asset_id']])
        self.assertEqual(candidates,before)

    def test_unrelated_roles_unchanged(self):
        self.assertIsNone(self.reason(asset('Outdoor Lounger'),dict(MASTER,role='armchair')))

    def test_non_source_reader_does_not_break_unrelated_roles(self):
        from semantic_eligibility import source_semantic_evidence
        candidate=asset('Unclassified')
        evidence=source_semantic_evidence(SimpleNamespace(),candidate)
        self.assertIsNone(self.reason(candidate,dict(MASTER,role='desk'),evidence=evidence))
        self.assertEqual(self.reason(candidate,evidence=evidence),'semantic_source_evidence_unavailable')


class SourceRecordContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        evidence_file = Path(cls.temporary.name) / 'source-evidence.txt'
        evidence_file.write_text('synthetic source evidence')
        evidence_sha = hashlib.sha256(evidence_file.read_bytes()).hexdigest()
        transform = {
            'matrix_row_major': [1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1.],
            'units': 'm', 'up_axis': 'Z', 'handedness': 'right',
        }
        authored = (
            ('fixture:lounger', 'Outdoor Lounger', 'lounger.n.01', 'chair'),
            ('fixture:toddler-bed', 'Toddler Bed', 'bed.n.01', 'bed'),
            ('fixture:platform-bed', 'Platform Bed', 'bed.n.01', 'bed'),
            ('fixture:single-bed', 'Single Bed', 'bed.n.01', 'bed'),
        )
        cls.rows = []
        for asset_id, name, synset, category in authored:
            identity = {
                'source': {'status': 'verified', 'value': {'sha256': evidence_sha, 'uri': str(evidence_file)}},
                'runtime': {'status': 'verified', 'value': {'sha256': evidence_sha, 'uri': str(evidence_file)}},
                'canonical_transform': {'status': 'verified', 'value': transform},
                'dependencies': {'status': 'verified', 'value': []},
            }
            attributes = {
                'pose_qualification': {'status': 'measured', 'provenance': {
                    'authored_orientation_readback': {
                        'source_name': name, 'wordnet_synset': synset, 'source_category': category,
                    }}, 'value': {}},
                'semantic_role': {'status': 'measured', 'value': {'physical_function_verified': False}},
                'geometry': {'status': 'measured', 'value': {'dimensions_xyz_m': [1.8, .9, .8]}},
                'quality': {'status': 'measured', 'value': {}},
                'functional_front': {'status': 'measured', 'value': {
                    'axis_frame': 'labelled_canonical_camera_frame',
                    'visual': {'axis': '+Y', 'confidence': .95}}},
            }
            cls.rows.append({
                'asset_id': asset_id, 'record_id': 'record:' + asset_id,
                'identity': identity, 'attributes': attributes,
                'evidence_registry': {
                    key: {'uri': str(evidence_file), 'sha256': evidence_sha}
                    for key in ('authored_semantic_record', 'authored_semantic_csv', 'direct_scope')
                },
                'scope': {'status': 'measured', 'value': {}},
                'processing': {'pool_status': 'prepared'},
            })

    def candidate(self,row):
        return {'asset_id':row['asset_id'], 'pool_candidate_key':'prepared:'+row['record_id'],
                'asset_sha256':row['identity']['source']['value']['sha256'],
                'runtime_sha256':row['identity']['runtime']['value']['sha256'],
                'canonical_transform':row['identity']['canonical_transform']['value']['matrix_row_major'],
                'canonical_path':row['identity']['source']['value']['uri'],
                'canonical_front_axis':'+Y', 'category':'bed','normalized_category':'bed','display_name':row['asset_id'],
                'dimensions_m':row['attributes']['geometry']['value']['dimensions_xyz_m']}

    def reader(self,rows):
        from stage_checkpoint import HashMemo
        return SimpleNamespace(by_asset={r['asset_id']:[r] for r in rows},
            sha256='test-sealed-release',scope='test-scope',delivery={'status':'prepared','release':'test'},
            memo=HashMemo(),used={},field=lambda row,section,name,*args,**kwargs:row[section][name]['value'])

    def test_source_semantic_evidence_preserves_record_identity(self):
        from semantic_eligibility import source_semantic_evidence,candidate_suitability
        reader=self.reader(self.rows)
        before=copy.deepcopy(self.rows)
        expected={'Outdoor Lounger':'semantic_source_class_conflicts_with_bed',
                  'Toddler Bed':'semantic_child_bed_requires_child_request',
                  'Platform Bed':None,'Single Bed':None}
        for row in self.rows:
            c=self.candidate(row)
            e=source_semantic_evidence(reader,c)
            name=e['authored_source']['source_name']
            self.assertEqual(candidate_suitability(MASTER,c,{},e),expected[name])
            self.assertFalse(e['semantic_role']['physical_function_verified'])
            self.assertEqual(e['record_id'],row['record_id'])
            self.assertEqual(e['evidence_references']['authored_semantic_csv']['sha256'],
                             row['evidence_registry']['authored_semantic_csv']['sha256'])
        self.assertEqual(before,self.rows)

    def test_actual_toddler_allowed_only_for_requested_child_bed(self):
        from semantic_eligibility import source_semantic_evidence,candidate_suitability
        row=next(r for r in self.rows if r['asset_id']=='fixture:toddler-bed')
        c=self.candidate(row)
        e=source_semantic_evidence(self.reader([row]),c)
        child={'entity_id':'kids__bed','role':'bed','room_id':'kids_room'}
        self.assertIsNone(candidate_suitability(child,c,{},e))

    def test_source_consumer_rejects_before_front_or_geometry(self):
        from source_attribute_consumer import consume
        reader=self.reader(self.rows)
        reader.field=lambda *a,**k:self.fail('invalid bed reached geometry/front consumption')
        for row in self.rows:
            if row['asset_id'] in {'fixture:lounger', 'fixture:toddler-bed'}:
                result,reason=consume(reader,self.candidate(row),{},MASTER,False)
                self.assertIsNone(result)
                self.assertTrue(reason.startswith('semantic_'))

    def test_actual_adult_source_consumer_preserves_semantic_evidence(self):
        from source_attribute_consumer import consume
        for row in self.rows:
            if row['asset_id'] in {'fixture:platform-bed', 'fixture:single-bed'}:
                evidence,reason=consume(self.reader([row]),self.candidate(row),{},MASTER,False)
                self.assertIsNone(reason)
                self.assertIn('source_semantics',evidence['consumed_fields'])
                self.assertTrue(evidence['source_semantic_evidence']['authored_source']['source_name'])

    def test_exact_identity_required_for_source_lookup(self):
        from semantic_eligibility import source_semantic_evidence,candidate_suitability
        row=self.rows[0];c=self.candidate(row);c['asset_sha256']='changed'
        evidence=source_semantic_evidence(self.reader([row]),c)
        self.assertEqual(candidate_suitability(MASTER,c,{},evidence),'semantic_source_evidence_unavailable')

    def test_source_reference_changed_is_not_accepted(self):
        from semantic_eligibility import source_semantic_evidence
        row=copy.deepcopy(self.rows[0])
        row['evidence_registry']['direct_scope']['sha256']='changed'
        with self.assertRaisesRegex(ValueError,'semantic_source_evidence_bytes_changed'):
            source_semantic_evidence(self.reader([row]),self.candidate(row),verify_files=True)


if __name__=='__main__':
    unittest.main()
