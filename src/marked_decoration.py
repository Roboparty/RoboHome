"""Native-size plant positions for the explicitly marked saved house."""
import copy
import math

def plant_bounds(mark, asset):
    w,d,h=asset['dimensions_m']
    angle=math.radians(mark['yaw_deg']);c,s=abs(math.cos(angle)),abs(math.sin(angle))
    w,d=c*w+s*d,s*w+c*d
    x,y=mark['bbox_center_xy_m']
    return [[x-w/2,y-d/2,0.],[x+w/2,y+d/2,h]]

def overlap(a,b,gap=0.):
    return all(min(a[1][i],b[1][i])-max(a[0][i],b[0][i]) > -gap+1e-6 for i in range(3))

def validate_placements(config, manifest, door_envelopes):
    rooms={r['room_id']:r for r in manifest['floor_plan']['rooms']}
    half=manifest['floor_plan']['wall_thickness_m']/2
    added=[];existing={e['entity_id'] for e in manifest['entities']}
    for mark in config['plants']:
        eid=mark['entity_id']
        if eid in existing:raise ValueError('Decoration entity already exists: '+eid)
        existing.add(eid)
        e=copy.deepcopy(config['assets'][mark['asset_id']]);b=plant_bounds(mark,e)
        bounds=rooms[mark['room_id']]['bounds_m']
        if any(b[0][i]<bounds[i]+half+.02 or b[1][i]>bounds[i+2]-half-.02 for i in (0,1)):
            raise ValueError('Plant outside room: '+eid)
        for old in manifest['entities']+added:
            if overlap(b,old['world_bbox_m'],config['minimum_furniture_gap_m']):
                raise ValueError('Plant overlaps furniture: '+eid+' / '+old['entity_id'])
        for door in door_envelopes:
            if overlap(b,door['bounds_xyz_m'],.02):raise ValueError('Plant enters door motion: '+eid)
        e.update(mark,category='plant',role='plant',binding_semantic_key='plant',
                 uniform_scale=1.,source_dimensions_m=e['dimensions_m'],world_bbox_m=b,
                 center_xy_m=list(mark['bbox_center_xy_m']),base_z_m=0.,contract_yaw_deg=mark['yaw_deg'],
                 layout_authority='explicit_marked_decoration',layout_relation='floor_corner',
                 room_inner_bounds_m=[bounds[0]+half,bounds[1]+half,bounds[2]-half,bounds[3]-half])
        added.append(e)
    return added
