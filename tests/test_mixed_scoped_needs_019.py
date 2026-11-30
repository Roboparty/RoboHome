"""Task 019: scoped discovery must coexist with complete-role discovery."""
import copy
import itertools
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import dynamic_retrieval as retrieval
from style_candidate_pools import scope_needs
from test_asset_retrieval_audit import DDL


class MixedScopedNeedsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'mixed #?.sqlite3'
        with sqlite3.connect(self.path) as db:
            db.executescript(DDL + '''
                CREATE TABLE retrieval_styles(style_id TEXT PRIMARY KEY, name_zh TEXT);
                CREATE TABLE style_role_candidates(
                    style_id TEXT, role TEXT, asset_id TEXT, membership_status TEXT,
                    PRIMARY KEY(style_id, role, asset_id));
                CREATE INDEX style_members_by_asset ON style_role_candidates(asset_id);
            ''')
            db.execute('INSERT INTO metadata VALUES (?, ?)', ('manifest', json.dumps({
                'schema': 'rhg.annotation_integration.v1'})))
            db.executemany('INSERT INTO retrieval_styles VALUES (?, ?)',
                           [('modern', '现代'), ('traditional', '传统')])
        self.add_asset('modern_sofa', 'sofa', 'modern', width=2.)
        self.add_asset('traditional_sofa', 'sofa', 'traditional', width=2.8)
        self.hard = dict(entity_id='hard', role='sofa', domain_style_ids=['modern'])
        self.soft = dict(entity_id='soft', role='sofa', style_policy='soft',
                         preferred_style_ids=['traditional'], target_width_m=2.)

    def add_asset(self, asset_id, role, style, width=2.):
        raw = dict(asset_id=asset_id, category=role, dimensions_m=[width, 1., .8],
                   dimensions_frame='canonical_z_up', canonical_front_axis='-Y',
                   style_tags=[style])
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO annotations VALUES (?, 1, 0, 0, ?, ?, ?)',
                       (asset_id, role, '[]', json.dumps(raw)))
            db.execute('INSERT INTO style_role_candidates VALUES (?, ?, ?, ?)',
                       (style, role, asset_id, 'reviewed'))

    def retrieve(self, needs):
        before = copy.deepcopy(needs)
        result = retrieval.retrieve_candidates(self.path, needs, seed=19, batch_size=4)
        self.assertEqual(needs, before)
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(result['errors'], [])
        self.assertEqual([row['entity_id'] for row in result['needs']],
                         [need['entity_id'] for need in needs])
        return {row['entity_id']: row for row in result['needs']}

    def assert_assets(self, report, expected):
        for field in ('ranked_assets', 'hits'):
            self.assertEqual([row['asset_id'] for row in report[field]], expected)
        self.assertEqual(report['full_match_count'], len(expected))

    def test_child_soft_preference_and_hard_domain_share_a_role_in_either_order(self):
        needs = scope_needs([
            dict(entity_id='hard', role='sofa'),
            dict(self.soft, children_room_style_preference='children_room'),
        ], dict(style_ids=['modern'], mode='random'), self.path)
        self.assertEqual(needs[0]['domain_style_ids'], ['modern'])
        self.assertNotIn('domain_style_ids', needs[1])
        for ordered in itertools.permutations(needs):
            with self.subTest(order=[need['entity_id'] for need in ordered]):
                reports = self.retrieve(list(ordered))
                self.assert_assets(reports['hard'], ['modern_sofa'])
                self.assertNotIn('style_domain_fallback', reports['hard'])
                self.assert_assets(reports['soft'], ['traditional_sofa', 'modern_sofa'])
                self.assertEqual([row['style_rank']['tier']
                                  for row in reports['soft']['ranked_assets']], [0, 2])
                self.assertEqual(reports['soft']['domain_scope'], 'complete_role_domain')

    def test_mixed_batch_matches_individual_need_reports(self):
        expected = {need['entity_id']: self.retrieve([need])[need['entity_id']]
                    for need in (self.hard, self.soft)}
        for ordered in itertools.permutations([self.hard, self.soft]):
            with self.subTest(order=[need['entity_id'] for need in ordered]):
                self.assertEqual(self.retrieve(list(ordered)), expected)

    def test_multiple_hard_styles_stay_separate_from_soft_and_legacy_pools(self):
        traditional = dict(self.hard, entity_id='other_hard', domain_style_ids=['traditional'])
        legacy = dict(entity_id='legacy', role='sofa', style_tags=['traditional'])
        for ordered in itertools.permutations([self.hard, traditional, self.soft, legacy]):
            with self.subTest(order=[need['entity_id'] for need in ordered]):
                reports = self.retrieve(list(ordered))
                self.assert_assets(reports['hard'], ['modern_sofa'])
                self.assert_assets(reports['other_hard'], ['traditional_sofa'])
                self.assert_assets(reports['soft'], ['traditional_sofa', 'modern_sofa'])
                self.assert_assets(reports['legacy'], ['traditional_sofa', 'modern_sofa'])

    def test_mixed_roles_do_not_hide_an_unscoped_role(self):
        self.add_asset('traditional_chair', 'dining_chair', 'traditional')
        for policy in ('hard', 'soft'):
            unscoped = dict(self.soft, role='dining_chair', style_policy=policy)
            for ordered in itertools.permutations([self.hard, unscoped]):
                with self.subTest(policy=policy, order=[n['entity_id'] for n in ordered]):
                    reports = self.retrieve(list(ordered))
                    self.assert_assets(reports['hard'], ['modern_sofa'])
                    self.assert_assets(reports['soft'], ['traditional_chair'])

    def test_scoped_pin_does_not_restrict_soft_role_pool(self):
        pinned = dict(self.hard, asset_id='modern_sofa')
        for ordered in itertools.permutations([pinned, self.soft]):
            with self.subTest(order=[need['entity_id'] for need in ordered]):
                reports = self.retrieve(list(ordered))
                self.assert_assets(reports['hard'], ['modern_sofa'])
                self.assert_assets(reports['soft'], ['traditional_sofa', 'modern_sofa'])

    def test_explicit_style_pin_cannot_bypass_membership_in_a_mixed_batch(self):
        pinned = dict(self.hard, asset_id='traditional_sofa',
                      explicit_appearance={'style_tags': ['modern']})
        reports = self.retrieve([pinned, self.soft])
        self.assert_assets(reports['hard'], [])
        self.assertNotIn('style_domain_fallback', reports['hard'])
        self.assert_assets(reports['soft'], ['traditional_sofa', 'modern_sofa'])

    def test_empty_hard_domain_does_not_borrow_soft_memberships(self):
        self.add_asset('traditional_desk', 'desk', 'traditional')
        hard = dict(self.hard, role='desk', explicit_appearance={'style_tags': ['modern']})
        soft = dict(self.soft, role='desk')
        for ordered in itertools.permutations([hard, soft]):
            with self.subTest(order=[need['entity_id'] for need in ordered]):
                reports = self.retrieve(list(ordered))
                self.assert_assets(reports['hard'], [])
                self.assertNotIn('style_domain_fallback', reports['hard'])
                self.assert_assets(reports['soft'], ['traditional_desk'])

    def test_existing_empty_domain_fallback_is_unchanged_in_mixed_batch(self):
        self.add_asset('traditional_desk', 'desk', 'traditional')
        hard = dict(self.hard, role='desk')
        soft = dict(self.soft, role='desk')
        expected = self.retrieve([hard])['hard']
        self.assertEqual(expected['style_domain_fallback']['status'],
                         'cross_style_fallback_empty_style_domain')
        for ordered in itertools.permutations([hard, soft]):
            with self.subTest(order=[need['entity_id'] for need in ordered]):
                self.assertEqual(self.retrieve(list(ordered))['hard'], expected)

    def test_all_hard_needs_keep_original_style_domains(self):
        traditional = dict(self.hard, entity_id='other', domain_style_ids=['traditional'])
        reports = self.retrieve([self.hard, traditional])
        self.assert_assets(reports['hard'], ['modern_sofa'])
        self.assert_assets(reports['other'], ['traditional_sofa'])

    def test_all_soft_needs_keep_complete_pools_and_preference_order(self):
        modern = dict(self.soft, entity_id='other', preferred_style_ids=['modern'])
        reports = self.retrieve([self.soft, modern])
        self.assert_assets(reports['soft'], ['traditional_sofa', 'modern_sofa'])
        self.assert_assets(reports['other'], ['modern_sofa', 'traditional_sofa'])


if __name__ == '__main__':
    unittest.main()
