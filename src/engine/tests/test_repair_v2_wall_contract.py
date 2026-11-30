"""User-authorized wall gaps never relax floor/surface or solid collision checks."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from engine import feedback, geometry_validation as geometry
from engine import support_contract
from engine.real_test import run_three_houses as runner
from engine.tests.test_geometry_validation import box, entity


class WallAcceptanceTests(unittest.TestCase):
    def test_owned_modules_are_loaded_from_new_root(self):
        root = Path(__file__).resolve().parents[1]
        for module in (feedback, geometry, support_contract, runner):
            path = Path(module.__file__).resolve()
            self.assertTrue(module.__name__.startswith('engine.'))
            self.assertIn('engine', path.parts)
            expected = root / Path(*module.__name__.split('.')[1:])
            self.assertEqual(path, expected.with_suffix('.py'))

    def fixture(self, gap, *, anchor='E', offset=0.):
        row = entity('cabinet', [offset-1., 0., 1.], [offset, 1., 2.])
        row.update(support_type='wall', wall_anchor=anchor, asset_id='native',
            asset_sha256='a'*64, runtime_sha256='b'*64, canonical_transform=[1, 0, 0, 1])
        meshes = [box('wall', [offset+gap, -2., 0.], [offset+gap+.2, 2., 3.]),
                  box('cabinet', [offset-1., 0., 1.], [offset, 1., 2.], 'cabinet')]
        return row, dict(world_vertices=True, source_blend_sha256='c'*64,
                        source_runtime_sha256='d'*64, meshes=meshes)

    def audit(self, row, payload):
        manifest = dict(entities=[row])
        if 'installation_gap' not in row:
            wall_x = min(v[0] for v in payload['meshes'][0]['vertices'])
            manifest['floor_plan'] = dict(wall_thickness_m=.2,
                rooms=[dict(room_id='room', bounds_m=[row['world_bbox_m'][0][0]-1., -2., wall_x+.1, 2.])])
        return geometry.audit_meshes(manifest, payload, {})

    def test_positive_wall_gaps_zero_to_ten_mm_inclusive_need_no_nominal_receipt(self):
        for offset in (0., 1., 12.):
            for gap in (0., .005, .01):
                with self.subTest(offset=offset, gap=gap):
                    row, payload = self.fixture(gap, offset=offset)
                    result = self.audit(row, payload)
                    self.assertTrue(result['geometry_passed'], result)
                    contact = result['contact_checks'][0]
                    self.assertEqual(contact['expected_gap_m'], 0.)
                    self.assertEqual(contact['accepted_gap_range_m'], [0., .01])
                    self.assertEqual(contact['gap_acceptance'], 'user_authorized_wall_installation_range')
                    self.assertNotIn('installation_evidence', contact)

    def test_negative_and_above_ten_mm_gaps_fail(self):
        for gap in (-.005, -.000001, -.000000001, .010001, .02):
            with self.subTest(gap=gap):
                row, payload = self.fixture(gap)
                result = self.audit(row, payload)
                self.assertFalse(result['geometry_passed'], result)
                self.assertFalse(result['contact_checks'][0]['passed'])

    def test_floor_and_table_support_do_not_inherit_wall_allowance(self):
        rows = [entity('table', [0, 0, 0], [2, 2, 1]),
                entity('cup', [.2, .2, 1.005], [.8, .8, 1.4], 'table'),
                entity('floating', [3, 0, .005], [4, 1, 1])]
        meshes = [box('floor', [-2, -2, -.2], [5, 5, 0]),
                  box('table', [0, 0, 0], [2, 2, 1], 'table'),
                  box('cup', [.2, .2, 1.005], [.8, .8, 1.4], 'cup'),
                  box('floating', [3, 0, .005], [4, 1, 1], 'floating')]
        result = geometry.audit_meshes(dict(entities=rows), dict(world_vertices=True, meshes=meshes), {})
        contacts = {r['entity_id']: r for r in result['contact_checks']}
        for name in ('cup', 'floating'):
            self.assertFalse(contacts[name]['passed'])
            self.assertNotIn('accepted_gap_range_m', contacts[name])

    def test_nominal_receipt_stays_bound_and_separate_from_acceptance_range(self):
        with tempfile.TemporaryDirectory() as temporary:
            for gap, accepted in ((.003, True), (.02, False)):
                row, payload = self.fixture(gap)
                nominal = .005 if accepted else .02
                receipt = dict(schema='rhg.source-installation-gap.v1', entity_id='cabinet',
                    support_type='wall', wall_anchor='E', gap_m=nominal,
                    source_identity={k: row[k] for k in
                        ('asset_id', 'asset_sha256', 'runtime_sha256', 'canonical_transform')},
                    scene_sha256=payload['source_blend_sha256'],
                    mesh_fingerprint=geometry.fingerprint(payload['meshes']), target_mesh_names=['wall'])
                path = Path(temporary) / 'nominal.json'
                path.write_text(json.dumps(receipt))
                row['installation_gap'] = dict(gap_m=nominal, evidence_path=str(path),
                    evidence_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                result = self.audit(row, payload)
                contact = result['contact_checks'][0]
                self.assertIs(contact['passed'], accepted)
                self.assertEqual(contact['expected_gap_m'], nominal)
                self.assertEqual(contact['accepted_gap_range_m'], [0., .01])
                self.assertIn('installation_evidence', contact)
                path.write_text('{}')
                self.assertFalse(self.audit(row, payload)['complete'])

    def test_feedback_reconciles_measured_wall_range_without_inventing_nominal_receipt(self):
        row, payload = self.fixture(.005)
        measured = self.audit(row, payload)
        contact = measured['contact_checks'][0]
        self.assertTrue(feedback._measured_contact(row, {'cabinet': row}, contact,
            measured['entity_checks']['cabinet'], measured))
        for value in (-.000001, .010001):
            changed = copy.deepcopy(contact)
            changed['gaps_m'][0] = value
            self.assertFalse(feedback._measured_contact(row, {'cabinet': row}, changed,
                measured['entity_checks']['cabinet'], measured))
        changed = copy.deepcopy(contact)
        changed['accepted_gap_range_m'] = [0., .1]
        self.assertFalse(feedback._measured_contact(row, {'cabinet': row}, changed,
            measured['entity_checks']['cabinet'], measured))
        changed = copy.deepcopy(contact)
        changed['nominal_gap_match'] = True
        self.assertFalse(feedback._measured_contact(row, {'cabinet': row}, changed,
            measured['entity_checks']['cabinet'], measured))


class ProjectedTaskTests(unittest.TestCase):
    def fixture(self):
        row = dict(entity_id='cup', room_id='kitchen', role='cup',
                   center_xy_m=[1., 1.], yaw_deg=0., base_z_m=.9)
        return dict(entities=[row], floor_plan=dict(rooms=[dict(room_id='kitchen')]))

    def test_original_natural_language_task_is_retained_exactly(self):
        manifest = self.fixture()
        manifest.update(natural_language_task='  Fetch the cup and place it on the dining table.\n',
                        task_text='Do not replace the authored natural language task.')
        before = copy.deepcopy(manifest)
        request, _ = runner.project_request(manifest, {'cup': ['candidate']}, semantic_key=lambda r: r['role'])
        self.assertEqual(request['task_text'], manifest['natural_language_task'])
        self.assertEqual(manifest, before)

    def test_invalid_authored_task_is_rejected_instead_of_replaced(self):
        for value in ('', '  ', {}, None):
            manifest = self.fixture()
            manifest['natural_language_task'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                runner.project_request(manifest, {'cup': ['candidate']}, semantic_key=lambda r: r['role'])


if __name__ == '__main__':
    unittest.main()
