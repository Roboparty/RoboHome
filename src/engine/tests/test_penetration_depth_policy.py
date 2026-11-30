"""Passed solid pairs: zero volume, or recorded equivalent depth within tolerance."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from room_program import _zero_or_tolerated_overlap as ok


class PenetrationDepthPolicyTests(unittest.TestCase):
    def test_zero_volume_passes_without_depth_fields(self):
        self.assertTrue(ok(dict(overlap_volume_m3=0.)))
        self.assertTrue(ok(dict(overlap_volume_m3=1e-15)))
        self.assertTrue(ok(dict(overlap_volume_m3=-1e-15)))

    def test_flush_contact_sliver_within_tolerance_passes(self):
        self.assertTrue(ok(dict(overlap_volume_m3=8.1e-12, overlap_equivalent_depth_m=6.65e-6,
                                penetration_tolerance_m=1e-5)))
        self.assertTrue(ok(dict(overlap_volume_m3=1e-9, overlap_equivalent_depth_m=1e-5,
                                penetration_tolerance_m=1e-5)))

    def test_depth_beyond_tolerance_fails(self):
        self.assertFalse(ok(dict(overlap_volume_m3=1e-9, overlap_equivalent_depth_m=1.01e-5,
                                 penetration_tolerance_m=1e-5)))

    def test_positive_volume_without_valid_depth_evidence_fails(self):
        for pair in (dict(overlap_volume_m3=1e-12),
                     dict(overlap_volume_m3=1e-12, overlap_equivalent_depth_m=None, penetration_tolerance_m=1e-5),
                     dict(overlap_volume_m3=1e-12, overlap_equivalent_depth_m=-1e-6, penetration_tolerance_m=1e-5),
                     dict(overlap_volume_m3=1e-12, overlap_equivalent_depth_m=1e-6, penetration_tolerance_m=0.),
                     dict(overlap_volume_m3=1e-12, overlap_equivalent_depth_m=1e-6, penetration_tolerance_m=1e-3),
                     dict(overlap_volume_m3=1e-12, overlap_equivalent_depth_m=float('nan'), penetration_tolerance_m=1e-5),
                     dict(overlap_volume_m3=float('inf')),
                     dict(overlap_volume_m3=-1e-12)):
            with self.subTest(pair=pair):
                self.assertFalse(ok(pair))


if __name__ == '__main__':
    unittest.main(verbosity=2)
