"""Native coal triangle collision screening against the frozen household meshes."""
import numpy as np


class ArmClearance:
    def __init__(self,robot,urdf,payload,side='left'):
        import coal
        import pinocchio as pin
        self.coal,self.pin,self.robot=coal,pin,robot
        self.model=robot.pinocchio_wrapper.model
        self.geometry=pin.buildGeomFromUrdf(self.model,str(urdf),pin.GeometryType.COLLISION,
                                          package_dirs=[str(urdf.parent)])
        self.data=pin.GeometryData(self.geometry)
        self.indices=[i for i,g in enumerate(self.geometry.geometryObjects)
                      if self.model.frames[g.parentFrame].name.startswith(side+'_') and any(
                          term in self.model.frames[g.parentFrame].name for term in ('shoulder','elbow','wrist','hand'))]
        self.distal_indices=[i for i in self.indices if any(term in self.model.frames[
            self.geometry.geometryObjects[i].parentFrame].name for term in ('elbow','wrist','hand'))]
        opposite='right_' if side=='left' else 'left_'
        self.body_indices=[i for i,g in enumerate(self.geometry.geometryObjects)
            if any(term in self.model.frames[g.parentFrame].name for term in ('torso','head','pelvis','logo','hip','knee','ankle'))
            or (self.model.frames[g.parentFrame].name.startswith(opposite) and any(term in
                self.model.frames[g.parentFrame].name for term in ('shoulder','elbow','wrist','hand')))]
        self.meshes=[]
        for mesh in payload['meshes']:
            points=np.asarray(mesh['vertices'])
            self.meshes.append(dict(source=mesh,low=points.min(axis=0),high=points.max(axis=0),bvh=None))

    def screen(self,q,root,margin=.008):
        self.robot.cache_forward_kinematics(q,auto_clip=False)
        self.pin.updateGeometryPlacements(self.model,self.robot.pinocchio_wrapper.data,self.geometry,self.data)
        self_minimum=.1;self_pair=None
        body_bounds={}
        for index in set(self.distal_indices+self.body_indices):
            geometry=self.geometry.geometryObjects[index].geometry;geometry.computeLocalAABB()
            bounds=geometry.aabb_local;pose=self.data.oMg[index]
            corners=np.asarray([[x,y,z] for x in (bounds.min_[0],bounds.max_[0])
                for y in (bounds.min_[1],bounds.max_[1]) for z in (bounds.min_[2],bounds.max_[2])])
            points=corners@pose.rotation.T+pose.translation
            body_bounds[index]=(points.min(axis=0),points.max(axis=0))
        for i in self.distal_indices:
            first=self.geometry.geometryObjects[i];a=self.data.oMg[i]
            for j in self.body_indices:
                second=self.geometry.geometryObjects[j];b=self.data.oMg[j]
                low,high=body_bounds[i];other_low,other_high=body_bounds[j]
                if np.linalg.norm(np.maximum(np.maximum(other_low-high,low-other_high),0.))>self_minimum: continue
                gap=self.coal.distance(first.geometry,self.coal.Transform3s(a.rotation,a.translation),
                    second.geometry,self.coal.Transform3s(b.rotation,b.translation),
                    self.coal.DistanceRequest(),self.coal.DistanceResult())
                if not np.isfinite(gap): raise ValueError('Nonfinite native self geometry distance')
                if gap<self_minimum:
                    self_minimum=float(gap);self_pair=[first.name,second.name]
        self_clear=dict(passed=self_minimum>=margin,minimum_distance_m=self_minimum,pair=self_pair,
            scope='selected_distal_arm_vs_nonadjacent_torso_head_pelvis_legs_opposite_arm')
        if not self_clear['passed']:
            return dict(passed=False,minimum_distance_m=self_minimum,closest={'self_geometry_pair':self_pair},self_clearance=self_clear)
        minimum=.1;closest=None
        for index in self.indices:
            geometry=self.geometry.geometryObjects[index]
            placement=root@self.data.oMg[index].homogeneous
            geometry.geometry.computeLocalAABB()
            bounds=geometry.geometry.aabb_local
            corners=np.array([[x,y,z] for x in (bounds.min_[0],bounds.max_[0])
                             for y in (bounds.min_[1],bounds.max_[1]) for z in (bounds.min_[2],bounds.max_[2])])
            world=corners@placement[:3,:3].T+placement[:3,3]
            low,high=world.min(axis=0),world.max(axis=0)
            transform=self.coal.Transform3s(placement[:3,:3],placement[:3,3])
            for mesh in self.meshes:
                lower=float(np.linalg.norm(np.maximum(np.maximum(mesh['low']-high,low-mesh['high']),0.)))
                if lower>minimum: continue
                if mesh['bvh'] is None:
                    source=mesh['source'];bvh=self.coal.BVHModelOBBRSS()
                    points=self.coal.StdVec_Vec3s();triangles=self.coal.StdVec_Triangle()
                    for v in source['vertices']: points.append(np.asarray(v,dtype=float))
                    for t in source['triangles']: triangles.append(self.coal.Triangle(*t))
                    bvh.beginModel(len(triangles),len(points));bvh.addSubModel(points,triangles);bvh.endModel()
                    mesh['bvh']=bvh
                distance=self.coal.distance(geometry.geometry,transform,mesh['bvh'],self.coal.Transform3s(),
                                            self.coal.DistanceRequest(),self.coal.DistanceResult())
                if not np.isfinite(distance): raise ValueError('Nonfinite native scene geometry distance')
                if distance<minimum:
                    minimum=float(distance);closest=dict(body=self.model.frames[geometry.parentFrame].name,
                        mesh=mesh['source']['name'],entity_id=mesh['source']['entity_id'])
                if distance<margin: return dict(passed=False,minimum_distance_m=minimum,closest=closest,self_clearance=self_clear)
        return dict(passed=True,minimum_distance_m=minimum,closest=closest,self_clearance=self_clear)
