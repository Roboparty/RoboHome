"""Recovery never deletes core furniture to make a layout feasible."""
import sys
import unittest
import unittest.mock
from pathlib import Path
sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src')))
sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation/real_assets'))
import layout_recovery_evidence as ev


def entity(eid, role, room='r', category=None):
    return dict(entity_id=eid, role=role, category=category or role, room_id=room, requirements=dict(best_effort_furnishing=True))


def case(*entities):
    original = dict(entities=list(entities), furniture=[], relations=[], constraints={})
    report = dict(status='infeasible_on_declared_pose_grid',
                  rooms=[dict(room_id='r', passed=False, conflict_evidence=[dict(entity_ids=[e['entity_id'] for e in entities], reason='furniture_collision')])])
    return original, report


class CoreFurniture(unittest.TestCase):
    def test_core_set(self):
        original, _ = case(entity('b', 'bed'), entity('w', 'wardrobe'), entity('s', 'sofa'), entity('d', 'dining_table'), entity('t', 'toilet'),
                           entity('k', 'cabinet', category='kitchen_counter'), entity('f', 'refrigerator'), entity('o', 'oven'),
                           entity('sh', 'shower'), entity('si', 'sink'), entity('l', 'lamp'), entity('c', 'cabinet', category='bookcase'))
        self.assertEqual(ev.core_layout_entities(original), {'b', 'w', 's', 'd', 't', 'k', 'f', 'o', 'sh', 'si'})

    def test_the_bed_is_never_the_omission_but_a_lamp_may_be(self):
        original, report = case(entity('bed', 'bed'), entity('lamp', 'lamp'))
        self.assertEqual(ev.optional_omission(original, original, report, ['bed', 'lamp'], set()), ('lamp', ['lamp']))

    def test_only_core_furniture_in_conflict_gives_no_omission(self):
        original, report = case(entity('bed', 'bed'), entity('w', 'wardrobe'))
        self.assertIsNone(ev.optional_omission(original, original, report, ['bed', 'w'], set()))

    def test_recorded_omission_of_core_furniture_is_rejected_on_replay(self):
        original, _ = case(entity('bed', 'bed'), entity('lamp', 'lamp'))
        with self.assertRaises(ValueError):
            ev.validate_layout_omissions(original, {'bed': dict(omitted_entity_ids=['bed'])})


def living_room(*extra):
    """A best-effort living room shaped like the generated one: the TV stands on the media console."""
    tv = entity('television', 'television', room='living')
    tv['supported_by_entity_id'] = 'media_console'
    return [entity('sofa', 'sofa', room='living'), entity('coffee_table', 'coffee_table', room='living'),
            entity('media_console', 'cabinet', room='living', category='media_console'), tv, *extra]


def budget_report(participants):
    return dict(status='search_budget_exhausted', passed=False, rooms=[dict(
        room_id='living', passed=False, budget_exhausted=True,
        conflict_evidence=[dict(entity_ids=list(participants), reason='entity_relation', count=10)])])


