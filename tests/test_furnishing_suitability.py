"""Behavioral regressions for soft preferences and saved readback audits."""
import copy
import importlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src') /
    'engine/source/scripts/internal/scene_generation/real_assets'))

def record(width, depth=.9, height=.85, **extra):
    return dict(asset_id=f'asset-{width}-{height}', source_dimensions_m=[width, depth, height],
                asset_sha256='source', runtime_sha256='runtime',
                canonical_transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1], **extra)


def scene(category='sofa', room='living', dimensions=(8.6, 5.5, 3)):
    public = {'master': 'bedroom_1', 'guest': 'bedroom_2', 'bath': 'bathroom'}.get(room, room)
    entity = dict(entity_id='item', room_id=room, category=category, role=category)
    request = dict(seed=17, entities=[entity], furniture=[dict(entity_id='item', candidate_record_ids=[])])
    spec = dict(rooms=[dict(room_id=public, dimensions_m=list(dimensions))],
                entities=[dict(entity, room_id=public)], constraints={})
    return request, spec


class SuitabilityTests(unittest.TestCase):
    def setUp(self):
        try:
            self.module = importlib.import_module('furnishing_suitability')
        except ModuleNotFoundError:
            self.fail('furnishing_suitability API has not been implemented')

    def rank(self, request, spec, catalog):
        request['furniture'][0]['candidate_record_ids'] = list(catalog)
        return self.module.rank_furnishing(request, spec, catalog)

    def entity(self, audit):
        return audit['per_entity']['item']

    def test_large_living_prefers_suitable_sofa_over_tiny_and_oversized(self):
        request, spec = scene()
        result, audit = self.rank(request, spec, {'tiny': record(1.3), 'good': record(2.75), 'huge': record(9)})
        self.assertEqual(result['furniture'][0]['preferred_candidate_record_ids'], ['good'])
        self.assertTrue(result['furniture'][0]['suitability_preference_generated'])
        row = self.entity(audit)
        self.assertEqual(row['room_dimensions_m'][:2], [8.6, 5.5])
        self.assertEqual(row['zone']['dimensions_m'], [4.2, 3.6])
        candidates = {c['record_id']: c for c in row['candidates']}
        self.assertEqual(candidates['tiny']['size_fit'], 'shortfall')
        self.assertEqual(candidates['huge']['size_fit'], 'oversized')
        self.assertLess(candidates['good']['cost'], candidates['tiny']['cost'])
        self.assertEqual(audit['entities'][0]['entity_id'], 'item')

    def test_explicit_small_zone_changes_preference(self):
        request, spec = scene()
        spec['constraints'] = {'furnishing': {'suitability': {'zones': {'living': {'dimensions_m': [3, 2.8]}}}}}
        result, _ = self.rank(request, spec, {'small': record(1.95), 'large': record(2.75)})
        self.assertEqual(result['furniture'][0]['preferred_candidate_record_ids'], ['small'])

    def test_current_eight_sofa_pool_reports_soft_capacity_shortfall(self):
        request, spec = scene()
        catalog = {str(i): record(w) for i, w in enumerate([1.878, 1.9, 1.95, 1.98, 2, 2.01, 2.033, 2.04])}
        result, audit = self.rank(request, spec, catalog)
        row = self.entity(audit)
        self.assertEqual(row['status'], 'capacity_shortfall')
        self.assertGreater(row['requirements']['min_width_m'], 2.04)
        self.assertEqual(result['furniture'][0]['candidate_record_ids'], list(catalog))
        self.assertTrue(row['fallback_allowed'])
        self.assertFalse(audit['geometry_qualified'])

    def test_pins_user_preferences_and_inputs_are_preserved(self):
        request, spec = scene()
        catalog = {'pinned': record(2.0), 'better': record(2.75), 'raw': record(2.8)}
        rule = request['furniture'][0]
        rule.update(candidate_record_ids=['pinned', 'better'], candidate_asset_ids=[catalog['pinned']['asset_id']],
                    asset_id=catalog['pinned']['asset_id'], source_sha256='source',
                    preferred_candidate_record_ids=['pinned'])
        before = copy.deepcopy((request, spec, catalog))
        result, audit = self.module.rank_furnishing(request, spec, catalog)
        self.assertEqual(result['furniture'][0], rule)
        self.assertEqual((request, spec, catalog), before)
        self.assertEqual([c['record_id'] for c in self.entity(audit)['candidates'] if c['eligible']], ['pinned'])
        self.assertNotIn('raw', [c['record_id'] for c in self.entity(audit)['candidates']])

    def test_empty_bound_domain_never_expands_from_catalog(self):
        request, spec = scene()
        result, audit = self.module.rank_furnishing(request, spec, {'raw': record(2.75)})
        self.assertEqual(self.entity(audit)['status'], 'no_eligible_records')
        self.assertNotIn('preferred_candidate_record_ids', result['furniture'][0])

    def test_native_source_dimensions_win_over_display_dimensions(self):
        request, spec = scene()
        tiny = record(1.2)
        tiny['dimensions_m'] = [2.75, .9, .85]
        result, _ = self.rank(request, spec, {'misleading': tiny, 'good': record(2.75)})
        self.assertEqual(result['furniture'][0]['preferred_candidate_record_ids'], ['good'])

    def test_missing_or_nonfinite_dimensions_never_become_good_fit(self):
        request, spec = scene()
        result, audit = self.rank(request, spec, {'nan': record(float('nan')), 'good': record(2.75)})
        self.assertEqual(result['furniture'][0]['preferred_candidate_record_ids'], ['good'])
        self.assertEqual(next(c for c in self.entity(audit)['candidates'] if c['record_id'] == 'nan')['size_fit'], 'unknown')

    def test_master_and_guest_bed_width_policy_uses_public_room_alias(self):
        catalog = {'narrow': record(1.0, 2, .9), 'double': record(1.5, 2, .9), 'master': record(1.8, 2, .9)}
        for room, expected in [('master', 'master'), ('guest', 'double')]:
            request, spec = scene('bed', room, (4.2, 4.3, 3))
            result, audit = self.rank(request, spec, catalog)
            self.assertEqual(result['furniture'][0]['preferred_candidate_record_ids'], [expected])
            self.assertEqual(self.entity(audit)['room_id'], {'master': 'bedroom_1', 'guest': 'bedroom_2'}[room])

    def test_wardrobe_prefers_useful_storage_width(self):
        request, spec = scene('wardrobe', 'master', (4.2, 4.3, 3))
        result, _ = self.rank(request, spec, {'small': record(.6, .6, 1.8), 'good': record(1.8, .6, 2), 'huge': record(5, .6, 2)})
        self.assertEqual(result['furniture'][0]['preferred_candidate_record_ids'], ['good'])

    def test_lamp_function_prefers_table_lamp_on_bedside_support(self):
        request, spec = scene('lamp', 'master')
        request['entities'][0].update(furnishing_function='bedside_lighting', supported_by_entity_id='nightstand')
        result, _ = self.rank(request, spec, {'floor': record(.4, .4, 1.65, subtype='floor_lamp'),
                                             'table': record(.25, .25, .45, subtype='table_lamp')})
        self.assertEqual(result['furniture'][0]['preferred_candidate_record_ids'], ['table'])

    def test_source_lamp_categories_enforce_support_function_without_size_guess(self):
        request, spec = scene('lamp', 'master')
        request['entities'][0].update(supported_by_entity_id='nightstand', support_relation='on_top')
        for field in ('category', 'normalized_category', 'binding_semantic_key', 'role',
                      'canonical_role', 'primary_role'):
            with self.subTest(field=field):
                _, audit = self.rank(request, spec, {
                    'floor': record(.3, .3, .45, **{field: 'floor_lamp'}),
                    'table': record(.3, .3, 1.4, **{field: 'table_lamp'}),
                    'unknown': record(.3, .3, 1.4, description='floor lamp')})
                rows = {r['record_id']: r for r in self.entity(audit)['candidates']}
                self.assertFalse(rows['floor']['hard_size_eligible'])
                self.assertIn('lamp_subtype_unsuitable_for_function', rows['floor']['hard_size_reasons'])
                self.assertEqual(rows['floor']['subtype'], 'floor_lamp')
                self.assertTrue(rows['table']['hard_size_eligible'])
                self.assertTrue(rows['unknown']['hard_size_eligible'])

    def test_explicit_lamp_subtype_is_preserved(self):
        for wanted, other in (('table_lamp', 'floor_lamp'), ('floor_lamp', 'table_lamp'),
                              ('ceiling_light', 'table_lamp'), ('wall_lamp', 'table_lamp'),
                              ('table_lamp', 'ceiling_light'), ('table_lamp', 'wall_lamp')):
            with self.subTest(wanted=wanted):
                request, spec = scene(wanted)
                _, audit = self.rank(request, spec, {'matching': record(.3,.3,.5,category=wanted),
                                                     'other': record(.3,.3,.5,category=other)})
                rows = {r['record_id']: r for r in self.entity(audit)['candidates']}
                self.assertTrue(rows['matching']['hard_size_eligible'])
                self.assertFalse(rows['other']['hard_size_eligible'])

    def test_coffee_table_proportion_tracks_preferred_sofa(self):
        request, spec = scene()
        request['entities'].append(dict(entity_id='table', room_id='living', category='coffee_table'))
        request['furniture'] = [dict(entity_id='table', candidate_record_ids=['tiny', 'table', 'huge']),
                                dict(entity_id='item', candidate_record_ids=['sofa'])]
        catalog = {'sofa': record(2.75), 'tiny': record(.4, .6, .45),
                   'table': record(1.5, .7, .45), 'huge': record(3.0, 1, .45)}
        result, audit = self.module.rank_furnishing(request, spec, catalog)
        self.assertEqual(result['furniture'][0]['preferred_candidate_record_ids'], ['table'])
        self.assertEqual(audit['per_entity']['table']['requirements']['reference_sofa_width_m'], 2.75)

    def test_small_admissible_sofa_seeds_actual_dependent_table_proportions(self):
        request,spec=scene()
        request['entities'].append(dict(entity_id='table',room_id='living',category='coffee_table'))
        request['furniture']=[dict(entity_id='item',candidate_record_ids=['tiny_sofa']),dict(entity_id='table',candidate_record_ids=['table'])]
        _,audit=self.module.rank_furnishing(request,spec,{'tiny_sofa':record(1.3),'table':record(1.8,.8,.5)})
        self.assertFalse(audit['per_entity']['table']['requirements'].get('reference_pending'))
        self.assertEqual(audit['per_entity']['table']['requirements']['reference_sofa_width_m'],1.3)

    def test_seed_and_catalog_order_are_deterministic_and_cohort_excludes_bad_size(self):
        request, spec = scene()
        catalog = {'a': record(2.75), 'b': record(2.75), 'tiny': record(1.2)}
        first, audit = self.rank(request, spec, catalog)
        second, _ = self.module.rank_furnishing(request, spec, dict(reversed(list(catalog.items()))))
        self.assertEqual(first, second)
        self.assertEqual(set(self.entity(audit)['top_suitability_cohort']), {'a', 'b'})

    def saved(self, dimensions=(2.75, .9, .85)):
        return dict(geometry_passed=True, complete=True, entity_readbacks={'item': dict(
            dimensions_m=list(dimensions), world_bbox_m=[[1, 1, 0], [1+dimensions[0], 1+dimensions[1], dimensions[2]]],
            record_id='chosen', asset_id=record(2.75)['asset_id'],
            asset_sha256='source', runtime_sha256='runtime')})

    def ranked(self):
        request, spec = scene()
        request, _ = self.rank(request, spec, {'chosen': record(2.75)})
        return request, spec

    def test_saved_geometry_dimension_mismatch_is_unqualified(self):
        request, spec = self.ranked()
        audit = self.module.audit_furnishing_geometry(spec, request, self.saved((1.2, .9, .85)))
        self.assertEqual(self.entity(audit)['status'], 'source_dimension_mismatch')
        self.assertFalse(audit['qualified'])

    def test_saved_geometry_source_hash_mismatch_is_unqualified(self):
        request, spec = self.ranked()
        geometry = self.saved()
        geometry['entity_readbacks']['item']['asset_sha256'] = 'wrong'
        audit = self.module.audit_furnishing_geometry(spec, request, geometry)
        self.assertEqual(self.entity(audit)['status'], 'source_identity_mismatch')
        self.assertFalse(audit['qualified'])

    def test_actual_short_sofa_fallback_reports_shortfall_not_geometry_failure(self):
        request, spec = scene()
        request, _ = self.rank(request, spec, {'chosen': record(2.033)})
        geometry = self.saved((2.033, .9, .85))
        geometry['entity_readbacks']['item']['asset_id'] = record(2.033)['asset_id']
        audit = self.module.audit_furnishing_geometry(spec, request, geometry)
        self.assertEqual(self.entity(audit)['status'], 'suitable')
        self.assertEqual(self.entity(audit)['size_fit'], 'shortfall')
        self.assertTrue(audit['native_geometry_passed'])
        self.assertTrue(audit['qualified'])

    def test_missing_readbacks_and_source_binding_stay_pending(self):
        request, spec = self.ranked()
        audit = self.module.audit_furnishing_geometry(spec, request, {})
        self.assertEqual(self.entity(audit)['status'], 'pending_saved_geometry')
        geometry = self.saved()
        for key in ['record_id', 'asset_id', 'asset_sha256', 'runtime_sha256']:
            geometry['entity_readbacks']['item'].pop(key)
        audit = self.module.audit_furnishing_geometry(spec, request, geometry)
        self.assertEqual(self.entity(audit)['status'], 'pending_source_binding')
        self.assertFalse(audit['qualified'])

    def test_matching_readback_dimensions_and_source_can_pass_scoped_audit(self):
        request, spec = self.ranked()
        audit = self.module.audit_furnishing_geometry(spec, request, self.saved())
        self.assertEqual(self.entity(audit)['status'], 'suitable')
        self.assertTrue(audit['qualified'])
        self.assertFalse(audit['whole_house_acceptance'])

    def test_saved_geometry_must_match_placeholder_within_five_centimetres_per_axis(self):
        request, spec = self.ranked()
        request['entities'][0]['procedural_placeholder'] = dict(
            dimensions_m=[2.70, .90, .85], tolerance_m=.05)
        accepted = self.module.audit_furnishing_geometry(spec, request, self.saved())
        self.assertTrue(self.entity(accepted)['procedural_placeholder_dimension_match'])
        self.assertEqual(self.entity(accepted)['status'], 'suitable')
        request['entities'][0]['procedural_placeholder']['dimensions_m'] = [2.69, .90, .85]
        rejected = self.module.audit_furnishing_geometry(spec, request, self.saved())
        self.assertFalse(self.entity(rejected)['procedural_placeholder_dimension_match'])
        self.assertEqual(self.entity(rejected)['status'], 'procedural_placeholder_dimension_mismatch')
        self.assertFalse(rejected['qualified'])

    def test_saved_geometry_uses_ten_percent_for_new_placeholder_contract(self):
        request, spec = self.ranked()
        request['entities'][0]['procedural_placeholder'] = dict(
            dimensions_m=[2.5, .90, .85], tolerance_ratio=.10)
        accepted = self.module.audit_furnishing_geometry(spec, request, self.saved())
        self.assertTrue(self.entity(accepted)['procedural_placeholder_dimension_match'])
        request['entities'][0]['procedural_placeholder']['dimensions_m'][0] = 2.49
        rejected = self.module.audit_furnishing_geometry(spec, request, self.saved())
        self.assertFalse(self.entity(rejected)['procedural_placeholder_dimension_match'])
        self.assertEqual(self.entity(rejected)['status'], 'procedural_placeholder_dimension_mismatch')

    def test_outside_actual_room_bounds_is_not_suitable(self):
        request, spec = self.ranked()
        spec['rooms'][0]['bounds_m'] = [0, 0, 8.6, 5.5]
        geometry = self.saved()
        geometry['entity_readbacks']['item']['world_bbox_m'] = [[8, 1, 0], [10.75, 1.9, .85]]
        audit = self.module.audit_furnishing_geometry(spec, request, geometry)
        self.assertEqual(self.entity(audit)['status'], 'outside_room_or_zone')
        self.assertFalse(audit['qualified'])

    def test_declared_zone_audits_four_seat_screen_and_actual_extent_separately(self):
        request, spec = scene()
        request['furnishing_zones'] = [dict(zone_id='living_seating', room_id='living',
            bounds_xy_m=[2.3, 2.7, 6.8, 5.5], entity_ids=['item', 'chair1', 'chair2'],
            purpose='four_adult_seating_and_cup_task', required_seats=4)]
        for eid in ['chair1', 'chair2']:
            request['entities'].append(dict(entity_id=eid, room_id='living', category='armchair'))
            request['furniture'].append(dict(entity_id=eid, candidate_record_ids=['chair']))
        request['furniture'][0]['candidate_record_ids'] = ['chosen']
        request, _ = self.module.rank_furnishing(request, spec,
            {'chosen': record(2.033), 'chair': record(.8, .8, .85)})
        geometry = self.saved((2.033, .9, .85))
        geometry['entity_readbacks']['item'].update(asset_id=record(2.033)['asset_id'],
            world_bbox_m=[[2.5, 4.5, 0], [4.533, 5.4, .85]])
        for eid, x in [('chair1', 5), ('chair2', 6)]:
            geometry['entity_readbacks'][eid] = dict(dimensions_m=[.8, .8, .85], record_id='chair',
                asset_id=record(.8, .8, .85)['asset_id'], asset_sha256='source', runtime_sha256='runtime',
                world_bbox_m=[[x, 3, 0], [x+.8, 3.8, .85]])
        audit = self.module.audit_furnishing_geometry(spec, request, geometry)
        zone = audit['zones'][0]
        self.assertAlmostEqual(zone['room_area_m2'], 47.3)
        self.assertAlmostEqual(zone['zone_area_m2'], 12.6)
        self.assertEqual(zone['seat_capacity_screen']['observed_seats'], 4)
        self.assertEqual(zone['position_status'], 'inside_zone')
        self.assertEqual(self.entity(audit)['status'], 'suitable')
        self.assertEqual(self.entity(audit)['size_fit'], 'shortfall')
        self.assertTrue(audit['qualified'])
        geometry['entity_readbacks']['chair2']['world_bbox_m'] = [[7, 3, 0], [7.8, 3.8, .85]]
        audit = self.module.audit_furnishing_geometry(spec, request, geometry)
        self.assertEqual(audit['zones'][0]['position_status'], 'outside_zone')

    def test_only_unknown_sizes_do_not_generate_a_preference(self):
        request, spec = scene()
        result, audit = self.rank(request, spec, {'unknown': record(float('nan'))})
        self.assertNotIn('preferred_candidate_record_ids', result['furniture'][0])
        self.assertEqual(self.entity(audit)['top_suitability_cohort'], [])

    def test_invalid_declared_zone_cannot_become_a_fit(self):
        request, spec = scene()
        request['furnishing_zones'] = [dict(zone_id='bad', room_id='living',
            bounds_xy_m=[6, 2, 3, 5], entity_ids=['item'])]
        result, audit = self.rank(request, spec, {'sofa': record(2.75)})
        self.assertEqual(self.entity(audit)['candidates'][0]['size_fit'], 'unknown')
        self.assertNotIn('preferred_candidate_record_ids', result['furniture'][0])

    def test_native_failed_geometry_cannot_become_a_qualified_final_audit(self):
        request, spec = self.ranked()
        geometry = self.saved()
        geometry['geometry_passed'] = False
        audit = self.module.audit_furnishing_geometry(spec, request, geometry)
        self.assertFalse(audit['qualified'])

    def test_explicit_empty_user_preference_is_respected(self):
        request, spec = scene()
        request['furniture'][0]['preferred_candidate_record_ids'] = []
        result, _ = self.rank(request, spec, {'good': record(2.75)})
        self.assertEqual(result['furniture'][0]['preferred_candidate_record_ids'], [])
        self.assertNotIn('suitability_preference_generated', result['furniture'][0])

    def test_saved_source_frame_identity_and_yaw_do_not_swap_bed_dimensions(self):
        request, spec = scene('bed', 'master', (4.2, 4.3, 3))
        source = record(1.8, 2, .9)
        request, _ = self.rank(request, spec, {'chosen': source})
        geometry = dict(geometry_passed=True, complete=True, entity_readbacks={'item': dict(
            dimensions_m=[1.8, 2, .9], yaw_deg=90,
            world_bbox_m=[[.1, .1, 0], [2.1, 1.9, .9]],
            collision_representation={k: source[k] for k in ('asset_id', 'asset_sha256', 'runtime_sha256')})})
        before = copy.deepcopy((spec, request, geometry))
        audit = self.module.audit_furnishing_geometry(spec, request, geometry)
        self.assertEqual(self.entity(audit)['status'], 'suitable')
        self.assertEqual((spec, request, geometry), before)

    def test_catalog_hash_pins_are_not_relaxed_for_a_larger_record(self):
        request, spec = scene()
        request['furniture'][0]['source_sha256'] = 'source'
        wrong = record(2.75)
        wrong['asset_sha256'] = 'wrong'
        result, audit = self.rank(request, spec, {'small': record(2), 'wrong': wrong})
        self.assertEqual(result['furniture'][0]['preferred_candidate_record_ids'], ['small'])
        self.assertFalse(next(c for c in self.entity(audit)['candidates'] if c['record_id'] == 'wrong')['eligible'])

    def test_final_table_reference_uses_actual_selected_sofa_not_ranked_winner(self):
        request, spec = scene()
        request['entities'].append(dict(entity_id='table', room_id='living', category='coffee_table'))
        request['furniture'] = [dict(entity_id='item', candidate_record_ids=['large', 'small']),
                                dict(entity_id='table', candidate_record_ids=['table'])]
        catalog = {'large': record(2.75), 'small': record(2), 'table': record(1.5, .7, .45)}
        request, _ = self.module.rank_furnishing(request, spec, catalog)
        geometry = self.saved((2, .9, .85))
        geometry['entity_readbacks']['item'].update(record_id='small', asset_id=catalog['small']['asset_id'])
        geometry['entity_readbacks']['table'] = dict(dimensions_m=[1.5, .7, .45], record_id='table',
            asset_id=catalog['table']['asset_id'], asset_sha256='source', runtime_sha256='runtime',
            world_bbox_m=[[1, 1, 0], [2.5, 1.7, .45]])
        audit = self.module.audit_furnishing_geometry(spec, request, geometry)
        self.assertEqual(audit['per_entity']['table']['requirements']['reference_sofa_width_m'], 2)
        self.assertEqual(audit['per_entity']['table']['status'], 'suitable')
        self.assertEqual(audit['per_entity']['table']['size_fit'], 'oversized')

    def test_missing_zone_member_keeps_four_seat_claim_pending(self):
        request, spec = self.ranked()
        request['furnishing_zones'] = [dict(zone_id='living_seating', room_id='living',
            bounds_xy_m=[0, 0, 4.2, 3.6], entity_ids=['item', 'missing'], required_seats=4)]
        audit = self.module.audit_furnishing_geometry(spec, request, self.saved())
        self.assertEqual(audit['zones'][0]['seat_capacity_screen']['status'], 'pending')
        self.assertFalse(audit['qualified'])

    def test_incomplete_native_geometry_remains_pending(self):
        request, spec = self.ranked()
        geometry = self.saved()
        geometry['complete'] = False
        self.assertFalse(self.module.audit_furnishing_geometry(spec, request, geometry)['qualified'])

    def test_size_suitable_native_backup_still_requires_a_fallback_receipt(self):
        request, spec = scene()
        request, _ = self.rank(request, spec, {'preferred': record(2.75), 'backup': record(2.5)})
        geometry = self.saved((2.5, .9, .85))
        geometry['entity_readbacks']['item'].update(record_id='backup', asset_id=record(2.5)['asset_id'])
        self.assertNotIn('backup', request['furniture'][0]['preferred_candidate_record_ids'])
        audit = self.module.audit_furnishing_geometry(spec, request, geometry)
        row = self.entity(audit)
        self.assertEqual(row['status'], 'suitable')
        self.assertTrue(row['fallback_receipt']['required'])
        self.assertEqual(row['fallback_receipt']['reason'], 'native_selected_nonpreferred_record')

    def test_backup_inside_grouped_preference_list_is_still_recorded_as_fallback(self):
        request,spec=scene()
        request,_=self.rank(request,spec,{'preferred':record(2.75),'backup':record(2.5)})
        request['furniture'][0]['preferred_candidate_record_ids']=['preferred','backup']
        geometry=self.saved((2.5,.9,.85))
        geometry['entity_readbacks']['item'].update(record_id='backup',asset_id=record(2.5)['asset_id'])
        row=self.entity(self.module.audit_furnishing_geometry(spec,request,geometry))
        self.assertEqual(row['status'],'suitable')
        self.assertTrue(row['fallback_receipt']['required'])

    def test_saved_assessment_retains_authenticated_source_lamp_subtype(self):
        for taxonomy in ({'subtype':'floor_lamp'}, {'category':'floor_lamp'},
                         {'subtype':'table_lamp','category':'floor_lamp'}):
            with self.subTest(taxonomy=taxonomy):
                request,spec=scene('lamp','master')
                request['entities'][0]['furnishing_function']='bedside_lighting'
                source=record(.25,.25,.45,**taxonomy)
                request,_=self.rank(request,spec,{'chosen':source})
                geometry=self.saved((.25,.25,.45))
                geometry['entity_readbacks']['item']['asset_id']=source['asset_id']
                row=self.entity(self.module.audit_furnishing_geometry(spec,request,geometry))
                self.assertFalse(row['qualified'])
                self.assertIn('lamp_subtype_unsuitable_for_function',row['reasons'])


