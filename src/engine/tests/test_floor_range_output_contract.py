import copy
import unittest

from engine.run_chain import floor_range_released_support, output_diagnostics

ASSET = dict(asset_id='range-src', dimensions_m=[.9, .6, .9], center_xy_m=[1., 1.], yaw_deg=0.)


def manifest(**stove):
    row = dict(entity_id='stove', room_id='kitchen', role='oven', base_z_m=.9, **ASSET)
    row.update(stove)
    counter = dict(entity_id='kitchen_counter', room_id='kitchen', role='cabinet', asset_id='c', dimensions_m=[1.5, .6, .9],
                   center_xy_m=[0., 0.], yaw_deg=0., base_z_m=0.)
    return dict(floor_plan={'rooms': [{'room_id': 'kitchen'}]}, entities=[counter, row])


REQUEST = dict(mode='pool', furniture=[dict(entity_id='stove', candidate_asset_ids=['range-src']),
                                       dict(entity_id='kitchen_counter', candidate_asset_ids=['c'])])
BEFORE = manifest(supported_by_entity_id='kitchen_counter', support_entity_id='kitchen_counter')
RANGE = dict(supported_by_entity_id=None, support_entity_id=None, cooking_appliance_mode='floor_range',
             floor_range_counter_id='kitchen_counter', base_z_m=0.)


def codes(after):
    return sorted(p['code'] + ':' + p['message'] for p in output_diagnostics(BEFORE, after, REQUEST))


class FloorRangeContract(unittest.TestCase):
    def test_a_bound_floor_range_may_let_go_of_its_counter(self):
        self.assertEqual(codes(manifest(**RANGE)), [])

    def test_an_unexplained_loss_of_the_parent_is_still_a_contract_change(self):
        self.assertEqual(len(codes(manifest(supported_by_entity_id=None, support_entity_id=None, base_z_m=0.))), 2)

    def test_each_condition_is_required(self):
        for change in (dict(cooking_appliance_mode='counter_cooktop'), dict(cooking_appliance_mode=None),
                       dict(floor_range_counter_id='another_counter'), dict(floor_range_counter_id=None),
                       dict(base_z_m=.9), dict(base_z_m=.006)):
            self.assertEqual(len(codes(manifest(**dict(RANGE, **change)))), 2, change)

    def test_only_the_support_keys_are_released_and_other_changes_still_fail(self):
        after = manifest(**RANGE)
        after['entities'][1]['room_id'] = 'dining'
        self.assertTrue(any('room_id changed' in c for c in codes(after)))
        after = manifest(**dict(RANGE, parent_entity_id='x'))
        self.assertTrue(any('parent_entity_id changed' in c for c in codes(after)))

    def test_a_different_parent_is_not_a_release(self):
        after = manifest(**dict(RANGE, supported_by_entity_id='other_counter'))
        self.assertTrue(any('supported_by_entity_id changed' in c for c in codes(after)))

    def test_a_dropped_parent_entity_id_is_not_released(self):
        before = copy.deepcopy(BEFORE)
        before['entities'][1]['parent_entity_id'] = 'kitchen_counter'
        after = manifest(**RANGE)
        problems = [p['message'] for p in output_diagnostics(before, after, REQUEST)]
        self.assertEqual(problems, ['parent_entity_id changed'])

    def test_the_helper_only_releases_a_parent_that_existed_and_became_none(self):
        actual = dict(RANGE)
        self.assertTrue(floor_range_released_support(dict(supported_by_entity_id='kitchen_counter'), actual, 'supported_by_entity_id'))
        self.assertFalse(floor_range_released_support(dict(supported_by_entity_id=None), actual, 'supported_by_entity_id'))
        self.assertFalse(floor_range_released_support(dict(supported_by_entity_id='kitchen_counter'),
                                                      dict(actual, support_entity_id='kitchen_counter'), 'support_entity_id'))
        self.assertFalse(floor_range_released_support(dict(room_id='a'), dict(actual, room_id=None), 'room_id'))


if __name__ == '__main__':
    unittest.main()
