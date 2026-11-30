"""A cabinet's hinge-side protrusion must reserve space above its counter."""
import copy
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from opening_volume_layout import placement_errors


class OpeningVolumeTests(unittest.TestCase):
    def setUp(self):
        self.value={'schema':'rhg.opening_swept_volumes.v1','frame':'canonical_center_xy_floor_z',
            'volumes':[{'bounds_xyz_m':[[-.331816306,-.760050419,.007990798],
                                       [.308494141,-.142631491,.760387757]]}]}
        self.cabinet={'entity_id':'upper','room_id':'kitchen','center_xy_m':[2.06650851,.279197811],
            'base_z_m':1.38,'yaw_deg':180.,'dimensions_m':[.600500047,.348395608,.770000041],
            'uniform_scale':1.,'_inner':[.105,.105,5.,4.]}
        self.hood={'entity_id':'hood','room_id':'kitchen','center_xy_m':[2.668,.34],
            'base_z_m':1.56455779,'yaw_deg':0.,'dimensions_m':[.6,.47,.693345785],
            'uniform_scale':1.,'_inner':[.105,.105,5.,4.]}
        self.plan={'wall_height_m':3.}

    def test_rejects_observed_hinge_side_collision(self):
        errors=placement_errors(self.value,self.cabinet,{'hood':self.hood},self.plan)
        self.assertIn('opening_volume_blocked',{e['reason'] for e in errors})

    def test_rejects_later_hood_insertion(self):
        self.assertEqual(placement_errors(self.value,self.cabinet,{},self.plan),[])
        errors=placement_errors(None,self.hood,{'upper':self.cabinet},self.plan)
        self.assertIn('blocks_existing_opening_volume',{e['reason'] for e in errors})

    def test_allows_counter_below_door(self):
        counter=dict(self.hood,entity_id='counter',center_xy_m=[2.1,.4],base_z_m=0.,dimensions_m=[1.5,.7,.93])
        self.assertEqual(placement_errors(self.value,self.cabinet,{'counter':counter},self.plan),[])

    def test_clearance_changes_placement_without_changing_envelope(self):
        before=copy.deepcopy(self.value);self.cabinet['center_xy_m'][0]-=.1
        self.assertEqual(placement_errors(self.value,self.cabinet,{'hood':self.hood},self.plan),[])
        self.assertEqual(self.value,before)


if __name__=='__main__':unittest.main()
