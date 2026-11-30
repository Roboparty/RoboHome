import json
import math
import unittest
from pathlib import Path

import dynamic_retrieval as dr


class AssetBlocklistTest(unittest.TestCase):
    def test_blocklist_loaded(self):
        rows = json.loads(Path(dr.__file__).with_name('asset_blocklist.json').read_text())
        self.assertTrue(rows and all(r['asset_id'] and r['reason'] for r in rows))
        self.assertEqual(dr.ASSET_BLOCKLIST, frozenset(r['asset_id'] for r in rows))
        self.assertIn('hssd:objects/0/0c22fc3147a2787e85cedfbf231aa45cdc08e25e', dr.ASSET_BLOCKLIST)

    def test_band_groups_close_scores(self):
        band = lambda s: math.floor(s / dr.SCORE_BAND)
        self.assertGreater(dr.SCORE_BAND, 0)
        self.assertEqual(band(0.0), band(dr.SCORE_BAND * 0.99))
        self.assertLess(band(0.0), band(dr.SCORE_BAND * 1.01))


if __name__ == '__main__':
    unittest.main()
