"""Conservative authored robot hull checks at measured native body poses."""
import hashlib
import numpy as np

MANIPULATION_PHASES=frozenset({'raise_hand','orient_hand','pregrasp','align_branch','descend','close',
    'lift','lift_hold','retract','carry_settle','carry','lower_body','place_above','place_lower',
    'release','retreat','place_hold'})


def selected_pairs(names,side):
    if side not in {'left','right'}: raise ValueError('Invalid selected arm')
    other='right' if side=='left' else 'left'
    moving=[i for i,n in enumerate(names) if n.startswith(side+'_') and
            any(part in n for part in ('elbow','wrist','hand'))]
    bodies=[i for i,n in enumerate(names) if any(part in n for part in
            ('torso','head','pelvis','logo','hip','knee','ankle')) or
            (n.startswith(other+'_') and any(part in n for part in ('shoulder','elbow','wrist','hand')))]
    pairs=[(i,j) for i in moving for j in bodies if i!=j]
    prefix=side+'_hand_'
    for i,name in enumerate(names):
        if not name.startswith(prefix+'thumb_'):continue
        for j,other_name in enumerate(names):
            opposing=other_name.startswith((prefix+'index_',prefix+'middle_'))
            palm=other_name==prefix+'palm_link' and name!=prefix+'thumb_0_link'
            separated_thumb=name==prefix+'thumb_2_link' and other_name==prefix+'thumb_0_link'
            if opposing or palm or separated_thumb:pairs.append((i,j))
    return pairs


def body_matrices(positions,quaternions,count,normalize=True):
    positions=np.asarray(positions,dtype=float);quaternions=np.asarray(quaternions,dtype=float)
    if (positions.shape!=(count,3) or quaternions.shape!=(count,4)
            or not np.isfinite(positions).all() or not np.isfinite(quaternions).all()
            or not np.allclose(np.linalg.norm(quaternions,axis=1),1.,atol=1e-5,rtol=0)):
        raise ValueError('Invalid measured body pose inventory')
    if normalize: quaternions=quaternions/np.linalg.norm(quaternions,axis=1)[:,None]
    result=[]
    for xyz,(x,y,z,w) in zip(positions,quaternions):
        matrix=np.eye(4);matrix[:3,3]=xyz
        matrix[:3,:3]=[[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],
            [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],
            [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]]
        result.append(matrix)
    return result


