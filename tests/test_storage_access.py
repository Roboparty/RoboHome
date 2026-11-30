import hashlib
import json
import tempfile
import unittest
from pathlib import Path
import sys
sys.path.insert(0,str((Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'))
from storage_access import attach, corner_exception

class StorageAccessTests(unittest.TestCase):
    def fixture(self):
        candidate=dict(asset_id='source:wardrobe',asset_sha256='s',runtime_sha256='r',canonical_transform=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1],canonical_front_axis='-Y')
        joint=dict(joint_path='/door/joint',body0=['/frame'],body1=['/door'],type='PhysicsPrismaticJoint',enabled=True,axis='X',world_motion_axis=[1,0,0],lower_limit_m=0,upper_limit_m=.5)
        obs=dict(schema='rhg.usd-storage-mechanism.v1',asset_id=candidate['asset_id'],source_sha256='s',runtime_sha256='r',canonical_transform=candidate['canonical_transform'],front_axis='-Y',canonical_bounds_xyz_m=[[-1,-.3,0],[1,.3,2]],sliding_doors=[joint],drawers=[],other_movable_joints=[],complete_observation=True)
        return candidate,obs
    def certify(self,candidate,obs):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'obs.json';p.write_text(json.dumps(obs));digest=hashlib.sha256(p.read_bytes()).hexdigest()
            return attach(candidate,dict(source_functional_layout=dict(storage_access=dict(mechanism='sliding',source_joint_observation=dict(uri=str(p),sha256=digest)))))
    def test_source_identity_and_unknown_mechanisms_fail_closed(self):
        c,o=self.fixture();self.assertIn('storage_access_certificate',self.certify(c,o))
        o['source_sha256']='other'
        with self.assertRaises(ValueError):self.certify(c,o)
        c,o=self.fixture();o['other_movable_joints']=[{'type':'unknown'}]
        with self.assertRaises(ValueError):self.certify(c,o)
    def test_nonidentity_canonical_transform_is_explicitly_unsupported(self):
        c,o=self.fixture()
        c['canonical_transform'][12]=1
        o['canonical_transform']=c['canonical_transform']
        with self.assertRaisesRegex(ValueError,'identity canonical transform'):
            self.certify(c,o)

    def test_observation_hash_and_nonparallel_rail_are_rejected(self):
        c,o=self.fixture()
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'obs.json';p.write_text(json.dumps(o))
            with self.assertRaises(ValueError):
                attach(c,dict(functional_layout=dict(storage_access=dict(mechanism='sliding',observation_uri=str(p),observation_sha256='wrong'))))
        o['sliding_doors'][0]['world_motion_axis']=[0,1,0]
        with self.assertRaises(ValueError):self.certify(c,o)

    def poses(self):
        c,o=self.fixture();w=self.certify(c,o)
        w.update(entity_id='wardrobe',role='wardrobe',room_id='r',center_xy_m=[1,3.7],dimensions_m=[2,.6,2],yaw_deg=0,_inner=[0,0,4,4])
        n=dict(entity_id='night',category='nightstand',role='side_table',room_id='r',center_xy_m=[.25,3.05],dimensions_m=[.5,.5,.5],yaw_deg=0)
        b=dict(entity_id='bed',role='bed',room_id='r',canonical_front_axis='+X',yaw_deg=0)
        return w,n,{'bed':b}
    def bounds(self,p):
        x,y=p['center_xy_m'];a,b,_=p['dimensions_m'];return [x-a/2,y-b/2,x+a/2,y+b/2]
    def front(self,p):
        import math
        ang=math.radians(p.get('yaw_deg',0)+{'-Y':-90,'+X':0}[p['canonical_front_axis']]);return [math.cos(ang),math.sin(ang)]
    def test_only_clear_bedside_corner_with_usable_width_is_exempt(self):
        w,n,a=self.poses();self.assertTrue(corner_exception(w,n,a,self.bounds,self.front))
        n['dimensions_m'][0]=1.5;n['center_xy_m'][0]=.75
        self.assertFalse(corner_exception(w,n,a,self.bounds,self.front))
    def test_other_furniture_wrong_wall_and_high_drawers_are_not_over_exempt(self):
        w,n,a=self.poses();n['category']='desk'
        self.assertFalse(corner_exception(w,n,a,self.bounds,self.front))
        w,n,a=self.poses();n['center_xy_m'][0]+=.04
        self.assertFalse(corner_exception(w,n,a,self.bounds,self.front))
        w,n,a=self.poses();w['storage_access_certificate']['drawer_swept_bounds_xyz_m']=[[[-1,-1,1],[-.5,-.3,1.5]]]
        self.assertTrue(corner_exception(w,n,a,self.bounds,self.front))
        w['yaw_deg']=90
        self.assertFalse(corner_exception(w,n,a,self.bounds,self.front))

    def test_drawer_source_origin_is_recentered_before_pose_rotation(self):
        w,n,a=self.poses()
        cert=w['storage_access_certificate']
        cert['canonical_bounds_xyz_m']=[[9,19.7,3],[11,20.3,5]]
        cert['drawer_swept_bounds_xyz_m']=[[[9,19,3],[9.5,19.7,3.6]]]
        self.assertFalse(corner_exception(w,n,a,self.bounds,self.front))
        w['base_z_m']=2
        self.assertTrue(corner_exception(w,n,a,self.bounds,self.front))

    def test_drawer_sweep_collision_and_mirror(self):
        w,n,a=self.poses();w['storage_access_certificate']['drawer_swept_bounds_xyz_m']=[[[-1,-1,0],[-.5,-.3,.6]]]
        self.assertFalse(corner_exception(w,n,a,self.bounds,self.front))
        w,n,a=self.poses();w['center_xy_m']=[3, .3];w['yaw_deg']=180;n['center_xy_m']=[3.75,.95];a['bed']['yaw_deg']=180
        self.assertTrue(corner_exception(w,n,a,self.bounds,self.front))
        w['storage_access_certificate']['drawer_swept_bounds_xyz_m']=[[[-1,-1,0],[-.5,-.3,.6]]]
        self.assertFalse(corner_exception(w,n,a,self.bounds,self.front))
