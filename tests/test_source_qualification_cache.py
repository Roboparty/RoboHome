import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import trimesh
from source_qualification_cache import make_qualifier, reusable_result, precheck_candidates

HELPERS=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'
spec=importlib.util.spec_from_file_location('qualification_cache_test_native',HELPERS/'asset_collision_qualification.py')
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)

class SourceQualificationReuseTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.cache=self.root/'shared'
        box=trimesh.creation.box();box.update_faces(np.arange(len(box.faces)-1))
        path=self.root/'open.glb';box.export(path)
        sha=hashlib.sha256(path.read_bytes()).hexdigest()
        self.row=dict(asset_id='a',pool_candidate_key='a',canonical_path=str(path),runtime_path=str(path),
            asset_sha256=sha,runtime_sha256=sha,canonical_transform=np.eye(4).reshape(-1).tolist(),
            source_dependency_sha256={str(path):sha})

    def qualify(self,row=None,lookup=False):
        return make_qualifier(native,self.cache,lookup_only=lookup).qualify(
            row or self.row,fresh_source_verification=True)

    def test_two_generations_reuse_measured_negative_without_reader(self):
        first=self.qualify();self.assertTrue(reusable_result(first))
        with patch.object(native,'_glb_meshes',side_effect=AssertionError('expensive reader called')):
            second=self.qualify(lookup=True)
        self.assertTrue(second['cache_hit']);self.assertEqual(first['qualification_key'],second['qualification_key'])
        self.assertFalse(second['asset_defect_established'])

    def test_qualified_positive_reused_only_as_geometry_evidence(self):
        path=Path(self.row['runtime_path']);trimesh.creation.box().export(path)
        sha=hashlib.sha256(path.read_bytes()).hexdigest()
        self.row.update(asset_sha256=sha,runtime_sha256=sha,source_dependency_sha256={str(path):sha})
        self.assertTrue(self.qualify()['eligible'])
        with patch.object(native,'_glb_meshes',side_effect=AssertionError('reader called')):
            result=self.qualify(lookup=True)
        self.assertTrue(result['eligible']);self.assertTrue(result['cache_hit'])
        self.assertFalse(result['physical_proof_complete'])

    def test_valid_json_measurement_corruption_is_a_miss(self):
        result=self.qualify();path=self.cache/(result['qualification_key']+'.json')
        value=json.loads(path.read_text());value['measurement']['triangle_count']+=1
        path.write_text(json.dumps(value))
        self.assertFalse(reusable_result(self.qualify(lookup=True)))

    def test_source_bytes_changed_preserved_timestamp_never_reject(self):
        self.qualify();path=Path(self.row['runtime_path']);stat=path.stat()
        path.write_bytes(path.read_bytes()+b'x');os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        result=self.qualify(lookup=True)
        self.assertFalse(reusable_result(result));self.assertEqual(result['reason'],'source_hash_mismatch')

    def test_dependency_bytes_changed_preserved_timestamp_never_reject(self):
        dependency=self.root/'dependency';dependency.write_bytes(b'old')
        self.row['source_dependency_sha256'][str(dependency)]=hashlib.sha256(b'old').hexdigest()
        self.qualify();stat=dependency.stat();dependency.write_bytes(b'new');os.utime(dependency,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        self.assertFalse(reusable_result(self.qualify(lookup=True)))

    def test_policy_and_mapping_changes_miss(self):
        self.qualify()
        with patch.object(native,'POLICY','changed'):
            self.assertFalse(reusable_result(self.qualify(lookup=True)))
        row=copy.deepcopy(self.row);row['source_geometry_variant']='repaired'
        self.assertFalse(reusable_result(self.qualify(row,lookup=True)))
        q=make_qualifier(native,self.cache,lookup_only=True)
        q.frame_mappings={'a':dict(asset_id='a',asset_sha256=row['asset_sha256'],
            runtime_sha256=row['runtime_sha256'],runtime_path=row['runtime_path'],frame_nodes=['other'])}
        self.assertFalse(reusable_result(q.qualify(self.row,fresh_source_verification=True)))

    def test_missing_corrupt_or_budget_proof_not_reused(self):
        self.assertFalse(reusable_result(self.qualify(lookup=True)))
        result=self.qualify();path=self.cache/(result['qualification_key']+'.json')
        path.write_text('{bad');self.assertFalse(reusable_result(self.qualify(lookup=True)))
        self.qualify();bad=json.loads(path.read_text());bad.update(reason='mesh_budget_exceeded',status='unknown',eligible=False)
        path.write_text(json.dumps(bad));self.assertFalse(reusable_result(self.qualify(lookup=True)))
        path.unlink();q=make_qualifier(native,self.cache);q.max_triangles=1
        self.assertEqual(q.qualify(self.row,fresh_source_verification=True)['reason'],'mesh_budget_exceeded')
        self.assertEqual(list(self.cache.glob('*.json')),[])

    def test_dynamic_negative_avoids_preparation_and_exclusion_is_case_local(self):
        from dynamic_selection import prepare_dynamic_domains
        from test_dynamic_selection import fixture, discovery
        request,spec,catalog=fixture();catalog.pop('new')
        measured=self.qualify();preparations=[];initial_exclusions=[]
        def retrieve(*args,**kwargs):
            excluded=args[1][0].get('exclude_asset_ids',[])
            initial_exclusions.append(list(excluded))
            return discovery((),()) if 'new' in excluded else discovery()
        def bind(runtime,original):
            result=copy.deepcopy(original)
            for rule in result['furniture']:
                rule.update(candidate_record_ids=[],candidate_asset_ids=[])
            return result,dict(passed=True,empty_entities=['sofa'])
        def activate(runtime,rows,out):
            preparations.extend(rows)
            return dict(status='failed',assets=[dict(asset_id='new',status='failed',reason='geometry')])
        for generation,negative in enumerate(({}, {0:measured})):
            with patch('source_qualification_cache.precheck_candidates',return_value=negative):
                prepare_dynamic_domains({'annotation_index':'full.sqlite','artifact_cache_root':str(self.root)},
                    request,spec,self.root/str(generation),seed=1,retrieve=retrieve,bind=bind,
                    load_catalog=lambda runtime:catalog,activate=activate,qualify=lambda *args:None,
                    max_rounds=3)
            if generation==0:
                self.assertEqual(len(preparations),1)
                initial_exclusions.clear()
            else:
                self.assertEqual(len(preparations),1)
                self.assertEqual(initial_exclusions[0],[])

    def test_worker_qualifies_actual_staged_variant_not_discovery(self):
        import contextlib
        import io
        import native_collision_filter as worker
        import native_asset_activation as activation
        import prepared_artifact_cache
        source=self.root/'source';source.mkdir()
        payload=self.root/'input.json'
        payload.write_text(json.dumps(dict(output=str(self.root),candidates={'0':{'asset_id':'a'}},
            max_checks=10,artifact_cache_root=str(self.root),lookup_only=True,resolve_prepared=True,
            runtime={'attribute_release':'release'})))
        self.qualify()
        def stage(row,entries,runtime):
            self.assertEqual(entries,['selected-release'])
            return {'variant':'repaired'},None
        repaired=copy.deepcopy(self.row);repaired['source_geometry_variant']='repaired'
        sys.modules['asset_collision_qualification']=native
        with patch.object(activation,'_native_context',return_value=object()), \
             patch.object(activation,'_release_records',return_value={'a':['selected-release']}), \
             patch.object(activation,'_coerce_candidate',return_value={'asset_id':'a'}), \
             patch.object(activation,'_stage_candidate',side_effect=stage), \
             patch.object(prepared_artifact_cache,'lookup_prepared_candidate',return_value=repaired), \
             patch('source_qualification_cache.native_cache_dir',return_value=self.cache), \
             patch.object(native,'_glb_meshes',side_effect=AssertionError('must not measure cache miss')):
            captured=io.StringIO()
            with contextlib.redirect_stdout(captured):worker._worker(payload)
            result=json.loads(captured.getvalue())['records']['0']
        self.assertFalse(reusable_result(result));self.assertEqual(result['reason'],'shared_source_qualification_cache_miss')

    def test_precheck_uses_resolver_worker_and_keeps_scene_state_local(self):
        result=self.qualify()
        with patch('native_collision_filter.filter_source_solids',return_value={'records':{'0':result}}) as check:
            one=precheck_candidates({'artifact_cache_root':str(self.cache)},[{'asset_id':'discovery'}],self.root/'out')
            self.assertEqual(one,{0:result});self.assertTrue(check.call_args.kwargs['resolve_prepared'])
        with patch('native_collision_filter.filter_source_solids',return_value={'records':{}}):
            self.assertEqual(precheck_candidates({'artifact_cache_root':str(self.cache)},[{'asset_id':'repaired'}],self.root/'out2'),{})

if __name__=='__main__':unittest.main()
