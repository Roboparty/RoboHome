
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import itertools
import unittest

from engine.room_program import _floor_range_released, _FLOOR_RANGE_TRANSITION_FIELDS, _binding_transition_fields
from engine.run_chain import floor_range_released_support

OLD = dict(supported_by_entity_id='counter', support_entity_id='counter')
RANGE = dict(cooking_appliance_mode='floor_range', floor_range_counter_id='counter', base_z_m=0., support_type='floor')


class RoomContract(unittest.TestCase):
    def test_a_bound_floor_range_is_released(self):
        self.assertTrue(_floor_range_released(OLD, RANGE))

    def test_each_condition_is_required(self):
        for change in (dict(cooking_appliance_mode='counter_cooktop'), dict(floor_range_counter_id='other'),
                       dict(floor_range_counter_id=None), dict(base_z_m=.9), dict(base_z_m=.006), dict(support_type='surface'),
                       dict(support_type=None), dict(supported_by_entity_id='counter'), dict(support_entity_id='counter'),
                       dict(parent_entity_id='counter')):
            self.assertFalse(_floor_range_released(OLD, dict(RANGE, **change)), change)

    def test_an_entity_that_never_had_a_parent_is_not_a_release(self):
        self.assertFalse(_floor_range_released({}, RANGE))
        self.assertFalse(_floor_range_released(dict(supported_by_entity_id=None), RANGE))

    def test_only_layout_relation_and_support_type_may_differ(self):
        self.assertEqual(set(_FLOOR_RANGE_TRANSITION_FIELDS), {'layout_relation', 'support_type'})

    def test_it_agrees_with_the_saved_scene_contract_in_run_chain(self):
        # whenever the room audit calls it a release, the output contract does too, for both support keys
        values = dict(cooking_appliance_mode=['floor_range', 'counter_cooktop'], floor_range_counter_id=['counter', 'x', None],
                      base_z_m=[0., .9], support_type=['floor', 'surface'])
        keys = list(values)
        for combo in itertools.product(*values.values()):
            row = dict(zip(keys, combo))
            if _floor_range_released(OLD, row):
                for key in ('supported_by_entity_id', 'support_entity_id'):
                    self.assertTrue(floor_range_released_support(OLD, dict(row, **{key: None}), key), row)


class RangeCategoryBinding(unittest.TestCase):
    SLOT = dict(entity_id='stove', room_id='k', role='oven', procedural_kind='cooktop', category='stove', asset_id='procedural:cooktop')
    MANIFEST = dict(fixed_layout_real_asset_binding=dict(binding_phase='final', final_binding_passed=True, uniform_scale_only=True,
                                                        preserve_source_materials=True))

    def bound(self, **extra):
        row = dict(entity_id='stove', room_id='k', role='oven', binding_semantic_key='cooktop', asset_id='hssd:range', category='oven',
                   asset_sha256='a' * 64, runtime_sha256='b' * 64, canonical_path=_fixture_path('p'), runtime_path=_fixture_path('q'),
                   dimensions_m=[.9, .6, .9], source_dimensions_m=[.9, .6, .9], uniform_scale=1.)
        row.update(extra)
        return row

    def test_a_floor_range_catalogued_as_an_oven_is_a_recognised_binding(self):
        fields = _binding_transition_fields(self.SLOT, self.bound(cooking_appliance_mode='floor_range', floor_range_counter_id='counter'),
                                            self.MANIFEST)
        self.assertTrue(fields)

    def test_an_oven_without_the_floor_range_marker_is_still_not_a_cooktop(self):
        self.assertEqual(_binding_transition_fields(self.SLOT, self.bound(), self.MANIFEST), ())
        self.assertEqual(_binding_transition_fields(self.SLOT, self.bound(cooking_appliance_mode='floor_range'), self.MANIFEST), ())

    def test_a_counter_cooktop_category_still_binds(self):
        self.assertTrue(_binding_transition_fields(self.SLOT, self.bound(category='cooktop'), self.MANIFEST))

    def test_the_marker_does_not_open_other_categories(self):
        marked = dict(cooking_appliance_mode='floor_range', floor_range_counter_id='counter')
        self.assertEqual(_binding_transition_fields(self.SLOT, self.bound(category='refrigerator', **marked), self.MANIFEST), ())


class PlantCategoryBinding(unittest.TestCase):
    SLOT = dict(entity_id='p', room_id='k', role='plant', procedural_kind='plant', category='plant', asset_id='procedural:plant')

    def bound(self, category):
        return dict(entity_id='p', room_id='k', role='plant', binding_semantic_key='plant', asset_id='hssd:x', category=category,
                    asset_sha256='a' * 64, runtime_sha256='b' * 64, canonical_path=_fixture_path('p'), runtime_path=_fixture_path('q'),
                    dimensions_m=[.4, .4, .9], source_dimensions_m=[.4, .4, .9], uniform_scale=1.)

    manifest = RangeCategoryBinding.MANIFEST

    def test_a_plant_slot_binds_to_a_planter_a_potted_plant_or_a_plant(self):
        for category in ('plant', 'planter', 'potted_plant', 'houseplant'):
            self.assertTrue(_binding_transition_fields(self.SLOT, self.bound(category), self.manifest), category)

    def test_other_categories_do_not_bind_to_a_plant_slot(self):
        for category in ('lamp', 'vase', 'sofa'):
            self.assertEqual(_binding_transition_fields(self.SLOT, self.bound(category), self.manifest), (), category)


if __name__ == '__main__':
    unittest.main()
