"""Bounded bedroom groups: storage opposite daylight, measured bed/bedside offsets.

All costs are soft. This module never relaxes collision, opening, or source gates.
"""

def role(p):
    from adaptive_relations import semantic
    if (p.get('_layout_kind')=='bedside' or 'nightstand' in str(p.get('layout_relation',''))
            or p.get('category')=='nightstand' or p.get('furnishing_function')=='bedside_surface'):
        return 'nightstand'
    return semantic(p)


def storage_wall(plan, room_id, inner):
    """The widest north/south window decides; ties are stable. No N/S window: N."""
    windows=[]
    for w in (plan or {}).get('windows',[]):
        if w.get('room_id')!=room_id or w.get('wall_orientation')!='H':continue
        span=w.get('window_interval_m')
        if not span:continue
        side='N' if w['wall_line_m']>(inner[1]+inner[3])/2 else 'S'
        windows.append((-(span[1]-span[0]),side,str(w.get('window_id',''))))
    if not windows:return 'N'
    return 'S' if min(windows)[1]=='N' else 'N'


def _back(f):
    if abs(f[0])>abs(f[1]):return 'W' if f[0]>0 else 'E'
    return 'S' if f[1]>0 else 'N'


def _head(bed,front):
    return _back(front(bed)) if bed else 'W'


def _edge_gap(b,inner,side):
    return {'W':b[0]-inner[0],'E':inner[2]-b[2],'S':b[1]-inner[1],'N':inner[3]-b[3]}[side]


def _error(value,target,tolerance=.02):
    return max(0.,abs(value-target)-tolerance)


def _room_rows(p,assigned):
    eid=p.get('entity_id')
    return [v for v in assigned.values() if v.get('room_id')==p.get('room_id') and (eid is None or v.get('entity_id')!=eid)]+[p]


def pose_terms(p,assigned,inner,bounds,front,plan=None):
    rows=_room_rows(p,assigned);r=role(p);terms={}
    bed=next((v for v in rows if role(v)=='bed'),None)
    wardrobes=[v for v in rows if role(v)=='wardrobe']
    if r not in {'bed','wardrobe','nightstand','desk'}:return terms
    # A non-bedroom wardrobe should not inherit a bedroom composition.
    room=next((v for v in (plan or {}).get('rooms',[]) if v.get('room_id')==p.get('room_id')),{})
    if bed is None and 'bedroom' not in room.get('room_type','') and r!='bed':return terms
    side=storage_wall(plan,p.get('room_id'),inner);head=_head(bed,front);b=bounds(p);f=front(p)
    if r=='wardrobe':
        terms['bedroom_wardrobe_wall']=8.*(_back(f)!=side)+4.*_error(_edge_gap(b,inner,side),0.)
        corner=head if head in ('W','E') else 'W'
        terms['bedroom_wardrobe_corner']=4.*_error(_edge_gap(b,inner,corner),0.)
    elif r=='bed':
        terms['bedroom_bed_axis']=0. if abs(f[0])>.99 else 3.
        if abs(f[0])>.99:
            correct=[v for v in wardrobes if _back(front(v))==side]
            depth=(max(bounds(v)[3] for v in correct) if side=='S' else min(bounds(v)[1] for v in correct)) if correct else (inner[1]+.6 if side=='S' else inner[3]-.6)
            gap=b[1]-depth if side=='S' else depth-b[3]
            terms['bedroom_storage_bed_gap']=4.*_error(gap,.75,.05)
            # Reserve a usable bedside end without treating the back corner as a route.
            other_gap=inner[3]-b[3] if side=='S' else b[1]-inner[1]
            terms['bedroom_outer_bedside_space']=4.*max(0.,.5-other_gap)
    elif r=='nightstand' and bed:
        bb=bounds(bed);bf=front(bed);axis=1 if abs(bf[0])>.99 else 0
        gap=max(b[axis]-bb[axis+2],bb[axis]-b[axis+2])
        terms['bedroom_bedside_gap']=4.*_error(gap,.04)
    elif r=='desk' and bed:
        bf=front(bed);opposite={'W':'E','E':'W','N':'S','S':'N'}[head]
        terms['bedroom_desk_opposite']=4.*_error(_edge_gap(b,inner,opposite),0.)+2.*max(0.,1.+sum(f[i]*bf[i] for i in (0,1)))
    return terms


def room_terms(rows,inner,bounds,front,plan=None):
    if not any(role(p)=='bed' for p in rows):return {}
    assigned={p['entity_id']:p for p in rows};terms={}
    for p in rows:
        for k,v in pose_terms(p,assigned,inner,bounds,front,plan).items():terms[k]=terms.get(k,0.)+v
    return terms


def points(p,assigned,inner,bounds,front,plan=None):
    r=role(p);local=bounds(dict(p,center_xy_m=[0.,0.]));f=front(p)
    lo=[inner[i]-local[i] for i in (0,1)];hi=[inner[i+2]-local[i+2] for i in (0,1)]
    if any(lo[i]>hi[i] for i in (0,1)):return []
    side=storage_wall(plan,p.get('room_id'),inner)
    rows=[v for v in assigned.values() if v.get('room_id')==p.get('room_id')]
    bed=next((v for v in rows if role(v)=='bed'),None)
    wardrobes=[v for v in rows if role(v)=='wardrobe' and _back(front(v))==side]
    out=[]
    if r=='wardrobe':
        y=hi[1] if side=='N' else lo[1]
        out=[[lo[0],y],[hi[0],y]]
    elif r=='bed' and wardrobes and abs(f[0])>.99:
        edge=min(bounds(v)[1] for v in wardrobes) if side=='N' else max(bounds(v)[3] for v in wardrobes)
        x=lo[0] if f[0]>0 else hi[0]
        for gap in (.75,.6,.45):
            y=edge-gap-local[3] if side=='N' else edge+gap-local[1]
            out.append([x,y])
    return [q for q in out if all(lo[i]-1e-8<=q[i]<=hi[i]+1e-8 for i in (0,1))]


def audit(rows,inner,bounds,front,plan):
    terms=room_terms(rows,inner,bounds,front,plan)
    rid=rows[0].get('room_id') if rows else None
    return dict(schema='rhg.bedroom-group.v1',wardrobe_target_wall=storage_wall(plan,rid,inner),
                terms={k:round(v,6) for k,v in terms.items()},relations_met=all(v<1e-5 for v in terms.values()),
                scope='layout_preferences_not_physical_acceptance')
