"""Height-aware placement of evidence-qualified, conservative opening volumes."""
import math


def world_volumes(value, pose):
    from source_support import transform_polygon
    if not isinstance(value,dict) or value.get('schema')!='rhg.opening_swept_volumes.v1':
        return []
    if value.get('frame')!='canonical_center_xy_floor_z':
        raise ValueError('Unsupported measured opening-volume frame')
    scale=float(pose.get('uniform_scale',1.))
    volumes=[]
    for volume in value['volumes']:
        lo,hi=volume['bounds_xyz_m']
        if len(lo)!=3 or len(hi)!=3 or any(not math.isfinite(x) for x in lo+hi) or any(a>=b for a,b in zip(lo,hi)):
            raise ValueError('Invalid measured opening-volume bounds')
        points=transform_polygon([[lo[0],lo[1]],[hi[0],lo[1]],[hi[0],hi[1]],[lo[0],hi[1]]],pose)
        volumes.append({'xy':[min(p[0] for p in points),min(p[1] for p in points),
                              max(p[0] for p in points),max(p[1] for p in points)],
                        'z':[pose.get('base_z_m',0)+scale*z for z in (lo[2],hi[2])]})
    return volumes


def placement_errors(value, pose, assigned, plan):
    from real_dimension_layout import bounds, intersection
    volumes=world_volumes(value,pose)
    # Kept on tentative poses so later furniture cannot invalidate an earlier
    # cabinet. This also makes the check independent of search insertion order.
    pose['_qualified_opening_volumes']=volumes
    errors=[]
    def overlaps(volume,other):
        low=other.get('base_z_m',0);high=low+other['dimensions_m'][2]
        return min(volume['z'][1],high)-max(volume['z'][0],low)>1e-6 and intersection(volume['xy'],bounds(other))>1e-7
    for volume in volumes:
        box=volume['xy'];inner=pose['_inner']
        if any((box[i]<inner[i]-1e-6 if i<2 else box[i]>inner[i]+1e-6) for i in range(4)):
            errors.append({'reason':'opening_volume_outside_room'})
        if volume['z'][0]<0 or volume['z'][1]>float(plan['wall_height_m']):
            errors.append({'reason':'opening_volume_outside_vertical_room_bounds'})
        for door in plan.get('_door_motion_volumes',[]):
            lo,hi=door['bounds_xyz_m']
            if (min(volume['z'][1],hi[2])-max(volume['z'][0],lo[2])>1e-6 and
                    intersection(box,[lo[0],lo[1],hi[0],hi[1]])>1e-7):
                errors.append({'reason':'opening_volume_blocks_door_motion','door_id':door['door_id']})
        for other in assigned.values():
            if other['room_id']==pose['room_id'] and overlaps(volume,other):
                errors.append({'reason':'opening_volume_blocked','other':other['entity_id']})
    for other in assigned.values():
        if other['room_id']==pose['room_id']:
            for volume in other.get('_qualified_opening_volumes',[]):
                if overlaps(volume,pose):
                    errors.append({'reason':'blocks_existing_opening_volume','other':other['entity_id']})
    return errors
