"""A saved narrow balcony permits native seating against its side walls."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from functional_asset_policy import attach, errors as functional_errors, seating_boundary
from joint_layout import front_vector, placement_errors, positions, solve


class SeatingBoundaryLayoutTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads((Path(__file__).parent / 'fixtures' / 'balcony_seating_boundary.json').read_text())
        self.entity = self.fixture['entity']
        self.plan = self.fixture['plan']
        self.room = self.plan['rooms'][0]
        self.request = self.fixture['request']
        candidate = copy.deepcopy(self.fixture['candidate'])
        candidate['canonical_front_axis'] = self.fixture['qualified_evidence']['functional_front_resolution']['effective_axis']
        self.candidate = attach(candidate, self.fixture['qualified_evidence'], self.request)

    def poses(self, entity=None, candidate=None):
        return positions(entity or self.entity, candidate or self.candidate,
                         self.room, self.plan, {}, self.request)

    def test_real_balcony_has_native_opening_and_heading_valid_side_wall_pose(self):
        self.assertEqual(seating_boundary(self.entity, self.room, self.plan), ('N', 'face_room_connection'))
        poses = self.poses()
        self.assertEqual(len(poses), 252)
        valid = [p for p in poses if not placement_errors(p, {}, self.plan, [])
                 and not functional_errors(p, {}, self.plan, front_vector)]
        self.assertTrue(valid, 'Native side-wall witnesses must survive the inferred N preference')
        self.assertEqual({p['seating_back_wall'] for p in valid}, {'E', 'W'})
        for pose in valid:
            self.assertEqual(pose['seating_back_wall'], pose['wall_anchor'])
            self.assertEqual(pose['seating_boundary_basis'], 'nearest_pose_boundary')
            self.assertEqual(pose['seating_preferred_back_wall'], 'N')
            self.assertEqual(pose['seating_preferred_boundary_basis'], 'face_room_connection')

    def test_explicit_n_anchor_remains_a_hard_heading_requirement(self):
        poses = self.poses(entity=dict(self.entity, wall_anchor='N'))
        clear = [p for p in poses if not placement_errors(p, {}, self.plan, [])]
        self.assertTrue(clear)
        self.assertTrue(all(functional_errors(p, {}, self.plan, front_vector) for p in clear))
        for pose in poses:
            self.assertEqual(pose['seating_back_wall'], 'N')
            self.assertEqual(pose['seating_boundary_basis'], 'declared_scene_boundary')
            self.assertNotIn('seating_preferred_back_wall', pose)
        north_heading = dict(clear[0], yaw_deg=0.)
        self.assertEqual(functional_errors(north_heading, {}, self.plan, front_vector), [])

    def test_pose_search_preserves_qualified_front_native_dimensions_and_footprint(self):
        before = copy.deepcopy(self.candidate)
        for pose in self.poses():
            self.assertEqual(pose['canonical_front_axis'], '-Y')
            self.assertEqual(pose['dimensions_m'], before['dimensions_m'])
            self.assertEqual(pose['source_dimensions_m'], before['dimensions_m'])
            self.assertEqual(pose['uniform_scale'], 1.)
            self.assertEqual(pose['source_visual_footprint_polygon_xy_m'], before['source_visual_footprint_polygon_xy_m'])
        self.assertEqual(self.candidate, before)

    def test_inferred_boundary_orders_otherwise_equal_poses(self):
        room = {'room_id': 'balcony', 'bounds_m': [0., 0., 4., 4.]}
        plan = dict(self.plan, rooms=[room], windows=[], topology_adjacencies=[{
            'room_ids': ['balcony', 'guest'], 'wall_orientation': 'H',
            'wall_line_m': 0., 'open_interval_m': [1., 3.], 'open_connection': True}])
        entity = dict(self.entity, center_xy_m=[2., 2.])
        candidate = dict(self.candidate, dimensions_m=[.5, .5, .8], source_visual_footprint_polygon_xy_m=None)
        poses = positions(entity, candidate, room, plan, {}, self.request)
        north = next(p for p in poses if p['yaw_deg'] == 0. and p['center_xy_m'] == [2., 3.645])
        south = next(p for p in poses if p['yaw_deg'] == 0. and p['center_xy_m'] == [2., .355])
        self.assertLess(north['_cost'], south['_cost'])

    def test_legacy_and_unqualified_candidates_do_not_gain_inferred_seating_fields(self):
        for request in (self.request, dict(self.request, functional_layout_policy='legacy')):
            evidence = self.fixture['qualified_evidence'] if request.get('functional_layout_policy') == 'legacy' else {}
            candidate = attach(copy.deepcopy(self.fixture['candidate']), evidence, request)
            poses = positions(self.entity, candidate, self.room, self.plan, {}, request)
            self.assertTrue(poses)
            self.assertTrue(all(not any(k.startswith('seating_') for k in pose) for pose in poses))

    def test_requirements_report_records_selected_and_preferred_boundaries(self):
        evidence = self.fixture['qualified_evidence']

        class SavedEvidenceReader:
            # This tests report serialization, without requalifying source files.
            def consume(self, *args, **kwargs):
                return copy.deepcopy(evidence), None

            def placement_errors(self, *args, **kwargs):
                return []

        request = dict(self.request, mode='pool', _sha256='fixture', task_text='Furnish the balcony.',
                       support_region_policy='mesh_union', floor_cover_policy='legacy',
                       furniture=[{'entity_id': self.entity['entity_id'],
                                   'candidate_asset_ids': [self.candidate['asset_id']]}])
        with tempfile.TemporaryDirectory() as tmp:
            chosen, _ = solve({'entities': [self.entity], 'floor_plan': self.plan},
                              [self.fixture['candidate']], request, tmp, SavedEvidenceReader())
            report = json.loads((Path(tmp) / 'functional_layout_requirements.json').read_text())
        row = report['entities'][self.entity['entity_id']]
        pose = chosen[self.entity['entity_id']][1]
        self.assertIn(row['seating_back_wall'], ('E', 'W'))
        self.assertEqual(row['seating_back_wall'], pose['seating_back_wall'])
        self.assertEqual(row['seating_boundary_basis'], 'nearest_pose_boundary')
        self.assertEqual(row['seating_preferred_back_wall'], 'N')
        self.assertEqual(row['seating_preferred_boundary_basis'], 'face_room_connection')


if __name__ == '__main__':
    unittest.main()
