"""Prefer an evidenced usable support before exhausting a warped candidate."""
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import joint_layout


def candidate(slope):
    triangles = [[[-.5,-.5,.9],[.5,-.5,.9+slope],[.5,.5,.9+slope]],
                 [[-.5,-.5,.9],[.5,.5,.9+slope],[-.5,.5,.9]]]
    return {'_surface_feedback': dict(
        evidence_sha256=hashlib.sha256(json.dumps(triangles).encode()).hexdigest(),
        identity={'asset_id':str(slope)},
        triangles_xyz_m=triangles,
        upward_planes=[dict(height_m=.9+slope/2,area_m2=1.)])}


class ParentSupportPriorityTests(unittest.TestCase):
    def test_measured_planar_parent_precedes_warped_parent(self):
        self.assertLess(joint_layout.support_contact_priority(candidate(0),.01,.02),
                        joint_layout.support_contact_priority(candidate(.0001),.01,.02))

    def test_area_is_only_a_priority_and_insufficient_area_is_lower(self):
        self.assertLess(joint_layout.support_contact_priority(candidate(0),.01,.02),
                        joint_layout.support_contact_priority(candidate(0),2.,.02))

    def test_no_surface_obligation_keeps_existing_order(self):
        self.assertEqual(joint_layout.support_contact_priority(candidate(.0001),0.,.02),0)


if __name__=='__main__':
    unittest.main()
