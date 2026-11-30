import copy
import unittest

from engine.real_test.projection_adapter import project_with_semantic_preservation


class ProjectionAdapterTests(unittest.TestCase):
    def test_projection_restores_procedural_kind_before_semantic_audit(self):
        source = {
            'entities': [{
                'entity_id': 'kitchen__vase__01__counter_decor',
                'role': 'vase',
                'procedural_kind': 'small_bowl',
                'asset_pool_key': 'vase',
            }]
        }
        request = {
            'entities': [{
                'entity_id': 'kitchen__vase__01__counter_decor',
                'role': 'vase',
                'asset_pool_key': 'vase',
            }]
        }

        def semantic_key(entity):
            return 'bowl' if entity.get('procedural_kind') == 'small_bowl' else entity['role']

        projected, audit = project_with_semantic_preservation(
            source, copy.deepcopy(request), semantic_key=semantic_key)

        self.assertEqual(projected['entities'][0]['procedural_kind'], 'small_bowl')
        self.assertEqual(audit['checked_count'], 1)
        self.assertEqual(audit['changed_count'], 1)
        self.assertEqual(audit['source_semantic_keys'], {'kitchen__vase__01__counter_decor': 'bowl'})
        self.assertEqual(audit['projected_semantic_keys'], {'kitchen__vase__01__counter_decor': 'bowl'})
        self.assertTrue(audit['passed'])

    def test_projection_rejects_conflicting_semantic_hint(self):
        source = {'entities': [{
            'entity_id': 'entity', 'role': 'vase', 'procedural_kind': 'small_bowl'}]}
        request = {'entities': [{
            'entity_id': 'entity', 'role': 'vase', 'procedural_kind': 'large_vase'}]}

        with self.assertRaisesRegex(ValueError, 'procedural_kind'):
            project_with_semantic_preservation(source, request,
                                                semantic_key=lambda entity: entity['role'])
