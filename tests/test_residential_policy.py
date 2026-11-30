import unittest
from residential_profile import load_profile, apply_policy

class PolicyTests(unittest.TestCase):
    def test_smaller_limits_and_explicit_environment(self):
        request={'search':{'max_seconds_total':17,'envelope_layout':False}}
        runtime={'layout_recovery_budget':{'max_attempts':2,'max_elapsed_s':50,'search_policy':'explicit'}}
        apply_policy(request,runtime,load_profile(),{'RHG_ENVELOPE_LAYOUT':'0','RHG_RECOVERY_SEARCH_BUDGET_POLICY':'explicit'})
        self.assertEqual(request['search']['max_seconds_total'],17)
        self.assertFalse(request['search']['envelope_layout'])
        self.assertEqual(runtime['layout_recovery_budget']['max_attempts'],2)
        self.assertEqual(runtime['layout_recovery_budget']['search_policy'],'explicit')

    def test_invalid_budget(self):
        with self.assertRaises(ValueError):
            apply_policy({'search':{'max_seconds_total':float('nan')}},{},load_profile(),{})
