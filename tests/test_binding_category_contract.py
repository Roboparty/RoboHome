"""One binding-category contract for retrieval (dynamic_selection) and the final room audit (room_program).

Found 2026-11-09 with retrieval v14 + release_10d (seed 1908412735): a kitchen island bound to the
kitchen_counter slot and a media console bound to the television slot passed selection and layout,
then failed the room audit with entity_semantics_changed; the overhead-storage slot (procedural kind
'upper_cabinet') could never pass because the catalogue has no 'upper_cabinet' category."""
import json
import unittest
from room_program import binding_allowed_categories, _binding_transition_fields
from dynamic_selection import _binding_category_reason


def hit(category):
    return {'asset_id': 'a', 'raw_record_json': json.dumps({'asset_id': 'a', 'category': category})}


class BindingCategoryContractTests(unittest.TestCase):
    def test_static_contract(self):
        self.assertEqual(binding_allowed_categories({'procedural_kind': 'upper_cabinet'}),
                         ('upper_cabinet', ('upper_cabinet', 'kitchen_wall_cabinet')))
        self.assertEqual(binding_allowed_categories({'procedural_kind': 'kitchen_upper_cabinet'})[1],
                         ('upper_cabinet', 'kitchen_wall_cabinet'))
        self.assertEqual(binding_allowed_categories({'procedural_kind': 'television'}), ('television', ('television',)))
        self.assertEqual(binding_allowed_categories({'procedural_kind': 'sink', 'category': 'sink'})[1], ('sink', 'bathroom_sink'))
        self.assertIsNone(binding_allowed_categories({'procedural_kind': 'something_else'}))

    def test_retrieval_rejects_what_the_audit_rejects(self):
        counter = {'entity_id': 'kitchen_counter', 'procedural_kind': 'kitchen_counter', 'category': 'kitchen_counter'}
        tv = {'entity_id': 'television', 'procedural_kind': 'television', 'category': 'television'}
        upper = {'entity_id': 'u', 'procedural_kind': 'upper_cabinet', 'category': 'upper_cabinet'}
        self.assertTrue(_binding_category_reason(counter, hit('kitchen_island')).startswith('binding_category_not_accepted'))
        self.assertTrue(_binding_category_reason(counter, hit('cabinet')))
        self.assertIsNone(_binding_category_reason(counter, hit('Kitchen Counter')))
        self.assertTrue(_binding_category_reason(tv, hit('media_console')))
        self.assertIsNone(_binding_category_reason(tv, hit('television')))
        self.assertIsNone(_binding_category_reason(upper, hit('kitchen_wall_cabinet')))
        self.assertTrue(_binding_category_reason(upper, hit('cabinet')))

    def test_source_dependent_and_unknown_slots_are_not_judged(self):
        self.assertIsNone(_binding_category_reason({'procedural_kind': 'bookcase'}, hit('shelf')))
        self.assertIsNone(_binding_category_reason({'procedural_kind': 'cooktop'}, hit('oven')))
        self.assertIsNone(_binding_category_reason({'procedural_kind': 'fallback_asset_pool_lamp', 'category': 'lamp'}, hit('malay_lamp_base')))
        self.assertIsNone(_binding_category_reason({'procedural_kind': 'unknown_kind'}, hit('anything')))
        self.assertIsNone(_binding_category_reason({'procedural_kind': 'television'}, {'asset_id': 'a'}))

    def test_audit_accepts_kitchen_wall_cabinet_for_upper_cabinet_slot(self):
        sha = 'a' * 64
        slot = {'entity_id': 'u', 'room_id': 'kitchen', 'role': 'cabinet', 'category': 'upper_cabinet',
                'procedural_kind': 'upper_cabinet', 'asset_id': None}
        bound = {'entity_id': 'u', 'room_id': 'kitchen', 'role': 'cabinet', 'category': 'kitchen_wall_cabinet',
                 'binding_semantic_key': 'upper_cabinet', 'asset_id': 'hssd:objects/0/x', 'asset_sha256': sha,
                 'runtime_sha256': sha, 'canonical_path': '/a.glb', 'runtime_path': '/a.glb',
                 'dimensions_m': [0.6, 0.35, 0.7], 'source_dimensions_m': [0.6, 0.35, 0.7]}
        manifest = {'fixed_layout_real_asset_binding': {'binding_phase': 'final', 'final_binding_passed': True,
                    'uniform_scale_only': True, 'preserve_source_materials': True}}
        self.assertEqual(_binding_transition_fields(slot, bound, manifest), ['procedural_kind', 'category', 'binding_semantic_key'])
        self.assertEqual(_binding_transition_fields(slot, dict(bound, category='cabinet'), manifest), ())

    def test_authored_slot_category_is_not_a_semantic_change(self):
        slot = {'procedural_kind': 'fallback_asset_pool_side_table', 'category': 'nightstand', 'role': 'side_table'}
        self.assertEqual(binding_allowed_categories(slot), ('side_table', ('side_table', 'nightstand')))
        self.assertIsNone(_binding_category_reason(slot, hit('nightstand')))
        self.assertTrue(_binding_category_reason(slot, hit('dresser')))


if __name__ == '__main__':
    unittest.main()
