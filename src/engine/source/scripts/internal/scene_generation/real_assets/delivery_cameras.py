"""Deterministic source-camera clearance; never select from consumer images."""
import math


def balcony_view(manifest, candidate, floor_connections=()):
    """Aim at the actual balcony passage, retaining an already matching view."""
    rooms={r['room_id']:r for r in manifest['rooms']}
    portals=[p for p in manifest.get('portals',[]) if p.get('kind')=='open_passage'
             and len(p.get('room_ids',[]))==2 and 'balcony' in p['room_ids']]
    if not portals:raise ValueError('No declared open balcony passage for a delivery view')
    portal=max(portals,key=lambda p:(math.dist(*p['opening_segment_xy_m']),p['portal_id']))
    room=next(r for r in portal['room_ids'] if r!='balcony')
    segment=portal['opening_segment_xy_m'];middle=[sum(v[i] for v in segment)/2 for i in (0,1)]
    fill=next((f for f in floor_connections if f['portal']==portal['portal_id']),None)
    if fill:middle=[(fill['bounds_m'][0][i]+fill['bounds_m'][1][i])/2 for i in (0,1)]
    result=dict(candidate,room_id=room,observed_portal=portal['portal_id'])
    # Existing validated living-west views remain byte-for-byte unchanged in
    # their camera parameters when they already look at this real opening.
    if room=='living' and math.dist(candidate['look_at'][:2],middle)<=.03:return result
    x0,y0,x1,y1=rooms[room]['bounds_m']
    result.update(eye=[(x0+x1)/2,(y0+y1)/2,1.55],look_at=[*middle,.5])
    return result


def clear_views(bpy,views,rooms):
    from mathutils import Vector
    bpy.context.view_layer.update();boxes=[]
    for obj in bpy.context.scene.objects:
        if obj.type!='MESH' or obj.hide_render or obj.get('delivery_visual_only'):continue
        points=[obj.matrix_world@Vector(v) for v in obj.bound_box]
        boxes.append((obj.name,[min(v[i] for v in points) for i in range(3)],[max(v[i] for v in points) for i in range(3)]))
    def conflicts(point):
        return [name for name,lo,hi in boxes if all(lo[i]-.08<=point[i]<=hi[i]+.08 for i in range(3))]
    def sight(point,target,lens):
        forward=(Vector(target)-Vector(point)).normalized()
        right=forward.cross(Vector((0,0,1))).normalized();up=right.cross(forward).normalized()
        distances=[]
        for y in (-.6,0.,.6):
            for x in (-.6,0.,.6):
                ray=(forward+right*x*15./lens+up*y*11.25/lens).normalized();nearest=1000.
                for name,lo,hi in boxes:
                    enter,leave=0.,1000.
                    for axis in range(3):
                        if abs(ray[axis])<1e-9:
                            if not lo[axis]<=point[axis]<=hi[axis]:leave=-1.;break
                        else:
                            a,b=sorted(((lo[axis]-point[axis])/ray[axis],(hi[axis]-point[axis])/ray[axis]));enter=max(enter,a);leave=min(leave,b)
                    if leave>=enter and leave>0:nearest=min(nearest,enter)
                distances.append(nearest)
        return dict(center_clearance_m=distances[4],near_occlusion_fraction=sum(d<.7 for d in distances)/len(distances))
    def readable(metrics):return metrics['center_clearance_m']>=.7 and metrics['near_occlusion_fraction']<.5
    changes=[]
    for v in views:
        original=list(v['eye']);blocking=conflicts(original);original_sight=sight(original,v['look_at'],v['lens'])
        if blocking or not readable(original_sight):
            room=v.get('room_id') or ('living' if v['name'].startswith('living') or v['name']=='balcony_floor' else v['name'])
            x0,y0,x1,y1=rooms[room]['bounds_m'];candidates=[]
            for z in [original[2],1.65,1.9,2.2]:
                for x in [x0+.35,x0+(x1-x0)*.25,(x0+x1)/2,x0+(x1-x0)*.75,x1-.35]:
                    for y in [y0+.35,y0+(y1-y0)*.25,(y0+y1)/2,y0+(y1-y0)*.75,y1-.35]:
                        point=[x,y,z]
                        if not conflicts(point) and math.dist(point,v['look_at'])>.6 and readable(sight(point,v['look_at'],v['lens'])):candidates.append(point)
            if not candidates:raise ValueError('No collision-clear source camera in '+room)
            v['eye']=min(candidates,key=lambda p:(math.dist(p,original),p))
        v['clip_start']=.05;v['clip_end']=1000.
        changes.append(dict(view=v['name'],original_eye=original,eye=v['eye'],blocking_source_objects=blocking,clearance_m=.08,original_sight=original_sight,selected_sight=sight(v['eye'],v['look_at'],v['lens']),chosen_from_consumer_results=False))
    return changes