if __name__ == '__main__':
    unittest.main()


def test_residential_desk_preferences_are_soft_and_opt_in():
    from furnishing_suitability import rank_furnishing
    req,spec=scene('desk','master')
    catalog={'console':record(1.2192,.36144,.8128,canonical_front_axis='-Y',source_semantic_evidence={'authored_source':{'wordnet_synset':'console_table.n.01'}}),
             'desk':record(1.2,.6,.75,canonical_front_axis='-Y',source_semantic_evidence={'authored_source':{'wordnet_synset':'desk.n.01'}})}
    req['furniture'][0]['candidate_record_ids']=list(catalog)
    _,old=rank_furnishing(req,spec,catalog)
    assert len({r['cost'] for r in old['per_entity']['item']['candidates']})==1
    spec['constraints']={'furnishing':{'quantity_program':{'residential_profile':{'name':'balanced_visual_v1'}}}}
    out,audit=rank_furnishing(req,spec,catalog)
    assert out['furniture'][0]['preferred_candidate_record_ids']==['desk']
    assert out['furniture'][0]['candidate_record_ids']==list(catalog)
    candidates={r['record_id']:r for r in audit['per_entity']['item']['candidates']}
    assert candidates['console']['eligible'] and candidates['console']['hard_size_eligible']
    assert candidates['console']['cost']>candidates['desk']['cost']
    req['furniture'][0].update(record_id='console',preferred_candidate_record_ids=['console'])
    out,_=rank_furnishing(req,spec,catalog)
    assert out['furniture'][0]['preferred_candidate_record_ids']==['console']


