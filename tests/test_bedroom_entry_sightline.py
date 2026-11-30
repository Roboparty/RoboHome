"""Preference tests: door-facing beds cost more; no physical rejection is added."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str((Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'))
import residential_soft_layout as soft


def bounds(e):
    return e['bbox']


PLAN={'wall_thickness_m':.2,'rooms':[{'room_id':'r','room_type':'bedroom','bounds_m':[0,0,5,5]}],
      'doors':[{'door_id':'entry','room_ids':['hall','r'],'wall_orientation':'H','wall_line_m':5,'door_interval_m':[3.5,4.5]}]}


def bed(box):
    return {'entity_id':'bed','room_id':'r','role':'bed','bbox':box,'base_z_m':0,'dimensions_m':[2,1,1], 'center_xy_m':[(box[0]+box[2])/2,(box[1]+box[3])/2]}


class BedroomEntrySightlineTests(unittest.TestCase):
    def score(self,rows,plan=PLAN):
        return soft.room_penalty({e['entity_id']:e for e in rows},'r',plan,soft.validate_config({}),bounds,lambda e:[1,0])

    def test_direct_bed_costs_more_than_offset_bed(self):
        direct=self.score([bed([3,1,4.8,2])])
        offset=self.score([bed([.2,1,2.2,2])])
        self.assertGreater(direct['weighted'],offset['weighted'])

    def test_tall_screen_reduces_cost_but_low_nightstand_does_not(self):
        b=bed([3,1,4.8,2])
        screen={'entity_id':'screen','room_id':'r','role':'wardrobe','bbox':[3.3,3,4.7,3.4], 'base_z_m':0,'dimensions_m':[1.4,.4,2.]}
        low=dict(screen,role='side_table',dimensions_m=[1.4,.4,.5])
        self.assertLess(self.score([b,screen])['weighted'],self.score([b,low])['weighted'])

    def test_missing_door_is_unknown_zero_preference(self):
        p=dict(PLAN,doors=[])
        result=self.score([bed([3,1,4.8,2])],p)
        self.assertEqual(result['terms'].get('bedroom_entry_sightline'),0.)

    def test_penalty_is_soft_and_can_report_undesirable_mirror(self):
        result=self.score([bed([3,1,4.8,2])])
        self.assertGreater(result['terms'].get('bedroom_entry_sightline',0),0)
        self.assertEqual(result['geometry_basis'],'search_native_aabb_proxy_soft_only')

    def test_same_bed_footprint_prefers_head_away_from_entry(self):
        b=bed([1,1,4.8,2])
        cfg=soft.validate_config({})
        head_near=soft.room_penalty({'bed':b},'r',PLAN,cfg,bounds,lambda e:[-1,0])
        head_far=soft.room_penalty({'bed':b},'r',PLAN,cfg,bounds,lambda e:[1,0])
        self.assertGreater(head_near['weighted'],head_far['weighted'])


if __name__=='__main__':unittest.main()
