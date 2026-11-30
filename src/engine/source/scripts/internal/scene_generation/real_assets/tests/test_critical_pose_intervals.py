"""Critical intervals derive from native access and assigned geometry."""
import copy,math
from pathlib import Path
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import joint_layout as joint
from repair_constraints import RepairConstraints

class CriticalPoseIntervalsTests(unittest.TestCase):
 def fixture(self,turn=0,scale=1.,offset=(0.,0.)):
  # Define a narrow wardrobe interval from its actual access depth and an
  # assigned body's lower edge, then rotate/translate the whole scene.
  angle=math.radians(turn);co,si=math.cos(angle),math.sin(angle)
  def point(p):return [offset[0]+co*p[0]-si*p[1],offset[1]+si*p[0]+co*p[1]]
  corners=[point([x,y]) for x in (0,5*scale) for y in (0,5*scale)]
  limits=[min(p[i] for p in corners) for i in (0,1)]+[max(p[i] for p in corners) for i in (0,1)]
  room=dict(room_id='r',bounds_m=limits)
  plan=dict(rooms=[room],wall_thickness_m=.2*scale,wall_height_m=4.,doors=[],windows=[])
  inset=.1*scale+.005;half=.295*scale;depth=.6*scale
  lower=inset+half+depth
  edge=lower+half+.002*scale
  obstacle=dict(entity_id='anchor',room_id='r',role='bed',center_xy_m=point([2.5*scale,edge+.5*scale]),
    dimensions_m=[4.*scale,1.*scale,.5],yaw_deg=turn,base_z_m=0.)
  entity=dict(entity_id='wardrobe',room_id='r',role='wardrobe',center_xy_m=point([2.5*scale,1.4*scale]),
    dimensions_m=[1.8*scale,.59*scale,2.],yaw_deg=turn,contract_yaw_deg=180+turn,base_z_m=0.,
    layout_relation='front_clearance_m='+str(depth))
  candidate=dict(asset_id='native',dimensions_m=entity['dimensions_m'],canonical_front_axis='-Y')
  req=dict(search=dict(grid_step_m=.4,critical_boundary_poses=True),support_region_policy='legacy_vertex',floor_cover_policy='legacy',furniture=[dict(entity_id='wardrobe')])
  return entity,candidate,room,plan,{'anchor':obstacle},req,lower
 def test_access_room_and_body_interval_interior_survives_rotation_translation_and_size(self):
  for turn in (0,90,180,270):
   for scale in (.7,1.3):
    with self.subTest(turn=turn,scale=scale):
     e,c,r,p,a,q,lower=self.fixture(turn,scale,(7.,-4.))
     poses=joint.positions(e,c,r,p,a,q)
     legal=[v for v in poses if not joint.placement_errors(v,a,p,[])]
     self.assertTrue(legal)
     # A robust interval interior must exist, beyond the two contact events.
     angle=math.radians(turn);co,si=math.cos(angle),math.sin(angle)
     ys=[-si*(v['center_xy_m'][0]-7.)+co*(v['center_xy_m'][1]+4.) for v in legal if v['yaw_deg']==turn]
     self.assertTrue(any(lower+1e-7<y<lower+.002*scale-1e-7 for y in ys))
     self.assertLess(len(poses),5000)
 def test_disabled_critical_flag_preserves_legacy_grid_and_misses_narrow_interval(self):
  e,c,r,p,a,q,_=self.fixture()
  q['search']['critical_boundary_poses']=False
  poses=joint.positions(e,c,r,p,a,q)
  self.assertFalse(any(v['yaw_deg']==0 and v['center_xy_m'][1]<2.5 and not joint.placement_errors(v,a,p,[]) for v in poses))
  self.assertEqual(len(poses),566)
 def test_no_geometry_events_does_not_uniformly_refine_the_declared_grid(self):
  e,c,r,p,a,q,_=self.fixture()
  e['role']='cabinet';e.pop('layout_relation')
  critical=joint.positions(e,c,r,p,{},q)
  q['search']['critical_boundary_poses']=False
  legacy=joint.positions(e,c,r,p,{},q)
  self.assertEqual([(v['center_xy_m'],v['yaw_deg']) for v in critical],[(v['center_xy_m'],v['yaw_deg']) for v in legacy])
 def test_fixed_pose_remains_singleton_even_when_critical_events_exist(self):
  e,c,r,p,a,q,lower=self.fixture()
  frozen=dict(e,asset_id='native',center_xy_m=[2.5,lower+.001],yaw_deg=0.)
  q['search_constraints']=dict(schema='rhg.search-constraints.v1',fixed_entities=[frozen])
  constraint=RepairConstraints(q)
  poses=joint.positions(e,c,r,p,a,q,constraint)
  self.assertEqual(len(poses),1)
  self.assertEqual(poses[0]['center_xy_m'],frozen['center_xy_m'])
  self.assertEqual(constraint.assignment_errors({'wardrobe':poses[0]}),[])
  blocked=dict(a['anchor'],entity_id='block',center_xy_m=frozen['center_xy_m'])
  self.assertIn('furniture_collision',[x['reason'] for x in joint.placement_errors(poses[0],dict(a,block=blocked),p,[])])
 def test_assigned_access_boundary_is_an_event_for_an_entity_without_own_access(self):
  e,c,r,p,a,q,lower=self.fixture()
  e['role']='cabinet';e.pop('layout_relation')
  # Existing access spans almost the entire room; only a sliver beside the
  # inner south wall can contain the new native body.
  anchor=a['anchor'];anchor['_access']=[.105,.105+.59+.002,4.895,4.895]
  poses=joint.positions(e,c,r,p,a,q)
  self.assertTrue(any(not joint.placement_errors(v,a,p,[]) for v in poses))
if __name__=='__main__':unittest.main()
