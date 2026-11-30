"""Measured bathroom preferences, shared by coarse and native layout.

No hard rejection, asset scaling, partition fabrication or physical qualification.
Distances use measured footprint centers/edges in the functional front frame.
Entry distances and bounded rectilinear dry routes are explicit heuristics.
"""
import math

DEFAULTS = dict(enabled=True, sink_front_target_m=.60, toilet_front_target_m=.60,
    shower_front_target_m=.60, toilet_center_wall_target_m=.40,
    toilet_center_fixture_target_m=.35, sink_center_wall_target_m=.35,
    sink_side_fixture_target_m=.10, shower_zone_width_target_m=.90,
    shower_zone_depth_target_m=.90, dry_route_width_target_m=.60,
    wall_gap_target_m=.05, corner_gap_target_m=.10,
    clearance_weight=2., entry_weight=1., wet_zone_weight=2., privacy_weight=.5,
    max_seed_points_per_yaw=16, max_route_tracks_per_axis=16,
    entry_facing_weight=2.5, toilet_shower_pair_weight=1.5,
    pair_back_alignment_target_m=.10, pair_max_side_gap_m=.80)
ROOM_TYPES = {'bathroom','bath','washroom','toilet','wc'}
FIXTURES = {'sink','toilet','shower','bathtub'}

def validate_config(config):
    if config is None:return None
    if not isinstance(config,dict) or set(config)-set(DEFAULTS):
        raise ValueError('bathroom layout requires declared configuration keys')
    result=dict(DEFAULTS,**config)
    if type(result['enabled']) is not bool:raise ValueError('bathroom.enabled must be boolean')
    for key,value in result.items():
        if key=='enabled':continue
        if type(value) not in (int,float) or not math.isfinite(value) or value<=0:
            raise ValueError('bathroom.'+key+' must be positive and finite')
    for key in ('max_seed_points_per_yaw','max_route_tracks_per_axis'):
        if type(result[key]) is not int or result[key]>16:raise ValueError('bathroom '+key+' must be an integer <=16')
    return result

def active(plan,room_id,config):
    return bool(config is not None and config.get('enabled',True) and any(
        r.get('room_id')==room_id and str(r.get('room_type','')).lower() in ROOM_TYPES
        for r in plan.get('rooms',[])))

def semantic(p):
    aliases={'bathroom_sink':'sink','bath_sink':'sink','washbasin':'sink','handwashing':'sink',
             'sanitation':'toilet','shower_stall':'shower','bathing':'shower'}
    for key in ('role','category','semantic','binding_semantic_key','furnishing_function'):
        value=aliases.get(p.get(key),p.get(key))
        if value in FIXTURES:return value
    return None

def _frame(p,bounds,front):
    f=front(p)
    if not f or len(f)!=2 or not all(math.isfinite(v) for v in f):return None
    length=math.hypot(*f)
    if length<1e-8:return None
    f=[v/length for v in f]
    a=0 if abs(f[0])>abs(f[1]) else 1
    if abs(f[a])<1-1e-6:return None
    b=list(bounds(p))
    if len(b)!=4 or not all(math.isfinite(v) for v in b) or b[0]>=b[2] or b[1]>=b[3]:return None
    # Side labels are local: positive is left of the functional front.
    return b,a,1 if f[a]>0 else -1

def _overlap(a,b):
    return max(0.,min(a[2],b[2])-max(a[0],b[0]))*max(0.,min(a[3],b[3])-max(a[1],b[1]))

def _area(b):return max(0.,b[2]-b[0])*max(0.,b[3]-b[1])
def _center(b):return [(b[0]+b[2])/2,(b[1]+b[3])/2]
def _loss(value,target):return max(0.,1.-value/target)

def _body(p):
    return p.get('role') not in {'rug','carpet','mirror','lamp'} and p.get('base_z_m',0)<1.4

