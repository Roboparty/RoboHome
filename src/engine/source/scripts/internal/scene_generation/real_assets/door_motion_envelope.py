"""Conservative full-motion bounds of the actual generated door collision meshes."""
import math
import numpy as np

EXCLUDED = ('door_hinge_pin__','door_hinge_plate__','door_hinge_continuous_bridge__')


def _coordinate_bounds(a, b, lower, upper):
    ends = [a*math.cos(t)+b*math.sin(t) for t in (lower,upper)]
    lo, hi = np.minimum(*ends), np.maximum(*ends)
    phase = np.arctan2(b,a)
    for sign, angle in ((1,phase),(-1,phase+math.pi)):
        first = angle+np.ceil((lower-angle)/(2*math.pi))*(2*math.pi)
        value = sign*np.hypot(a,b)
        inside = first<=upper+1e-12
        lo = np.where(inside,np.minimum(lo,value),lo)
        hi = np.where(inside,np.maximum(hi,value),hi)
    return float(lo.min()),float(hi.max())


def from_physics_input(data, margin=.003):
    volumes=[]
    for door in data['doors']:
        meshes=[o for o in data['objects'] if o.get('door_id')==door['door_id']
                and not o['name'].startswith(EXCLUDED)]
        points=np.asarray([p for mesh in meshes for p in mesh['points']],dtype=float)
        if not len(points) or not np.isfinite(points).all():
            raise ValueError('Missing finite collision geometry for '+door['door_id'])
        # Analytic bounds within each interval cover all intermediate angles.
        # Splitting avoids reserving the empty corner of a whole-quarter AABB.
        for lower in range(0,90,5):
            upper=lower+5
            angles=sorted(math.radians(door['closed_yaw_deg']+value*door['opening_sign'])
                          for value in (lower,upper))
            x=_coordinate_bounds(points[:,0],-points[:,1],*angles)
            y=_coordinate_bounds(points[:,1],points[:,0],*angles)
            z=(float(points[:,2].min()),float(points[:,2].max()))
            hinge=door['hinge_xyz_m']
            lo=[axis[0]+hinge[i]-margin for i,axis in enumerate((x,y,z))]
            hi=[axis[1]+hinge[i]+margin for i,axis in enumerate((x,y,z))]
            volumes.append(dict(door_id=door['door_id'],bounds_xyz_m=[lo,hi],
                opening_range_deg=[lower,upper],contact_margin_m=margin,
                collision_objects=[o['name'] for o in meshes],mesh_vertex_count=len(points),
                method='analytic extrema of generated-door collision vertex arcs in continuous five-degree intervals'))
    return volumes


def from_blender(bpy, plan):
    """Read the same local collision coordinates used by export_door_physics."""
    from mathutils import Matrix,Vector
    from door_joint_pose import read_joint_pose
    data={'doors':[],'objects':[]}
    from door_leaf_fallback import retained_doors,scene_receipt
    for door in retained_doors(plan,scene_receipt(bpy)):
        did=door['door_id'];leaf=bpy.data.objects.get('door_leaf__'+did)
        if leaf is None:raise ValueError('Missing generated door '+did)
        pose=read_joint_pose(bpy,door)
        hinge=pose['hinge_xyz_m'];yaw=pose['authored_yaw_deg']
        data['doors'].append(dict(door_id=did,hinge_xyz_m=hinge,
            closed_yaw_deg=pose['closed_yaw_deg'],opening_sign=pose['opening_sign'],
            pose_source=pose['pose_source']))
        origin=Vector(hinge);rotation=Matrix.Rotation(math.radians(-yaw),3,'Z')
        for obj in bpy.context.scene.objects:
            if obj.type!='MESH' or obj.name.startswith(EXCLUDED):continue
            moving=(obj==leaf or obj.get('derived_from_door_leaf')==leaf.name or
                    (obj.get('portal_id')==did and obj.name.startswith(('door_handle__','door_leaf_hinge_strap__'))))
            if moving:
                points=[list(rotation@(obj.matrix_world@v.co-origin)) for v in obj.data.vertices]
                data['objects'].append(dict(name=obj.name,door_id=did,points=points))
    return from_physics_input(data)
