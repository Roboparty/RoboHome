import os
import unittest
from unittest.mock import patch
from task_scene_setup import native_request
from residential_profile import apply_policy, load_profile
from full_furnishing import enrich_furnishing

class IntegrationFixTests(unittest.TestCase):
    def test_native_policy_environment(self):
        for flag in (None, '0', '1'):
            env = {} if flag is None else {'RHG_ENVELOPE_LAYOUT': flag}
            env['RHG_LAYOUT_RULES'] = 'current'
            with patch.dict(os.environ, env, clear=True):
                request = native_request({'task_text':'home', 'entities':[]})
                apply_policy(request, {}, load_profile())
            self.assertEqual(request['search']['envelope_layout'], flag != '0')
            self.assertTrue(request['search']['layout_loss_ordering'])
            self.assertEqual(request['search']['layout_rules_profile'], 'current')

    def test_dining_once(self):
        for kind, size, chairs in [('dining_room',[4,4],4),('kitchen',[4,4],4),('dining_room',[2,3],2)]:
            for extra in (False, True):
                spec={'rooms':[{'room_id':'d','room_type':kind,'dimensions_m':size}]}
                if extra:
                    spec['entities']=[{'entity_id':f'explicit{i}','room_id':'d','category':'dining_table','role':'dining_table'} for i in range(2)]
                out=enrich_furnishing(spec,residential_profile='balanced_visual_v1')
                rows=out['constraints']['furnishing']['quantity_program']['requirements']
                keys=[(r['room_id'],r['function']) for r in rows]
                self.assertEqual(len(keys),len(set(keys)))
                self.assertEqual(sum(e.get('category')=='dining_table' for e in out['entities']),2 if extra else 1)
                self.assertEqual(sum(e.get('category')=='dining_chair' for e in out['entities']),chairs)
                self.assertEqual(out,enrich_furnishing(out,residential_profile='balanced_visual_v1'))
