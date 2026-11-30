"""R3: fresh declared sink skips survive the room audit's contact gate only."""
import copy
import json
import unittest

from engine import room_program as room
from engine.tests import test_room_geometry_evidence as fixtures


class RoomProgramSinkScopeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.RoomGeometryEvidenceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        sink = self.fixture.manifest['entities'][1]
        sink.update(role='sink', support_type='inset')
        sink.pop('supported_by_entity_id')
        self.recompile()
        self.fixture.audit_current_scene()
        self.assertTrue(self.fixture.evidence['geometry_passed'])
        self.assertFalse(self.fixture.evidence['full_geometry_complete'])

    def recompile(self):
        self.fixture.program = room.compile_room_program(self.fixture.manifest,
            dict(task_kind='scene_generation', mode='locked', furniture=[
                dict(entity_id=e['entity_id'], asset_id=e['asset_id'])
                for e in self.fixture.manifest['entities']]))

    def rebind_manifest(self):
        f = self.fixture
        f.manifest_path.write_text(json.dumps(f.manifest))
        f.evidence.update(manifest_fingerprint=room._fingerprint(f.manifest),
                          manifest_sha256=fixtures.sha(f.manifest_path))
        f.evidence['input_sha256'][str(f.manifest_path)] = fixtures.sha(f.manifest_path)
        self.recompile()

    def evaluate(self, evidence=None):
        return room.evaluate_room_program(self.fixture.manifest, self.fixture.program,
            geometry_evidence=self.fixture.evidence if evidence is None else evidence)

    def assert_blocked(self, evidence=None):
        result = self.evaluate(evidence)
        self.assertFalse(result['passed'], result)
        return result

    def test_fresh_actual_scoped_skip_is_nonblocking_without_certifying_contact(self):
        before = copy.deepcopy((self.fixture.manifest, self.fixture.program, self.fixture.evidence))
        report = self.evaluate()
        self.assertTrue(report['passed'], report)
        self.assertEqual(report['unknowns'], [])
        self.assertEqual(report['skipped_checks'], self.fixture.evidence['skipped_checks'])
        self.assertEqual(report['acceptance_scope'], self.fixture.evidence['acceptance_scope'])
        self.assertFalse(report['full_geometry_complete'])
        self.assertFalse(report['full_geometry_passed'])
        self.assertFalse(report['full_scope_qualified'])
        contact = report['skipped_checks'][0]
        self.assertIsNone(contact['passed'])
        self.assertFalse(contact['complete'])
        self.assertEqual(contact['reason'], 'asset_installation_evidence_incomplete')
        self.assertFalse(report['physical_qualified'])
        self.assertFalse(report['whole_task_acceptance'])
        self.assertEqual((self.fixture.manifest, self.fixture.program, self.fixture.evidence), before)

    def test_missing_or_unlisted_skip_and_wrong_policy_stay_blocking(self):
        for field, value in (
                ('skipped_checks', []), ('acceptance_scope', {}),
                ('acceptance_scope', dict(self.fixture.evidence['acceptance_scope'],
                                         excluded_contact_entity_ids=[])),
                ('acceptance_scope', dict(self.fixture.evidence['acceptance_scope'],
                                         policy='skip_all_support')),
                ('acceptance_scope', dict(self.fixture.evidence['acceptance_scope'],
                                         policy_enabled=False)),
                ('full_geometry_complete', True), ('full_geometry_passed', True),
                ('full_scope_qualified', True)):
            with self.subTest(field=field, value=value):
                evidence = copy.deepcopy(self.fixture.evidence)
                evidence[field] = value
                self.assert_blocked(evidence)

    def test_duplicate_or_conflicting_skip_records_stay_blocking(self):
        for field in ('contact_checks', 'skipped_checks'):
            with self.subTest(field=field):
                evidence = copy.deepcopy(self.fixture.evidence)
                evidence[field].append(copy.deepcopy(evidence['skipped_checks'][0]))
                self.assert_blocked(evidence)
        evidence = copy.deepcopy(self.fixture.evidence)
        evidence['skipped_checks'][0]['reason'] = 'different_reason'
        self.assert_blocked(evidence)

    def test_non_sink_or_surface_cannot_reuse_declared_skip(self):
        for field, value in (('role', 'cooktop'), ('support_type', 'surface')):
            with self.subTest(field=field):
                original = copy.deepcopy(self.fixture.manifest)
                self.fixture.manifest['entities'][1][field] = value
                self.rebind_manifest()
                self.assert_blocked()
                self.fixture.manifest = original
                self.rebind_manifest()

    def test_other_entity_missing_contact_still_blocks(self):
        evidence = copy.deepcopy(self.fixture.evidence)
        evidence['contact_checks'] = [c for c in evidence['contact_checks'] if c['entity_id'] != 'bowl']
        report = self.assert_blocked(evidence)
        self.assertIn('bowl', fixtures.RoomGeometryEvidenceTests.unknown_ids(report))

    def test_stale_manifest_scene_or_export_stays_blocking(self):
        for path in (self.fixture.manifest_path, self.fixture.scene_path, self.fixture.mesh_path):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(original + b'changed')
                report = self.assert_blocked()
                self.assertIn('cup', fixtures.RoomGeometryEvidenceTests.unknown_ids(report))
                path.write_bytes(original)

    def test_sink_collision_unknown_failure_or_missing_pair_stays_blocking(self):
        for change in ('unknown', 'failure', 'missing', 'duplicate', 'summary'):
            with self.subTest(change=change):
                evidence = copy.deepcopy(self.fixture.evidence)
                pair = next(p for p in evidence['pair_checks']
                    if set((p['left'], p['right'])) == {'cup', 'table'})
                if change == 'unknown':
                    pair.update(passed=None, complete=False, status='pending')
                elif change == 'failure':
                    pair.update(passed=False, overlap_volume_m3=.001)
                elif change == 'missing':
                    evidence['pair_checks'].remove(pair)
                elif change == 'duplicate':
                    evidence['pair_checks'].append(copy.deepcopy(pair))
                else:
                    evidence['entity_checks']['cup']['collision_complete'] = False
                self.assert_blocked(evidence)

    def test_sink_collision_or_support_diagnostic_cannot_be_hidden_by_skip(self):
        for code in ('collision', 'support_contact_invalid', 'support_footprint_outside_region'):
            with self.subTest(code=code):
                evidence = copy.deepcopy(self.fixture.evidence)
                evidence['diagnostics'].append(dict(code=code, entity_ids=['cup']))
                self.assert_blocked(evidence)

    def test_skipped_support_does_not_hide_solid_geometry_unknown(self):
        evidence = copy.deepcopy(self.fixture.evidence)
        evidence.update(status='pending', complete=False, geometry_passed=False,
                        pending_fields=['non_solid_mesh:cup'])
        evidence['entity_checks']['cup']['solid_complete'] = False
        report = self.assert_blocked(evidence)
        self.assertEqual(report['skipped_checks'], evidence['skipped_checks'])
        self.assertIn('collision_geometry_unknown', {u['code'] for u in report['unknowns']})

    def test_unrelated_collision_unknown_or_failure_is_still_blocking(self):
        for passed in (None, False):
            with self.subTest(passed=passed):
                evidence = copy.deepcopy(self.fixture.evidence)
                pair = next(p for p in evidence['pair_checks']
                            if set((p['left'], p['right'])) == {'bowl', 'table'})
                pair['passed'] = passed
                if passed is None:
                    pair.update(complete=False, status='pending')
                report = self.assert_blocked(evidence)
                self.assertEqual(report['skipped_checks'], evidence['skipped_checks'])
                if passed is False:
                    self.assertIn('collision', {i['code'] for i in report['issues']})
                else:
                    self.assertIn('collision_geometry_unknown', {u['code'] for u in report['unknowns']})

    def test_missing_shell_pair_does_not_pass_collision_gate(self):
        evidence = copy.deepcopy(self.fixture.evidence)
        pair = next(p for p in evidence['pair_checks']
                    if 'cup' in (p['left'], p['right'])
                    and any(v.startswith('shell:') for v in (p['left'], p['right'])))
        evidence['pair_checks'].remove(pair)
        self.assert_blocked(evidence)

    def test_known_measured_contact_cannot_be_relabelled_as_skipped(self):
        for fields in (dict(gap_m=.2), dict(gaps_m=[-.001]), dict(passed=True), dict(complete=True)):
            with self.subTest(fields=fields):
                evidence = copy.deepcopy(self.fixture.evidence)
                contact = next(c for c in evidence['contact_checks'] if c['entity_id'] == 'cup')
                contact.update(fields)
                evidence['skipped_checks'] = [copy.deepcopy(contact)]
                self.assert_blocked(evidence)

    def test_malformed_skip_metadata_returns_structured_blocking_report(self):
        for field, value in (('skipped_checks', [None]),
                             ('acceptance_scope', []), ('skipped_pending_fields', None)):
            with self.subTest(field=field):
                evidence = copy.deepcopy(self.fixture.evidence)
                evidence[field] = value
                self.assert_blocked(evidence)


if __name__ == '__main__':
    unittest.main(verbosity=2)
