"""Finite measured-footprint preferences. Physical native gates remain authoritative."""
import math


def semantic(entity):
    """Normalize request/source/envelope roles without equating cabinets to bookshelves."""
    aliases={'tv_console':'media_console','reading_storage':'bookcase','shelf':'bookcase',
             'clothing_storage':'wardrobe','sleeping':'bed','work_surface':'desk',
             'additional_seating':'armchair','occasional_surface':'side_table','greenery':'plant'}
    values=[entity.get(k) for k in ('furnishing_function','binding_semantic_key','procedural_kind','category','semantic','role')]
    recognized={'media_console','bookcase','wardrobe','bed','sofa','desk','coffee_table','television','armchair','side_table','plant'}
    for value in values:
        value=aliases.get(value,value)
        if value in recognized:return value
    return entity.get('role')

def points(pose, assigned, inner, bounds, front, plan=None):
    role=semantic(pose);b=bounds(dict(pose,center_xy_m=[0,0]));f=front(pose)
    lo=[inner[i]-b[i] for i in (0,1)];hi=[inner[i+2]-b[i+2] for i in (0,1)]
    if any(lo[i]>hi[i] for i in (0,1)):return []
    c=[(lo[i]+hi[i])/2 for i in (0,1)]
    if role in {'bed','sofa','desk','wardrobe','bookcase','cabinet','media_console'}:
        from bedroom_relations import points as bedroom_points
        return bedroom_points(pose,assigned,inner,bounds,front,plan)+[[lo[0],c[1]],[hi[0],c[1]],[c[0],hi[1]],[c[0],lo[1]],
                [lo[0],hi[1]],[hi[0],hi[1]]]
    sofa=next((v for v in assigned.values() if semantic(v)=='sofa' and v.get('room_id')==pose.get('room_id')),None)
    if sofa and sofa_side_item(pose):
        return sofa_side_points(pose,sofa,inner,bounds,front)
    if sofa and role in {'coffee_table','armchair'}:
        sb=bounds(sofa);sf=front(sofa);axis=0 if abs(sf[0])>abs(sf[1]) else 1;sign=1 if sf[axis]>0 else -1
        q=list(sofa['center_xy_m']);q[axis]=(sb[axis+2]+.4-b[axis]) if sign>0 else (sb[axis]-.4-b[axis+2])
        choices=[q]
        if role=='armchair':
            offset=(sb[3-axis]-sb[1-axis])/2+.5
            choices=[list(q),list(q)]
            for value,sign in zip(choices,(-1,1)):value[1-axis]+=sign*offset
        return [value for value in choices if all(lo[i]<=value[i]<=hi[i] for i in (0,1))]
    return []

