"""A fixed measured door frame cannot be repaired by unrelated furniture."""
import copy
import os
import unittest
from unittest.mock import patch

import layout_recovery
from layout_recovery_evidence import structural_participants, exhaustion_key


def fixture():
    original = dict(entities=[
        dict(entity_id=eid, room_id='living', requirements={'required': True})
        for eid in ('cup', 'table', 'stand', 'lamp')],
        furniture=[dict(entity_id=eid) for eid in ('cup', 'table', 'stand', 'lamp')])
    selected = copy.deepcopy(original)
    for rule in selected['furniture']:
        rule.update(candidate_asset_ids=[rule['entity_id']+'_a'],
                    candidate_record_ids=[rule['entity_id']+'_a_ref'])
    domains = {e['entity_id']: [e['entity_id']+'_a', e['entity_id']+'_b']
               for e in selected['entities']}
    frame = dict(reason='door_frame_clearance', entity_ids=['cup'], count=42)
    report = dict(status='infeasible_on_declared_pose_grid', passed=False,
                  rooms=[dict(room_id='living', passed=False, budget_exhausted=False,
                              conflict_evidence=[frame],
                              last_conflict=dict(entity_id='cup', errors=[
                                  dict(reason='door_frame_clearance', opening_id='door__living')]))],
                  completed_room_assignments={})
    return original, selected, domains, report


class DoorFrameRecoveryScopeTests(unittest.TestCase):
    def participants(self, selected, report):
        return structural_participants(report, {e['entity_id']:e for e in selected['entities']})

    def plan(self, original, selected, domains, report, **kwargs):
        with patch.dict(os.environ, {'RHG_LAYOUT_RECOVERY_POLICY':'conflict_weighted'}):
            return layout_recovery.plan_recovery(original, selected, report, domains, {}, **kwargs)

    def test_pure_frame_conflict_has_only_its_actual_actor(self):
        original, selected, domains, report = fixture()
        self.assertEqual(self.participants(selected, report), {'cup'})
        plan = self.plan(original, selected, domains, report)
        self.assertEqual(plan['changed_entity_id'], 'cup')
        self.assertEqual(plan['conflict_scope'], 'structural_participants_and_support_parents')

    def test_exhausted_frame_actor_never_falls_back_to_unrelated_furniture(self):
        original, selected, domains, report = fixture()
        plan = self.plan(original, selected, domains, report, unavailable_replacements=['cup'])
        self.assertEqual(plan['status'], 'layout_candidates_exhausted')
        self.assertNotIn('changed_entity_id', plan)
        self.assertFalse(plan['inventory_reduction_allowed'])

    def test_supported_actor_keeps_full_parent_closure(self):
        original, selected, domains, report = fixture()
        selected['entities'][0]['supported_by_entity_id'] = 'table'
        selected['entities'][1]['support_entity_id'] = 'stand'
        self.assertEqual(self.participants(selected, report), {'cup', 'table', 'stand'})
        plan = self.plan(original, selected, domains, report,
                         unavailable_replacements=['cup', 'table'])
        self.assertEqual(plan['changed_entity_id'], 'stand')
        exhausted = self.plan(original, selected, domains, report,
                              unavailable_replacements=['cup', 'table', 'stand'])
        self.assertEqual(exhausted['status'], 'layout_candidates_exhausted')

    def test_mixed_furniture_conflict_does_not_narrow_room_scope(self):
        original, selected, domains, report = fixture()
        report['rooms'][0]['conflict_evidence'].append(
            dict(reason='furniture_collision', entity_ids=['cup', 'lamp'], count=3))
        self.assertIsNone(self.participants(selected, report))
        plan = self.plan(original, selected, domains, report, unavailable_replacements=['cup'])
        self.assertEqual(plan['conflict_scope'], 'failed_room')
        self.assertEqual(plan['changed_entity_id'], 'lamp')

    def test_multi_entity_frame_row_is_not_treated_as_pure_structural(self):
        _, selected, _, report = fixture()
        report['rooms'][0]['conflict_evidence'][0]['entity_ids'] = ['cup', 'lamp']
        self.assertIsNone(self.participants(selected, report))

    def test_pure_frame_exhaustion_identity_ignores_unrelated_asset_change(self):
        original, selected, domains, report = fixture()
        pool = {'report': {'needs': [dict(entity_id=eid, ranked_assets=assets)
                                    for eid,assets in domains.items()]}}
        before = exhaustion_key(original, selected, pool, report, 'cup')
        changed = copy.deepcopy(selected)
        changed['furniture'][-1].update(candidate_asset_ids=['lamp_c'],
                                       candidate_record_ids=['lamp_c_ref'])
        self.assertEqual(before, exhaustion_key(original, changed, pool, report, 'cup'))

    def test_mixed_conflict_exhaustion_identity_keeps_other_asset_change(self):
        original, selected, domains, report = fixture()
        report['rooms'][0]['conflict_evidence'].append(
            dict(reason='furniture_collision', entity_ids=['cup', 'lamp'], count=1))
        pool = {'report': {'needs': []}}
        before = exhaustion_key(original, selected, pool, report, 'cup')
        changed = copy.deepcopy(selected)
        changed['furniture'][-1]['candidate_asset_ids'] = ['lamp_c']
        self.assertNotEqual(before, exhaustion_key(original, changed, pool, report, 'cup'))

    def test_legacy_opening_and_frame_reasons_share_structural_scope(self):
        _, selected, _, report = fixture()
        report['rooms'][0]['conflict_evidence'].append(
            dict(reason='opening', entity_ids=['table'], count=1))
        self.assertEqual(self.participants(selected, report), {'cup', 'table'})


if __name__ == '__main__':
    unittest.main()
