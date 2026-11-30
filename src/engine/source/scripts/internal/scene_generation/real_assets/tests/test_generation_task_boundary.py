import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))
import stable_pipeline


class GenerationTaskBoundaryTests(unittest.TestCase):
    def test_success_records_limited_scope_and_stages(self):
        sync = Mock(return_value={'passed': True, 'scope': 'measured_binding'})
        plan = Mock(return_value={'passed': True, 'whole_task_acceptance': False})
        with tempfile.TemporaryDirectory() as temporary, patch.dict(sys.modules, {
            'synchronize_task_bindings': SimpleNamespace(synchronize=sync),
            'generation_task_plan': SimpleNamespace(plan_scene=plan),
        }):
            scene, row = Path(temporary), {'stages': []}
            stable_pipeline.complete_generation_task_plan(scene, row, {'task_binding_policy': 'strict'})
            self.assertTrue(row['task_binding_passed'])
            self.assertTrue(row['generation_task_plan']['passed'])
            self.assertFalse(row['generation_task_plan']['whole_task_acceptance'])
            self.assertEqual([stage['name'] for stage in row['stages']],
                             ['sync_task_binding_geometry', 'plan_generation_task'])
            sync.assert_called_once_with(scene, 'strict')
            plan.assert_called_once_with(scene)

    def test_failed_sync_prevents_planning(self):
        plan = Mock()
        with tempfile.TemporaryDirectory() as temporary, patch.dict(sys.modules, {
            'synchronize_task_bindings': SimpleNamespace(synchronize=Mock(return_value={'passed': False})),
            'generation_task_plan': SimpleNamespace(plan_scene=plan),
        }):
            row = {'stages': []}
            with self.assertRaisesRegex(RuntimeError, 'task_binding'):
                stable_pipeline.complete_generation_task_plan(Path(temporary), row, {})
            plan.assert_not_called()
            self.assertFalse(row['task_binding_passed'])

    def test_failed_plan_is_not_recorded_as_success(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(sys.modules, {
            'synchronize_task_bindings': SimpleNamespace(synchronize=Mock(return_value={'passed': True})),
            'generation_task_plan': SimpleNamespace(plan_scene=Mock(return_value={'passed': False})),
        }):
            row = {'stages': []}
            with self.assertRaisesRegex(RuntimeError, 'generation_task_plan'):
                stable_pipeline.complete_generation_task_plan(Path(temporary), row, {})
            self.assertFalse(row['stages'][-1]['passed'])

    def test_legacy_coordinates_preserves_sync_without_strict_planner(self):
        plan = Mock()
        with tempfile.TemporaryDirectory() as temporary, patch.dict(sys.modules, {
            'synchronize_task_bindings': SimpleNamespace(synchronize=Mock(return_value={'passed': True})),
            'generation_task_plan': SimpleNamespace(plan_scene=plan),
        }):
            row = {'stages': []}
            stable_pipeline.complete_generation_task_plan(Path(temporary), row,
                                                          {'task_binding_policy': 'legacy_coordinates'})
            plan.assert_not_called()
            self.assertTrue(row['task_binding_passed'])

    def test_boundary_report_does_not_certify_full_generation(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            row = {'stages': [], 'task_binding_passed': True,
                   'generation_task_plan': {'passed': True}}
            report = {'scenes': [row], 'passed': False, 'generation_passed': False}
            code = stable_pipeline.finish_task_plan_scope(report, output/'run_report.json', 0.)
            saved = json.loads((output/'run_report.json').read_text())
            self.assertEqual(code, 0)
            self.assertTrue(saved['requested_scope_passed'])
            self.assertFalse(saved['passed'])
            self.assertFalse(saved['generation_passed'])
            self.assertFalse(saved['whole_task_acceptance'])
            self.assertEqual(saved['usd_physics_isaac'], 'not_run')

    def test_boundary_rejects_missing_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(RuntimeError, 'task_plan_scope'):
                stable_pipeline.finish_task_plan_scope(
                    {'scenes': [{'task_binding_passed': True}]}, Path(temporary)/'report.json', 0.)


if __name__ == '__main__':
    unittest.main()
