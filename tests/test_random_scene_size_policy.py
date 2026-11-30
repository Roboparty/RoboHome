import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from living_seating_zone import declare_seating_zone
class RandomSceneSizePolicyTests(unittest.TestCase):
 def request(self):
  return {'entities':[{'entity_id':'coffee_table','room_id':'living','category':'coffee_table','preferred_center_xy_m':[.3,.3]},{'entity_id':'seat','room_id':'living','category':'armchair','furnishing_function':'additional_seating','wall_anchor':'E'}],'relations':[{'keep':'explicit'}],'reservations':[{'keep':'door'}],'furniture':[{'entity_id':'seat','candidate_asset_ids':['user_pin']}]}
 def test_valid_rooms_do_not_require_fixed_four_person_group_or_table_anchor(self):
  for bounds in [[0,0,3,3],[20,20,24,23],[0,0,8.6,5.5]]:
   with self.subTest(bounds=bounds):
    r=self.request();before=copy.deepcopy(r)
    out=declare_seating_zone(r,{'rooms':[{'room_id':'living','bounds_m':bounds}]})
    self.assertEqual(r,before);self.assertEqual(out['entities'],r['entities']);self.assertEqual(out['furniture'],r['furniture']);self.assertEqual(out['relations'],r['relations']);self.assertEqual(out['reservations'],r['reservations'])
    zone=out['furnishing_zones'][0];self.assertEqual(zone['bounds_xy_m'],bounds);self.assertNotIn('required_seats',zone)
 def test_missing_living_or_table_is_not_an_implicit_requirement(self):
  r={'entities':[{'entity_id':'bed','room_id':'bedroom_1','category':'bed'}]}
  self.assertEqual(declare_seating_zone(r,{'rooms':[]}),r)
  out=declare_seating_zone({'entities':[{'entity_id':'s','room_id':'living','category':'sofa'}]},{'rooms':[{'room_id':'living','bounds_m':[1,1,4,4]}]})
  self.assertEqual(out['furnishing_zones'][0]['entity_ids'],['s'])
 def test_explicit_zones_and_requests_are_preserved(self):
  r=self.request();r['furnishing_zones']=[{'zone_id':'living_seating','room_id':'living','bounds_xy_m':[0,0,2,2],'entity_ids':['seat'],'required_seats':2}];r['constraints']={'furnishing':{'suitability':{'required_living_seats':2}}}
  self.assertEqual(declare_seating_zone(r,{'rooms':[{'room_id':'living','bounds_m':[0,0,3,3]}]}),r)
 def test_prepare_does_not_build_size_placeholders_before_asset_selection(self):
  import task_scene_pipeline as p
  class ReachedRuntime(Exception):pass
  original=p.ENGINE/'runs/random_01/layout/fullhome_asset_v16_000/composition_manifest.runtime.json'
  if not original.exists():
   import os
   configured=os.environ.get('RHG_RANDOM_SCENE_MANIFEST')
   if not configured:self.skipTest('set RHG_RANDOM_SCENE_MANIFEST to the saved scene manifest')
   original=Path(configured)
  with tempfile.TemporaryDirectory() as td:
   case=Path(td);scene=case/'layout/fullhome_asset_v16_000';scene.mkdir(parents=True);(scene/'fullhome_asset_v16_000.blend').touch();(scene/'composition_manifest.runtime.json').write_bytes(original.read_bytes());(case/'scene_input.json').write_text(json.dumps({'description':''}))
   with patch('procedural_placeholder_contract.build_placeholder_plan',side_effect=AssertionError('Automatic random-size placeholder must not constrain discovery')),patch('prepare_task_runtime.prepare_runtime',side_effect=ReachedRuntime):
    with self.assertRaises(ReachedRuntime):p.prepare(case,Path('/unused'),seed=731530511)
