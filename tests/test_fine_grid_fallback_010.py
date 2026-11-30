"""Regression coverage for task 010 fine-grid room fallback."""
import sys
import tempfile
from pathlib import Path
import unittest


CODE = (Path(__file__).resolve().parents[1] / 'src') / 'engine' / 'source' / 'scripts' / 'internal' / 'scene_generation' / 'real_assets'
TREE = (Path(__file__).resolve().parents[1] / 'src')
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(TREE))

from joint_layout import (  # noqa: E402
    JointLayoutFailure,
    _fine_grid_fallback_step,
    _fine_grid_fallback_report,
    positions,
    solve,
)
import task_scene_setup  # noqa: E402
from unittest.mock import patch  # noqa: E402


class FineGridFallback010Tests(unittest.TestCase):
    def fixture(self):
        entity = dict(
            entity_id='small_room_prop', room_id='room', role='prop',
            dimensions_m=[.4, .4, .8], center_xy_m=[1., 1.],
            yaw_deg=0., base_z_m=0., canonical_front_axis='+Y', asset_id='native',
        )
        room = dict(room_id='room', bounds_m=[0., 0., 2.2, 2.2])
        plan = dict(wall_thickness_m=.2, wall_height_m=3., doors=[], windows=[])
        return entity, room, plan

    def test_declared_grid_can_miss_pose_that_fine_grid_reaches(self):
        entity, room, plan = self.fixture()
        coarse = positions(entity, entity, room, plan, {},
                           {'search': {'grid_step_m': .4}})
        fine = positions(entity, entity, room, plan, {},
                         {'search': {'grid_step_m': .4, '_active_grid_step_m': .2}})
        target = [.505, .505]
        def is_target(pose):
            return all(abs(a-b) < 1e-9 for a, b in zip(pose['center_xy_m'], target))
        self.assertFalse(any(is_target(p) for p in coarse))
        self.assertTrue(any(is_target(p) for p in fine))

    def test_fallback_is_only_for_declared_infeasibility(self):
        search = {'grid_step_m': .4, 'fine_grid_step_m': .2}
        self.assertEqual(_fine_grid_fallback_step(
            search, status='infeasible_on_declared_pose_grid',
            budget_exhausted=False, attempted=False), .2)
        self.assertIsNone(_fine_grid_fallback_step(
            search, status='feasible', budget_exhausted=False, attempted=False))
        self.assertIsNone(_fine_grid_fallback_step(
            search, status='infeasible_on_declared_pose_grid',
            budget_exhausted=True, attempted=False))
        self.assertIsNone(_fine_grid_fallback_step(
            {'grid_step_m': .4, 'fine_grid_step_m': 0},
            status='infeasible_on_declared_pose_grid',
            budget_exhausted=False, attempted=False))

    def test_fallback_report_records_step_result_and_budget_metrics(self):
        report = _fine_grid_fallback_report(.2, True, 17, 1.25)
        self.assertEqual(report, dict(step_m=.2, passed=True, nodes=17, elapsed_s=1.25))

    def test_task_request_persists_default_and_environment_override(self):
        with patch.dict('os.environ', {}, clear=True):
            self.assertEqual(task_scene_setup.native_request(
                {'task_text': 'test', 'entities': []})['search']['fine_grid_step_m'], .2)
        with patch.dict('os.environ', {'RHG_FINE_GRID_STEP_M': '0'}, clear=True):
            self.assertEqual(task_scene_setup.native_request(
                {'task_text': 'test', 'entities': []})['search']['fine_grid_step_m'], 0.)

    def test_solve_retries_only_the_failed_room_and_records_fallback(self):
        import bind_fixed_layout
        import joint_layout

        manifest = {
            'entities': [dict(entity_id='e', room_id='r', role='prop', category='prop',
                               center_xy_m=[1., 1.], yaw_deg=0., base_z_m=0.)],
            'floor_plan': {
                'rooms': [dict(room_id='r', room_type='r', bounds_m=[0., 0., 2.2, 2.2])],
                'wall_thickness_m': .2, 'wall_height_m': 3., 'doors': [], 'windows': [],
            },
        }
        candidate = {
            'asset_id': 'a', 'dimensions_m': [.4, .4, .8], 'canonical_front_axis': '+Y',
            'source_support_geometry': {'bottom_vertices_xyz_m': []},
            'prepared_source_frame_contract': {}, 'canonical_transform': [1] * 16,
            'asset_sha256': 'a' * 64, 'runtime_sha256': 'b' * 64,
            'pool_candidate_key': 'a',
        }
        request = {
            '_sha256': 'request', 'mode': 'locked', 'task_text': 'test',
            'furniture': [{'entity_id': 'e', 'asset_id': 'a'}],
            'search': {'grid_step_m': .4, 'fine_grid_step_m': .2,
                       'max_nodes_per_room': 100, 'max_seconds_per_room': 5,
                       'critical_boundary_poses': True},
            'support_region_policy': 'legacy_vertex', 'floor_cover_policy': 'legacy',
            'constraints': {},
        }

        class Constraints:
            enabled = False
            fixed = {}
            def __init__(self, *args, **kwargs):
                pass
            def candidate_error(self, *args):
                return None
            def assignment_errors(self, *args, **kwargs):
                return []
            def report(self, *args, **kwargs):
                return {}

        class Passage:
            def __init__(self, *args, **kwargs):
                pass
            def structure_error(self):
                return None
            def errors(self, *args, **kwargs):
                return []
            def report(self):
                return {}

        steps = []
        def fake_positions(entity, cand, room, plan, assigned, req, **kwargs):
            step = req.get('_active_grid_step_m', req['search']['grid_step_m'])
            steps.append(step)
            if step > .2:
                return []
            return [dict(entity, asset_id=cand['asset_id'], dimensions_m=list(cand['dimensions_m']),
                         source_dimensions_m=list(cand['dimensions_m']), uniform_scale=1.,
                         canonical_front_axis=cand['canonical_front_axis'], yaw_deg=0.,
                         center_xy_m=[.505, .505], base_z_m=0., contract_yaw_deg=0.,
                         _inner=[.105, .105, 2.095, 2.095], _access=None)]

        with patch.object(joint_layout, 'RepairConstraints', Constraints), \
             patch('required_passage.RequiredPassage', Passage), \
             patch.object(joint_layout, 'positions', fake_positions), \
             patch.object(joint_layout, 'placement_errors', lambda *a, **k: []), \
             patch.object(joint_layout, 'validate_furnishing_zones', lambda *a: None), \
             patch.object(joint_layout, 'compile_relations', lambda *a: []), \
             patch.object(joint_layout, 'support_mode', lambda *a: None), \
             patch.object(joint_layout, 'dimension_reason', lambda *a: None), \
             patch('bind_fixed_layout.semantic_match', lambda *a: True), \
             patch('bind_fixed_layout.prepared_candidate', lambda *a: True), \
             patch('semantic_eligibility.candidate_suitability', lambda *a: None), \
             patch('semantic_eligibility.source_semantic_evidence', lambda *a: None), \
             patch('static_rug_domain.first_proven_rug_failure', lambda *a, **k: None), \
             patch('floor_body_geometry.load', lambda *a: {}), \
             patch('layout_surface_feedback.load', lambda *a: {}), \
             patch('layout_surface_feedback.attach', lambda cand, surfaces: cand):
            with tempfile.TemporaryDirectory() as output:
                chosen, report = solve(manifest, [candidate], request, output)

        self.assertIn('e', chosen)
        self.assertEqual(steps, [.4, .2])
        self.assertEqual(report['status'], 'feasible')
        self.assertEqual(report['rooms'][0]['fine_grid_fallback'],
                         dict(step_m=.2, passed=True, nodes=1, elapsed_s=0.0))



if __name__ == '__main__':
    unittest.main()