class LivingRoomFunction(unittest.TestCase):
    """The television, its console and the coffee table are living-room content (room_audit_rules.CONTENT)."""

    def test_living_room_function_is_core(self):
        original = dict(entities=living_room(entity('bookcase', 'cabinet', room='living', category='bookcase'),
                                             entity('rug', 'rug', room='living'), entity('lamp', 'lamp', room='living')))
        self.assertEqual(ev.core_layout_entities(original), {'sofa', 'coffee_table', 'media_console', 'television'})

    def test_budget_gap_takes_the_bookcase_never_the_television(self):
        bookcase = entity('bookcase', 'cabinet', room='living', category='bookcase')
        original = dict(entities=living_room(bookcase), furniture=[], relations=[], constraints={})
        report = budget_report(['television', 'sofa', 'media_console', 'bookcase'])
        priority = ['television', 'media_console', 'sofa', 'bookcase']
        self.assertEqual(ev.optional_omission(original, original, report, priority, set(), allow_budget_exhausted=True),
                         ('bookcase', ['bookcase']))

    def test_console_omission_cannot_take_the_television_along(self):
        original = dict(entities=living_room(), furniture=[], relations=[], constraints={})
        report = budget_report(['media_console', 'sofa', 'television'])
        self.assertIsNone(ev.optional_omission(original, original, report, ['media_console', 'television', 'sofa'],
                                               set(), allow_budget_exhausted=True))

    def test_recorded_television_gap_is_rejected_on_replay(self):
        original = dict(entities=living_room(), furniture=[], relations=[], constraints={})
        for omitted in (['television'], ['media_console', 'television'], ['coffee_table']):
            with self.subTest(omitted=omitted), self.assertRaisesRegex(ValueError, 'protected'):
                ev.validate_layout_omissions(original, {eid: dict(omitted_entity_ids=omitted) for eid in omitted})

    def test_repeated_budget_failure_replaces_instead_of_omitting_the_television(self):
        import layout_recovery as recovery
        original = dict(entities=living_room(), furniture=[dict(entity_id=e['entity_id']) for e in living_room()])
        selected = {k: [dict(v) for v in rows] for k, rows in original.items()}
        for row in selected['furniture']:
            row.update(candidate_asset_ids=[row['entity_id'] + '_a'], candidate_record_ids=[row['entity_id'] + '_a_ref'])
        domains = {e['entity_id']: [e['entity_id'] + '_a', e['entity_id'] + '_b'] for e in living_room()}
        report = budget_report(['television', 'sofa', 'media_console'])
        history = [dict(recovery_plan=dict(failed_room_id='living', changed_entity_id=e))
                   for e in ('sofa', 'television', 'media_console', 'television')]
        with unittest.mock.patch.dict('os.environ', {'RHG_LAYOUT_RECOVERY_POLICY': 'conflict_weighted'}):
            plan = recovery.plan_recovery(original, selected, report, domains, {}, history=history)
        self.assertEqual(plan['status'], 'retry_same_style_function_pool')
        self.assertNotIn('layout_omitted_entity_ids', plan)
        self.assertEqual(set(plan['required_entity_ids']), {'sofa', 'coffee_table', 'media_console', 'television'})

    def test_rug_assembly_gap_cannot_take_a_television_along(self):
        import layout_recovery as recovery
        tv = entity('television', 'television', room='living')
        tv['supported_by_entity_id'] = 'rug'
        rows = [entity('table', 'side_table', room='living'), entity('rug', 'rug', room='living'), tv]
        original = dict(entities=rows)
        manifest = dict(entities=[
            dict(entity_id='table', derived_support_relation=dict(
                source='actual_floor_cover_mesh_and_furniture_bottom_contacts', added_support_parent_entity_id='rug')),
            dict(entity_id='rug', role='rug'), dict(entity_id='television', role='television')])
        record = dict(entity_id='table', parent_entity_id='rug')
        self.assertIsNone(recovery.assembly_omission_target(original, original, manifest, record))
        tv['role'] = tv['category'] = 'plant'
        self.assertEqual(recovery.assembly_omission_target(original, original, manifest, record),
                         ('rug', ['rug', 'television']))



class ProtectionBoundaries(unittest.TestCase):
    def test_decorative_lamp_cannot_take_a_core_dependent(self):
        lamp = entity('lamp', 'lamp', room='living')
        lamp['supported_by_entity_id'] = 'table'
        tv = entity('tv', 'television', room='living')
        tv['supported_by_entity_id'] = 'lamp'
        original = dict(entities=[entity('table', 'side_table', room='living'), lamp, tv])
        self.assertIsNone(ev._decorative_lamp_target(original, original, ['lamp', 'table']))
        tv['role'] = tv['category'] = 'plant'
        self.assertEqual(ev._decorative_lamp_target(original, original, ['lamp', 'table']),
                         ('lamp', 'table', ['lamp', 'tv']))

    def test_exhausted_core_pool_stops_instead_of_dropping_core(self):
        import layout_recovery as recovery
        original = dict(entities=living_room(), furniture=[dict(entity_id=e['entity_id']) for e in living_room()])
        selected = dict(entities=living_room(), furniture=[dict(entity_id=e['entity_id'],
            candidate_asset_ids=[e['entity_id']+'_a'], candidate_record_ids=[e['entity_id']+'_r']) for e in living_room()])
        domains = {e['entity_id']: [e['entity_id']+'_a'] for e in living_room()}
        report = budget_report(['television', 'sofa', 'media_console', 'coffee_table'])
        with unittest.mock.patch.dict('os.environ', {'RHG_LAYOUT_RECOVERY_POLICY': 'stable_group_v1'}):
            plan = recovery.plan_recovery(original, selected, report, domains, {},
                history_counts={'living': {'television': 5}})
        self.assertEqual(plan['status'], 'layout_candidates_exhausted')
        self.assertNotIn('layout_omitted_entity_ids', plan)

    def test_pinned_decoration_is_not_used_as_tv_escape_route(self):
        bookcase = entity('bookcase', 'cabinet', room='living', category='bookcase')
        bookcase['requirements']['must_include'] = True
        original = dict(entities=living_room(bookcase), furniture=[], relations=[], constraints={})
        report = budget_report(['television', 'media_console', 'bookcase'])
        self.assertIsNone(ev.optional_omission(original, original, report,
            ['television', 'media_console', 'bookcase'], set(), allow_budget_exhausted=True))

if __name__ == '__main__':
    unittest.main()
