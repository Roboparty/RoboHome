"""Generate src/engine/source/configs/floorplans/demo_floorplans.json: hand-authored demo floor plans (not derived from any dataset). Rectangles in metres; normalised to a (0,0) origin."""
import json, sys
# usage: python3 tools/floorplan/make_demo_floorplans.py RAW.json
#        python3 tools/rplan_library/screen_library.py --src . --library RAW.json \
#            --out src/engine/source/configs/floorplans/demo_floorplans.json
T = dict(living='living_room', dining='dining_room', kitchen='kitchen', bath='bathroom', master='master_bedroom',
         guest='guest_bedroom', hallway='hallway', balcony='balcony')
PLANS = {
  # 2 bedrooms off a corridor, balcony in front of the living room (~97 m2)
  'demo_2br_corridor': dict(living=[0,1.4,5.6,6.0], dining=[5.6,1.4,8.0,6.0], kitchen=[8.0,1.4,10.4,6.0], balcony=[0,0,5.6,1.4],
                            master=[0,6.0,4.2,10.0], hallway=[4.2,6.0,10.4,7.2], guest=[4.2,7.2,7.4,10.0], bath=[7.4,7.2,10.4,10.0]),
  # compact 2 bedrooms opening onto the living room, no corridor (~70 m2)
  'demo_2br_compact': dict(living=[0,0,6.0,4.4], dining=[6.0,0,8.8,2.8], kitchen=[8.8,0,11.2,2.8], bath=[6.0,2.8,8.8,4.5],
                           master=[0,4.4,3.6,8.4], guest=[3.6,4.4,6.0,8.4]),
  # 1 bedroom (~55 m2)
  'demo_1br': dict(living=[0,0,5.6,4.4], dining=[5.6,0,8.2,2.4], kitchen=[5.6,2.4,8.2,4.4], master=[0,4.4,3.6,7.8],
                   bath=[3.6,4.4,5.6,7.8]),
  # 2 bedrooms, balcony off the master bedroom (~104 m2)
  'demo_2br_master_balcony': dict(living=[0,0,5.6,4.6], dining=[5.6,0,8.0,4.6], kitchen=[8.0,0,10.4,4.6],
                                  master=[0,4.6,4.2,8.6], balcony=[0,8.6,4.2,10.0], hallway=[4.2,4.6,10.4,5.8],
                                  guest=[4.2,5.8,7.4,8.6], bath=[7.4,5.8,10.4,8.6]),
  # wide 2 bedrooms with corridor and front balcony (~118 m2)
  'demo_2br_wide': dict(living=[0,1.4,7.0,6.2], dining=[7.0,1.4,10.0,6.2], kitchen=[10.0,1.4,12.6,6.2], balcony=[0,0,7.0,1.4],
                        master=[0,6.2,3.2,10.8], hallway=[3.2,6.2,12.6,7.4], guest=[3.2,7.4,7.0,10.8], bath=[7.0,7.4,9.6,10.8]),
}
plans = []
for pid, rooms in PLANS.items():
    ox = min(r[0] for r in rooms.values()); oy = min(r[1] for r in rooms.values())
    plans.append({'plan_id': pid, 'source': 'robohome_hand_authored_demo_v1',
                  'rooms': [{'room_id': rid, 'room_type': T[rid], 'bounds_m': [round(r[0]-ox,2), round(r[1]-oy,2), round(r[2]-ox,2), round(r[3]-oy,2)]}
                            for rid, r in rooms.items()],
                  'open_room_type_pairs': [['kitchen', 'dining_room'], ['dining_room', 'living_room']],
                  'wall_thickness_m': 0.2, 'wall_height_m': 3.0})
json.dump({'schema': 'robohome.floorplan_library.v1', 'source': 'hand-authored demo floor plans (no third-party data)',
           'plan_count': len(plans), 'plans': plans}, open(sys.argv[1], 'w'), indent=1)
print('wrote', len(plans), 'plans')