def test_only_console_remains_available_with_explicit_fallback_evidence():
    from furnishing_suitability import rank_furnishing
    req,spec=scene('desk','master')
    spec['constraints']={'furnishing':{'quantity_program':{'residential_profile':{'name':'balanced_visual_v1'}}}}
    req['furniture'][0]['candidate_record_ids']=['console']
    catalog={'console':record(1.2192,.36144,.8128,canonical_front_axis='-Y',wordnet_synset='console_table.n.01')}
    out,audit=rank_furnishing(req,spec,catalog)
    row=audit['per_entity']['item']
    assert row['fallback_allowed'] and row['fallback_receipt_required']
    assert row['candidates'][0]['hard_size_eligible'] and row['candidates'][0]['eligible']
    assert out['furniture'][0]['candidate_record_ids']==['console']
    assert 'source_use_conflict_soft_preference' in row['candidates'][0]['reasons']


def test_residential_prepared_desk_depth_uses_front_x_and_unknown_stays_unknown():
    from furnishing_suitability import rank_furnishing
    req,spec=scene('desk','master')
    spec['constraints']={'furnishing':{'quantity_program':{'residential_profile':{'name':'balanced_visual_v1'}}}}
    catalog={'shallow_x':record(.36,1.2,.75,canonical_front_axis='+X'),
             'desk_x':record(.60,1.2,.75,canonical_front_axis='+X'),
             'unknown':record(1.2,.60,.75)}
    req['furniture'][0]['candidate_record_ids']=list(catalog)
    out,audit=rank_furnishing(req,spec,catalog)
    rows={r['record_id']:r for r in audit['per_entity']['item']['candidates']}
    assert rows['shallow_x'].get('observed_depth_m')==.36
    assert rows['desk_x'].get('observed_depth_m')==.60
    assert rows['unknown'].get('depth_status')=='unknown_front'
    assert rows['unknown']['observed_depth_m'] is None
    assert rows['unknown']['hard_size_eligible']
    assert out['furniture'][0]['preferred_candidate_record_ids']==['desk_x']


