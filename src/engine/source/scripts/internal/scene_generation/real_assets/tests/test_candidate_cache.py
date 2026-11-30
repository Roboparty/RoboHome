import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import bind_fixed_layout as binding


class CandidateCacheTests(unittest.TestCase):
    def test_legacy_source_pool_is_reused_across_shell_only_changes(self):
        from stage_checkpoint import HashMemo,atomic_json,fingerprint
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library,helpers,cache = root/'library',root/'helpers',root/'cache'
            (library/'registry').mkdir(parents=True)
            helpers.mkdir()
            cache.mkdir()
            (library/'registry/asset_index.sqlite3').write_bytes(b'index')
            (library/'registry/manifest.json').write_text('{}')
            generator = helpers/'rhg_task_contract_generate_v16_1p_procedural_pure.py'
            generator.write_text('def load_asset_pools_v16_13(): return []\n')
            shell = helpers/'build_native_shell_blender_v16_1g.py'
            shell.write_text('def build_one(): return "full"\n')
            source_helper = helpers/'source_admission.py'
            source_helper.write_text('def admit(): return True\n')
            memo = HashMemo()
            identity = {'schema':3,'library':memo.hashes([library/'registry/asset_index.sqlite3',library/'registry/manifest.json']),
                'binder_retrieval':binding.retrieval_implementation_fingerprint(),
                'generator_retrieval':binding.generator_retrieval_fingerprint(generator),
                'retrieval':memo.hashes([shell,source_helper])}
            key = fingerprint(identity)
            pool = cache/('candidate_pool_'+key+'.json')
            atomic_json(pool,{'candidates':[{'asset_id':'all_qualified_sources'}],'diagnostics':{'source':'original_pool'}})
            atomic_json(cache/('candidate_pool_'+key+'.receipt.json'),{'identity':identity,'pool_sha256':memo.digest(pool)})
            shell.write_text('def build_one(): return "shell"\n')
            with patch.dict(os.environ,{'RHG_CANDIDATE_CACHE_DIR':str(cache)}), \
                 patch.object(binding,'_retrieve_candidates',return_value=([{'asset_id':'new_pool'}],{})) as retrieve:
                candidates,report = binding.load_candidates(library,helpers,root/'scene')
                self.assertEqual(candidates,[{'asset_id':'all_qualified_sources'}])
                self.assertTrue(report['cache_hit'])
                self.assertTrue(report['compatible_legacy_pool_reused'])
                self.assertEqual(retrieve.call_count,0)
                source_helper.write_text('def admit(): return False\n')
                _,changed = binding.load_candidates(library,helpers,root/'changed')
                self.assertFalse(changed['cache_hit'])
                self.assertEqual(retrieve.call_count,1)

    def test_annotation_matching_changes_do_not_invalidate_source_retrieval(self):
        source=Path(binding.__file__).read_text()
        changed=source.replace('return key in roles if roles else None','return bool(roles) and key in roles')
        self.assertNotEqual(source,changed)
        self.assertEqual(binding.retrieval_implementation_fingerprint(source),binding.retrieval_implementation_fingerprint(changed))

    def test_reuses_normalized_pool_and_invalidates_changed_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library,helpers = root/'library',root/'helpers'
            (library/'registry').mkdir(parents=True)
            helpers.mkdir()
            index = library/'registry/asset_index.sqlite3'
            index.write_bytes(b'index-v1')
            (library/'registry/manifest.json').write_text('{}')
            generator=helpers/'rhg_task_contract_generate_v16_1p_procedural_pure.py'
            generator.write_text('def load_asset_pools_v16_13(): return []\n')
            shell = helpers/'build_native_shell_blender_v16_1g.py'
            shell.write_text('def build_one(): return "full"\n')
            candidates = [dict(asset_id='z',quality_tier='A'),dict(asset_id='a',quality_score=.4)]
            with patch.dict(os.environ,{'RHG_CANDIDATE_CACHE_DIR':str(root/'cache')}),patch.object(binding,'_retrieve_candidates',return_value=(candidates,{'source':'real-library'})) as retrieve:
                first,first_report = binding.load_candidates(library,helpers,root/'scene1')
                second,second_report = binding.load_candidates(library,helpers,root/'scene2')
                self.assertEqual(first,second)
                self.assertFalse(first_report['cache_hit'])
                self.assertTrue(second_report['cache_hit'])
                self.assertEqual(retrieve.call_count,1)
                shell.write_text('def build_one(): return "shell"\n')
                _,shell_report=binding.load_candidates(library,helpers,root/'shell_change')
                self.assertTrue(shell_report['cache_hit'])
                self.assertEqual(retrieve.call_count,1)
                generator.write_text(generator.read_text()+'\ndef generate_layout(): return "new layout"\n')
                _,layout_report=binding.load_candidates(library,helpers,root/'layout_change')
                self.assertTrue(layout_report['cache_hit'])
                self.assertEqual(retrieve.call_count,1)
                generator.write_text(generator.read_text().replace('return []','return [{}]'))
                _,retrieval_report=binding.load_candidates(library,helpers,root/'retrieval_change')
                self.assertFalse(retrieval_report['cache_hit'])
                self.assertEqual(retrieve.call_count,2)
                index.write_bytes(b'index-v2')
                binding.load_candidates(library,helpers,root/'scene3')
                self.assertEqual(retrieve.call_count,3)
