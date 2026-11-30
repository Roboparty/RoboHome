"""Source-qualified furniture functions, separate from visual dimensions."""
import math

POLICY='source_attributes_v1'


def enabled(request):
    policy=request.get('functional_layout_policy',POLICY)
    if policy not in (POLICY,'legacy'):raise ValueError('Unknown functional layout policy')
    return policy==POLICY


def television_pair(entity):
    return entity.get('role')=='television' and bool(entity.get('supported_by_entity_id') or entity.get('support_entity_id'))


def seating_boundary(entity,room,plan):
    if entity.get('wall_anchor') in {'N','S','E','W'}:
        return entity['wall_anchor'],'declared_scene_boundary'
    bounds=room['bounds_m'];origin=entity['center_xy_m'];openings=[]
    rows=list(plan.get('doors',[]))+[r for r in plan.get('topology_adjacencies',[]) if r.get('open_connection')]
    for row in rows:
        if room['room_id'] not in row.get('room_ids',[]):continue
        interval=row.get('door_interval_m') or row.get('open_interval_m') or row.get('overlap_interval_m')
        if not interval:continue
        line=row['wall_line_m'];middle=sum(interval)/2
        point=[line,middle] if row.get('wall_orientation')=='V' else [middle,line]
        side=min({'W':abs(point[0]-bounds[0]),'E':abs(point[0]-bounds[2]),
                  'S':abs(point[1]-bounds[1]),'N':abs(point[1]-bounds[3])}.items(),key=lambda x:x[1])[0]
        openings.append((math.dist(origin,point),side))
    if openings:
        toward=min(openings)[1]
        return {'N':'S','S':'N','E':'W','W':'E'}[toward],'face_room_connection'
    side=min({'W':origin[0]-bounds[0],'E':bounds[2]-origin[0],
              'S':origin[1]-bounds[1],'N':bounds[3]-origin[1]}.items(),key=lambda x:x[1])[0]
    return side,'nearest_original_boundary'


def attach(candidate,evidence,request):
    if not enabled(request):return candidate
    value=(evidence or {}).get('functional_layout') or {}
    result=dict(candidate,source_functional_layout=value)
    family=(evidence or {}).get('shape_family')
    if family:result['shape_family']=family
    support=value.get('television_support')
    if support:
        row=result.get('_surface_feedback')
        if not row:raise ValueError('Functional television surface requires measured triangles')
        height=support['height_m']
        if not any(abs(p['height_m']-height)<.001 and p['area_m2']>=.05 for p in row['upward_planes']):
            raise ValueError('Functional television height is absent from measured source')
        result['_surface_feedback']=dict(row,functional_surface_height_m=height)
        result['source_support_plane_offset_m']=height
        result['source_support_plane_evidence']={'height_m':height,'status':'measured',
            'method':'source_qualified_television_bay','evidence_path':row['evidence_path'],
            'evidence_sha256':row['evidence_sha256'],'functional_layout':support}
        # The old projection describes a different (usually highest) plane.
        result.pop('_support_obstacles',None)
    from storage_access import attach as attach_storage_access
    return attach_storage_access(result,evidence)


def anchor(parent):
    support=(parent.get('source_functional_layout') or {}).get('television_support') or {}
    xy=support.get('center_xy_m',[0.,0.]);yaw=math.radians(parent['yaw_deg'])
    c,s=math.cos(yaw),math.sin(yaw)
    return [parent['center_xy_m'][0]+c*xy[0]-s*xy[1],parent['center_xy_m'][1]+s*xy[0]+c*xy[1]]


def constrain_tv_points(entity,pose,parent,points,front_vector):
    if not television_pair(entity):return points
    a,b=front_vector(pose),front_vector(parent)
    if sum(x*y for x,y in zip(a,b))<math.cos(math.radians(5)):return []
    center=anchor(parent);tangent=[-b[1],b[0]]
    from source_support import support_mode
    if support_mode(entity)=='surface':return [center]
    # Wall-mounted televisions keep their wall distance, but their width center
    # follows the functional parent rather than arbitrary offset grid points.
    result=[]
    for point in points:
        shift=sum((center[i]-point[i])*tangent[i] for i in (0,1))
        result.append([point[i]+shift*tangent[i] for i in (0,1)]+list(point[2:]))
    return result


