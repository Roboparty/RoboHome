import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from dynamic_selection import attach_activation_release_pointers as attach
PTR={'delivery':'/r/delivery.json','sha256':'a'*64}
class T(unittest.TestCase):
    def test_attaches_on_matching_record(self):
        cat={'r1':{'pool_candidate_key':'k1','source_release_record_id':'rec'}}
        out=attach(cat,{'k1':('rec',PTR)})
        self.assertEqual(out['r1']['source_attribute_release'],PTR); self.assertNotIn('source_attribute_release',cat['r1'])
    def test_record_mismatch_not_attached(self):
        out=attach({'r1':{'pool_candidate_key':'k1','source_release_record_id':'other'}},{'k1':('rec',PTR)})
        self.assertNotIn('source_attribute_release',out['r1'])
    def test_existing_pointer_untouched(self):
        own={'delivery':'/x','sha256':'b'*64}
        out=attach({'r1':{'pool_candidate_key':'k1','source_release_record_id':'rec','source_attribute_release':own}},{'k1':('rec',PTR)})
        self.assertEqual(out['r1']['source_attribute_release'],own)
    def test_unknown_key_and_empty(self):
        c={'r1':{'pool_candidate_key':'zz','source_release_record_id':'rec'}}
        self.assertNotIn('source_attribute_release',attach(c,{'k1':('rec',PTR)})['r1']); self.assertIs(attach(c,{}),c)
if __name__=='__main__': unittest.main()
