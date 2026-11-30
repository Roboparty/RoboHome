"""_release_records through the verified offset index returns exactly the full-scan result."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation/real_assets'))
import native_asset_activation as activation


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class IndexedReleaseRecordsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.records = root / 'records.jsonl'
        rows = [dict(schema_version='1.0.0', scope_sha256='scope', record_id='r%d' % i,
                     asset_id='asset%d' % (i // 2), attributes={'n': i}) for i in range(9)]
        self.records.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        self.delivery = root / 'delivery.json'
        self.delivery.write_text(json.dumps(dict(scope_sha256='scope', artifacts={'records.jsonl': dict(
            uri=str(self.records), sha256=sha(self.records))})))
        self.spec = dict(delivery=str(self.delivery), sha256=sha(self.delivery))
        self.cache = root / 'index_cache'

    def run_lookup(self, wanted, indexed):
        env = dict(os.environ)
        env.pop('RHG_ATTRIBUTE_INDEX_CACHE', None)
        if indexed:
            env['RHG_ATTRIBUTE_INDEX_CACHE'] = str(self.cache)
        with patch.dict(os.environ, env, clear=True):
            return activation._release_records(self.spec, wanted)

    def test_index_matches_full_scan(self):
        wanted = {'asset0', 'asset3', 'asset4', 'missing'}
        scan = self.run_lookup(wanted, False)
        first = self.run_lookup(wanted, True)    # builds the index
        second = self.run_lookup(wanted, True)   # index cache hit
        self.assertEqual(scan, first)
        self.assertEqual(scan, second)
        self.assertEqual([r['record']['record_id'] for r in scan['asset0']], ['r0', 'r1'])
        self.assertEqual(scan['missing'], [])
        self.assertTrue(any(self.cache.glob('*.index.json')))

    def test_changed_records_are_rejected(self):
        self.run_lookup({'asset0'}, True)
        self.records.write_text(self.records.read_text().replace('"n": 0', '"n": 7'))
        with self.assertRaises(ValueError):
            self.run_lookup({'asset0'}, True)


if __name__ == '__main__':
    unittest.main()
