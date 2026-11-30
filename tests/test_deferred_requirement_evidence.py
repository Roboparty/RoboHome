"""Deferred requirement reasons live in the qualified goal and are reproducible."""
import copy
import unittest

from furnishing_fulfillment import project_available_furnishing


def goal():
    best = dict(best_effort_furnishing=True)
    original = dict(
        entities=[dict(entity_id='kitchen_counter', room_id='kitchen', role='kitchen_counter'),
                  dict(entity_id='sink', room_id='kitchen', role='sink', requirements=best,
                       supported_by_entity_id='kitchen_counter'),
                  dict(entity_id='lamp', room_id='living', role='lamp', requirements=best)],
        furniture=[dict(entity_id='kitchen_counter'), dict(entity_id='sink'), dict(entity_id='lamp')])
    qualified = copy.deepcopy(original)
    for rule in qualified['furniture']:
        refs = [] if rule['entity_id'] in ('sink', 'lamp') else [rule['entity_id'] + '_ref']
        rule.update(candidate_record_ids=refs, candidate_asset_ids=[r[:-4] for r in refs])
    evidence = dict(reason='sink_counter_pair_requires_verified_component', counter_entity_id='kitchen_counter')
    qualified['deferred_requirement_evidence'] = dict(sink=evidence)
    return original, qualified, evidence


class DeferredRequirementEvidenceTests(unittest.TestCase):
    def test_specific_reason_is_reproduced_and_not_forwarded(self):
        original, qualified, evidence = goal()
        request, _, ledger = project_available_furnishing(qualified, {}, original=original, stop_reason='x')
        self.assertEqual(ledger['omissions']['sink'], evidence)
        self.assertEqual(ledger['omissions']['lamp']['reason'], 'no_qualified_source_after_candidate_exhaustion')
        self.assertNotIn('deferred_requirement_evidence', request)
        self.assertEqual([e['entity_id'] for e in request['entities']], ['kitchen_counter'])
        _, _, again = project_available_furnishing(qualified, {}, original=original, stop_reason='x')
        self.assertEqual(again, ledger)

    def test_evidence_never_overrides_an_admitted_entity(self):
        original, qualified, _ = goal()
        qualified['deferred_requirement_evidence']['kitchen_counter'] = dict(reason='bogus')
        _, _, ledger = project_available_furnishing(qualified, {}, original=original, stop_reason='x')
        self.assertNotIn('kitchen_counter', ledger['omissions'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
