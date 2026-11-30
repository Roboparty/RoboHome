"""A record shared by a counter (support parent) and a storage cabinet: parent-surface
evidence gaps must only exclude the source for the parent entity."""
import unittest
from dynamic_selection import _evidence_gap_applies

INVENTORY = {'entities': [
    {'entity_id': 'kitchen_counter'},
    {'entity_id': 'sink', 'supported_by_entity_id': 'kitchen_counter', 'layout_slot_id': 'kitchen_sink'},
    {'entity_id': 'cooktop', 'support_entity_id': 'kitchen_counter'},
    {'entity_id': 'bathroom__utility_storage__01'},
    {'entity_id': 'lamp', 'supported_by_entity_id': 'nightstand'},
    {'entity_id': 'nightstand'},
]}


class EvidenceGapScopeTests(unittest.TestCase):
    def test_surface_gap_applies_only_to_parent(self):
        for missing in (['surface', 'obstacles'], ['surface'], ['support_plane'], ['surface_attach']):
            self.assertTrue(_evidence_gap_applies('kitchen_counter', missing, INVENTORY))
            self.assertFalse(_evidence_gap_applies('bathroom__utility_storage__01', missing, INVENTORY))

    def test_floor_gap_applies_to_floor_entities_only(self):
        self.assertTrue(_evidence_gap_applies('bathroom__utility_storage__01', ['floor_body'], INVENTORY))
        self.assertTrue(_evidence_gap_applies('kitchen_counter', ['floor_attach'], INVENTORY))
        self.assertFalse(_evidence_gap_applies('lamp', ['floor_body'], INVENTORY))

    def test_mixed_and_unknown_kinds_stay_conservative(self):
        self.assertTrue(_evidence_gap_applies('bathroom__utility_storage__01', ['surface', 'floor_body'], INVENTORY))
        self.assertTrue(_evidence_gap_applies('lamp', ['something_new'], INVENTORY))
        self.assertTrue(_evidence_gap_applies('lamp', [], INVENTORY))
        self.assertTrue(_evidence_gap_applies('unknown_entity', ['surface', 'mystery'], {'entities': []}))

    def test_parent_of_surface_child_is_parent(self):
        self.assertTrue(_evidence_gap_applies('nightstand', ['surface', 'obstacles'], INVENTORY))
        self.assertFalse(_evidence_gap_applies('lamp', ['surface', 'obstacles'], INVENTORY))


class EvidenceGapScopeSharedRecordTests(unittest.TestCase):
    """v14_142088473 / v14_1908412735: one cabinet record served the kitchen counter (parent of sink
    and cooktop) and the bathroom utility storage. The counter's missing surface evidence must not
    exclude the storage's retained source."""
    def setUp(self):
        from dynamic_selection import _evidence_gap_scope
        self.scope = _evidence_gap_scope
        self.catalog = {'rec': {'asset_id': 'cab'}, 'other': {'asset_id': 'x'}}
        self.inventory = dict(INVENTORY, furniture=[
            {'entity_id': 'kitchen_counter', 'candidate_record_ids': ['rec']},
            {'entity_id': 'bathroom__utility_storage__01', 'candidate_record_ids': ['rec', 'other']},
            {'entity_id': 'sink', 'candidate_record_ids': ['other']}])

    def test_shared_record_excluded_only_for_parent(self):
        got = self.scope(self.inventory, self.catalog, {'rec': ['surface', 'obstacles']}, set())
        self.assertEqual(got, {('kitchen_counter', 'rec')})

    def test_plane_gap_asset_shared(self):
        got = self.scope(self.inventory, self.catalog, {}, {'cab'})
        self.assertEqual(got, {('kitchen_counter', 'rec')})

    def test_single_holder_keeps_previous_rule(self):
        inventory = dict(self.inventory, furniture=[{'entity_id': 'bathroom__utility_storage__01', 'candidate_record_ids': ['rec']}])
        got = self.scope(inventory, self.catalog, {'rec': ['surface']}, set())
        self.assertEqual(got, {('bathroom__utility_storage__01', 'rec')})

    def test_no_identifiable_consumer_excludes_all_holders(self):
        inventory = {'entities': [{'entity_id': 'a'}, {'entity_id': 'b'}],
                     'furniture': [{'entity_id': 'a', 'candidate_record_ids': ['rec']},
                                   {'entity_id': 'b', 'candidate_record_ids': ['rec']}]}
        got = self.scope(inventory, self.catalog, {'rec': ['surface']}, set())
        self.assertEqual(got, {('a', 'rec'), ('b', 'rec')})

    def test_floor_gap_shared_by_floor_entities(self):
        got = self.scope(self.inventory, self.catalog, {'rec': ['floor_body']}, set())
        self.assertEqual(got, {('kitchen_counter', 'rec'), ('bathroom__utility_storage__01', 'rec')})


if __name__ == '__main__':
    unittest.main()