class DefaultSizePreferenceTests(unittest.TestCase):
 def test_discovery_has_no_default_hard_minimum_or_maximum(self):
  from dynamic_selection import retrieval_needs
  from test_dynamic_selection import fixture
  req,spec,_=fixture();need=retrieval_needs(req,spec)[0]
  for key in ('min_width_m','max_width_m','min_height_m','max_height_m'):
   self.assertNotIn(key,need)
  req['entities'][0]['requirements']={'suitability':{'min_width_m':2.8}}
  self.assertEqual(retrieval_needs(req,spec)[0]['min_width_m'],2.8)
 def test_small_but_valid_sofa_remains_available_and_explicit_limits_still_apply(self):
  from test_dynamic_selection import DynamicSelectionTests,fixture,discovery
  h=DynamicSelectionTests();req,spec,cat=fixture()
  (rt,out,audit),_=h.run_case(req,spec,cat,retrieve=lambda *a,**k:discovery(('old',),('old',)))
  self.assertTrue(audit['passed']);self.assertEqual(out['furniture'][0]['candidate_asset_ids'],['old'])
  req['entities'][0]['requirements']={'suitability':{'min_width_m':2.0}}
  (rt,out,audit),_=h.run_case(req,spec,cat,retrieve=lambda *a,**k:discovery(('old',),('old',)))
  self.assertFalse(audit['passed'])
 def test_explicit_table_proportion_cannot_pass_without_a_sofa_reference(self):
  import furnishing_suitability as f
  from test_furnishing_suitability import scene,record
  for key,value in [('coffee_table_min_sofa_ratio',.4),('coffee_table_max_sofa_ratio',.5)]:
   with self.subTest(policy=key):
    req,spec=scene('coffee_table');req['furniture'][0]['candidate_record_ids']=['chosen']
    spec['constraints']={'furnishing':{'suitability':{key:value}}}
    source=record(1.0,.6,.4);catalog={'chosen':source}
    ranked,audit=f.rank_furnishing(req,spec,catalog)
    candidate=audit['per_entity']['item']['candidates'][0]
    self.assertFalse(candidate['hard_size_eligible'])
    self.assertIn('explicit_sofa_reference_unavailable',candidate['hard_size_reasons'])
    saved={'geometry_passed':True,'complete':True,'entity_readbacks':{'item':dict(
     dimensions_m=[1.0,.6,.4],world_bbox_m=[[1,1,0],[2,1.6,.4]],record_id='chosen',
     asset_id=source['asset_id'],asset_sha256='source',runtime_sha256='runtime')}}
    self.assertFalse(f.audit_furnishing_geometry(spec,ranked,saved)['qualified'])
    req['entities'].append({'entity_id':'sofa','room_id':'living','category':'sofa'})
    req['furniture'].append({'entity_id':'sofa','candidate_record_ids':['sofa']})
    catalog['sofa']=record(2.0)
    _,audit=f.rank_furnishing(req,spec,catalog)
    self.assertTrue(audit['per_entity']['item']['candidates'][0]['hard_size_eligible'])
 def test_real_room_fit_and_unknown_measurements_still_block(self):
  from test_dynamic_selection import DynamicSelectionTests,fixture
  for dims in ([20,20,1],[1,1,20],[float('nan'),1,1]):
   req,spec,cat=fixture();cat['new']['dimensions_m']=dims
   (_,out,audit),_=DynamicSelectionTests().run_case(req,spec,cat)
   self.assertFalse(audit['passed'])
 def test_saved_geometry_does_not_require_unrequested_four_seats_or_default_sofa_width(self):
  from test_furnishing_suitability import SuitabilityTests,scene,record
  import furnishing_suitability as f
  h=SuitabilityTests();h.setUp();req,spec=scene();req['furnishing_zones']=[{'zone_id':'living_seating','room_id':'living','bounds_xy_m':[0,0,8.6,5.5],'entity_ids':['item']}]
  req,_=h.rank(req,spec,{'chosen':record(1.3)})
  saved=h.saved((1.3,.9,.85));saved['entity_readbacks']['item']['asset_id']=record(1.3)['asset_id']
  audit=f.audit_furnishing_geometry(spec,req,saved)
  self.assertTrue(audit['qualified']);self.assertEqual(audit['zones'][0]['seat_capacity_screen']['status'],'not_requested')
  req['furnishing_zones'][0]['required_seats']=4
  self.assertFalse(f.audit_furnishing_geometry(spec,req,saved)['qualified'])
if __name__=='__main__':unittest.main()
