"""Selection-side rules of the layout-convention work: request tokens, dining-table sizing, cooking-slot classes,
support-pair exhaustion in recovery, and the per-round retrieval record."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import dynamic_selection
import furnishing_suitability as suitability
import layout_recovery as recovery
import task_scene_setup as setup
from semantic_eligibility import COOKING_SLOT_ALLOWED_CLASSES, candidate_suitability, cooktop_source_reason


def native(*rows):
    request = dict(task_text='x', source_prompt='x', entities=[dict(role=r, category=c, room_id=room, entity_id=e, **extra)
                                                                for e, r, c, room, extra in rows], furniture=[])
    return setup.native_request(request)


class RequestTokens(unittest.TestCase):
    def relation(self, role, category, room, **extra):
        result = native(('e', role, category, room, extra))
        return result['entities'][0].get('layout_relation')

    def test_fixtures_that_stand_on_a_wall_get_the_token(self):
        self.assertEqual(self.relation('wardrobe', 'wardrobe', 'master'), 'wall_flush_back')
        self.assertEqual(self.relation('refrigerator', 'refrigerator', 'kitchen'), 'wall_flush_back')
        self.assertEqual(self.relation('toilet', 'toilet', 'bath'), 'wall_flush_back')
        self.assertEqual(self.relation('cabinet', 'media_console', 'living'), 'wall_flush_back')

    def test_the_counter_carries_the_window_allowance_and_nothing_else_does(self):
        self.assertEqual(self.relation('cabinet', 'kitchen_counter', 'kitchen'),
                         'wall_flush_back front_clearance_m=0.75 window_sill_overlap_m=0.10')
        for role, category, room in (('wardrobe', 'wardrobe', 'master'), ('toilet', 'toilet', 'bath'), ('shower', 'shower', 'bath')):
            self.assertNotIn('window_sill_overlap_m', self.relation(role, category, room))

    def test_the_search_breaks_the_symmetry_of_identical_chairs(self):
        self.assertIs(native()['search']['chair_symmetry_breaking'], True)

    def test_front_clearance_is_part_of_the_token(self):
        self.assertEqual(self.relation('shower', 'shower', 'bath'), 'wall_flush_back front_clearance_m=0.40')
        self.assertEqual(self.relation('sink', 'sink', 'bath'), 'wall_flush_back front_clearance_m=0.50')
        self.assertTrue(self.relation('cabinet', 'kitchen_counter', 'kitchen').startswith('wall_flush_back front_clearance_m=0.75'))

    def test_kitchen_sink_and_supported_items_are_left_alone(self):
        self.assertIsNone(self.relation('sink', 'sink', 'kitchen'))
        self.assertIsNone(self.relation('wardrobe', 'wardrobe', 'master', supported_by_entity_id='x'))
        self.assertIsNone(self.relation('sofa', 'sofa', 'living'))

    def test_existing_relations_are_kept_and_the_token_is_added_once(self):
        row = dict(role='toilet', category='toilet', room_id='bath', entity_id='t', layout_relation='front_target')
        setup.apply_layout_conventions(row)
        setup.apply_layout_conventions(row)
        self.assertEqual(row['layout_relation'], 'front_target wall_flush_back')

    def test_bed_keeps_its_own_relation(self):
        self.assertEqual(self.relation('bed', 'bed', 'master'), 'headboard_against_wall_not_access_side')

    def test_the_search_asks_for_whole_edge_chair_samples(self):
        self.assertEqual(native()['search']['chair_edge_offset_step_m'], .30)


class DiningTableSize(unittest.TestCase):
    def requirements(self, room_dims, explicit=()):
        policy = suitability._policy({}, {})
        policy = dict(policy, explicit_policy_keys=list(explicit))
        room = dict(room_id='dining', bounds_m=[0., 0., room_dims[0], room_dims[1]], dimensions_m=list(room_dims) + [3.])
        zone = dict(dimensions_m=list(room_dims))
        return suitability._requirements(dict(entity_id='t', category='dining_table', room_id='dining'), room, zone, policy)

    def test_the_table_window_follows_the_room(self):
        req = self.requirements([3.65, 2.54])
        self.assertAlmostEqual(req['max_width_m'], 3.65 * .55)
        self.assertAlmostEqual(req['target_width_m'], 3.65 * .40)
        self.assertAlmostEqual(req['min_width_m'], 3.65 * .25)

    def test_a_big_room_allows_a_big_table(self):
        self.assertGreater(self.requirements([6., 4.])['max_width_m'], self.requirements([3.65, 2.54])['max_width_m'])

    def test_the_two_metre_table_is_oversized_in_the_small_room_and_the_small_one_fits(self):
        room = dict(room_id='dining', bounds_m=[0., 0., 3.65, 2.54], dimensions_m=[3.65, 2.54, 3.])
        zone = dict(dimensions_m=[3.65, 2.54])
        entity = dict(entity_id='t', category='dining_table', room_id='dining')
        policy = suitability._policy({}, {})
        req = suitability._requirements(entity, room, zone, policy)
        big = suitability._assess(entity, dict(source_dimensions_m=[2.18, .97, .76]), room, zone, req)
        small = suitability._assess(entity, dict(source_dimensions_m=[1.2, .9, .76]), room, zone, req)
        self.assertEqual((big['size_fit'], small['size_fit']), ('oversized', 'fit'))
        self.assertGreater(big['cost'], small['cost'])

    def test_the_limit_is_hard_only_when_the_caller_makes_it_explicit(self):
        self.assertEqual(self.requirements([3.65, 2.54])['hard_requirements'], {})
        hard = self.requirements([3.65, 2.54], explicit=['dining_table_max_room_long_ratio'])['hard_requirements']
        self.assertAlmostEqual(hard['max_width_m'], 3.65 * .55)


class KitchenCounterSize(unittest.TestCase):
    def requirements(self, room_dims, explicit=()):
        policy = dict(suitability._policy({}, {}), explicit_policy_keys=list(explicit))
        room = dict(room_id='kitchen', bounds_m=[0., 0., room_dims[0], room_dims[1]], dimensions_m=list(room_dims) + [3.])
        zone = dict(dimensions_m=list(room_dims))
        return suitability._requirements(dict(entity_id='c', category='kitchen_counter', room_id='kitchen'), room, zone, policy)

    def test_the_window_leaves_room_for_clearance_beside_the_counter(self):
        req = self.requirements([2.43, 2.6])
        self.assertAlmostEqual(req['max_width_m'], 2.6 - .8)
        self.assertAlmostEqual(req['target_width_m'], 1.6)
        self.assertAlmostEqual(req['min_width_m'], 1.0)

    def test_a_tiny_room_never_pushes_the_maximum_below_the_minimum(self):
        self.assertGreaterEqual(self.requirements([1.2, 1.5])['max_width_m'], 1.0)

    def test_the_two_metre_counter_is_oversized_in_the_small_kitchen_and_the_shorter_one_fits(self):
        room = dict(room_id='kitchen', bounds_m=[0., 0., 2.43, 2.6], dimensions_m=[2.43, 2.6, 3.])
        zone = dict(dimensions_m=[2.43, 2.6])
        entity = dict(entity_id='c', category='kitchen_counter', room_id='kitchen')
        req = suitability._requirements(entity, room, zone, suitability._policy({}, {}))
        long = suitability._assess(entity, dict(source_dimensions_m=[1.99, .8, .95]), room, zone, req)
        short = suitability._assess(entity, dict(source_dimensions_m=[1.6, .6, .9]), room, zone, req)
        self.assertEqual((long['size_fit'], short['size_fit']), ('oversized', 'fit'))
        self.assertLess(short['cost'], long['cost'])

    def test_the_limit_is_hard_only_when_explicit(self):
        self.assertEqual(self.requirements([2.43, 2.6])['hard_requirements'], {})
        hard = self.requirements([2.43, 2.6], explicit=['kitchen_counter_edge_reserve_m'])['hard_requirements']
        self.assertAlmostEqual(hard['max_width_m'], 2.6 - .8)


class WardrobeSize(unittest.TestCase):
    def requirements(self, room_dims, explicit=()):
        policy = dict(suitability._policy({}, {}), explicit_policy_keys=list(explicit))
        room = dict(room_id='guest', bounds_m=[0., 0., room_dims[0], room_dims[1]], dimensions_m=list(room_dims) + [3.])
        zone = dict(dimensions_m=list(room_dims))
        return suitability._requirements(dict(entity_id='w', category='wardrobe', room_id='guest'), room, zone, policy)

    def test_the_window_follows_the_room(self):
        req = self.requirements([3.4, 3.4])
        self.assertAlmostEqual(req['max_width_m'], 3.4 * .50)
        self.assertAlmostEqual(req['target_width_m'], 3.4 * .40)
        self.assertAlmostEqual(req['min_width_m'], 1.2)

    def test_a_big_room_keeps_the_usual_target_and_a_tiny_room_never_inverts_the_window(self):
        self.assertAlmostEqual(self.requirements([8., 6.])['target_width_m'], 1.8)
        small = self.requirements([2.0, 2.0])
        self.assertGreaterEqual(small['target_width_m'], small['min_width_m'])
        self.assertGreaterEqual(small['max_width_m'], small['min_width_m'])

    def test_other_storage_keeps_the_generic_window(self):
        policy = suitability._policy({}, {})
        room = dict(room_id='r', bounds_m=[0., 0., 3.4, 3.4], dimensions_m=[3.4, 3.4, 3.])
        req = suitability._requirements(dict(entity_id='c', category='cabinet', room_id='r'), room, dict(dimensions_m=[3.4, 3.4]), policy)
        self.assertAlmostEqual(req['max_width_m'], 3.4 - .6)

    def test_the_wide_wardrobe_is_oversized_in_the_small_guest_room_and_the_narrow_one_fits(self):
        room = dict(room_id='guest', bounds_m=[0., 0., 3.4, 3.4], dimensions_m=[3.4, 3.4, 3.])
        zone = dict(dimensions_m=[3.4, 3.4])
        entity = dict(entity_id='w', category='wardrobe', room_id='guest')
        req = suitability._requirements(entity, room, zone, suitability._policy({}, {}))
        wide = suitability._assess(entity, dict(source_dimensions_m=[1.82, .59, 2.2]), room, zone, req)
        narrow = suitability._assess(entity, dict(source_dimensions_m=[1.4, .6, 2.0]), room, zone, req)
        self.assertEqual((wide['size_fit'], narrow['size_fit']), ('oversized', 'fit'))
        self.assertLess(narrow['cost'], wide['cost'])

    def test_the_limit_is_hard_only_when_explicit(self):
        self.assertEqual(self.requirements([3.4, 3.4])['hard_requirements'], {})
        hard = self.requirements([3.4, 3.4], explicit=['wardrobe_max_room_long_ratio'])['hard_requirements']
        self.assertAlmostEqual(hard['max_width_m'], 3.4 * .50)


class OutdoorTableAndCounterWindow(unittest.TestCase):
    def reasons(self, entity, dims, room_dims, req=None):
        room = dict(room_id='r', bounds_m=[0., 0., room_dims[0], room_dims[1]], dimensions_m=list(room_dims) + [3.])
        zone = dict(dimensions_m=list(room_dims))
        policy = suitability._policy({}, {})
        req = req or suitability._requirements(entity, room, zone, policy)
        return suitability._hard_size_reasons(entity, dict(source_dimensions_m=dims), room, zone, req)

    def test_a_balcony_table_larger_than_a_metre_is_ruled_out_and_a_bistro_table_is_not(self):
        entity = dict(entity_id='t', category='dining_table', furnishing_function='outdoor_surface', room_id='balcony')
        self.assertIn('outdoor_table_too_large_for_balcony', self.reasons(entity, [2.0, 1.0, .75], [1.7, 4.3]))
        self.assertNotIn('outdoor_table_too_large_for_balcony', self.reasons(entity, [.7, .7, .7], [1.7, 4.3]))
        self.assertNotIn('outdoor_table_too_large_for_balcony', self.reasons(entity, [1.0, .8, .7], [1.7, 4.3]))

    def test_the_outdoor_window_is_small_and_an_indoor_dining_table_keeps_the_room_window(self):
        policy = suitability._policy({}, {})
        room = dict(room_id='r', bounds_m=[0., 0., 5., 4.], dimensions_m=[5., 4., 3.])
        outdoor = suitability._requirements(dict(entity_id='t', category='dining_table', furnishing_function='outdoor_surface'),
                                            room, dict(dimensions_m=[5., 4.]), policy)
        indoor = suitability._requirements(dict(entity_id='t', category='dining_table'), room, dict(dimensions_m=[5., 4.]), policy)
        self.assertAlmostEqual(outdoor['max_width_m'], .9)
        self.assertAlmostEqual(indoor['max_width_m'], 5. * .55)

    def test_a_kitchen_counter_longer_than_the_room_window_is_ruled_out(self):
        entity = dict(entity_id='c', category='kitchen_counter', room_id='kitchen')
        room_dims = [2.211, 2.722]   # window = 2.722 - 0.8
        self.assertIn('kitchen_counter_wider_than_room_window', self.reasons(entity, [2.477, .657, 1.13], room_dims))
        self.assertNotIn('kitchen_counter_wider_than_room_window', self.reasons(entity, [1.6, .6, .9], room_dims))
        self.assertNotIn('kitchen_counter_wider_than_room_window', self.reasons(entity, [1.92, .6, .9], room_dims))

    def test_other_categories_are_not_given_the_counter_rule(self):
        entity = dict(entity_id='w', category='wardrobe', room_id='r')
        self.assertNotIn('kitchen_counter_wider_than_room_window', self.reasons(entity, [2.5, .6, 2.0], [3.4, 3.4]))


class CookingSlot(unittest.TestCase):
    def reason(self, **candidate):
        return cooktop_source_reason(dict(asset_id='a', **candidate))

    def test_unrelated_source_classes_are_rejected(self):
        for category in ('rug', 'cushion', 'clock', 'mirror', 'radiator', 'cup', 'bed', 'dresser', 'kitchenware'):
            self.assertEqual(self.reason(category=category), 'semantic_source_class_conflicts_with_cooktop', category)

    def test_surface_cooking_classes_and_combined_ranges_pass(self):
        for category in ('cooktop', 'cooker', 'stove', 'range', 'hob', 'burner', 'range oven'):
            self.assertIsNone(self.reason(category=category), category)

    def test_oven_only_and_microwave_cannot_replace_a_cooktop(self):
        self.assertEqual(self.reason(category='oven'), 'semantic_oven_without_cooktop')
        self.assertEqual(self.reason(category='microwave'), 'semantic_source_class_conflicts_with_cooktop')

    def test_unknown_or_missing_classes_are_never_rejected(self):
        self.assertIsNone(self.reason())
        self.assertIsNone(self.reason(category='unknown'))
        self.assertIsNone(self.reason(category=''))

    def test_a_name_that_is_both_a_cooker_and_something_else_passes(self):
        self.assertIsNone(self.reason(category='cooker kitchenware'))
        self.assertEqual(self.reason(category='kitchenware'), 'semantic_source_class_conflicts_with_cooktop')

    def test_suitability_routes_cooking_slots_and_leaves_other_roles_alone(self):
        rug = dict(asset_id='r', category='rug')
        self.assertEqual(candidate_suitability(dict(role='oven', procedural_kind='cooktop'), rug, {}),
                         'semantic_source_class_conflicts_with_cooktop')
        self.assertEqual(candidate_suitability(dict(role='cooktop'), rug, {}), 'semantic_source_class_conflicts_with_cooktop')
        self.assertIsNone(candidate_suitability(dict(role='coffee_table'), rug, {}))
        slot = dict(role='oven', procedural_kind='cooktop')
        self.assertEqual(candidate_suitability(slot, dict(asset_id='o', category='oven'), {}),
                         'semantic_oven_without_cooktop')
        self.assertEqual(candidate_suitability(slot, dict(asset_id='m', category='microwave'), {}),
                         'semantic_source_class_conflicts_with_cooktop')
        self.assertIsNone(candidate_suitability(slot, dict(asset_id='r', category='range oven'), {}))
        self.assertIsNone(candidate_suitability(dict(role='oven', procedural_kind='other'), rug, {}))


class CookingApplianceSelection(unittest.TestCase):
    def reason(self, dims, parent_role='kitchen_counter', role='cooktop'):
        from task_candidate_policy import task_candidate_reason
        counter = dict(entity_id='counter', role='cabinet', category='kitchen_counter', binding_semantic_key='kitchen_counter')
        stove = dict(entity_id='stove', role='oven', category='stove', procedural_kind=role, support_entity_id='counter')
        request = dict(entities=[counter, stove])
        return task_candidate_reason(stove, dict(source_dimensions_m=dims), request, semantic_key='cooktop')

    def test_a_counter_cooktop_and_a_free_standing_range_are_both_accepted(self):
        self.assertIsNone(self.reason([.55, .47, .06]))
        self.assertIsNone(self.reason([.6, .64, .9]))
        self.assertIsNone(self.reason([1.1, .6, .9]))

    def test_in_between_and_oversized_appliances_are_still_rejected_with_a_named_reason(self):
        for dims in ([.6, .5, .37], [.6, .6, .66], [.5, .5, 1.65], [1.2, 1.2, .9]):
            self.assertEqual(self.reason(dims), 'cooking_appliance_dimensions_unsupported', dims)

    def test_the_old_reason_stays_a_hard_rejection_and_the_new_one_joins_it(self):
        text = Path(dynamic_selection.__file__).read_text()
        self.assertIn("'counter_supported_cooktop_native_height_exceeds_0_25m','cooking_appliance_dimensions_unsupported'", text)

    def test_the_supported_pair_precheck_does_not_judge_a_free_standing_range(self):
        import furnishing_support_precheck as precheck
        counter = dict(entity_id='counter', room_id='kitchen', role='cabinet')
        stove = dict(entity_id='stove', room_id='kitchen', role='oven', support_entity_id='counter')
        parent = dict(asset_id='c', dimensions_m=[2., .6, .9])
        range_ = dict(asset_id='r', dimensions_m=[.6, .64, .9])
        result = precheck.check_supported_pair(counter, parent, stove, range_)
        self.assertEqual((result['status'], result['reason']), ('unknown', 'floor_standing_range_has_no_surface_pair'))
        cooktop = dict(asset_id='k', dimensions_m=[.55, .47, .06])
        self.assertNotEqual(precheck.check_supported_pair(counter, parent, stove, cooktop)['reason'],
                            'floor_standing_range_has_no_surface_pair')
        oven_on_other_role = dict(stove, role='cabinet')
        self.assertNotEqual(precheck.check_supported_pair(counter, parent, oven_on_other_role, range_)['reason'],
                            'floor_standing_range_has_no_surface_pair')


class SupportPairExhaustion(unittest.TestCase):
    def build(self, tmp, status):
        root = Path(tmp) / 'case'
        previous = root / 'attempt_001'
        previous.mkdir(parents=True)
        recovery.save(root / 'source_request.json', dict(entities=[], furniture=[]))
        recovery.save(root / 'desired_scene_spec.json', dict(entities=[]))
        for name in ('runtime-prep.json', 'robot_task_intent.json', 'deferred_requirements.json', 'input_provenance.json'):
            recovery.save(root / name, {})
        recovery.save(previous / 'runtime.json', dict(seed=1))
        recovery.save(previous / 'dynamic_selection.json', dict(case_id='c', request_fingerprint='f'))
        recovery.save(previous / 'furnishing_fulfillment.json', dict(layout_omissions={}))
        attempt = Path(tmp) / 'failed_attempt'
        attempt.mkdir()
        selection = dict(passed=False, status=status, errors=[])
        return root, previous, selection, attempt

    def run_prepare(self, status, plan_status='retry_same_style_function_pool', errors=None):
        with tempfile.TemporaryDirectory() as tmp:
            root, previous, selection, attempt = self.build(tmp, status)
            selection['errors'] = errors or []
            plan = dict(status=plan_status, changed_entity_id='stove', fixed_entities=[])
            with mock.patch('dynamic_selection.prepare_dynamic_domains', return_value=(dict(seed=1), {}, selection)):
                return recovery._prepare_retry(root, previous, Path(tmp) / 'next', plan, dict(attempt=str(attempt)), Path('.'))

    def test_a_pair_exhaustion_turns_into_a_replacement_pool_exhaustion_of_the_changed_item(self):
        with self.assertRaises(recovery.ReplacementPoolExhausted) as caught:
            self.run_prepare('support_pair_candidates_exhausted')
        self.assertEqual(caught.exception.entity_ids, ['stove'])

    def test_other_unfinished_selections_still_stop_the_controller(self):
        with self.assertRaisesRegex(ValueError, 'layout_recovery_selection_unfinished: native_preparation_required'):
            self.run_prepare('native_preparation_required')

    def test_a_pair_exhaustion_with_errors_is_not_treated_as_exhaustion(self):
        with self.assertRaisesRegex(ValueError, 'layout_recovery_selection_unfinished'):
            self.run_prepare('support_pair_candidates_exhausted', errors=['boom'])

    def test_a_plan_that_names_no_changed_item_is_not_converted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, previous, selection, attempt = self.build(tmp, 'support_pair_candidates_exhausted')
            plan = dict(status='retry_same_style_function_pool', changed_entity_id=None, fixed_entities=[])
            with mock.patch('dynamic_selection.prepare_dynamic_domains', return_value=(dict(seed=1), {}, selection)):
                with self.assertRaisesRegex(ValueError, 'layout_recovery_selection_unfinished'):
                    recovery._prepare_retry(root, previous, Path(tmp) / 'next', plan, dict(attempt=str(attempt)), Path('.'))


class RetrievalRecord(unittest.TestCase):
    def discovery(self, **rows):
        return dict(status='ok', needs=[dict(entity_id=e, ranked_assets=[dict(asset_id=a) for a in ids]) for e, ids in rows.items()])

    def test_round_one_is_complete_and_later_rounds_record_only_the_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            r1, r2, r3 = (Path(tmp) / ('round_0%d' % i) for i in (1, 2, 3))
            for d in (r1, r2, r3):
                d.mkdir()
            filler = ['asset_%03d' % i for i in range(300)]
            base = dynamic_selection._save_retrieval(r1, self.discovery(a=['x', 'y', 'z'] + filler, b=['p']), None)
            self.assertIsNotNone(base)
            full = json.loads((r1 / 'retrieval.json').read_text())
            self.assertEqual(len(full['needs']), 2)
            base = dynamic_selection._save_retrieval(r2, self.discovery(a=['y', 'z'] + filler, b=['p']), base)
            delta = json.loads((r2 / 'retrieval.json').read_text())
            self.assertEqual(delta['schema'], 'rhg.retrieval_delta.v1')
            self.assertEqual(delta['ranked_assets_removed_by_need'], dict(a=['x']))
            self.assertEqual(delta['ranked_assets_added_by_need'], {})
            self.assertEqual(delta['baseline_retrieval'], str(r1 / 'retrieval.json'))
            dynamic_selection._save_retrieval(r3, self.discovery(a=['z'] + filler, b=[]), base)
            delta = json.loads((r3 / 'retrieval.json').read_text())
            self.assertEqual(delta['ranked_assets_removed_by_need'], dict(a=['x', 'y'], b=['p']))
            self.assertLess((r3 / 'retrieval.json').stat().st_size, (r1 / 'retrieval.json').stat().st_size)

    def test_a_failed_first_retrieval_does_not_become_the_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / 'round_01'
            d.mkdir()
            self.assertIsNone(dynamic_selection._save_retrieval(d, dict(status='failed', needs=[], errors=['e']), None))
            self.assertEqual(json.loads((d / 'retrieval.json').read_text())['status'], 'failed')


if __name__ == '__main__':
    unittest.main()