def penalty(p,assigned,inner,bounds,front,plan=None):
    role=semantic(p);b=bounds(p);f=front(p);cost=0.
    rows=[v for v in assigned.values() if v.get('room_id')==p.get('room_id')]
    bed=next((v for v in rows if semantic(v)=='bed'),None)
    if role=='bed':cost+=0. if abs(f[0])>.99 else 3.
    if bed and role=='desk':
        bf=front(bed);axis=0 if abs(bf[0])>abs(bf[1]) else 1
        # Bed native front runs from head to foot. Desk sits opposite its head.
        sign=1 if bf[axis]>0 else -1
        cost+=3.*abs((b[axis+2] if sign>0 else b[axis])-(inner[axis+2] if sign>0 else inner[axis]))
    if role=='sofa':
        axis=0 if abs(f[0])>abs(f[1]) else 1
        side=('E' if f[0]>0 else 'W') if axis==0 else ('N' if f[1]>0 else 'S')
        intervals=wall_openings(plan,p.get('room_id'),inner,side)
        span=inner[3-axis]-inner[1-axis]
        cost+=5.*(1.-longest_free(inner[1-axis],inner[3-axis],intervals)/max(span,1e-6))
    if role in {'television','media_console'}:
        for side,edge in [('W',b[0]-inner[0]),('E',inner[2]-b[2]),('S',b[1]-inner[1]),('N',inner[3]-b[3])]:
            if edge>.8:continue
            tangent=1 if side in ('W','E') else 0
            for lo,hi in wall_openings(plan,p.get('room_id'),inner,side,windows_only=True):
                overlap=max(0.,min(b[tangent+2],hi)-max(b[tangent],lo))
                cost+=6.*overlap/max(b[tangent+2]-b[tangent],1e-6)
    from bedroom_relations import pose_terms
    cost+=sum(pose_terms(p,assigned,inner,bounds,front,plan).values())
    sofa=next((v for v in rows if semantic(v)=='sofa'),None)
    if sofa and role in {'coffee_table','media_console','television','armchair','bookcase'}:
        sf=front(sofa);delta=[p['center_xy_m'][i]-sofa['center_xy_m'][i] for i in (0,1)]
        forward=sum(delta[i]*sf[i] for i in (0,1));lateral=abs(delta[0]*sf[1]-delta[1]*sf[0])
        if role in {'coffee_table','media_console','television'}:cost+=max(0.,.3-forward)*4+lateral
        if role=='armchair':
            coffee=next((v for v in rows if semantic(v)=='coffee_table'),sofa)
            cost+=max(0.,math.dist(p['center_xy_m'],coffee['center_xy_m'])-1.3)
            toward=[coffee['center_xy_m'][i]-p['center_xy_m'][i] for i in (0,1)]
            distance=math.hypot(*toward)
            if distance>1e-6:
                dot=sum(f[i]*toward[i] for i in (0,1))/distance
                cost+=2.*(1.-max(-1.,min(1.,dot)))
        if role=='television':
            estimate=eye_screen_estimate(sofa,p,bounds,front)
            distance=estimate['distance_m'];width=estimate['screen_width_m']
            near=width/(2*math.tan(math.radians(40)/2));far=width/(2*math.tan(math.radians(30)/2))
            cost+=max(0.,near-distance,distance-far)
        if role=='bookcase':
            # Rear retrieval is a preference only; source/route gates still apply.
            cost+=max(0.,forward+.7)*2
    cost+=sum(living_relation_terms(p,rows,bounds,front).values())
    return cost


def sofa_side_item(p):
    """Floor side tables/plants only; bedside and supported props keep their rules."""
    return (semantic(p) in {'side_table','plant'}
            and p.get('_layout_kind')!='bedside'
            and 'nightstand' not in str(p.get('layout_relation',''))
            and p.get('furnishing_function')!='bedside_surface'
            and not (p.get('supported_by_entity_id') or p.get('support_entity_id')))


def _project(b,axis):
    values=[x*axis[0]+y*axis[1] for x in (b[0],b[2]) for y in (b[1],b[3])]
    return min(values),max(values)


def sofa_side_points(p,sofa,inner,bounds,front):
    """At most six points: both seat-row ends, rear/middle/front depth alignments."""
    sf=front(sofa);t=(-sf[1],sf[0]);sb=bounds(sofa)
    b=bounds(dict(p,center_xy_m=[0,0]));pl,ph=_project(b,t);fl,fh=_project(b,sf)
    sl,sh=_project(sb,t);back,face=_project(sb,sf)
    gap=.15 if semantic(p)=='plant' else .05
    choices=[]
    for lateral in (sl-gap-ph,sh+gap-pl):
        for depth in (back-fl,(back+face-fl-fh)/2,face-fh):
            q=[lateral*t[i]+depth*sf[i] for i in (0,1)]
            if all(inner[i]-b[i]-1e-8<=q[i]<=inner[i+2]-b[i+2]+1e-8 for i in (0,1)):
                if not any(math.dist(q,old)<1e-7 for old in choices):choices.append(q)
    return choices


