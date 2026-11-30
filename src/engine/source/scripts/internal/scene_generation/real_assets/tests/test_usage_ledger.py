import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class LedgerTests(unittest.TestCase):
    def test_only_commit_counts_and_is_idempotent(self):
        import usage_ledger as ledger
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'usage.json'
            self.assertEqual(ledger.read_counts(path),{})
            self.assertTrue(ledger.commit(path,'scene','digest',['chair','chair']))
            self.assertFalse(ledger.commit(path,'scene','digest',['chair','chair']))
            self.assertEqual(ledger.read_counts(path),{'chair':2})
            with self.assertRaises(ValueError):
                ledger.commit(path,'scene','changed',['chair'])

    def test_matching_chairs_count_as_one_suite(self):
        import usage_ledger as ledger
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'usage.json'
            choices = [dict(asset_id='chair',role='dining_chair',room_id='dining') for _ in range(4)]
            ledger.commit(path,'scene','digest',choices)
            self.assertEqual(ledger.read_counts(path),{'chair':1})

    def test_accepted_scene_revision_replaces_counts_without_inflation(self):
        import usage_ledger as ledger
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'usage.json'
            ledger.commit(path,'scene','first',['chair','wall:one','door:one'])
            self.assertTrue(ledger.commit(path,'scene','second',['chair','wall:two','door:one'],replace_scene=True))
            self.assertEqual(ledger.read_counts(path),{'chair':1,'wall:two':1,'door:one':1})
            self.assertFalse(ledger.commit(path,'scene','second',['chair','wall:two','door:one'],replace_scene=True))
