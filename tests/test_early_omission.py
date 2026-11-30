"""[claude] Unit checks for early optional omission switch and validator."""
import os, unittest
import layout_recovery as lr
import layout_recovery_evidence as ev


class T(unittest.TestCase):
    def tearDown(self):
        os.environ.pop('RHG_EARLY_OMISSION_MIN_ATTEMPTS', None)

    def test_switch(self):
        os.environ.pop('RHG_EARLY_OMISSION_MIN_ATTEMPTS', None)
        self.assertIsNone(lr.early_omission_min_attempts())
        os.environ['RHG_EARLY_OMISSION_MIN_ATTEMPTS'] = '0'
        self.assertIsNone(lr.early_omission_min_attempts())
        os.environ['RHG_EARLY_OMISSION_MIN_ATTEMPTS'] = '2'
        self.assertEqual(lr.early_omission_min_attempts(), 2)
        os.environ['RHG_EARLY_OMISSION_MIN_ATTEMPTS'] = '999'
        with self.assertRaises(ValueError):
            lr.early_omission_min_attempts()

    def test_validator(self):
        ok = dict(omission_basis='repeated_room_layout_failure', replacement_exhausted=False, room_replacement_attempts=2)
        self.assertTrue(ev._omission_basis_valid(ok))
        self.assertFalse(ev._omission_basis_valid(dict(ok, replacement_exhausted=True)))
        self.assertFalse(ev._omission_basis_valid(dict(ok, room_replacement_attempts=0)))
        self.assertFalse(ev._omission_basis_valid(dict(ok, omission_basis='other')))

    def test_core_roles_protected(self):
        for role in ('bed', 'wardrobe', 'sofa', 'television', 'coffee_table', 'dining_table'):
            self.assertIn(role, ev.CORE_LAYOUT_ROLES)

    def test_priority_tiebreak(self):
        ents = [dict(entity_id=e, room_id='r', category=c, requirements=dict(best_effort_furnishing=True))
                for e, c in (('a_shelf', 'shelf'), ('z_rug', 'rug'), ('sofa', 'sofa'))]
        ents[2]['role'] = 'sofa'
        sel = dict(entities=ents, furniture=[])
        orig = dict(entities=ents, furniture=[])
        rep = dict(status='infeasible_on_declared_pose_grid', rooms=[dict(room_id='r', passed=False, conflict_evidence=[
            dict(entity_ids=['z_rug', 'sofa'], count=50), dict(entity_ids=['a_shelf', 'sofa'], count=5)])])
        old = ev.optional_omission(orig, sel, rep, ['z_rug', 'a_shelf', 'sofa'], {})
        new = ev.optional_omission(orig, sel, rep, ['z_rug', 'a_shelf', 'sofa'], {}, prefer_priority=True)
        self.assertEqual(old[0], 'a_shelf')   # old: alphabetical tie-break
        self.assertEqual(new[0], 'z_rug')     # new: most-conflicting first
        self.assertNotIn('sofa', new[1])


class Fallback(unittest.TestCase):
    def test_room_fallback_without_conflict_evidence(self):
        if 'room_fallback' not in ev.optional_omission.__code__.co_varnames:
            self.skipTest('C11 tree')
        ents = [dict(entity_id='rug', room_id='r', category='rug', requirements=dict(best_effort_furnishing=True)),
                dict(entity_id='sofa', room_id='r', role='sofa', category='sofa', requirements=dict(best_effort_furnishing=True)),
                dict(entity_id='bed', room_id='q', role='bed', category='bed', requirements=dict(best_effort_furnishing=True))]
        sel = dict(entities=ents, furniture=[]); orig = dict(entities=ents, furniture=[])
        rep = dict(status='search_budget_exhausted', rooms=[dict(room_id='r', passed=False, budget_exhausted=True, conflict_evidence=[])])
        self.assertIsNone(ev.optional_omission(orig, sel, rep, ['sofa', 'rug'], {}, allow_budget_exhausted=True))
        got = ev.optional_omission(orig, sel, rep, ['sofa', 'rug'], {}, allow_budget_exhausted=True,
                                   prefer_priority=True, room_fallback=True)
        self.assertEqual(got, ('rug', ['rug']))   # sofa is core, bed is another room


class Cap(unittest.TestCase):
    def tearDown(self):
        os.environ.pop('RHG_RECOVERY_SOLVE_CAP_S', None)

    def test_cap(self):
        import recovery_search_budget as rb
        os.environ.pop('RHG_RECOVERY_SOLVE_CAP_S', None)
        self.assertEqual(rb._solve_cap(None), 0)
        os.environ['RHG_RECOVERY_SOLVE_CAP_S'] = '240'
        self.assertEqual(rb._solve_cap(None), 240.0)
        self.assertEqual(rb._solve_cap(0), 0)
        with self.assertRaises(ValueError):
            rb._solve_cap(-1)


if __name__ == '__main__':
    unittest.main()