class SelfGeometry:
    def __init__(self,usd,body_names,side,normalize_quaternions=True):
        import coal
        from pxr import Usd,UsdGeom,UsdPhysics
        self.coal=coal;self.body_names=list(body_names);self.shapes=[]
        self.normalize_quaternions=normalize_quaternions
        stage=Usd.Stage.Open(str(usd));cache=UsdGeom.XformCache()
        if stage is None: raise ValueError('Missing robot collision USD')
        for prim in stage.Traverse():
            if not prim.HasAPI(UsdPhysics.CollisionAPI) or not UsdPhysics.CollisionAPI(prim).GetCollisionEnabledAttr().Get():
                continue
            body=prim
            while body and not body.HasAPI(UsdPhysics.RigidBodyAPI): body=body.GetParent()
            name=body.GetName()
            if name not in self.body_names: raise ValueError('Missing measured collision body: '+name)
            transform=np.asarray(cache.ComputeRelativeTransform(prim,body)[0]).T
            scale=np.linalg.norm(transform[:3,:3],axis=0)
            if not np.isfinite(transform).all() or np.any(scale<=0): raise ValueError('Invalid collider transform')
            rotation=transform[:3,:3]/scale
            local=transform.copy();local[:3,:3]=rotation
            if prim.IsA(UsdGeom.Mesh):
                if UsdPhysics.MeshCollisionAPI(prim).GetApproximationAttr().Get()!='convexHull':
                    raise ValueError('Unsupported robot mesh approximation')
                points=np.unique(np.asarray(UsdGeom.Mesh(prim).GetPointsAttr().Get(),dtype=float),axis=0)
                points=points@transform[:3,:3].T+transform[:3,3]
                vertices=coal.StdVec_Vec3s()
                for point in points: vertices.append(point)
                shape=coal.ConvexBase.convexHull(vertices,True,'Qt');local=np.eye(4)
            elif prim.IsA(UsdGeom.Cube):
                shape=coal.Box(*(float(UsdGeom.Cube(prim).GetSizeAttr().Get())*scale))
            elif prim.IsA(UsdGeom.Sphere) or prim.IsA(UsdGeom.Capsule):
                if not np.allclose(scale,scale[0],atol=1e-6): raise ValueError('Nonuniform round collider')
                if prim.IsA(UsdGeom.Sphere):
                    shape=coal.Sphere(float(UsdGeom.Sphere(prim).GetRadiusAttr().Get())*scale[0])
                else:
                    capsule=UsdGeom.Capsule(prim)
                    shape=coal.Capsule(float(capsule.GetRadiusAttr().Get())*scale[0],float(capsule.GetHeightAttr().Get())*scale[0])
                    adjustments={'X':np.array([[0,0,1],[0,1,0],[-1,0,0]]),
                        'Y':np.array([[1,0,0],[0,0,1],[0,-1,0]]),'Z':np.eye(3)}
                    local[:3,:3]=rotation@adjustments[str(capsule.GetAxisAttr().Get())]
            else: raise ValueError('Unsupported robot collider: '+str(prim.GetPath()))
            shape.computeLocalAABB();box=shape.aabb_local
            corners=np.asarray([[x,y,z] for x in (box.min_[0],box.max_[0])
                for y in (box.min_[1],box.max_[1]) for z in (box.min_[2],box.max_[2])])
            self.shapes.append(dict(name=name,index=self.body_names.index(name),shape=shape,
                local=local,corners=corners,path=str(prim.GetPath())))
        self.pairs=selected_pairs([s['name'] for s in self.shapes],side)
        if not self.pairs: raise ValueError('Empty self geometry pair inventory')
        self.protocol=dict(robot_usd_sha256=hashlib.sha256(usd.read_bytes()).hexdigest(),
            geometry='authored_full_convex_hulls_and_primitives_at_measured_body_poses',
            scope='selected_distal_arm_vs_nonadjacent_body_and_thumb_vs_palm_opposing_fingers' ,
            collision_shape_paths=[s['path'] for s in self.shapes],pair_indices=self.pairs,
            minimum_allowed_distance_m=0.,distance_search_horizon_m=.1,
            native_self_collisions_unchanged=True)
        if normalize_quaternions:
            self.protocol['body_quaternion_policy']='normalize_valid_near_unit_xyzw'

    def screen(self,positions,quaternions):
        body=body_matrices(positions,quaternions,len(self.body_names),getattr(self,'normalize_quaternions',True))
        poses=[body[s['index']]@s['local'] for s in self.shapes];bounds=[]
        for shape,pose in zip(self.shapes,poses):
            points=shape['corners']@pose[:3,:3].T+pose[:3,3]
            bounds.append((points.min(axis=0),points.max(axis=0)))
        minimum=.1;pair=None;coal=self.coal
        for i,j in self.pairs:
            low,high=bounds[i];other_low,other_high=bounds[j]
            if np.linalg.norm(np.maximum(np.maximum(other_low-high,low-other_high),0))>max(0.,minimum): continue
            a,b=poses[i],poses[j]
            distance=float(coal.distance(self.shapes[i]['shape'],coal.Transform3s(a[:3,:3],a[:3,3]),
                self.shapes[j]['shape'],coal.Transform3s(b[:3,:3],b[:3,3]),coal.DistanceRequest(),coal.DistanceResult()))
            if not np.isfinite(distance): raise ValueError('Nonfinite self geometry distance')
            if distance<minimum: minimum,pair=distance,[self.shapes[i]['name'],self.shapes[j]['name']]
        return dict(passed=minimum>=0.,minimum_distance_m=minimum,pair=pair)