def living_relation_terms(p,rows,bounds,front):
    """Numerical preferences shared by pose order and final-room choice.

    Sofa functional front defines depth; its perpendicular defines seat row
    even for a chaise sofa. Distances use whole projected footprints, not centers.
    Square/round coffee tables (aspect<=1.10) have no long-axis preference.
    """
    role=semantic(p);terms={}
    sofa=next((v for v in rows if semantic(v)=='sofa' and v.get('room_id')==p.get('room_id')),None)
    if sofa is None:return terms
    sf=front(sofa);t=(-sf[1],sf[0]);b=bounds(p);sb=bounds(sofa)
    if role=='coffee_table':
        # Measure the source outline before world yaw so source +X/+Y front
        # conventions and nonzero source pivots cannot flip the long edge.
        local=bounds(dict(p,center_xy_m=[0,0],yaw_deg=0))
        w,d=local[2]-local[0],local[3]-local[1]
        if max(w,d)>1.10*max(min(w,d),1e-8):
            angle=math.radians(p.get('yaw_deg',0)+(0 if w>d else 90))
            alignment=abs(math.cos(angle)*t[0]+math.sin(angle)*t[1])
            terms['coffee_parallel']=3.*max(0.,1.-min(1.,alignment))
    if sofa_side_item(p):
        sl,sh=_project(sb,t);pl,ph=_project(b,t)
        back,face=_project(sb,sf);pf,pb=_project(b,sf)
        left,right=sl-ph,pl-sh
        gap=max(left,right)
        gap_lo,gap_hi=(.10,.60) if role=='plant' else (.03,.45)
        # Negative gap means the whole object has not cleared either arm end.
        lateral_cost=max(0.,gap_lo-gap,gap-gap_hi)
        depth_cost=max(0.,back-pf,pb-face)
        terms['plant_at_sofa_side' if role=='plant' else 'table_at_sofa_side']=4.*lateral_cost+2.*depth_cost
    return terms

def eye_screen_estimate(sofa, television, bounds, front):
    """Measured screen-front to seated-eye proxy; no ergonomic certification."""
    sf=front(sofa);sb=bounds(sofa);tf=front(television);tb=bounds(television)
    sa=0 if abs(sf[0])>abs(sf[1]) else 1;ta=0 if abs(tf[0])>abs(tf[1]) else 1
    eye=list(sofa['center_xy_m']);screen=list(television['center_xy_m'])
    eye[sa]=(sb[sa]+.30) if sf[sa]>0 else (sb[sa+2]-.30)
    screen[ta]=tb[ta+2] if tf[ta]>0 else tb[ta]
    width=tb[3-ta]-tb[1-ta]
    return dict(distance_m=math.dist(eye,screen),screen_width_m=width,
                eye_xy_m=eye,screen_xy_m=screen,basis='measured_screen_front_sofa_back_plus_0.30m_eye_proxy')

def retrieval_connected(pose, rows, inner, bounds, front, width=.8, entries=None):
    """Conservative AABB retrieval strip connected to actual door approach.

    Missing entries return None (unverified). This is an AABB proxy. Final native
    circulation checks retain authority. No moving-door mechanism is inferred.
    """
    from shapely.geometry import box, Point
    from shapely.ops import unary_union
    f=front(pose);a=0 if abs(f[0])>abs(f[1]) else 1;b=bounds(pose);strip=list(b)
    if f[a]>0:strip[a]=b[a+2];strip[a+2]=b[a+2]+width
    else:strip[a+2]=b[a];strip[a]=b[a]-width
    region=box(*inner)
    if not region.covers(box(*strip)):return False
    obstacles=[box(*bounds(p)) for p in rows if p.get('entity_id')!=pose.get('entity_id') and p.get('role')!='rug' and p.get('base_z_m',0)<1.4]
    if any(o.intersection(box(*strip)).area>1e-8 for o in obstacles):return False
    free=region.buffer(-width/2).difference(unary_union(obstacles+[box(*b)]).buffer(width/2-.001))
    if not entries:return None
    targets=[Point(*point) for point in entries]
    access=Point((strip[0]+strip[2])/2,(strip[1]+strip[3])/2)
    parts=list(free.geoms) if hasattr(free,'geoms') else [free]
    return any(q.buffer(.002).covers(access) and any(q.buffer(.002).covers(target) for target in targets) for q in parts)


