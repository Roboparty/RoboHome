"""Reusable design intent, explicit precedence and isolation from asset/size gates."""
import copy
import importlib
import json
import unittest


def scene():
    entities = [
        dict(entity_id='seat', category='sofa', role='sofa', room_id='living'),
        dict(entity_id='shelves', category='bookcase', role='cabinet', room_id='living'),
    ]
    spec = dict(schema='rhg.scene-spec.v1', scene_id='home',
                rooms=[dict(room_id='living', dimensions_m=[8.6, 5.5, 3.])],
                entities=copy.deepcopy(entities), constraints={})
    request = dict(entities=entities, furniture=[dict(entity_id='seat')], seed=17,
                   tasks=[dict(kind='lift', subject_entity_id='cup')],
                   relations=[dict(kind='on', subject='cup', object='table')])
    return spec, request


class StyleCombinationTests(unittest.TestCase):
    def setUp(self):
        try:
            self.module = importlib.import_module('style_combination')
        except ModuleNotFoundError:
            self.fail('style_combination pure API is not implemented')

    def test_default_is_reusable_intent_with_uncertified_evidence(self):
        plan = self.module.build_style_plan(*scene())
        self.assertEqual(plan['schema'], 'rhg.style_combination.v1')
        self.assertEqual(plan['name'], 'modern_warm_neutral')
        self.assertEqual(plan['style_selection_mode'], 'combination_first')
        self.assertEqual(plan['evidence_status'], 'unknown')
        self.assertFalse(plan['style_certified'])
        self.assertEqual(plan['scope'], 'design_intent_not_asset_certification')
        self.assertEqual(plan['style_tag_match'], 'any')
        for category in ['sofa', 'coffee_table', 'bed', 'wardrobe', 'bookcase',
                         'nightstand', 'desk', 'lamp', 'rug', 'dining_chair']:
            target = plan['roles'][category]
            self.assertEqual(target['style_tags'], ['modern', 'contemporary'])
            for dimension in ['colors', 'materials', 'shapes']:
                self.assertTrue(target[dimension], (category, dimension))

    def test_id_ignores_house_geometry_inventory_ids_assets_seed_and_cache(self):
        spec, request = scene()
        original = self.module.build_style_plan(spec, request)['style_plan_id']
        spec.update(scene_id='another_house', rooms=[dict(room_id='studio', bounds_m=[-8, 0, 2, 5])])
        spec['entities'] = [dict(entity_id='other', category='bed', asset_id='asset-new')]
        spec['constraints'] = {'furnishing': {'suitability': {'sofa_min_zone_width_ratio': .4}}}
        request.update(seed=999, entities=[dict(entity_id='new', category='cup', room_id='studio')],
                       cache={'asset_ids': ['cached']}, geometry={'bbox': [1, 2, 3]},
                       furniture=[dict(entity_id='new', asset_id='pinned', candidate_record_ids=['record'])])
        self.assertEqual(self.module.build_style_plan(spec, request)['style_plan_id'], original)

    def test_style_change_changes_semantic_id(self):
        spec, request = scene()
        original = self.module.build_style_plan(spec, request)['style_plan_id']
        spec['style'] = {'design_style': 'industrial'}
        plan = self.module.build_style_plan(spec, request)
        self.assertNotEqual(plan['style_plan_id'], original)
        self.assertEqual(plan['roles']['sofa']['style_tags'], ['industrial'])

    def test_style_tag_order_and_duplicates_have_same_semantic_id(self):
        spec, request = scene()
        spec['style'] = {'style_tags': ['industrial', 'minimalist', 'industrial']}
        first = self.module.build_style_plan(spec, request)
        spec['style'] = {'style_tags': ['minimalist', 'industrial']}
        self.assertEqual(first['style_plan_id'], self.module.build_style_plan(spec, request)['style_plan_id'])

    def test_explicit_sofa_overrides_only_its_dimensions(self):
        spec, request = scene()
        request['entities'][0]['requirements'] = {'appearance': {'colors': ['navy']}}
        request['entities'][0]['appearance'] = {'materials': ['leather_look']}
        plan = self.module.build_style_plan(spec, request)
        needs = self.module.needs_for_entity(plan, request['entities'][0])
        self.assertEqual(needs['explicit_appearance'], {'colors': ['navy'], 'materials': ['leather_look']})
        self.assertEqual(needs['style_preferences']['colors'], ['navy'])
        self.assertEqual(needs['style_preferences']['materials'], ['leather_look'])
        self.assertEqual(needs['style_preferences']['shapes'], plan['roles']['sofa']['shapes'])
        self.assertEqual(needs['style_preferences']['style_tags'], ['modern', 'contemporary'])
        self.assertEqual(needs['style_selection_mode'], 'combination_first')
        self.assertEqual(plan['entity_overrides']['seat'], needs['explicit_appearance'])
        self.assertNotIn('navy', plan['roles']['sofa']['colors'])
        self.assertNotEqual(self.module.needs_for_entity(plan, request['entities'][1])['style_preferences']['colors'], ['navy'])

    def test_direct_appearance_wins_same_dimension_and_preserves_other_requirement(self):
        spec, request = scene()
        request['entities'][0].update(requirements={'appearance': {'colors': ['red'], 'shapes': ['curved']}},
                                      appearance={'colors': ['blue']})
        needs = self.module.needs_for_entity(self.module.build_style_plan(spec, request), request['entities'][0])
        self.assertEqual(needs['explicit_appearance'], {'colors': ['blue'], 'shapes': ['curved']})

    def test_public_spec_appearance_survives_native_entity_without_it(self):
        spec, request = scene()
        spec['entities'][0]['requirements'] = {'appearance': {'colors': ['cream'], 'materials': ['fabric_look']}}
        request['entities'][0]['requirements'] = {'upright': True}
        request['entities'][0]['appearance'] = {'colors': ['blue']}
        plan = self.module.build_style_plan(spec, request)
        self.assertEqual(self.module.needs_for_entity(plan, request['entities'][0])['explicit_appearance'],
                         {'colors': ['blue'], 'materials': ['fabric_look']})

    def test_entity_overrides_do_not_change_reusable_plan_id(self):
        spec, request = scene()
        before = self.module.build_style_plan(spec, request)
        request['entities'][0]['appearance'] = {'colors': ['blue']}
        after = self.module.build_style_plan(spec, request)
        self.assertEqual(before['style_plan_id'], after['style_plan_id'])
        self.assertNotEqual(before['entity_overrides'], after['entity_overrides'])

    def test_legacy_explicit_global_style_protected_without_native_default_switch(self):
        spec, request = scene()
        spec['style'] = {'design_style': 'modern', 'colors': ['cream']}
        request['style'] = {'design_style': 'traditional', 'colors': ['burgundy'], 'minimum_confidence': .97}
        before = copy.deepcopy(request)
        plan = self.module.build_style_plan(spec, request)
        self.assertEqual(plan['legacy_explicit_style'], request['style'])
        self.assertEqual(plan['roles']['sofa']['style_tags'], ['traditional'])
        self.assertEqual(plan['roles']['sofa']['colors'], ['burgundy'])
        self.assertEqual(request, before)
        self.assertNotIn('style', plan)

    def test_empty_legacy_style_does_not_erase_public_design_intent(self):
        spec, request = scene()
        spec['style'] = 'industrial'
        request['style'] = {}
        self.assertEqual(self.module.build_style_plan(spec, request)['roles']['sofa']['style_tags'], ['industrial'])

    def test_category_precedes_native_role_and_unknown_category_has_no_invented_target(self):
        spec, request = scene()
        plan = self.module.build_style_plan(spec, request)
        shelves = self.module.needs_for_entity(plan, request['entities'][1])
        self.assertEqual(shelves['style_preferences'], plan['roles']['bookcase'])
        unknown = self.module.needs_for_entity(plan, {'entity_id': 'other', 'category': 'custom_machine'})
        self.assertEqual(unknown['style_preferences'], {})
        self.assertEqual(unknown['explicit_appearance'], {})

    def test_empty_explicit_dimension_clears_default_without_a_hard_empty_requirement(self):
        spec, request = scene()
        request['entities'][0]['requirements'] = {'appearance': {'colors': ['red']}}
        request['entities'][0]['appearance'] = {'colors': [], 'materials': []}
        plan = self.module.build_style_plan(spec, request)
        needs = self.module.needs_for_entity(plan, request['entities'][0])
        self.assertNotIn('colors', needs['style_preferences'])
        self.assertNotIn('materials', needs['style_preferences'])
        self.assertEqual(needs['explicit_appearance'], {})
        self.assertTrue(needs['style_preferences']['shapes'])
        self.assertEqual(plan['entity_overrides']['seat']['colors'], [])

    def test_unknown_category_keeps_nonempty_explicit_dimensions_only(self):
        plan = self.module.build_style_plan(*scene())
        needs = self.module.needs_for_entity(plan, dict(entity_id='new', category='custom',
                                                       appearance={'colors': ['blue'], 'shapes': []}))
        self.assertEqual(needs['style_preferences'], {'colors': ['blue']})
        self.assertEqual(needs['explicit_appearance'], {'colors': ['blue']})

    def test_native_global_style_name_and_compatible_labels_ignore_numeric_metadata(self):
        spec, request = scene()
        request['style'] = dict(name='modern', compatible_labels=['contemporary', 'minimalist'],
                                weights={'style': .6, 'colors': .4}, min_score=.75,
                                min_confidence=.9, threshold=.8)
        plan = self.module.build_style_plan(spec, request)
        self.assertEqual(plan['roles']['sofa']['style_tags'], ['modern', 'contemporary', 'minimalist'])
        self.assertEqual(plan['legacy_explicit_style'], request['style'])
        plain = dict(request, style={'name': 'modern', 'compatible_labels': ['contemporary', 'minimalist']})
        self.assertEqual(plan['style_plan_id'], self.module.build_style_plan(spec, plain)['style_plan_id'])

    def test_public_native_style_is_retained_when_request_style_missing_or_empty(self):
        spec, request = scene()
        spec['style'] = {'name': 'industrial', 'compatible_labels': ['loft'], 'threshold': .8}
        for value in [None, {}]:
            if value is not None:
                request['style'] = value
            plan = self.module.build_style_plan(spec, request)
            self.assertEqual(plan['legacy_explicit_style'], spec['style'])
            self.assertEqual(plan['roles']['sofa']['style_tags'], ['industrial', 'loft'])

    def test_request_native_name_overrides_public_style_tags(self):
        spec, request = scene()
        spec['style'] = {'style_tags': ['modern'], 'colors': ['cream']}
        request['style'] = {'name': 'traditional', 'compatible_labels': ['classic']}
        plan = self.module.build_style_plan(spec, request)
        self.assertEqual(plan['roles']['sofa']['style_tags'], ['traditional', 'classic'])
        self.assertEqual(plan['roles']['sofa']['colors'], ['cream'])

    def test_native_compatible_label_weight_map_selects_only_finite_positive_nonbool_keys(self):
        spec, request = scene()
        request['style'] = {
            'name': 'modern', 'minimum_compatibility': .8,
            'compatible_labels': {'contemporary': .9, 'minimalist': .4, 'zero': 0,
                                  'negative': -.2, 'bool': True, 'text': '0.9',
                                  'missing': None, 'nan': float('nan'), 'infinite': float('inf')},
        }
        plan = self.module.build_style_plan(spec, request)
        self.assertEqual(plan['roles']['sofa']['style_tags'], ['modern', 'contemporary', 'minimalist'])
        self.assertEqual(plan['legacy_explicit_style'], request['style'])
        self.assertNotIn('minimum_compatibility', plan['roles']['sofa'])

    def test_actual_native_weight_map_builds_without_mutating_request(self):
        spec, request = scene()
        request['style'] = {'name': 'modern', 'compatible_labels': {'modern': 1., 'contemporary': .85},
                            'minimum_compatibility': .7, 'minimum_confidence': .9}
        before = copy.deepcopy(request)
        plan = self.module.build_style_plan(spec, request)
        self.assertEqual(plan['roles']['sofa']['style_tags'], ['modern', 'contemporary'])
        self.assertEqual(request, before)

    def test_inputs_and_size_task_rules_unchanged(self):
        from furnishing_suitability import _policy, _requirements
        spec, request = scene()
        request['entities'][0]['requirements'] = {'suitability': {'min_width_m': 2.5}, 'appearance': {'colors': ['blue']}}
        before = copy.deepcopy((spec, request))
        policy = _policy(spec, request)
        zone = {'dimensions_m': [4.2, 3.6]}
        dimensions = _requirements(request['entities'][0], spec['rooms'][0], zone, policy)
        plan = self.module.build_style_plan(spec, request)
        self.module.needs_for_entity(plan, request['entities'][0])
        self.assertEqual((spec, request), before)
        self.assertEqual(_policy(spec, request), policy)
        self.assertEqual(_requirements(request['entities'][0], spec['rooms'][0], zone, policy), dimensions)

    def test_no_asset_pool_or_geometry_in_combination(self):
        spec, request = scene()
        spec['entities'][0].update(asset_id='private-pinned-asset', dimensions_m=[2.7, 2, 1])
        request['furniture'][0].update(candidate_asset_ids=['private-domain'], candidate_record_ids=['private-record'])
        plan = self.module.build_style_plan(spec, request)
        encoded = json.dumps(plan)
        for forbidden in ['private-pinned-asset', 'private-domain', 'private-record', 'asset_id', 'dimensions_m', 'candidate_record_ids']:
            self.assertNotIn(forbidden, encoded)

    def test_returned_values_are_independent_copies(self):
        spec, request = scene()
        request['entities'][0]['appearance'] = {'colors': ['blue']}
        plan = self.module.build_style_plan(spec, request)
        saved = copy.deepcopy(plan)
        needs = self.module.needs_for_entity(plan, request['entities'][0])
        needs['style_preferences']['colors'].append('red')
        needs['explicit_appearance']['colors'].append('green')
        self.assertEqual(plan, saved)
        plan['roles']['sofa']['style_tags'].append('another')
        self.assertEqual(self.module.build_style_plan(spec, request), saved)

    def test_duplicate_entity_ids_fail_instead_of_silently_overwriting(self):
        spec, request = scene()
        request['entities'].append(copy.deepcopy(request['entities'][0]))
        with self.assertRaisesRegex(ValueError, 'Duplicate entity'):
            self.module.build_style_plan(spec, request)

    def test_pair_group_is_plan_room_category_not_entity_or_asset(self):
        spec, request = scene()
        plan = self.module.build_style_plan(spec, request)
        entity = request['entities'][0]
        first = self.module.needs_for_entity(plan, entity)
        second = self.module.needs_for_entity(plan, dict(entity, entity_id='another', asset_id='new'))
        other_room = self.module.needs_for_entity(plan, dict(entity, room_id='bedroom'))
        self.assertEqual(first['pair_group'], second['pair_group'])
        self.assertNotEqual(first['pair_group'], other_room['pair_group'])
        self.assertNotIn('style', first)

    def test_invalid_explicit_appearance_fails_instead_of_ignoring_hard_requirement(self):
        spec, request = scene()
        for appearance in [None, 'blue', {'colors': [False]}, {'colors': ''}, {'asset_id': 'model'}]:
            request['entities'][0]['appearance'] = appearance
            with self.subTest(appearance=appearance), self.assertRaises(ValueError):
                self.module.build_style_plan(spec, request)


if __name__ == '__main__':
    unittest.main()
