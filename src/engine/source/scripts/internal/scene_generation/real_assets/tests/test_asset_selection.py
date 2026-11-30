
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bind_fixed_layout as binding


class SelectionTests(unittest.TestCase):
    def test_seed_and_input_order(self):
        entity = dict(entity_id='chair', role='dining_chair', dimensions_m=[1,1,1])
        candidates = [dict(asset_id=str(i), category='chair', canonical_path='/'+str(i), dimensions_m=[1,1,1]) for i in range(5)]
        selected = lambda seed, pool: binding.choose_candidate(entity, pool, seed=seed)[0]['asset_id']
        self.assertEqual(selected(3,candidates),selected(3,list(reversed(candidates))))
        self.assertGreater(len({selected(seed,candidates) for seed in range(20)}),1)

    def test_reuse_lowers_weight(self):
        from asset_selection import selection_weight
        item = dict(asset_id='chair', quality_tier='A')
        self.assertGreater(selection_weight(item,1,0,.75),selection_weight(item,1,4,.75))

    def test_probe_rejection_retains_remaining_order(self):
        entity = dict(entity_id='chair', role='dining_chair', dimensions_m=[1,1,1])
        candidates = [dict(asset_id=str(i), category='chair', canonical_path='/'+str(i), dimensions_m=[1,1,1]) for i in range(5)]
        before, after = {}, {}
        binding.choose_candidate(entity,candidates,seed=9,selection_report=before)
        rejected = before['weighted_order'][0]['asset_id']
        candidates = [dict(item,probe_rejected='bad_mesh') if item['asset_id'] == rejected else item for item in candidates]
        binding.choose_candidate(entity,candidates,seed=9,selection_report=after)
        self.assertEqual([r['identity'] for r in before['weighted_order'][1:]],[r['identity'] for r in after['weighted_order']])

    def test_suite_preference_is_subject_to_hard_gates(self):
        from asset_selection import stable_identity
        entity = dict(entity_id='chair',role='dining_chair',dimensions_m=[1,1,1])
        preferred = dict(asset_id='suite',category='chair',canonical_path=_fixture_path('suite'),dimensions_m=[1,1,1])
        other = dict(preferred,asset_id='other',canonical_path=_fixture_path('other'))
        self.assertEqual(binding.choose_candidate(entity,[preferred,other],preferred_identity=stable_identity(preferred))[0]['asset_id'],'suite')
        report = {}
        self.assertEqual(binding.choose_candidate(entity,[dict(preferred,probe_rejected='bad'),other],preferred_identity=stable_identity(preferred),selection_report=report)[0]['asset_id'],'other')
        self.assertTrue(report['suite_break'])

    def test_probe_dimension_updates_preserve_frozen_replay_order(self):
        entity = dict(entity_id='chair',role='dining_chair',dimensions_m=[1,1,1])
        candidates = [dict(asset_id=str(i),category='chair',canonical_path='/'+str(i),dimensions_m=[1,1,1]) for i in range(4)]
        first,second = {},{}
        binding.choose_candidate(entity,candidates,seed=3,selection_report=first)
        replay = [row['identity'] for row in first['weighted_order']]
        revised = [dict(item,dimensions_m=[1,.2,1]) if item['asset_id'] == first['weighted_order'][0]['asset_id'] else item for item in candidates]
        binding.choose_candidate(entity,revised,seed=3,selection_report=second,replay_order=replay)
        self.assertEqual(replay,[row['identity'] for row in second['weighted_order']])
