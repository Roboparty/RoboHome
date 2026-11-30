import sys,unittest,math
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from functional_asset_policy import diversity_rank,errors,constrain_tv_points,seating_boundary

def front(e):
    a=math.radians(e['yaw_deg']+{'-Y':-90,'+Y':90}[e['canonical_front_axis']])
    return [math.cos(a),math.sin(a)]

class FunctionalPolicyTests(unittest.TestCase):
    def test_missing_slot_anchor_is_derived_from_balcony_connection(self):
        room={'room_id':'balcony','bounds_m':[3.499,12.117,7.68,13.824]}
        e={'center_xy_m':[4.84,12.971],'wall_anchor':None}
        plan={'topology_adjacencies':[{'room_ids':['master','balcony'],'wall_orientation':'H',
            'wall_line_m':11.947,'open_interval_m':[3.949,7.23],'open_connection':True}]}
        self.assertEqual(seating_boundary(e,room,plan),('N','face_room_connection'))

    def test_room_center_does_not_hide_wrong_seating_heading(self):
        e={'entity_id':'chair','role':'armchair','room_id':'room','center_xy_m':[2.5,2.5],
            'yaw_deg':270.,'canonical_front_axis':'-Y','seating_back_wall':'N',
            'source_functional_layout':{'seating':{'face_room_interior':True,'backrest_to_layout_boundary':True}}}
        plan={'rooms':[{'room_id':'room','bounds_m':[0,0,5,5]}]}
        self.assertTrue(errors(e,{},plan,front))
        e['yaw_deg']=0.
        self.assertEqual(errors(e,{},plan,front),[])

    def test_chair_source_front_is_not_reversed_to_fix_world_pose(self):
        e={'entity_id':'chair','role':'armchair','room_id':'room','center_xy_m':[1.,2.5],
           'yaw_deg':270.,'canonical_front_axis':'-Y','source_functional_layout':{'seating':{'face_room_interior':True}}}
        plan={'rooms':[{'room_id':'room','bounds_m':[0,0,5,5]}]}
        self.assertTrue(errors(e,{},plan,front))
        e['yaw_deg']=90.
        self.assertEqual(errors(e,{},plan,front),[])
        self.assertEqual(e['canonical_front_axis'],'-Y')

    def test_colored_duplicates_do_not_gain_extra_family_draws(self):
        a={'asset_id':'a','shape_family':{'family_id':'retro','member_asset_ids':['a','a2']}}
        a2={'asset_id':'a2','shape_family':a['shape_family']}
        b={'asset_id':'b','shape_family':{'family_id':'flat','member_asset_ids':['b']}}
        for seed in range(100):
            winner=lambda rows:min(rows,key=lambda c:diversity_rank(c,'fridge',seed,{},{}))['shape_family']['family_id']
            self.assertEqual(winner([a,b]),winner([a,a2,b]))

    def test_family_history_is_shared_by_unused_color_variants(self):
        a={'asset_id':'a2','shape_family':{'family_id':'retro','member_asset_ids':['a','a2']}}
        b={'asset_id':'b','shape_family':{'family_id':'flat','member_asset_ids':['b']}}
        self.assertLess(diversity_rank(b,'fridge',0,{}, {'a':3}),diversity_rank(a,'fridge',0,{}, {'a':3}))

    def test_tv_uses_functional_bay_center_instead_of_whole_unit_center(self):
        p={'entity_id':'unit','center_xy_m':[4,5],'yaw_deg':0.,'canonical_front_axis':'+Y',
            'source_functional_layout':{'television_support':{'center_xy_m':[-.3,0]}}}
        e={'entity_id':'tv','role':'television','supported_by_entity_id':'unit','layout_relation':'tv_panel_centered_on_media_console'}
        pose=dict(e,yaw_deg=180.,canonical_front_axis='-Y')
        self.assertEqual(constrain_tv_points(e,pose,p,[[4,5],[4.25,5.25]],front),[[3.7,5.]])

if __name__=='__main__':unittest.main()
