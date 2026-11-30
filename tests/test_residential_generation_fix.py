import unittest
from residential_profile import load_profile, apply_policy
class Regression(unittest.TestCase):
 def test_preserves_explicit_choices(self):
  req={'search':{'envelope_layout':False}}
  apply_policy(req,{},load_profile(),{'RHG_ENVELOPE_LAYOUT':'0'})
  self.assertFalse(req['search']['envelope_layout'])
 def test_integer_attempts(self):
  with self.assertRaises(ValueError):apply_policy({}, {'layout_recovery_budget':{'max_attempts':1.5}},load_profile(),{})
