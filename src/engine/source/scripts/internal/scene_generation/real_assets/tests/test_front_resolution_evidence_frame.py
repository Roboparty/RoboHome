"""Post-bind source evidence may be measured in the prior or in the entity's own frame."""
import unittest
from unittest import mock

import stable_pipeline as sp


def entity():
    transform = [1., 0., 0., 0., 0., 0., -1., 0., 0., 1., 0., 0., 0., 0., 0., 1.]
    return dict(entity_id='media_console', asset_sha256='a', runtime_sha256='r', canonical_transform=transform,
                canonical_front_axis='-Y', units='m', up_axis='Z', uniform_scale=1., pool_candidate_key='k',
                style_attribute_consumption=dict(evidence_verification='current_bytes_verified', pool_candidate_key='k'),
                functional_front_resolution=dict(policy='prefer_visual', prior_axis='+Y', effective_axis='-Y',
                                                 source_sha256='a', runtime_sha256='r', canonical_transform=transform))


def frame_decision(e, probe, *args, **kwargs):
    ok = probe['axis'] == e['canonical_front_axis']
    return dict(passed=ok, reason='measured' if ok else 'source_coordinate_frame_changed')


def frame_sources(entities, probe, *args, **kwargs):
    return all(frame_decision(e, probe)['passed'] for e in entities)


def frame_contacts(entities, report, **kwargs):
    return all(report['axis'] == e['canonical_front_axis'] for e in entities)


class EvidenceFrameTests(unittest.TestCase):
    def setUp(self):
        for name, fake in (('_source_measurement_decision', frame_decision), ('_selected_sources_measured', frame_sources),
                           ('_selected_contacts_measured', frame_contacts)):
            patcher = mock.patch.object(sp, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_pool_evidence_in_prior_frame_still_passes(self):
        self.assertTrue(sp.selected_sources_measured([entity()], dict(axis='+Y')))
        self.assertTrue(sp.selected_contacts_measured([entity()], dict(axis='+Y')))
        self.assertTrue(sp.source_measurement_decision(entity(), dict(axis='+Y'))['passed'])

    def test_in_run_evidence_in_effective_frame_passes(self):
        self.assertTrue(sp.selected_sources_measured([entity()], dict(axis='-Y')))
        self.assertTrue(sp.selected_contacts_measured([entity()], dict(axis='-Y')))
        self.assertTrue(sp.source_measurement_decision(entity(), dict(axis='-Y'))['passed'])

    def test_evidence_in_any_other_frame_is_stale(self):
        self.assertFalse(sp.selected_sources_measured([entity()], dict(axis='+X')))
        self.assertFalse(sp.selected_contacts_measured([entity()], dict(axis='+X')))
        decision = sp.source_measurement_decision(entity(), dict(axis='+X'))
        self.assertEqual(decision['reason'], 'source_coordinate_frame_changed')

    def test_unverified_semantic_front_still_raises(self):
        bad = entity()
        bad['style_attribute_consumption']['evidence_verification'] = 'stale'
        with self.assertRaises(ValueError):
            sp.selected_sources_measured([bad], dict(axis='-Y'))

    def test_empty_selection_is_not_measured(self):
        self.assertFalse(sp.selected_sources_measured([], dict(axis='-Y')))


if __name__ == '__main__':
    unittest.main(verbosity=2)
