import unittest
from residential_profile import load_profile
from full_furnishing import enrich_furnishing

class ProfileTests(unittest.TestCase):
    def test_independent(self):
        p=load_profile();p['name']='changed'
        self.assertEqual(load_profile()['name'],'balanced_visual_v1')
        with self.assertRaises(ValueError):load_profile('other')
    def test_rooms(self):
        spec={'rooms':[{'room_id':'bedroom_1','room_type':'bedroom','dimensions_m':[4,4]}, {'room_id':'study','room_type':'study','dimensions_m':[3,3]}]}
        out=enrich_furnishing(spec,residential_profile='balanced_visual_v1')
        rows=out['constraints']['furnishing']['quantity_program']['requirements']
        targets={(r['room_id'],r['function']):r['target_count'] for r in rows}
        self.assertEqual(targets['bedroom_1','bedside_lighting'],2)
        self.assertEqual(targets['bedroom_1','work_surface'],1)
        self.assertEqual(targets['study','reading_storage'],1)
        lamps=[e for e in out['entities'] if e.get('furnishing_function')=='bedside_lighting']
        self.assertEqual(len({e['support_entity_id'] for e in lamps}),2)
        self.assertEqual(out,enrich_furnishing(out,residential_profile='balanced_visual_v1'))
    def test_explicit_and_legacy(self):
        spec={'rooms':[{'room_id':'bedroom_1','room_type':'bedroom','dimensions_m':[2,3]}], 'entities':[{'entity_id':'desk','room_id':'bedroom_1','category':'desk','custom':'keep'}]}
        out=enrich_furnishing(spec,residential_profile='balanced_visual_v1')
        self.assertEqual(out['entities'][0],spec['entities'][0])
        self.assertNotIn('residential_profile',enrich_furnishing(spec)['constraints']['furnishing']['quantity_program'])