def entry_points(plan,room_id,inner,width=.8):
    points=[]
    for door in (plan or {}).get('doors',[]):
        if room_id not in door.get('room_ids',[]) or not door.get('door_interval_m'):continue
        a=0 if door.get('wall_orientation')=='V' else 1
        q=[0.,0.];q[1-a]=sum(door['door_interval_m'])/2
        q[a]=inner[a]+width/2+.01 if door['wall_line_m']<(inner[a]+inner[a+2])/2 else inner[a+2]-width/2-.01
        points.append(q)
    return points


def retrieval_penalty(p,assigned,inner,bounds,front,plan):
    if semantic(p)!='bookcase':return 0.
    rows=[v for v in assigned.values() if v.get('room_id')==p.get('room_id')]
    status=retrieval_connected(p,rows,inner,bounds,front,entries=entry_points(plan,p.get('room_id'),inner))
    return 4. if status is False else 0.


def wall_openings(plan,room_id,inner,side,windows_only=False):
    """Projected real opening intervals on one room wall; no height waiver."""
    axis=0 if side in ('W','E') else 1
    intervals=[]
    for kind in (('windows',) if windows_only else ('windows','doors','topology_adjacencies')):
        for row in (plan or {}).get(kind,[]):
            if row.get('room_id')!=room_id and room_id not in row.get('room_ids',[]):continue
            if (row.get('wall_orientation')=='V')!=(axis==0):continue
            line=row.get('wall_line_m')
            if line is None:continue
            low=line<(inner[axis]+inner[axis+2])/2
            actual=('W' if low else 'E') if axis==0 else ('S' if low else 'N')
            if actual!=side:continue
            face=inner[axis] if low else inner[axis+2]
            tolerance=float((plan or {}).get('wall_thickness_m',.2))/2+.02
            if abs(line-face)>tolerance:
                # Native topology may bridge an admitted boundary gap using
                # its shared midline; require both actual neighbour boundaries.
                rooms={r['room_id']:r for r in (plan or {}).get('rooms',[])}
                ids=row.get('room_ids',[])
                neighbours=[rooms[rid] for rid in ids if rid!=room_id and rid in rooms]
                own=rooms.get(room_id)
                if kind!='topology_adjacencies' or own is None or len(neighbours)!=1:continue
                own_face=own['bounds_m'][axis if low else axis+2]
                neighbour=neighbours[0]['bounds_m']
                other_face=neighbour[axis+2 if low else axis]
                if (abs(line-own_face)>.31 or abs(line-other_face)>.31
                        or abs(own_face-other_face)>.58+.001
                        or abs(line-(own_face+other_face)/2)>.02):continue
                overlap=(max(own['bounds_m'][1-axis],neighbour[1-axis]),
                         min(own['bounds_m'][3-axis],neighbour[3-axis]))
                candidate=row.get('open_interval_m') or row.get('door_interval_m')
                if not candidate or candidate[0]<overlap[0]-.02 or candidate[1]>overlap[1]+.02:continue
            interval=(row.get('window_interval_m') if kind=='windows' else
                      (row.get('open_interval_m') if row.get('open_connection') else row.get('door_interval_m')))
            if interval:intervals.append(tuple(interval))
    return sorted(set(intervals))

def longest_free(lo,hi,intervals):
    cursor=lo;best=0.
    for a,b in sorted(intervals):
        a=max(lo,min(hi,a));b=max(lo,min(hi,b))
        best=max(best,a-cursor);cursor=max(cursor,b)
    return max(best,hi-cursor)
