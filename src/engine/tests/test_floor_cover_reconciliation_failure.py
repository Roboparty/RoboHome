"""A floor-cover reconciliation failure names its entity and numbers; thresholds are unchanged."""
import importlib.util
import json
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'source/scripts/internal/scene_generation/real_assets/support_reconciliation.py'
sys.path.insert(0, str(HELPER.parent))
spec = importlib.util.spec_from_file_location('support_reconciliation_failure_under_test', HELPER)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class StructuredFailureTests(unittest.TestCase):
    # The two real failures seen on fresh seeds (um-scale penetration, budget below it).
    SOFA = dict(gaps=[-6.79e-07] * 5 + [-6.75e-07], scale=.46, height=.0201, budget=2.43e-07)
    TABLE = dict(gaps=[-8.791685104370117e-07], scale=.4641, height=.0201159, budget=1.2852251529693604e-07)

    def step(self, case, entity='sofa', parent='living__floor_softening__01'):
        return module._reconciliation_step(case['gaps'], case['scale'], case['height'], case['budget'], entity, parent)

    def test_real_penetration_raises_a_structured_value_error(self):
        for case, entity in ((self.SOFA, 'sofa'), (self.TABLE, 'coffee_table')):
            with self.subTest(entity=entity), self.assertRaises(module.FloorCoverReconciliationError) as caught:
                self.step(case, entity)
            error = caught.exception
            self.assertIsInstance(error, ValueError)                      # existing handlers keep working
            self.assertEqual(str(error), 'Actual penetration exceeds float32 precision budget')
            record = error.record
            self.assertEqual(record['schema'], 'rhg.floor-cover-reconciliation-failure.v1')
            self.assertEqual((record['entity_id'], record['parent_entity_id']), (entity, 'living__floor_softening__01'))
            self.assertEqual(record['gap_min_m'], min(case['gaps']))
            self.assertEqual(record['repair_budget_m'], case['budget'])
            self.assertEqual(record['contact_count'], len(case['gaps']))
            self.assertEqual(record['contact_tolerance_m'], module.CONTACT_TOLERANCE_M)
            json.dumps(record, allow_nan=False)                           # writable as strict JSON

    def test_thresholds_and_successful_repairs_are_unchanged(self):
        self.assertEqual(module.CONTACT_TOLERANCE_M, 1e-5)
        direct = module.correction_step([-1.9e-7, -1.2e-7], .85, .017)
        wrapped = module._reconciliation_step([-1.9e-7, -1.2e-7], .85, .017, None, 'sofa', 'rug')
        self.assertEqual(direct, wrapped)
        self.assertEqual(module._reconciliation_step([0., 3e-7], .85, 0., None, 'sofa', 'rug'), 0.)

    def test_every_failure_mode_of_correction_step_is_wrapped_and_serializable(self):
        for gaps in ([-1e-6], [None], [], [math.nan], [1.00001e-5], [-1e-7, 1e-5]):
            with self.subTest(gaps=gaps), self.assertRaises(module.FloorCoverReconciliationError) as caught:
                module._reconciliation_step(gaps, .85, 0., None, 'sofa', 'rug')
            json.dumps(caught.exception.record, allow_nan=False)

    def test_an_already_structured_error_is_not_wrapped_twice(self):
        error = module.FloorCoverReconciliationError('x', entity='a', parent='b', gaps_m=[0.], repair_budget_m=1e-7,
                                                    vertical_scale_m=1., contact_height_m=0.)
        original = module.correction_step
        module.correction_step = lambda *a, **k: (_ for _ in ()).throw(error)
        try:
            with self.assertRaises(module.FloorCoverReconciliationError) as caught:
                module._reconciliation_step([0.], 1., 0., None, 'other', 'rug')
        finally:
            module.correction_step = original
        self.assertIs(caught.exception, error)


if __name__ == '__main__':
    unittest.main()
