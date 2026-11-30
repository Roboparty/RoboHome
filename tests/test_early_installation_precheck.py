import copy,unittest
from unittest.mock import patch
from early_installation_precheck import check_before_preparation
class EarlyInstallationTests(unittest.TestCase):
 def setUp(self):
  self.c={'asset_id':'source','source_attribute_release':{'delivery':'old'}}
  self.pin={'delivery':'verified','sha256':'a'*64}
 def test_unrelated_category_does_not_check(self):
  with patch('installation_contracts._source_installation') as check:
   self.assertIsNone(check_before_preparation(self.c,self.pin,{'category':'chair'}));check.assert_not_called()
 def test_unknown_context_defers(self):
  self.assertIsNone(check_before_preparation(self.c,self.pin,None))
 def test_valid_source_preserved(self):
  with patch('installation_contracts._source_installation',return_value=({'type':'wall'},{'proof':'source'},None)):
   r=check_before_preparation(self.c,self.pin,{'entity_id':'mirror1','category':'mirror'})
  self.assertIsNone(r['reason']);self.assertEqual(r['source_installation'],{'type':'wall'})
 def test_rejection_preserved(self):
  with patch('installation_contracts._source_installation',return_value=(None,{},'installation_type_wall_unverified_visual_mount')):
   r=check_before_preparation(self.c,self.pin,{'category':'range_hood'})
  self.assertEqual(r['reason'],'installation_type_wall_unverified_visual_mount')
 def test_inputs_unchanged(self):
  old=copy.deepcopy(self.c);pin=copy.deepcopy(self.pin)
  with patch('installation_contracts._source_installation',return_value=(None,{},'reason')):
   check_before_preparation(self.c,self.pin,{'category':'vanity'})
  self.assertEqual(self.c,old);self.assertEqual(self.pin,pin)
 def test_uses_current_staged_release(self):
  with patch('installation_contracts._source_installation',return_value=(None,{},None)) as check:
   check_before_preparation(self.c,self.pin,{'category':'mirror'})
  self.assertEqual(check.call_args.args[0]['source_attribute_release'],self.pin)
 def test_source_corruption_propagates(self):
  with patch('installation_contracts._source_installation',side_effect=ValueError('source changed')):
   with self.assertRaisesRegex(ValueError,'source changed'):check_before_preparation(self.c,self.pin,{'category':'upper_cabinet'})
 def test_procedural_category_routing(self):
  with patch('installation_contracts._source_installation',return_value=(None,{},'pending')) as check:
   r=check_before_preparation(self.c,self.pin,{'procedural_kind':'mirror'})
  self.assertEqual(r['reason'],'pending');check.assert_called_once()
if __name__=='__main__':unittest.main()
