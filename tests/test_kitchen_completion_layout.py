import unittest
from kitchen_completion_layout import plan_completion
class PlannerTests(unittest.TestCase):
 def setUp(self):
  self.m={'floor_plan':{'rooms':[{'room_id':'k','room_type':'kitchen','bounds_m':[0,0,4,4]}]},'entities':[]}
 def test_fallback(self):
  r=plan_completion(self.m,[]);self.assertEqual(r['added_entities'],[])
 def test_unknown(self):
  r=plan_completion(self.m,[{'asset_id':'x','dimensions_m':[1,1,1]}]);self.assertTrue(r['omissions'])
 def test_budget(self):
  with self.assertRaises(ValueError):plan_completion(self.m,[],{'max_seconds':float('nan')})
if __name__=='__main__':unittest.main()

class GeometryTests(unittest.TestCase):
 def catalog(self):
  return [dict(asset_id=c,category=c,reviewed_installation=i,canonical_front_axis='-Y',dimensions_m=d) for c,i,d in [('kitchen_counter','floor',[.45,.6,.9]),('upper_cabinet','wall',[.6,.3,.6]),('range_hood','wall',[1.1957,.4,.5])]]
 def fixture(self):
  import json
  from pathlib import Path
  source=Path(__file__).resolve().parents[1] / 'tests/fixtures/kitchen_completion_scene.json'
  if not source.is_file():self.skipTest('RPLAN-derived fixture is not distributed: '+source.name)
  with source.open() as f:return json.load(f)
 def test_fixture_geometry(self):
  from kitchen_completion_layout import overlap
  m=self.fixture();r=plan_completion(m,self.catalog());self.assertTrue(r['added_entities'])
  for i,e in enumerate(r['added_entities']):
   for other in r['existing_entities']+r['added_entities'][:i]:self.assertFalse(overlap(e['world_bbox_m'],other['world_bbox_m']))
  self.assertLessEqual(r['alternatives_evaluated'],24)
  original={e['entity_id']:e for e in m['entities'] if e['room_id']=='kitchen'};updated={e['entity_id']:e for e in r['existing_entities']}
  for axis in (0,1):self.assertAlmostEqual(original['sink']['center_xy_m'][axis]-original['kitchen_counter']['center_xy_m'][axis],updated['sink']['center_xy_m'][axis]-updated['kitchen_counter']['center_xy_m'][axis])
 def test_small_budgets(self):
  r=plan_completion(self.fixture(),self.catalog(),{'max_layouts':1,'max_floor_modules':1,'max_upper_cabinets':1,'max_seconds':.000001});self.assertLessEqual(r['alternatives_evaluated'],1);self.assertLessEqual(len(r['added_entities']),3)
 def test_malformed(self):
  for d in ([float('nan'),1,1],[-1,1,1],[1,2],['x',1,1]):
   c=self.catalog()[0];c['dimensions_m']=d;r=plan_completion(self.fixture(),[c]);self.assertFalse(r['added_entities'])
 def test_compact(self):
  m={'floor_plan':{'rooms':[{'room_id':'k','room_type':'kitchen','bounds_m':[0,0,1,1]}]},'entities':[]};self.assertFalse(plan_completion(m,self.catalog())['added_entities'])
 def test_rotations(self):
  import copy
  m=self.fixture()
  for _ in range(4):
   r=plan_completion(m,self.catalog());self.assertTrue(r['added_entities'])
   fp=m['floor_plan']
   for room in fp['rooms']:
    x,y,X,Y=room['bounds_m'];room['bounds_m']=[-Y,x,-y,X]
   for e in m['entities']:
    if 'world_bbox_m' not in e:continue
    b=e['world_bbox_m'];e['world_bbox_m']=[[-b[1][1],b[0][0],b[0][2]],[-b[0][1],b[1][0],b[1][2]]];x,y=e['center_xy_m'];e['center_xy_m']=[-y,x];x,y=e.get('world_front_vector_xy',[0,1]);e['world_front_vector_xy']=[-y,x];e['yaw_deg']=(e.get('yaw_deg',0)+90)%360
   for o in fp.get('windows',[])+fp.get('topology_adjacencies',[]):
    horizontal=o['wall_orientation']=='H';o['wall_orientation']='V' if horizontal else 'H'
    if horizontal:o['wall_line_m']=-o['wall_line_m']
    else:
     for key in ('window_interval_m','door_interval_m','open_interval_m','overlap_interval_m'):
      if key in o:a,b=o[key];o[key]=[-b,-a]
 def test_window_and_door_clear(self):
  from kitchen_completion_layout import overlap
  m=self.fixture();r=plan_completion(m,self.catalog())
  for o in m['floor_plan']['windows']+m['floor_plan']['topology_adjacencies']:
   if o.get('room_id','kitchen')!='kitchen' or ('room_ids' in o and 'kitchen' not in o['room_ids']):continue
   interval=o.get('window_interval_m') or o.get('open_interval_m') or o.get('door_interval_m')
   if not interval:continue
   a=1 if o['wall_orientation']=='H' else 0;t=1-a;access='window_interval_m' not in o;b=[[0,0,o.get('sill_height_m',0)],[0,0,o.get('head_height_m',2.4)]];b[0][t],b[1][t]=interval;b[0][a]=o['wall_line_m']-(.9 if access else .105);b[1][a]=o['wall_line_m']+(.9 if access else .105)
   for e in r['added_entities']:self.assertFalse(overlap(e['world_bbox_m'],b))
 def test_installation_contradiction(self):
  c=self.catalog()[0];c['reviewed_installation']='wall';self.assertFalse(plan_completion(self.fixture(),[c])['added_entities'])
 def test_none_dimensions_and_nan_gap(self):
  for key,value in [('dimensions_m',None),('mounting_gap_m',float('nan'))]:
   c=self.catalog()[2];c[key]=value;self.assertFalse(plan_completion(self.fixture(),[c])['added_entities'])
 def test_upper_support_provenance(self):
  r=plan_completion(self.fixture(),self.catalog())
  for e in r['added_entities']:
   if e['category']=='upper_cabinet':self.assertIn('supporting_run_id',e)
 def test_covering_window_omitted(self):
  m=self.fixture();m['floor_plan']['windows'].append(dict(room_id='kitchen',wall_orientation='H',wall_line_m=0,window_interval_m=[7.93,10.98],sill_height_m=1.2,head_height_m=3))
  r=plan_completion(m,self.catalog());self.assertFalse(any(e['category']=='range_hood' for e in r['added_entities']))
 def test_explicit_door_blocks_hood(self):
  m=self.fixture();m['floor_plan']['doors']=[dict(room_ids=['kitchen'],wall_orientation='H',wall_line_m=0,door_interval_m=[7.93,10.98],head_height_m=3)]
  self.assertFalse(any(e['category']=='range_hood' for e in plan_completion(m,self.catalog())['added_entities']))
 def test_upper_containment_and_cap(self):
  r=plan_completion(self.fixture(),self.catalog());runs={}
  for e in r['added_entities']:
   if e['category']=='upper_cabinet':runs[e['supporting_run_id']]=runs.get(e['supporting_run_id'],0)+1
  self.assertTrue(all(n<=2 for n in runs.values()))
 def test_huge_count_runtime_bounded(self):
  import time
  start=time.monotonic();r=plan_completion(self.fixture(),self.catalog(),{'max_floor_modules':10**12,'max_seconds':.02});self.assertLess(time.monotonic()-start,.5)
 def test_original_operating_strips(self):
  from kitchen_completion_layout import overlap
  import copy
  r=plan_completion(self.fixture(),self.catalog())
  for anchor in r['existing_entities']:
   if anchor['category'] not in ('refrigerator','cooktop','kitchen_counter','kitchen_sink'):continue
   b=copy.deepcopy(anchor['world_bbox_m']);f=anchor['world_front_vector_xy'];a=0 if abs(f[0])>.5 else 1;b[0][2]=0;b[1][2]=1.2
   if f[a]>0:b[0][a]=b[1][a];b[1][a]+=.9
   else:b[1][a]=b[0][a];b[0][a]-=.9
   for e in r['added_entities']:self.assertFalse(overlap(e['world_bbox_m'],b))
 def test_paired_upper_row(self):
  r=plan_completion(self.fixture(),self.catalog());groups={}
  for e in r['added_entities']:
   if e['category']=='upper_cabinet':groups.setdefault(e['supporting_run_id'],[]).append(e)
  for es in groups.values():
   if len(es)==2:
    a=0 if abs(es[0]['world_front_vector_xy'][0])>.5 else 1;t=1-a;es.sort(key=lambda e:e['world_bbox_m'][0][t]);self.assertAlmostEqual(es[1]['world_bbox_m'][0][t]-es[0]['world_bbox_m'][1][t],.003,places=5)
 def test_door_access_measured_from_inner_face(self):
  from unittest.mock import patch
  import kitchen_completion_layout as planner
  m=self.fixture();m['floor_plan']['doors']=[dict(room_ids=['kitchen'],wall_orientation='H',wall_line_m=0,door_interval_m=[8,9],head_height_m=2.4)]
  seen=[];real=planner.overlap
  def capture(a,b):
   if b[0][0]==8 and b[1][0]==9 and b[1][2]==2.4:seen.append(b)
   return real(a,b)
  with patch.object(planner,'overlap',capture):planner.plan_completion(m,self.catalog())
  self.assertTrue(seen);self.assertAlmostEqual(seen[0][1][1],1.0)
 def small_valid_scene(self,width):
  return {'floor_plan':{'wall_thickness_m':.2,'wall_height_m':2.6,'rooms':[{'room_id':'small','room_type':'kitchen','bounds_m':[0,0,width,1.95]}]},'entities':[{'entity_id':'counter','room_id':'small','category':'kitchen_counter','asset_id':'source_counter','world_bbox_m':[[.105,.105,0],[.705,.705,.9]],'center_xy_m':[.405,.405],'yaw_deg':180,'world_front_vector_xy':[0,1],'dimensions_m':[.6,.6,.9],'base_z_m':0}]}
 def test_valid_narrow_kitchen_omits_floor_extensions(self):
  import copy
  m=self.small_valid_scene(.95);before=copy.deepcopy(m);r=plan_completion(m,self.catalog(),{'max_layouts':2})
  self.assertEqual(m,before);self.assertEqual(r['existing_entities'],m['entities']);self.assertEqual(r['metrics']['new_function_counts']['kitchen_counter'],0);self.assertLessEqual(r['alternatives_evaluated'],2)
  b=m['entities'][0]['world_bbox_m'];self.assertGreaterEqual(b[0][0],.1);self.assertLessEqual(b[1][0],.85);self.assertLessEqual(b[1][1]+.9,1.85)
 def test_valid_small_kitchen_reduces_optional_modules(self):
  from kitchen_completion_layout import overlap
  m=self.small_valid_scene(1.4);r=plan_completion(m,self.catalog(),{'max_layouts':2,'max_floor_modules':1})
  floor=[e for e in r['added_entities'] if e['category']=='kitchen_counter'];self.assertEqual(len(floor),1);self.assertLessEqual(r['alternatives_evaluated'],2)
  for e in floor:
   b=e['world_bbox_m'];self.assertGreaterEqual(b[0][0],.105-1e-8);self.assertLessEqual(b[1][0],1.295+1e-8);self.assertLessEqual(b[1][1]+.9,1.845+1e-8);self.assertFalse(overlap(b,m['entities'][0]['world_bbox_m']))
