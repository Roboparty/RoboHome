"""The repair floor widens only the repair budget; the legacy budget, the tolerance and fail-closed rules stay."""
import importlib.util
import math
import unittest
from pathlib import Path

PATH = (Path(__file__).resolve().parents[1] / 'source/scripts/internal/scene_generation/real_assets/support_reconciliation.py')
spec = importlib.util.spec_from_file_location('support_reconciliation_floor_test', PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RepairFloorTests(unittest.TestCase):
    def budget(self, **kw):
        return module.contact_precision_budget(.85, .85, .017, **kw)

    def test_legacy_budget_is_unchanged_without_floor(self):
        legacy = 4 * module.float32_step(.85) * 2 + module.float32_step(.017)
        self.assertEqual(self.budget(), legacy)

    def test_floor_raises_small_budget_only(self):
        self.assertEqual(self.budget(floor_m=module.REPAIR_BUDGET_FLOOR_M), module.REPAIR_BUDGET_FLOOR_M)
        self.assertEqual(self.budget(floor_m=1e-9), self.budget())

    def test_floor_stays_below_contact_tolerance(self):
        self.assertLess(module.REPAIR_BUDGET_FLOOR_M, module.CONTACT_TOLERANCE_M)
        for bad in (-1e-9, math.nan, math.inf, 2e-5):
            with self.subTest(floor=bad), self.assertRaises(ValueError):
                self.budget(floor_m=bad)

    def test_observed_submicron_crossing_is_repairable_only_with_floor(self):
        gaps = [-6.789e-07]
        with self.assertRaisesRegex(ValueError, 'precision budget'):
            module.correction_step(gaps, .85, .017, repair_budget_m=self.budget())
        delta = module.correction_step(gaps, .85, .017, repair_budget_m=self.budget(floor_m=module.REPAIR_BUDGET_FLOOR_M))
        self.assertGreater(delta, 6.789e-07)
        self.assertLessEqual(delta, module.REPAIR_BUDGET_FLOOR_M)

    def test_penetration_beyond_floor_still_fails_closed(self):
        budget = self.budget(floor_m=module.REPAIR_BUDGET_FLOOR_M)
        for gap in (-6e-6, -1e-5, -1e-4):
            with self.subTest(gap=gap), self.assertRaises(ValueError):
                module.correction_step([gap], .85, .017, repair_budget_m=budget)

    def test_gap_above_contact_tolerance_still_fails(self):
        budget = self.budget(floor_m=module.REPAIR_BUDGET_FLOOR_M)
        with self.assertRaises(ValueError):
            module.correction_step([-1e-6, 1.00001e-5], .85, .017, repair_budget_m=budget)

    def test_default_correction_step_budget_is_not_widened(self):
        with self.assertRaises(ValueError):
            module.correction_step([-1e-6], .85)

    def test_bases_are_distinct_and_report_uses_floor_basis(self):
        self.assertNotEqual(module.LEGACY_BUDGET_BASIS, module.FLOOR_BUDGET_BASIS)
        self.assertIn('repair_floor', module.FLOOR_BUDGET_BASIS)
        text = PATH.read_text()
        self.assertIn("repair_budget_basis=FLOOR_BUDGET_BASIS", text)


if __name__ == '__main__':
    unittest.main()
