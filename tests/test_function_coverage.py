import copy
import unittest
from unittest.mock import patch
from full_furnishing import enrich_furnishing
from full_furnishing_layout import furnished_anchors
from task_scene_setup import residential_plan


def room(rid, kind):
    return dict(room_id=rid, room_type=kind, bounds_m=[0, 0, 8, 8])


def entity(eid, rid, category, **kw):
    return dict(entity_id=eid, room_id=rid, category=category, role=category, **kw)


class FunctionCoverageTests(unittest.TestCase):
    def test_existing_counter_and_bedside_light_are_not_multiplied(self):
        spec=dict(rooms=[room('k','kitchen'),room('b','bedroom')],entities=[
            entity('counter','k','kitchen_counter'),entity('lamp','b','lamp')])
        result=enrich_furnishing(spec)
        for category in ('kitchen_counter','lamp','nightstand','upper_cabinet'):
            self.assertEqual(sum(e['category']==category for e in result['entities']),1,category)

    def test_separate_bedrooms_chair_sets_originals_and_idempotence(self):
        originals=[entity('bed1','b1','bed',asset_id='shared'),
                   entity('bed2','b2','bed',asset_id='shared')]
        originals += [entity('chair'+str(i),'k','dining_chair') for i in range(6)]
        spec=dict(rooms=[room('b1','bedroom'),room('b2','bedroom'),room('k','kitchen'),room('bal','balcony')],entities=originals)
        result=enrich_furnishing(spec)
        self.assertEqual(result['entities'][:len(originals)],originals)
        self.assertEqual(spec['entities'], originals)
        self.assertEqual(enrich_furnishing(result),result)
        self.assertEqual(sum(e['category']=='bed' for e in result['entities']),2)
        self.assertEqual(sum(e['category']=='dining_chair' and e['room_id']=='k' for e in result['entities']),6)
        self.assertEqual(sum(e['category']=='dining_chair' and e['room_id']=='bal' for e in result['entities']),2)

    def test_one_unassigned_chair_cannot_cover_desk_and_dining(self):
        # A dining surface can already be authored in a bedroom; functions
        # assigned to another use must not be silently claimed by desk seating.
        spec=dict(rooms=[room('b','bedroom')],entities=[entity('chair','b','dining_chair',furnishing_function='dining_seating')])
        result=enrich_furnishing(spec)
        row=next(r for r in result['constraints']['furnishing']['quantity_program']['requirements'] if r['function']=='desk_seating')
        self.assertNotIn('chair',row['entity_ids'])

    def test_unassigned_chair_is_allocated_once_across_independent_uses(self):
        # Exercise a kitchen with a separate desk as well as its dining set.
        # Public category alone cannot satisfy both functional allocations.
        import full_furnishing
        desk_rule=('desk_seating','dining_chair',1,'dining_chair','dining_chair')
        spec=dict(rooms=[room('k','kitchen')],entities=[entity('chair','k','dining_chair')])
        with patch.object(full_furnishing,'KITCHEN',full_furnishing.KITCHEN+(desk_rule,)):
            result=enrich_furnishing(spec)
            self.assertEqual(enrich_furnishing(result),result)
        rows={r['function']:r for r in result['constraints']['furnishing']['quantity_program']['requirements']}
        self.assertTrue(set(rows['desk_seating']['entity_ids']).isdisjoint(rows['dining_seating']['entity_ids']))
        self.assertEqual(len(rows['dining_seating']['entity_ids']),4)

    def test_each_empty_bedroom_gets_its_own_bed(self):
        result=enrich_furnishing(dict(rooms=[room('b1','bedroom'),room('b2','bedroom')],entities=[]))
        self.assertEqual({e['room_id'] for e in result['entities'] if e['category']=='bed'}, {'b1','b2'})

    def test_candidate_exhaustion_leaves_missing_function_visible(self):
        spec=dict(rooms=[room('k','kitchen')],entities=[],constraints={'furnishing':{
            'native_capabilities':{'kitchen_counter':{'candidate_count':0}}}})
        program=enrich_furnishing(spec)['constraints']['furnishing']['quantity_program']
        row=next(r for r in program['requirements'] if r['function']=='worktop')
        self.assertEqual(row['entity_ids'],[])
        self.assertEqual(row['missing_count'],1)
        self.assertEqual(row['status'],'blocked_native_candidate_domain')
        self.assertGreaterEqual(program['function_coverage']['missing_function_count'],3)

    def test_coverage_records_unsupported_essentials_without_fake_entities(self):
        result=enrich_furnishing(dict(rooms=[room('k','kitchen')],entities=[]))
        program=result['constraints']['furnishing']['quantity_program']
        gaps={r['function']:r for r in program['coverage_gaps']}
        self.assertIn('laundry',gaps)
        self.assertIn('curtains',gaps)
        coverage=program['function_coverage']
        self.assertGreaterEqual(coverage['missing_function_count'],2)
        self.assertEqual(coverage['fulfilled_function_count'],0)
        self.assertFalse(coverage['native_assets_qualified'])
        self.assertFalse(any(e.get('furnishing_function') in gaps for e in result['entities']))


class AbsoluteAnchorTests(unittest.TestCase):
    def test_translated_resized_dining_centers_are_actual_coordinates(self):
        plan=copy.deepcopy(residential_plan())
        r=next(r for r in plan['rooms'] if r['room_id']=='kitchen')
        r['bounds_m']=[20,30,30,38]
        entities=[entity('table','kitchen','dining_table',furnishing_function='dining_surface')]
        entities += [entity('c'+str(i),'kitchen','dining_chair',furnishing_function='dining_seating') for i in range(4)]
        result=furnished_anchors(dict(entities=entities),plan)
        self.assertEqual(result['entities'][0]['preferred_center_xy_m'],[25,34])
        self.assertEqual([e['preferred_center_xy_m'] for e in result['entities'][1:]],[[25,33.3],[25,34.7],[24.05,34],[25.95,34]])

    def test_mapped_living_parent_anchor_is_not_mapped_again(self):
        plan=copy.deepcopy(residential_plan())
        r=next(r for r in plan['rooms'] if r['room_id']=='living')
        r['bounds_m']=[20,30,36,40]
        result=furnished_anchors(dict(entities=[entity('side','living','side_table'),entity('lamp','living','lamp')]),plan)
        self.assertEqual(result['entities'][0]['preferred_center_xy_m'],result['entities'][1]['preferred_center_xy_m'])
