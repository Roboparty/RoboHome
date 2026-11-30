import unittest
import kitchen_relations as k
class KitchenTest(unittest.TestCase):
 def test_validation(self):
  self.assertEqual(k.validate_config({})['prep_target_m'],.8)
  with self.assertRaises(ValueError):k.validate_config({'max_seed_points_per_yaw':17})
 def test_off(self):
  self.assertFalse(k.active({'rooms':[{'room_id':'r','room_type':'bedroom'}]},'r',{}))
 def test_prep_and_props(self):
  plan={'rooms':[{'room_id':'r','room_type':'kitchen'}]}
  def row(id,role,b,**kw):return dict(entity_id=id,role=role,room_id='r',b=b,dimensions_m=[1,1,.9],**kw)
  counter=row('c','kitchen_counter',[0,0,2,.6]);sink=row('s','kitchen_sink',[1.5,0,1.9,.6],supported_by_entity_id='c')
  stove=row('o','stove',[-.6,0,0,.6],floor_range_counter_id='c')
  def measure(rows):return k.evaluate(rows,'r',plan,[-1,-1,4,4],lambda p:p['b'],lambda p:[0,1],{})['measurements'][0]['value']
  self.assertAlmostEqual(measure([counter,sink,stove]),1.5)
  stove['b']=[2,0,2.6,.6]
  self.assertAlmostEqual(measure([counter,sink,stove]),.1)
  stove['b']=[-.6,0,0,.6]
  prop=row('p','prop',[.7,0,.9,.6],supported_by_entity_id='c')
  self.assertAlmostEqual(measure([counter,sink,stove,prop]),.7)
  stove.pop('floor_range_counter_id')
  self.assertIsNone(measure([counter,sink,stove]))
 def test_semantic_alias(self):
  self.assertEqual(k.semantic({'role':'cabinet','binding_semantic_key':'kitchen_counter'}),'counter')
 def test_counter_seeds(self):
  p=dict(entity_id='c',room_id='r',role='cabinet',category='kitchen_counter',center_xy_m=[0,0])
  q=k.points(p,{},[0,0,4,4],lambda p:[p['center_xy_m'][0]-.75,p['center_xy_m'][1]-.3,p['center_xy_m'][0]+.75,p['center_xy_m'][1]+.3],lambda p:[0,1],{'rooms':[{'room_id':'r','room_type':'kitchen'}]}, {})
  self.assertIn([1.4,.3],q)
  self.assertLessEqual(len(q),16)
 def test_four_rotations_gap_height_and_disabled(self):
  plan={'rooms':[{'room_id':'r','room_type':'kitchen'}]}
  rows=[dict(entity_id='c',role='cabinet',category='kitchen_counter',b=[0,0,2,.6]),dict(entity_id='s',role='kitchen_sink',b=[1.5,0,1.9,.6],supported_by_entity_id='c'),dict(entity_id='o',role='stove',b=[-.6,0,0,.6],floor_range_counter_id='c')]
  for p in rows:p.update(room_id='r',dimensions_m=[1,1,.9])
  front=[0,1]
  def report(cfg={}):return k.evaluate(rows,'r',plan,[-5,-5,5,5],lambda p:p['b'],lambda p:front,cfg)
  for rotation in range(4):
   self.assertAlmostEqual(report()['measurements'][0]['value'],1.5)
   for p in rows:
    x0,y0,x1,y1=p['b'];p['b']=[-y1,x0,-y0,x1]
   front=[-front[1],front[0]]
  rows[-1]['b']=[-.8,0,-.2,.6]
  self.assertIsNone(report()['measurements'][0]['value'])
  rows[-1]['b']=[-.6,0,0,.6];rows[-1]['dimensions_m'][2]=1.2
  self.assertIsNone(report()['measurements'][0]['value'])
  self.assertEqual(report({'enabled':False})['terms'],{})
 def test_parent_assembly_order(self):
  plan={'rooms':[{'room_id':'r','room_type':'kitchen'}]}
  p=dict(role='cabinet',category='kitchen_counter',room_id='r',b=[.1,0,1.6,.6])
  bounds=lambda p:p['b'];front=lambda p:[0,1]
  bad=k.parent_assembly_loss(p,[0,0,4,4],bounds,front,plan,{})
  p['b']=[.65,0,2.15,.6]
  self.assertLess(k.parent_assembly_loss(p,[0,0,4,4],bounds,front,plan,{}),bad)
 def test_unknown_front_cost_and_audit_keys(self):
  p=dict(entity_id='c',role='cabinet',category='kitchen_counter',room_id='r',b=[0,0,2,.6],dimensions_m=[2,.6,.9])
  result=k.evaluate([p],'r',{'rooms':[{'room_id':'r','room_type':'kitchen'}]},[-1,-1,4,4],lambda p:p['b'],lambda p:[.707,.707],{})
  self.assertGreater(result['terms']['kitchen_aisle'],0)
  self.assertTrue(set(result['unknown_terms'])<=set(result['terms']))
  self.assertTrue(any(m['value'] is None and m['status']=='unknown' for m in result['measurements']))
  self.assertEqual(set(result['missing_functions']),{'sink','stove','fridge'})
  self.assertEqual(result['optional_installation_status']['hood'],'not_installed')
 def test_only_countertop_height_props_block_prep(self):
  rows=[dict(entity_id='c',role='kitchen_counter',b=[0,0,2,.6]),dict(entity_id='s',role='kitchen_sink',b=[1.5,0,1.9,.6],supported_by_entity_id='c'),dict(entity_id='o',role='stove',b=[-.6,0,0,.6],floor_range_counter_id='c'),dict(entity_id='p',role='cabinet',b=[.7,0,.9,.6],supported_by_entity_id='c',base_z_m=1.5)]
  for p in rows:p.update(room_id='r',dimensions_m=[1,1,.9])
  def prep():return k.evaluate(rows,'r',{'rooms':[{'room_id':'r','room_type':'kitchen'}]},[-1,-1,4,4],lambda p:p['b'],lambda p:[0,1],{})['measurements'][0]['value']
  self.assertAlmostEqual(prep(),1.5)
  rows[-1].update(base_z_m=.9,dimensions_m=[.2,.6,.3])
  self.assertAlmostEqual(prep(),.7)
  rows[-1].pop('dimensions_m')
  self.assertIsNone(prep())
 def test_window_must_be_on_back_wall(self):
  sink=dict(entity_id='s',room_id='r',role='kitchen_sink',b=[1,0,1.5,.6])
  plan=dict(rooms=[dict(room_id='r',room_type='kitchen')],windows=[dict(room_id='r',wall_orientation='H',wall_line_m=4,window_interval_m=[1,2])])
  def report():return k.evaluate([sink],'r',plan,[0,0,4,4],lambda p:p['b'],lambda p:[0,1],{})
  distant=report();self.assertEqual(distant['terms']['kitchen_window'],1.)
  plan['windows'][0]['wall_line_m']=0
  self.assertEqual(report()['terms']['kitchen_window'],0.)