def errors(pose,assigned,plan,front_vector):
    result=[]
    function=pose.get('source_functional_layout') or {}
    if function.get('seating',{}).get('face_room_interior'):
        room=next(r for r in plan['rooms'] if r['room_id']==pose['room_id'])
        bounds=room['bounds_m'];delta=[(bounds[i]+bounds[i+2])/2-pose['center_xy_m'][i] for i in (0,1)]
        distance=math.hypot(*delta)
        wall=pose.get('seating_back_wall') if function['seating'].get('backrest_to_layout_boundary') else None
        directions={'N':[0,-1],'S':[0,1],'E':[-1,0],'W':[1,0]}
        if wall in directions:
            if sum(a*b for a,b in zip(front_vector(pose),directions[wall]))<math.cos(math.radians(30)):
                result.append({'reason':'seating_backrest_not_facing_declared_boundary','boundary':wall})
        elif distance>.15 and sum(a*b for a,b in zip(front_vector(pose),delta))/distance<.5:
            result.append({'reason':'seating_front_away_from_room_interior'})
    parent_id=pose.get('supported_by_entity_id') or pose.get('support_entity_id')
    if television_pair(pose) and parent_id in assigned:
        parent=assigned[parent_id];front=front_vector(parent);own=front_vector(pose)
        if sum(a*b for a,b in zip(front,own))<math.cos(math.radians(5)):
            result.append({'reason':'television_front_not_aligned_with_parent'})
        target=anchor(parent);tangent=[-front[1],front[0]]
        offset=abs(sum((pose['center_xy_m'][i]-target[i])*tangent[i] for i in (0,1)))
        if offset>.03:result.append({'reason':'television_not_centered_on_functional_bay','offset_m':offset})
        from source_support import support_mode
        if support_mode(pose)=='surface':
            support=(parent.get('source_functional_layout') or {}).get('television_support')
            if support:
                lo,hi=support['free_volume_bounds_xyz_m'];yaw=math.radians(-parent['yaw_deg']);c,s=math.cos(yaw),math.sin(yaw)
                from source_support import rectangle
                points=rectangle(pose);local=[]
                for x,y in points:
                    x-=parent['center_xy_m'][0];y-=parent['center_xy_m'][1];local.append((c*x-s*y,s*x+c*y))
                bottom=pose['base_z_m']-parent.get('base_z_m',0)
                if (any(p[i]<lo[i]-.001 or p[i]>hi[i]+.001 for p in local for i in (0,1))
                        or bottom<lo[2]-.005 or bottom+pose['dimensions_m'][2]>hi[2]-.005):
                    result.append({'reason':'television_outside_qualified_bay'})
            elif pose['base_z_m']-parent.get('base_z_m',0)>1.2:
                result.append({'reason':'high_media_unit_requires_qualified_tv_surface'})
    return result


def diversity_rank(candidate,eid,seed,chosen,counts):
    import hashlib,json
    source=candidate['asset_id'];family=(candidate.get('shape_family') or {}).get('family_id') or source
    local_family=sum(((c.get('shape_family') or {}).get('family_id') or c['asset_id'])==family for c,_,_ in chosen.values())
    members=(candidate.get('shape_family') or {}).get('member_asset_ids') or [source]
    history_family=sum(counts.get(aid,0) for aid in members)
    draw=lambda name:hashlib.sha256(json.dumps([seed,eid,name]).encode()).hexdigest()
    return (history_family+local_family,draw(family),counts.get(source,0)+sum(c['asset_id']==source for c,_,_ in chosen.values()),draw(source))