def test_saved_desk_audit_carries_bound_canonical_front_axis():
    from furnishing_suitability import rank_furnishing,audit_furnishing_geometry
    req,spec=scene('desk','master')
    spec['constraints']={'furnishing':{'quantity_program':{'residential_profile':{'name':'balanced_visual_v1'}}}}
    source=record(.36,1.2,.75,canonical_front_axis='+X')
    req['furniture'][0]['candidate_record_ids']=['console']
    ranked,_=rank_furnishing(req,spec,{'console':source})
    readback=dict(dimensions_m=[.36,1.2,.75],record_id='console',world_bbox_m=[[1,1,0],[1.36,2.2,.75]],
                  **{k:source[k] for k in ('asset_id','asset_sha256','runtime_sha256','canonical_transform')})
    audit=audit_furnishing_geometry(spec,ranked,{'entity_readbacks':{'item':readback}})
    row=audit['per_entity']['item']
    assert row['source_binding_status']=='matched'
    assert row.get('observed_depth_m')==.36
    assert 'depth_below_function_target' in row['reasons']


def test_adaptive_wardrobe_width_scales_with_east_west_wall_and_stays_soft():
    import furnishing_suitability as fs
    for width, expected in [(4.2, 'wide'), (2.8, 'small')]:
        request, spec = scene('wardrobe', 'master', (width, 4.8, 3))
        request['search']={'residential_soft_layout':{'adaptive_relations':True}}
        request['furniture'][0]['candidate_record_ids']=['small','wide']
        result,audit=fs.rank_furnishing(request,spec,{'small':record(1.8,.6,2), 'wide':record(2.8,.6,2.6)})
        assert result['furniture'][0]['preferred_candidate_record_ids']==[expected]
        assert audit['per_entity']['item']['requirements']['hard_requirements']=={}


def test_explicit_storage_width_survives_adaptive_default():
    import furnishing_suitability as fs
    request,spec=scene('wardrobe','master',(4.2,4.8,3))
    request['search']={'residential_soft_layout':{'adaptive_relations':True}}
    spec['constraints']={'furnishing':{'suitability':{'storage_target_width_m':1.8}}}
    request['furniture'][0]['candidate_record_ids']=['small','wide']
    result,_=fs.rank_furnishing(request,spec,{'small':record(1.8,.6,2), 'wide':record(2.8,.6,2.6)})
    assert result['furniture'][0]['preferred_candidate_record_ids']==['small']