def _related(p,q):
    return (p['entity_id']==q['entity_id'] or
        (q.get('supported_by_entity_id') or q.get('support_entity_id'))==p['entity_id'] or
        (p.get('supported_by_entity_id') or p.get('support_entity_id'))==q['entity_id'])

def entries(plan,room_id,inner,config):
    result=[]
    portals=list(plan.get('doors',[]))+[p for p in plan.get('topology_adjacencies',[]) if p.get('open_connection')]
    for p in portals:
        interval=p.get('door_interval_m') or p.get('open_interval_m')
        if room_id not in p.get('room_ids',[]) or not interval or p.get('wall_orientation') not in ('V','H'):continue
        a=0 if p['wall_orientation']=='V' else 1;t=1-a
        if not all(math.isfinite(v) for v in (*interval,p['wall_line_m'])) or interval[1]<=interval[0]:continue
        sign=1 if p['wall_line_m']<(inner[a]+inner[a+2])/2 else -1
        c=[0.,0.];c[a]=p['wall_line_m'];c[t]=sum(interval)/2
        q=list(c);q[a]=inner[a]+config['dry_route_width_target_m']/2+.01 if sign>0 else inner[a+2]-config['dry_route_width_target_m']/2-.01
        row=dict(center_xy_m=c,approach_xy_m=q,axis=a,sign=sign,width_m=interval[1]-interval[0],interval_m=list(interval))
        if not any(r['center_xy_m']==c for r in result):result.append(row)
    return result

def _front_gap(p,b,a,sign,rows,inner,bounds):
    t=1-a
    gap=inner[a+2]-b[a+2] if sign>0 else b[a]-inner[a]
    for q in rows:
        if _related(p,q) or not _body(q):continue
        ob=bounds(q)
        if min(b[t+2],ob[t+2])<=max(b[t],ob[t])+1e-8:continue
        if sign>0 and ob[a+2]>b[a+2]:gap=min(gap,max(0.,ob[a]-b[a+2]))
        elif sign<0 and ob[a]<b[a]:gap=min(gap,max(0.,b[a]-ob[a+2]))
    return max(0.,gap)

def _wet_zone(b,a,sign,inner,cfg):
    t=1-a;z=list(b)
    width=max(b[t+2]-b[t],cfg['shower_zone_width_target_m'])
    low=(b[t]+b[t+2]-width)/2
    if inner[t+2]-inner[t]>=width:low=max(inner[t],min(low,inner[t+2]-width))
    z[t],z[t+2]=low,low+width
    depth=max(b[a+2]-b[a],cfg['shower_zone_depth_target_m'])
    if sign>0:z[a+2]=b[a]+depth
    else:z[a]=b[a+2]-depth
    return z

