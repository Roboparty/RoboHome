import json
from pathlib import Path
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))
from diagnostics.migrate_candidate_cache import migrate
from stage_checkpoint import HashMemo, atomic_json


class MigrationTests(unittest.TestCase):
    def fixture(self,root):
        library,helpers,cache = root/'library',root/'helpers',root/'cache'
        (library/'registry').mkdir(parents=True)
        (helpers/'base').mkdir(parents=True)
        cache.mkdir()
        for name in ('asset_index.sqlite3','manifest.json'):
            (library/'registry'/name).write_bytes(b'frozen library')
        (helpers/'helper.py').write_text('value = 1\n')
        old = root/'old_binding.py'
        old.write_text((CODE/'bind_fixed_layout.py').read_text()+'\n# Previous full-module receipt\n')
        memo = HashMemo()
        identity = {'schema':1,'library':memo.hashes([library/'registry/asset_index.sqlite3',library/'registry/manifest.json']),
                    'retrieval':{**memo.hashes([helpers/'helper.py']),str((CODE/'bind_fixed_layout.py').resolve()):memo.digest(old)}}
        pool = cache/'candidate_pool_old.json'
        atomic_json(pool,{'candidates':[{'asset_id':'verified'}],'diagnostics':{}})
        atomic_json(cache/'candidate_pool_old.receipt.json',{'identity':identity,'pool_sha256':memo.digest(pool)})
        return library,helpers,cache,old,pool

    def test_verified_equivalent_retrieval_migrates_without_changing_pool(self):
        with tempfile.TemporaryDirectory() as tmp:
            library,helpers,cache,old,pool = self.fixture(Path(tmp).resolve())
            result = migrate(library,helpers,cache,old)
            self.assertTrue(result['passed'])
            self.assertEqual(pool.read_bytes(),Path(result['destination']).read_bytes())
            self.assertEqual(migrate(library,helpers,cache,old)['pool_sha256'],result['pool_sha256'])

    def test_changed_helper_or_corrupt_pool_cannot_be_migrated(self):
        with tempfile.TemporaryDirectory() as tmp:
            library,helpers,cache,old,pool = self.fixture(Path(tmp).resolve())
            (helpers/'helper.py').write_text('value = 2\n')
            with self.assertRaisesRegex(ValueError,'no matching verified'):
                migrate(library,helpers,cache,old)
            (helpers/'helper.py').write_text('value = 1\n')
            pool.write_text('{"candidates":[]}')
            with self.assertRaisesRegex(ValueError,'content hash mismatch'):
                migrate(library,helpers,cache,old)


if __name__ == '__main__':
    unittest.main()
