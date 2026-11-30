import ast
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))
import bind_fixed_layout as binding
from stage_checkpoint import HashMemo,atomic_json,fingerprint


class SemanticCacheMigrationTests(unittest.TestCase):
    def historical_source(self):
        tree=ast.parse((CODE/'bind_fixed_layout.py').read_text())
        tree.body=[node for node in tree.body if getattr(node,'name',None)!='semantic_match']
        class LegacyNames(ast.NodeTransformer):
            def visit_Name(self,node):
                if node.id=='source_semantic_match':node.id='semantic_match'
                return node
            def visit_FunctionDef(self,node):
                if node.name=='source_semantic_match':node.name='semantic_match'
                return self.generic_visit(node)
        return ast.unparse(LegacyNames().visit(tree))

    def setUp(self):
        spec=importlib.util.spec_from_file_location('semantic_migration',CODE/'diagnostics/migrate_semantic_candidate_cache.py')
        self.module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def fixture(self,root):
        library,helpers,cache=root/'library',root/'helpers',root/'cache'
        (library/'registry').mkdir(parents=True)
        (helpers/'base').mkdir(parents=True)
        cache.mkdir()
        for path in (library/'registry/asset_index.sqlite3',library/'registry/manifest.json',helpers/'helper.py',helpers/'base/base.py'):
            path.write_text('revision')
        tree=ast.parse(self.historical_source())
        tree.body=[n for n in tree.body if getattr(n,'name',None)!='classified_source_category']
        semantic=next(n for n in tree.body if getattr(n,'name',None)=='semantic_match')
        semantic.body=semantic.body[3:]
        old=root/'old_binding.py'
        old.write_text(ast.unparse(tree))
        memo=HashMemo()
        identity={'schema':2,'library':memo.hashes([library/'registry/asset_index.sqlite3',library/'registry/manifest.json']),
                  'retrieval':memo.hashes([helpers/'helper.py',helpers/'base/base.py']),
                  'binder_retrieval':binding.retrieval_implementation_fingerprint(old.read_text())}
        pool=cache/('candidate_pool_'+fingerprint(identity)+'.json')
        atomic_json(pool,{'candidates':[{'asset_id':'lamp','category':'table lamp desk lamp bedside lamp lighting'}],'diagnostics':{}})
        digest=memo.digest(pool)
        atomic_json(pool.with_name(pool.stem+'.receipt.json'),{'identity':identity,'pool_sha256':digest})
        return library,helpers,cache,old,pool,digest

    def test_verified_superset_migration_preserves_pool_and_new_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            args=self.fixture(Path(tmp))
            synthetic_code = Path(tmp) / 'synthetic_code'
            synthetic_code.mkdir()
            binder = self.historical_source().replace("'armchair': {'armchair'}, ", '')
            (synthetic_code / 'bind_fixed_layout.py').write_text(binder)
            with patch.object(self.module, 'CODE', synthetic_code):
                report=self.module.migrate(*args)
            self.assertTrue(report['passed'])
            self.assertTrue(args[4].is_file())
            target=Path(report['destination'])
            self.assertEqual(target.read_bytes(),args[4].read_bytes())
            candidate=json.loads(target.read_text())['candidates'][0]
            self.assertFalse(binding.semantic_match('vanity',candidate))
            self.assertTrue(binding.semantic_match('lamp',candidate))

    def test_expanded_armchair_admission_requires_pool_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            args=self.fixture(Path(tmp))
            with self.assertRaisesRegex(ValueError, 'approved rejection-only guard'):
                self.module.migrate(*args)

    def test_rejects_other_retrieval_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            args=self.fixture(Path(tmp))
            changed=args[3].read_text().replace("LIMIT 128","LIMIT 127")
            args[3].write_text(changed)
            with self.assertRaises(ValueError): self.module.migrate(*args)

    def test_proof_rejects_loosened_guard_changed_legacy_and_impure_classifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            args=self.fixture(Path(tmp))
            old=args[3].read_text()
            new=(CODE/'bind_fixed_layout.py').read_text()
            variants=[new.replace('if classified and key not in compatible[classified]:','if False:'),
                      new.replace("('bedside', 'bed sheet', 'bedcover')","('bedside', 'bed sheet')"),
                      new.replace("category = ' '.join", "candidate.clear()\n    category = ' '.join")]
            for variant in variants:
                with self.subTest(variant=variant[:30]),self.assertRaises(ValueError):
                    self.module.restrictive_proof(old,variant)

    def test_rejects_hash_receipt_library_and_helper_mutations(self):
        for mutation in ('pool','expected_hash','receipt','library','helpers'):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmp:
                args=list(self.fixture(Path(tmp)))
                if mutation=='pool': args[4].write_text('{}')
                elif mutation=='expected_hash': args[5]='0'*64
                elif mutation=='receipt': args[4].with_name(args[4].stem+'.receipt.json').write_text('{}')
                elif mutation=='library': (args[0]/'registry/manifest.json').write_text('changed')
                else: (args[1]/'helper.py').write_text('changed')
                with self.assertRaises((ValueError,KeyError)): self.module.migrate(*args)


if __name__=='__main__': unittest.main()
