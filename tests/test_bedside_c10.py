"""[claude] Minimal checks for C10 additions: stable source permutation and bed blocklist."""
import json, unittest
from pathlib import Path
import bedside_recovery as br

BED = 'hssd:objects/9/9698b67f0b863ee3d6d761478c2aac4f2e06310f'


class T(unittest.TestCase):
    def test_permutation_only(self):
        rows = [dict(asset_id=a) for a in 'abcd']
        out = br.prioritize_sources(rows, ['c', 'zzz'])
        self.assertEqual([r['asset_id'] for r in out], ['c', 'a', 'b', 'd'])
        self.assertEqual(br.prioritize_sources(rows, None), rows)
        self.assertEqual(br.prioritize_sources(rows, [1]), rows)

    def test_no_policy_no_hint(self):
        import os
        old = os.environ.pop('RHG_LAYOUT_RECOVERY_POLICY', None)
        try:
            self.assertIsNone(br.recommend_bedside_sources('/x', '/x', {'report': {}}, {}, {}, {}, {}, {}, '/x'))
        finally:
            if old is not None: os.environ['RHG_LAYOUT_RECOVERY_POLICY'] = old

    def test_bed_blocked(self):
        import dynamic_retrieval
        self.assertIn(BED, dynamic_retrieval.ASSET_BLOCKLIST)


if __name__ == '__main__':
    unittest.main()