def _route_candidates(start,end,radius,inner,obstacles,cap):
    """At most 2+2*cap paths, each with at most two turns; no grid search."""
    paths=[[start,[start[0],end[1]],end],[start,[end[0],start[1]],end]]
    for axis in (0,1):
        low,high=inner[axis]+radius,inner[axis+2]-radius
        events={low,high,start[axis],end[axis]}
        events.update(v for b in obstacles for v in (b[axis]-radius,b[axis+2]+radius))
        events=sorted(v for v in events if low<=v<=high)
        # Interval midpoints find narrow viable corridors without dense grids.
        tracks=list(dict.fromkeys([(a+b)/2 for a,b in zip(events,events[1:])]+events))
        if len(tracks)>cap:
            tracks=[tracks[i*(len(tracks)-1)//max(1,cap-1)] for i in range(cap)]
        for value in tracks:
            a=list(start);b=list(end);a[axis]=b[axis]=value
            paths.append([start,a,b,end])
    for vertices in paths:
        strips=[[min(a[0],b[0])-radius,min(a[1],b[1])-radius,
                 max(a[0],b[0])+radius,max(a[1],b[1])+radius]
                for a,b in zip(vertices,vertices[1:])]
        yield vertices,strips

def evaluate(rows,room_id,plan,inner,bounds,front,config):
    cfg=validate_config(config)
    output=dict(terms={},measurements=[],wet_zones=[],dry_routes=[],missing_functions=[],unknown_terms=[],
        scope='AABB bathroom preferences; Manhattan entry and bounded two-turn dry-route proxies',
        physical_qualification_claimed=False)
    if not active(plan,room_id,cfg):return output
    rows=[p for p in rows if p.get('room_id')==room_id]
    fixtures=[p for p in rows if semantic(p)]
    kinds={semantic(p) for p in fixtures}
    output['missing_functions']=[k for k in ('sink','toilet') if k not in kinds]+([] if kinds&{'shower','bathtub'} else ['shower_or_bathtub'])
    terms={k:0. for k in ('bath_front','bath_sides','bath_entrance','bath_wet_zone','bath_dry_route','bath_privacy','bath_wall_corner','bath_unknown','bath_pair_group','bath_entry_facing')}
    doors=entries(plan,room_id,inner,cfg);frames={p['entity_id']:_frame(p,bounds,front) for p in fixtures}
    unknown_wet_zone=any(semantic(p)=='shower' and frames[p['entity_id']] is None for p in fixtures)
    if unknown_wet_zone:output['unknown_terms']=['bath_wet_zone','bath_dry_route','bath_entry_facing']
    def add(p,key,value,target=None,status=None):
        if status is None:status='unknown' if value is None else ('measured' if target is None else 'meets_target' if value>=target-1e-8 else 'below_target')
        output['measurements'].append(dict(entity_id=p['entity_id'],metric=key,value=value,target=target,status=status))
    for p in fixtures:
        frame=frames[p['entity_id']]
        if frame is None:
            # Keep these poses as feasible fallbacks, without letting omitted
            # measurements beat every measured pose or trigger zero-cost stop.
            # This is a conservative per-fixture bound on the known soft terms.
            terms['bath_unknown']+=(5*cfg['clearance_weight']+cfg['entry_weight']+
                2*cfg['wet_zone_weight']+cfg['privacy_weight']+2.+
                cfg['entry_facing_weight']+cfg['toilet_shower_pair_weight'])
            add(p,'cardinal_front_and_bounds',None)
            if semantic(p)=='shower':add(p,'wet_zone_free_ratio',None,1.)
            continue
        b,a,sign=frame
        if semantic(p)=='shower':
            z=_wet_zone(b,a,sign,inner,cfg)
            occupied=sum(_overlap(z,bounds(q)) for q in rows if not _related(p,q) and _body(q))
            free=max(0.,(_overlap(z,inner)-occupied)/max(_area(z),1e-9))
            output['wet_zones'].append(dict(entity_id=p['entity_id'],bounds_m=z,
                interior_usable_space_status='not_verified',basis='footprint_extended_to_target_not_interior_mesh'))
            add(p,'wet_zone_free_ratio',free,1.)
            terms['bath_wet_zone']+=cfg['wet_zone_weight']*(1.-free)
    for p in fixtures:
        frame=frames[p['entity_id']]
        if frame is None:continue
        b,a,sign=frame;t=1-a;kind=semantic(p);c=_center(b)
        front_target=cfg.get(kind+'_front_target_m',cfg['shower_front_target_m'])
        gap=_front_gap(p,b,a,sign,rows,inner,bounds);add(p,'front_clearance_m',gap,front_target)
        terms['bath_front']+=cfg['clearance_weight']*_loss(gap,front_target)
        rear=b[a]-inner[a] if sign>0 else inner[a+2]-b[a+2]
        terms['bath_wall_corner']+=min(1.,max(0.,rear-cfg['wall_gap_target_m'])/.5)
        if kind=='shower':
            corner=min(b[t]-inner[t],inner[t+2]-b[t+2])
            terms['bath_wall_corner']+=min(1.,max(0.,corner-cfg['corner_gap_target_m'])/.5)
        if kind in ('sink','toilet'):
            for relative,label in ((-1,'negative'),(1,'positive')):
                direction=relative*(sign if a==0 else -sign)
                wall_gap=(inner[t+2]-c[t]) if direction>0 else c[t]-inner[t]
                target=cfg[kind+'_center_wall_target_m'];add(p,'side_center_wall_'+label+'_m',wall_gap,target)
                terms['bath_sides']+=cfg['clearance_weight']*_loss(wall_gap,target)
                distances=[]
                for q in rows:
                    if _related(p,q) or not _body(q):continue
                    ob=bounds(q)
                    if min(b[a+2],ob[a+2])<=max(b[a],ob[a])+1e-8:continue
                    if (direction>0 and ob[t+2]<=c[t]) or (direction<0 and ob[t]>=c[t]):continue
                    edge=ob[t] if direction>0 else ob[t+2]
                    distance=(edge-c[t])*direction
                    if kind=='sink':distance-=(b[t+2]-b[t])/2
                    distances.append(max(0.,distance))
                target=cfg['toilet_center_fixture_target_m'] if kind=='toilet' else cfg['sink_side_fixture_target_m']
                value=min(distances) if distances else None
                key=('side_center_fixture_' if kind=='toilet' else 'side_fixture_')+label+'_m'
                add(p,key,value,target,status='not_applicable' if value is None else None)
                if value is not None:terms['bath_sides']+=cfg['clearance_weight']*_loss(value,target)
        approach=list(c);approach[a]=(b[a+2] if sign>0 else b[a])+sign*cfg['dry_route_width_target_m']/2
        if kind in ('sink','shower','bathtub'):
            distance=min((sum(abs(approach[i]-d['approach_xy_m'][i]) for i in (0,1)) for d in doors),default=None)
            add(p,'entry_manhattan_proxy_m',distance)
            if distance is not None:
                ratio=min(1.,distance/max(inner[2]-inner[0]+inner[3]-inner[1],1e-9))
                terms['bath_entrance']+=cfg['entry_weight']*(ratio if kind=='sink' else 1.-ratio)
        if kind=='shower':
            facing=[]
            for door in doors:
                toward=[door['approach_xy_m'][i]-c[i] for i in (0,1)];length=math.hypot(*toward)
                if length>1e-8:facing.append(sign*toward[a]/length)
            alignment=max(facing) if facing else None
            add(p,'entry_facing_alignment',alignment)
            if alignment is not None:terms['bath_entry_facing']+=cfg['entry_facing_weight']*(1.-alignment)/2
            elif 'bath_entry_facing' not in output['unknown_terms']:output['unknown_terms'].append('bath_entry_facing')
        if kind in ('sink','toilet'):
            radius=cfg['dry_route_width_target_m']/2
            obstacles=[bounds(q) for q in rows if _body(q)]
            obstacles += [z['bounds_m'] for z in output['wet_zones']]
            available=None if not doors or unknown_wet_zone else False
            for door in (doors if not unknown_wet_zone else []):
                if door['width_m']+1e-8<2*radius:continue
                for vertices,strips in _route_candidates(door['approach_xy_m'],approach,radius,inner,obstacles,cfg['max_route_tracks_per_axis']):
                    if all(_area(s)-_overlap(s,inner)<1e-8 and all(_overlap(s,o)<1e-8 for o in obstacles) for s in strips):
                        available=True
                        output['dry_routes'].append(dict(entity_id=p['entity_id'],width_m=2*radius,centerline_xy_m=vertices))
                        break
                if available:break
            add(p,'dry_route_available',available,status='unknown' if available is None else 'meets_target' if available else 'below_target')
            if available is False:terms['bath_dry_route']+=cfg['wet_zone_weight']
        if kind=='toilet':
            privacy=None if not doors else 0.
            for door in doors:
                da=door['axis'];dt=1-da;lo,hi=door['interval_m']
                overlap=max(0.,min(b[dt+2],hi)-max(b[dt],lo))/max(b[dt+2]-b[dt],1e-9)
                toward=[door['center_xy_m'][i]-c[i] for i in (0,1)];length=math.hypot(*toward)
                facing=max(0.,sign*toward[a]/length) if length else 1.
                privacy=max(privacy,overlap*(.25+.75*facing))
            add(p,'door_exposure_proxy',privacy)
            if privacy is not None:terms['bath_privacy']+=cfg['privacy_weight']*privacy
    showers=[p for p in fixtures if semantic(p)=='shower']
    for p in (p for p in fixtures if semantic(p)=='toilet' and showers):
        frame=frames[p['entity_id']];costs=[]
        for shower in showers:
            other=frames[shower['entity_id']]
            if frame is None or other is None:continue
            b,a,sign=frame;ob,oa,osign=other
            if (a,sign)!=(oa,osign):costs.append(1.);continue
            rear=b[a]-inner[a] if sign>0 else inner[a+2]-b[a+2]
            orear=ob[a]-inner[a] if sign>0 else inner[a+2]-ob[a+2]
            t=1-a;gap=max(b[t]-ob[t+2],ob[t]-b[t+2])
            cost=(abs(rear-orear)/cfg['pair_back_alignment_target_m']+
                  max(0.,max(rear,orear)-cfg['wall_gap_target_m'])/.5+
                  max(0.,gap-cfg['pair_max_side_gap_m'])/cfg['pair_max_side_gap_m'])
            costs.append(min(1.,cost) if gap>=0 else 1.)
        value=min(costs) if costs else None
        add(p,'same_wall_shower_pair_loss',value)
        if value is None:
            if 'bath_pair_group' not in output['unknown_terms']:output['unknown_terms'].append('bath_pair_group')
        else:terms['bath_pair_group']+=cfg['toilet_shower_pair_weight']*value
    output['terms']={k:round(v,6) for k,v in terms.items()}
    return output

def points(pose,assigned,inner,bounds,front,plan,config):
    cfg=validate_config(config);rid=pose.get('room_id');kind=semantic(pose)
    if not active(plan,rid,cfg) or kind not in FIXTURES:return []
    local=dict(pose,center_xy_m=[0.,0.]);frame=_frame(local,bounds,front)
    if frame is None:return []
    b,a,sign=frame;t=1-a
    low=[inner[i]-b[i] for i in (0,1)];high=[inner[i+2]-b[i+2] for i in (0,1)]
    if any(low[i]>high[i] for i in (0,1)):return []
    center_offset=(b[t]+b[t+2])/2
    margin=cfg.get(kind+'_center_wall_target_m',(b[t+2]-b[t])/2)
    values=[low[t],high[t],(low[t]+high[t])/2,
            inner[t]+margin-center_offset,inner[t+2]-margin-center_offset]
    values += [d['center_xy_m'][t]-center_offset for d in entries(plan,rid,inner,cfg)]
    for other in assigned.values():
        if other.get('room_id')!=rid or not _body(other):continue
        ob=bounds(other)
        margin=cfg['toilet_center_fixture_target_m'] if kind=='toilet' else (b[t+2]-b[t])/2+cfg['sink_side_fixture_target_m']
        values += [ob[t]-margin-center_offset,ob[t+2]+margin-center_offset]
    out=[]
    for value in values:
        if not low[t]-1e-8<=value<=high[t]+1e-8:continue
        point=[0.,0.];point[a]=low[a] if sign>0 else high[a];point[t]=max(low[t],min(value,high[t]))
        if not any(math.dist(point,q)<1e-7 for q in out):out.append(point)
        if len(out)>=cfg['max_seed_points_per_yaw']:break
    return out
