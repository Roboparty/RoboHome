"""Regressions from full-scene activation failures and native-size placement."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from unified_asset_catalog import normalize_candidates, shortlist, freeze_bundle
from real_dimension_layout import placement, bounds, intersection, opening_boxes, move_supported_children


class ActivationRegressionTests(unittest.TestCase):
    def test_room_label_does_not_erase_verified_single_prop_entry(self):
        # Full C_r1 runs lost their only usable cooktop because the inherited
        # registry labels Stovetop012, an individual USD, as ROOM.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'registry').mkdir()
            records = [{'asset_id': aid, 'asset_kind': kind, 'canonical_role':'cooktop',
                        'canonical_library_locator':_fixture_path('assets/'+aid+'.usd'),
                        'acceptance_status':'not_evaluated_by_library_setup'}
                       for aid,kind in [('cooktop','ROOM'),('whole_kitchen','ROOM'),('resource','FRAGMENT')]]
            (root/'registry/assets.jsonl').write_text('\n'.join(json.dumps(r) for r in records))
            candidates = [dict(asset_id='cooktop',source='Lightwheel SimReady',dimensions_m=[.84,.55,.045],
                               canonical_path=_fixture_path('assets/Lightwheel/Locomotion/KitchenRoom/Stovetop012/Stovetop012.usd')),
                          dict(asset_id='whole_kitchen',source='Lightwheel SimReady',dimensions_m=[8,6,3],
                               canonical_path=_fixture_path('assets/Lightwheel/Locomotion/KitchenRoom/KitchenRoom.usd')),
                          dict(asset_id='resource',source='ArtVIP',dimensions_m=[1,1,1],
                               canonical_path=_fixture_path('assets/resource/material.usd'))]
            rows, report = normalize_candidates(candidates,root,root/'cache',required_roles={'cooktop'},legacy_match=lambda role,row:role=='cooktop')
            self.assertEqual([row['asset_id'] for row in rows],['cooktop'])
            self.assertEqual(rows[0]['catalog_formal_kind'],'ROOM')
            self.assertEqual(rows[0]['catalog_state'],'placement_candidate_unprepared')
            self.assertEqual(report['provisional_kind_conflicts'],1)

    def test_small_random_working_set_retains_required_sink_counter_derivative(self):
        # Full C_r2 runs dropped the only certified counter component while
        # retaining many incompatible cabinet alternatives.
        rows = [dict(asset_id='cabinet_'+str(i),canonical_path=_fixture_path('assets/'+str(i)+'.usd'),
                     catalog_roles=['kitchen_counter'],catalog_state='placement_candidate_unprepared',
                     catalog_origin='legacy_or_derivative') for i in range(100)]
        component = dict(rows[0],asset_id='counter_component',canonical_path=_fixture_path('assets/counter_component.usda'),
                         source_component_provenance={'component':'plain_counter'})
        rows.append(component)
        chosen = set()
        for seed in range(16):
            pool,report = shortlist(rows,seed=seed,scene_id='scene',roles=['kitchen_counter'],limit_per_role=2)
            self.assertIn('counter_component',{row['asset_id'] for row in pool})
            self.assertEqual(report['roles']['kitchen_counter']['available_rows'],101)
            chosen.update(row['asset_id'] for row in pool)
        self.assertGreater(len(chosen),60)

    def test_real_desk_remains_full_height_and_preserves_door_approach(self):
        # The former .46 m slot scaled a 1.40 x .70 m desk below .60 m height.
        entity = {'entity_id':'desk','room_id':'guest','role':'desk','dimensions_m':[.95,.46,.74],
                  'center_xy_m':[.335,2.0],'yaw_deg':-90,'wall_anchor':'W','base_z_m':0}
        candidate = {'dimensions_m':[1.4,.7,.75],'canonical_front_axis':'+Y',
                     'source_geometry_probe_key':'measured'}
        proposed = dict(entity,dimensions_m=candidate['dimensions_m'],uniform_scale=1.)
        floor = {'rooms':[{'room_id':'guest','bounds_m':[0,0,4,4]}], 'wall_thickness_m':.2,
                 'doors':[{'door_id':'entry','room_ids':['guest'],'wall_orientation':'H',
                           'wall_line_m':0,'door_interval_m':[1.5,2.5]}]}
        plan,failure = placement(entity,candidate,proposed,[],floor,'desk')
        self.assertIsNone(failure)
        self.assertEqual(plan['uniform_scale'],1)
        self.assertEqual(plan['dimensions_m'][2],.75)
        actual = dict(proposed,center_xy_m=plan['center_xy_m'])
        self.assertTrue(all(intersection(bounds(actual),box)==0 for _,box in opening_boxes(floor,'guest')))
        self.assertAlmostEqual(plan['center_xy_m'][0],.455)
        child = {'entity_id':'lamp','center_xy_m':[.335,2.0],'supported_by_entity_id':'desk'}
        move_supported_children(actual,entity,[[child]])
        self.assertAlmostEqual(child['center_xy_m'][0],.455)

    def test_a_native_desk_that_cannot_fit_is_rejected_not_shrunk(self):
        entity = {'entity_id':'desk','room_id':'guest','role':'desk','dimensions_m':[.95,.46,.74],
                  'center_xy_m':[.5,.5],'yaw_deg':0,'wall_anchor':'S','base_z_m':0}
        candidate = {'dimensions_m':[1.4,.7,.75],'canonical_front_axis':'+Y'}
        plan,failure = placement(entity,candidate,dict(entity,dimensions_m=candidate['dimensions_m']),[],
            {'rooms':[{'room_id':'guest','bounds_m':[0,0,1,1]}]},'desk')
        self.assertIsNone(plan)
        self.assertEqual(failure['reason'],'native_asset_exceeds_room')

    def test_storage_can_change_wall_when_original_front_access_is_blocked(self):
        entity = {'entity_id':'wardrobe','room_id':'guest','role':'wardrobe','dimensions_m':[.9,.45,1.95],
                  'center_xy_m':[.335,2.0],'yaw_deg':-90,'contract_yaw_deg':-90,'wall_anchor':'W','base_z_m':0}
        candidate = {'dimensions_m':[.8,.5,1.8],'canonical_front_axis':'+Y'}
        blocker = {'entity_id':'bed','room_id':'guest','role':'bed','dimensions_m':[.4,3.8,.5],
                   'center_xy_m':[1.0,2.0],'yaw_deg':0,'base_z_m':0}
        floor = {'rooms':[{'room_id':'guest','bounds_m':[0,0,4,4]}]}
        plan,failure = placement(entity,candidate,dict(entity,dimensions_m=candidate['dimensions_m']),[blocker],floor,'wardrobe')
        self.assertIsNone(failure)
        self.assertEqual(plan['reanchored_from_side'],'W')
        self.assertNotEqual(plan['wall_anchor'],'W')
        self.assertEqual(plan['uniform_scale'],1)

    def test_narrow_dining_room_reflows_seats_to_the_other_table_sides(self):
        table = {'entity_id':'table','room_id':'dining','role':'dining_table','dimensions_m':[1.05,.7,.74],
                 'center_xy_m':[1.2,2.4],'yaw_deg':0,'base_z_m':0}
        candidate = {'dimensions_m':[1.5,.8,.75],'canonical_front_axis':'+Y'}
        chairs = [dict(entity_id='chair_'+str(i),room_id='dining',role='dining_chair',
                       dimensions_m=[.44,.44,.85],center_xy_m=[x,2.4],yaw_deg=0,base_z_m=0)
                  for i,x in enumerate((.3,2.1))]
        plan,failure = placement(table,candidate,dict(table,dimensions_m=candidate['dimensions_m']),chairs,
            {'rooms':[{'room_id':'dining','bounds_m':[0,0,2.4,4.8]}]},'dining_table')
        self.assertIsNone(failure)
        self.assertEqual({row['dining_seat_axis'] for row in plan['companion_placements']},{1})
        self.assertEqual(plan['uniform_scale'],1.)

    def test_desk_chair_placement_side_is_facing_not_a_wall_anchor(self):
        desk = {'entity_id':'desk','room_id':'guest','role':'desk','dimensions_m':[1.2,.6,.75],
                'center_xy_m':[.405,2.0],'yaw_deg':-90,'contract_yaw_deg':-90,'wall_anchor':'W',
                'base_z_m':0,'real_dimension_layout':{'access_box_xy_m':[.705,1.4,1.425,2.6]}}
        chair = {'entity_id':'chair','room_id':'guest','role':'dining_chair','dimensions_m':[.42,.46,.82],
                 'center_xy_m':[1.3,2.0],'yaw_deg':90,'contract_yaw_deg':90,'placement_side':'E',
                 'base_z_m':0,'front_target_entity_id':'desk'}
        candidate = {'dimensions_m':[.55,.6,.9],'canonical_front_axis':'+Y'}
        plan,failure = placement(chair,candidate,dict(chair,dimensions_m=candidate['dimensions_m']),[desk],
            {'rooms':[{'room_id':'guest','bounds_m':[0,0,4,4]}]},'dining_chair')
        self.assertIsNone(failure)
        self.assertIsNone(plan['wall_anchor'])
        self.assertAlmostEqual(plan['center_xy_m'][0],1.045)
        self.assertEqual(plan['contract_yaw_deg'],90)

    def test_freestanding_sofa_does_not_get_pushed_into_its_facing_wall_door(self):
        entity = {'entity_id':'sofa','room_id':'living','role':'sofa','dimensions_m':[1.9,.82,.86],
                  'center_xy_m':[4.734,5.446],'wall_anchor':'S','yaw_deg':0,'base_z_m':0}
        candidate = {'dimensions_m':[2.,.9,.9],'canonical_front_axis':'+Y'}
        floor = {'rooms':[{'room_id':'living','bounds_m':[2.402,4.016,7.065,8.478]}],
                 'doors':[{'door_id':'bath','room_ids':['living'],'wall_orientation':'H',
                           'wall_line_m':4.016,'door_interval_m':[4.1,5.3]}]}
        plan,failure = placement(entity,candidate,dict(entity,dimensions_m=candidate['dimensions_m']),[],floor,'sofa')
        self.assertIsNone(failure)
        self.assertGreater(plan['preserved_layout_setback_m'],.9)
        self.assertAlmostEqual(plan['center_xy_m'][1],5.486)


if __name__ == '__main__':
    unittest.main()
