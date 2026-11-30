"""Incomplete contact hints must not abort real asset domain preparation."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import joint_layout


def entry(hull, height=.2):
    return (0.,'record',{'_layout_contact_hull':hull,'dimensions_m':[1.,1.,height]},None)


class ContactDemandTests(unittest.TestCase):
    def test_degenerate_hints_do_not_abort_or_remove_valid_alternatives(self):
        children=[{'entity_id':'prop'}]
        domains={'prop':[entry(None),entry([]),entry([[0.,0.]]),entry([[0.,0.],[1.,0.]]),
                         entry([[0.,0.],[1.,0.],[2.,0.]]),
                         entry([[0.,0.],[.2,0.],[.2,.2],[0.,.2]],.1)]}
        area,height=joint_layout.surface_contact_demand(children,domains)
        self.assertAlmostEqual(area,.04)
        self.assertEqual(height,.1)
        self.assertEqual(len(domains['prop']),6)

    def test_all_degenerate_is_no_hint_and_keeps_candidates(self):
        domains={'prop':[entry([[0.,0.],[1.,0.]])]}
        self.assertIsNone(joint_layout.surface_contact_demand([{'entity_id':'prop'}],domains))
        self.assertEqual(len(domains['prop']),1)

    def test_largest_required_child_uses_smallest_usable_candidate_footprint(self):
        small=[[0.,0.],[.1,0.],[.1,.1],[0.,.1]]
        large=[[0.,0.],[.5,0.],[.5,.5],[0.,.5]]
        children=[{'entity_id':'a'},{'entity_id':'b'}]
        domains={'a':[entry(large),entry(small,.1)],'b':[entry(large,.3)]}
        self.assertEqual(joint_layout.surface_contact_demand(children,domains),(.25,.3))


if __name__=='__main__':
    unittest.main()
