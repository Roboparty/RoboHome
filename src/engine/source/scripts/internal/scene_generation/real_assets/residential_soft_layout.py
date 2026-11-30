"""Opt-in, bounded residential preferences; never a physical acceptance rule.

Geometry is the search's native AABB proxy. Route and worktop estimates are
preferences, not claims about human movement, apertures or component function.
This module deliberately has no engine imports so profiles can validate it.
"""
import copy
import math
from functools import lru_cache


DEFAULTS = dict(enabled=True, adaptive_relations=False, bathroom=None, kitchen=None, weight=4., chair_rear_m=.45, toilet_side_m=.20,
                armchair_front_m=.55, armchair_front_weight=2.,
                bedside_route_width_m=.45, kitchen_prep_m=.45,
                max_complete_solutions=8, max_extra_nodes=1500, max_extra_seconds=3.,
                max_scored_poses_per_domain=256)
MEANINGFUL_ROLES = frozenset({'bed', 'side_table', 'dining_table', 'dining_chair', 'desk_chair',
    'chair', 'armchair', 'desk', 'wardrobe', 'cabinet', 'sofa', 'coffee_table', 'media_console',
    'bookcase', 'toilet', 'sink', 'bathroom_sink', 'shower', 'bathtub', 'kitchen_sink',
    'kitchen_counter', 'oven', 'cooktop', 'stove', 'refrigerator'})
SEAT_ROLES = frozenset({'dining_chair', 'desk_chair', 'chair', 'armchair'})
PULL_OUT_SEAT_ROLES = SEAT_ROLES-{'armchair'}
MAX_POSE_EVALUATIONS = 256


def meaningful_for_improvement(entity, config):
    if entity.get('role') in MEANINGFUL_ROLES:return True
    if config and config.get('enabled',True) and config.get('kitchen',{}):
        if __package__:
            from .kitchen_relations import semantic
        else:
            from kitchen_relations import semantic
        if semantic(entity):return True
    if config and config.get('enabled',True):
        from adaptive_relations import sofa_side_item
        if sofa_side_item(entity):return True
    if config and config.get('enabled',True) and config.get('adaptive_relations'):
        from adaptive_relations import sofa_side_item
        from bedroom_relations import role as bedroom_role
        return sofa_side_item(entity) or bedroom_role(entity) in {'bed','wardrobe','nightstand','desk'}
    return False


def validate_config(config):
    if config is None:
        return None
    if not isinstance(config, dict) or set(config) - set(DEFAULTS):
        raise ValueError('search.residential_soft_layout must be a mapping with declared keys')
    result = dict(DEFAULTS, **config)
    if __package__:
        from .bathroom_relations import validate_config as validate_bathroom
    else:
        from bathroom_relations import validate_config as validate_bathroom
    result['bathroom'] = validate_bathroom(result['bathroom'])
    if __package__:
        from .kitchen_relations import validate_config as validate_kitchen
    else:
        from kitchen_relations import validate_config as validate_kitchen
    result['kitchen']=validate_kitchen(result['kitchen'])
    if type(result['adaptive_relations']) is not bool:
        raise ValueError('residential_soft_layout.adaptive_relations must be boolean')
    if type(result['enabled']) is not bool:
        raise ValueError('residential_soft_layout.enabled must be boolean')
    for key, value in result.items():
        if key in ('enabled','adaptive_relations','bathroom','kitchen'):
            continue
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError('residential_soft_layout.' + key + ' must be positive and finite')
    for key, cap in [('max_complete_solutions',8), ('max_extra_nodes',1500),('max_scored_poses_per_domain',MAX_POSE_EVALUATIONS)]:
        if type(result[key]) is not int or result[key] > cap:
            raise ValueError('residential_soft_layout.' + key + ' exceeds finite integer cap')
    if result['max_extra_seconds'] > 3:
        raise ValueError('residential_soft_layout.max_extra_seconds exceeds 3 seconds')
    return result


def enabled(config):
    return bool(config and config['enabled'])


def _inner(plan, room_id):
    room = next(r for r in plan['rooms'] if r['room_id'] == room_id)
    wall = float(plan.get('wall_thickness_m', .2)) / 2 + .005
    a = room['bounds_m']
    return [a[0]+wall, a[1]+wall, a[2]-wall, a[3]-wall]


def _axis(front):
    axis = 0 if abs(front[0]) > abs(front[1]) else 1
    return axis, 1 if front[axis] >= 0 else -1


def _gap(pose, rows, inner, direction, bounds):
    """Clearance in an axis-aligned strip from the footprint to the first body."""
    axis, sign = _axis(direction)
    tangent = 1-axis
    box = bounds(pose)
    gap = inner[axis+2]-box[axis+2] if sign > 0 else box[axis]-inner[axis]
    for other in rows:
        if other['entity_id'] == pose['entity_id'] or other.get('role') == 'rug':
            continue
        if other.get('base_z_m',0) > 1.4:
            continue
        b = bounds(other)
        if min(box[tangent+2],b[tangent+2])-max(box[tangent],b[tangent]) <= 1e-6:
            continue
        if sign > 0 and b[axis+2] > box[axis+2]:
            gap = min(gap,max(0.,b[axis]-box[axis+2]))
        elif sign < 0 and b[axis] < box[axis]:
            gap = min(gap,max(0.,box[axis]-b[axis+2]))
    return max(0.,gap)


def _shortfall(gap, target):
    return max(0.,1.-gap/target)


def living_accessories_at_backwall(rows, inner, bounds, front_vector):
    """Prefer nearby floor decor toward the rear wall of a wall-backed sofa.

    Applies in any cardinal orientation. Furniture farther from the sofa and
    supported/bedside objects retain their own rules; this never rejects a pose.
    """
    from adaptive_relations import sofa_side_item, semantic
    total=0.
    sofas=[p for p in rows if semantic(p)=='sofa']
    for item in (p for p in rows if sofa_side_item(p)):
        b=bounds(item);costs=[]
        for sofa in sofas:
            front=front_vector(sofa);axis,sign=_axis(front);tangent=1-axis
            if abs(front[axis])<.99:continue
            sb=bounds(sofa)
            rear_gap=sb[axis]-inner[axis] if sign>0 else inner[axis+2]-sb[axis+2]
            if rear_gap>.65:continue
            side_gap=max(sb[tangent]-b[tangent+2],b[tangent]-sb[tangent+2])
            depth_gap=max(sb[axis]-b[axis+2],b[axis]-sb[axis+2])
            if not -.05<=side_gap<=.8 or depth_gap>.25:continue
            gap=b[axis]-inner[axis] if sign>0 else inner[axis+2]-b[axis+2]
            costs.append(1.5*max(0.,gap-.10))
        total+=min(costs,default=0.)
    return total


def bedroom_entry_sightline(rows, room_id, plan, bounds):
    """Penalize beds in the inward doorway strip; never reject a layout.

    Five parallel rays across each aperture estimate 'straight in front of the
    door'. Tall storage may screen a ray. This is an AABB ranking proxy, not a
    statement of photographic privacy, material opacity or door-leaf occlusion.
    Explicit user placements retain authority even when their score is worse.
    """
    room = next((r for r in plan.get('rooms',[]) if r['room_id']==room_id),None)
    if room is None:
        return 0.
    room_box = room['bounds_m']
    total = 0.
    for bed in (r for r in rows if r.get('role')=='bed'):
        bb = bounds(bed)
        worst = 0.
        for door in plan.get('doors',[]):
            interval = door.get('door_interval_m')
            if room_id not in door.get('room_ids',[]) or not interval or door.get('wall_orientation') not in ('H','V'):
                continue
            axis = 0 if door['wall_orientation']=='V' else 1
            tangent = 1-axis
            line = door['wall_line_m']
            sign = 1 if line < (room_box[axis]+room_box[axis+2])/2 else -1
            near = bb[axis] if sign>0 else bb[axis+2]
            bed_distance = sign*(near-line)
            if bed_distance <= 0:
                continue
            visible = 0
            for fraction in (.1,.3,.5,.7,.9):
                lateral = interval[0]+fraction*(interval[1]-interval[0])
                if not bb[tangent] <= lateral <= bb[tangent+2]:
                    continue
                blocked = False
                for other in rows:
                    if other['entity_id']==bed['entity_id'] or other.get('role') not in ('wardrobe','cabinet','bookcase','screen'):
                        continue
                    dimensions = other.get('dimensions_m') or [0,0,0]
                    if other.get('base_z_m',0)>1.2 or other.get('base_z_m',0)+dimensions[2]<1.2:
                        continue
                    ob = bounds(other)
                    distance = sign*((ob[axis] if sign>0 else ob[axis+2])-line)
                    if 0<distance<bed_distance and ob[tangent]<=lateral<=ob[tangent+2]:
                        blocked = True
                        break
                visible += not blocked
            worst = max(worst,visible/5.)
        total += worst
    # Seeing a bed's foot is a smaller preference than exposing its head.
    return .5*total


def bedroom_entry_headboard(rows, room_id, plan, bounds, front_vector):
    """Prefer the bed head farther from and less aligned with bedroom entry.

    Native front vectors point toward the foot; the opposite bbox edge is the
    head. This ranking is geometric only and does not certify sight obstruction.
    """
    total=0.
    for bed in (r for r in rows if r.get('role')=='bed'):
        bb=bounds(bed);front=front_vector(bed);axis,sign=_axis(front)
        head=[(bb[i]+bb[i+2])/2 for i in (0,1)]
        head[axis]=bb[axis] if sign>0 else bb[axis+2]
        worst=0.
        for door in plan.get('doors',[]):
            interval=door.get('door_interval_m')
            if room_id not in door.get('room_ids',[]) or not interval or door.get('wall_orientation') not in ('H','V'):continue
            normal=0 if door['wall_orientation']=='V' else 1
            tangent=1-normal
            entry=[0.,0.];entry[normal]=door['wall_line_m'];entry[tangent]=sum(interval)/2
            distance=math.hypot(head[0]-entry[0],head[1]-entry[1])
            alignment=1./(1.+abs(head[tangent]-entry[tangent])/(distance+.1))
            worst=max(worst,2.*alignment/(1.+distance))
        total+=worst
    return total


def chair_slot_points(chair, table, bounds, front_vector):
    """At most three slots for this yaw: centered or a pair on the table edge.

    Points are in the table footprint frame; source chair dimensions and front
    determine its offset. All existing collision/relation checks still run.
    """
    axis, sign = _axis(front_vector(chair))
    tangent = 1-axis
    tb = bounds(table)
    local = bounds(dict(chair,center_xy_m=[0.,0.]))
    normal = tb[axis]-local[axis+2]-.04 if sign > 0 else tb[axis+2]-local[axis]+.04
    center = (tb[tangent]+tb[tangent+2])/2
    half = (tb[tangent+2]-tb[tangent])/4
    values = [center]
    # Paired slots cannot overlap each other and stay within the table edge.
    width = local[tangent+2]-local[tangent]
    if 2*half >= width+.04 and 2*half >= width:
        values += [center-half,center+half]
    points = []
    for value in values:
        point = [0.,0.]
        point[axis],point[tangent] = normal,value
        points.append(point)
    return points


def chair_group_templates(chair, table, count, bounds, front_vector):
    """Finite *whole* groups, labelled in the existing chair-symmetry order.

    Independent zero-cost center/paired slots can trap DFS after it commits an
    upper slot for the smallest chair ID. A template couples those decisions,
    while leaving every non-template pose in the ordinary fallback domain.
    """
    sides={}
    for yaw in (0.,90.,180.,270.):
        pose=dict(chair,yaw_deg=yaw)
        axis,sign=_axis(front_vector(pose))
        sides[axis,sign]=[dict(center_xy_m=p,yaw_deg=yaw) for p in chair_slot_points(pose,table,bounds,front_vector)]
    templates={}
    if count==4:
        templates['four_edges']=[slots[0] for slots in sides.values()]
        for axis in (0,1):
            a,b=sides[axis,-1],sides[axis,1]
            if len(a)==len(b)==3:
                tangent=1-axis
                tb=bounds(table)
                center=(tb[tangent]+tb[tangent+2])/2
                locals_=[bounds(dict(chair,center_xy_m=[0.,0.],yaw_deg=side[0]['yaw_deg'])) for side in (a,b)]
                width=max(local[tangent+2]-local[tangent] for local in locals_)
                # Quarter-edge seats and compact paired seats, each with five
                # bounded tangent shifts. These are candidate arrangements, not
                # symmetry requirements. Native edge/opening checks remain final.
                spreads=sorted({(tb[tangent+2]-tb[tangent])/4,(width+.06)/2})
                for spread in spreads:
                    for shift in (0.,-.10,.10,-.20,.20):
                        slots=[]
                        for side,local in zip((a,b),locals_):
                            for sign in (-1,1):
                                point=list(side[0]['center_xy_m'])
                                point[tangent]=center+sign*spread+shift
                                if point[tangent]+local[tangent]<tb[tangent]-1e-9 or point[tangent]+local[tangent+2]>tb[tangent+2]+1e-9:break
                                slots.append(dict(center_xy_m=point,yaw_deg=side[0]['yaw_deg']))
                        if len(slots)==4:
                            templates['paired_%d_%.6f_%.2f'%(axis,spread,shift)]=slots
    elif count==2:
        for axis in (0,1):
            templates['opposite_'+str(axis)]=[sides[axis,-1][0],sides[axis,1][0]]
    # Exactly the rounded key used by functional_layout.chair_symmetry_errors.
    return {name:sorted(slots,key=lambda p:(round(p['center_xy_m'][0],4),
                    round(p['center_xy_m'][1],4),round(p['yaw_deg']%360,4))) for name,slots in templates.items()}


def chair_template_points(chair, table, bounds, front_vector):
    ids=table.get('_residential_chair_ids') or []
    if chair['entity_id'] not in ids:return []
    index=sorted(ids).index(chair['entity_id'])
    return [slot['center_xy_m'] for slots in chair_group_templates(chair,table,len(ids),bounds,front_vector).values()
            for slot in [slots[index]] if abs((slot['yaw_deg']-chair['yaw_deg']+180)%360-180)<1e-6]


def _template_prior(name, table, count, bounds):
    tb=bounds(table)
    width,depth=tb[2]-tb[0],tb[3]-tb[1]
    if count!=4 or max(width,depth)/max(min(width,depth),1e-6)<1.4:return 0.
    preferred='paired_'+str(1 if width>depth else 0)+'_'
    return 0. if name.startswith(preferred) else .10 if name=='four_edges' else .20


def _template_assignment_penalty(table, chairs, bounds, front_vector):
    ids=table.get('_residential_chair_ids')
    if not ids or len(ids) not in (2,4):return 0.
    ids=sorted(ids)
    errors={}
    available=None
    for chair in chairs:
        if chair['entity_id'] not in ids:continue
        templates=chair_group_templates(chair,table,len(ids),bounds,front_vector)
        available=set(templates) if available is None else available & set(templates)
        index=ids.index(chair['entity_id'])
        for name,slots in templates.items():
            wanted=slots[index]
            displacement=min(1.,math.dist(chair['center_xy_m'],wanted['center_xy_m'])/.30)
            turn=abs((chair['yaw_deg']-wanted['yaw_deg']+180)%360-180)/180
            errors[name]=errors.get(name,0.)+displacement+turn
    # Keep the prior and slot fit attached to the SAME template. Taking their
    # separate minima would let a centered first seat borrow the zero prior of
    # the paired template while actually matching the four-edge template.
    return min((errors[name]/len(ids)+_template_prior(name,table,len(ids),bounds) for name in available or ()),default=0.)


def _seating_penalty(table, chairs, bounds, front_vector):
    if not chairs:
        return 0.
    counts = [0]*4
    slot_error = 0.
    for chair in chairs:
        axis, sign = _axis(front_vector(chair))
        counts[axis*2+(sign>0)] += 1
        slots = chair_slot_points(chair,table,bounds,front_vector)
        slot_error += min(1.,min(math.dist(chair['center_xy_m'],p) for p in slots)/.3)
    expected = table.get('_residential_chair_count',len(chairs))
    priors = None
    if expected == 4:
        targets = [(1,1,1,1),(2,2,0,0),(0,0,2,2)]
        tb=bounds(table)
        width,depth=tb[2]-tb[0],tb[3]-tb[1]
        if max(width,depth)/max(min(width,depth),1e-6)>=1.4:
            # Long tables favor two seats along each long edge; all-four-edge
            # seating stays available with a small soft cost.
            priors = [.10,.20 if width>depth else 0.,0. if width>depth else .20]
    elif expected == 2:
        targets = [(1,1,0,0),(0,0,1,1)]
    else:
        return slot_error/max(len(chairs),1)*.25
    if table.get('_residential_chair_ids'):
        priors = None  # The coherent template penalty includes its own prior.
    excess = min(sum(max(0,n-t) for n,t in zip(counts,target))/expected+prior
                 for target,prior in zip(targets,priors or [0.]*len(targets)))
    if table.get('_residential_chair_ids'):
        return excess+_template_assignment_penalty(table,chairs,bounds,front_vector)
    return excess + .25*slot_error/max(len(chairs),1)


def _table_lookahead(table, rows, inner, config, bounds, front_vector, structure_blocked=None):
    """Finite anchor lookahead using a measured child candidate, never nominal scaling."""
    shape = table.get('_residential_chair_shape')
    count = table.get('_residential_chair_count')
    if not shape or count not in (2,4):
        return 0.
    chair = dict(shape,entity_id='__seat_lookahead__',role='dining_chair',room_id=table['room_id'],
                 center_xy_m=[0.,0.],yaw_deg=0.,base_z_m=0.)
    alternatives=[]
    for name,slots in chair_group_templates(chair,table,count,bounds,front_vector).items():
        costs=[]
        for slot in slots:
            pose = dict(chair,**slot)
            b = bounds(pose)
            outside = max(inner[0]-b[0],inner[1]-b[1],b[2]-inner[2],b[3]-inner[3],0.)
            rear = _gap(pose,rows,inner,[-x for x in front_vector(pose)],bounds)
            overlap = any(min(b[2],bounds(o)[2]) > max(b[0],bounds(o)[0])+1e-6
                          and min(b[3],bounds(o)[3]) > max(b[1],bounds(o)[1])+1e-6
                          for o in rows if o['entity_id'] != table['entity_id'] and o.get('role') != 'rug')
            blocked=bool(structure_blocked and structure_blocked(pose))
            costs.append(_shortfall(rear,config['chair_rear_m'])+min(1.,outside/.4)+(1. if overlap or blocked else 0.))
        alternatives.append(sum(costs)/count+_template_prior(name,table,count,bounds))
    return min(alternatives,default=0.)


def _bedside_routes(rows, room_id, plan, inner, config, bounds, front_vector):
    beds = [p for p in rows if p.get('role') == 'bed']
    if not beds:
        return 0.
    radius = config['bedside_route_width_m']/2
    obstacles = tuple(sorted(tuple(bounds(p)) for p in rows if p.get('role') not in SEAT_ROLES|{'rug'}
                 and p.get('base_z_m',0) < 1.4))
    starts = []
    for door in plan.get('doors',[]):
        if room_id not in door.get('room_ids',[]):
            continue
        interval = door.get('door_interval_m')
        if not interval:
            continue
        axis = 0 if door.get('wall_orientation') == 'V' else 1
        tangent = 1-axis
        point = [0.,0.]
        point[tangent] = sum(interval)/2
        line = door['wall_line_m']
        point[axis] = inner[axis]+radius+.01 if line < (inner[axis]+inner[axis+2])/2 else inner[axis+2]-radius-.01
        starts.append(tuple(point))
    if not starts:
        return 0.  # Missing entry evidence is not a blocked-route claim.
    targets = []
    for bed in beds:
        axis,_ = _axis(front_vector(bed))
        lateral = 1-axis
        bb = bounds(bed)
        sides = set()
        for night in rows:
            target = night.get('_layout_parent_id') or night.get('front_target_entity_id')
            if target == bed['entity_id'] and (night.get('_layout_kind') == 'bedside' or 'nightstand' in night.get('layout_relation','')):
                sides.add(1 if night['center_xy_m'][lateral] > bed['center_xy_m'][lateral] else -1)
        if bed.get('_residential_bedside_count',0)>=2:
            sides.update((-1,1))
        elif not sides and bed.get('_residential_bedside_count')==1:
            # The planned bedside sign is relative to the bed's head/right.
            front=front_vector(bed)
            right=[-front[1],front[0]]
            sides.add(1 if bed.get('_residential_bedside_sign',1)*right[lateral]>=0 else -1)
        # The desired sides are the attached bedside positions, not any easy side.
        for sign in sides:
            point = list(bed['center_xy_m'])
            point[lateral] = bb[lateral+2]+radius+.01 if sign > 0 else bb[lateral]-radius-.01
            targets.append(tuple(point))
    return _route_failure_count(tuple(inner),obstacles,tuple(starts),tuple(targets),radius)


@lru_cache(maxsize=2048)
def _route_failure_count(inner, obstacles, starts, targets, radius):
    """Cache only immutable geometry/results; chair/decor yaws share the key."""
    if not targets:return 0.
    from shapely.geometry import Point, box
    from shapely.ops import unary_union
    free=box(*inner).difference(unary_union([box(*b) for b in obstacles])).buffer(-radius,join_style=2)
    components=list(free.geoms) if free.geom_type=='MultiPolygon' else [free]
    reachable=[c for c in components if any(c.covers(Point(start)) for start in starts)]
    return float(sum(not any(c.covers(Point(point)) for c in reachable) for point in targets))


def _kitchen_sequence(rows, config, bounds):
    by_id = {p['entity_id']:p for p in rows}
    penalty = 0.
    for sink in rows:
        parent_id = sink.get('supported_by_entity_id') or sink.get('support_entity_id')
        if sink.get('role') not in {'kitchen_sink','sink'} or parent_id not in by_id:
            continue
        counter = by_id[parent_id]
        cb,sb = bounds(counter),bounds(sink)
        axis = 0 if cb[2]-cb[0] >= cb[3]-cb[1] else 1
        tangent = 1-axis
        for stove in rows:
            if stove.get('role') not in {'oven','cooktop','stove'}:
                continue
            if (stove.get('floor_range_counter_id') or stove.get('supported_by_entity_id') or stove.get('support_entity_id')) != parent_id:
                continue
            ob = bounds(stove)
            if min(ob[tangent+2],cb[tangent+2]) <= max(ob[tangent],cb[tangent]):
                continue
            low,high = (sb[axis+2],ob[axis]) if ob[axis] >= sb[axis+2] else (ob[axis+2],sb[axis])
            intervals = [(max(low,cb[axis]),min(high,cb[axis+2]))]
            for other in rows:
                if other['entity_id'] in {parent_id,sink['entity_id'],stove['entity_id']}:
                    continue
                if (other.get('supported_by_entity_id') or other.get('support_entity_id')) != parent_id:
                    continue
                b = bounds(other)
                intervals = [(a,min(z,b[axis])) for a,z in intervals if a < min(z,b[axis])] + [
                    (max(a,b[axis+2]),z) for a,z in intervals if max(a,b[axis+2]) < z]
            available = max([max(0.,b-a) for a,b in intervals] or [0.])
            penalty += _shortfall(available,config['kitchen_prep_m'])
    return penalty


def room_penalty(assigned, room_id, plan, config, bounds, front_vector, lookahead=False, structure_blocked=None):
    rows = [p for p in assigned.values() if p.get('room_id') == room_id]
    inner = _inner(plan,room_id)
    if __package__:
        from .bathroom_relations import active as bathroom_active, evaluate as bathroom_evaluate
    else:
        from bathroom_relations import active as bathroom_active, evaluate as bathroom_evaluate
    bath_active = bathroom_active(plan,room_id,config.get('bathroom'))
    terms = dict(seating_group=0.,chair_rear=0.,armchair_front=0.,toilet_sides=0.,bedside_route=0.,kitchen_sequence=0.,table_lookahead=0.)
    for pose in rows:
        role = pose.get('role')
        front = front_vector(pose)
        if role in PULL_OUT_SEAT_ROLES:
            terms['chair_rear'] += _shortfall(_gap(pose,rows,inner,[-x for x in front],bounds),config['chair_rear_m'])
        if role == 'armchair':
            # Fixed lounge chairs need access at their front, not pull-out space
            # behind their backrest. This stays a preference over the full domain.
            terms['armchair_front'] += config['armchair_front_weight']*_shortfall(
                _gap(pose,rows,inner,front,bounds),config['armchair_front_m'])
        if role == 'toilet' and not bath_active:
            side = [-front[1],front[0]]
            terms['toilet_sides'] += sum(_shortfall(_gap(pose,rows,inner,[s*x for x in side],bounds),config['toilet_side_m']) for s in (-1,1))
        if role == 'dining_table':
            chairs = [p for p in rows if p.get('role') in SEAT_ROLES
                      and (p.get('_layout_parent_id') or p.get('front_target_entity_id')) == pose['entity_id']]
            terms['seating_group'] += _seating_penalty(pose,chairs,bounds,front_vector)
            if lookahead and not chairs:
                terms['table_lookahead'] += _table_lookahead(pose,rows,inner,config,bounds,front_vector,structure_blocked)
    terms['living_accessories_at_backwall'] = living_accessories_at_backwall(rows,inner,bounds,front_vector)
    terms['bedside_route'] = _bedside_routes(rows,room_id,plan,inner,config,bounds,front_vector)
    terms['bedroom_entry_sightline'] = bedroom_entry_sightline(rows,room_id,plan,bounds)
    terms['bedroom_entry_headboard'] = bedroom_entry_headboard(rows,room_id,plan,bounds,front_vector)
    if __package__:
        from .kitchen_relations import evaluate as kitchen_evaluate, active as kitchen_active
    else:
        from kitchen_relations import evaluate as kitchen_evaluate, active as kitchen_active
    kitchen=kitchen_evaluate(rows,room_id,plan,inner,bounds,front_vector,config.get('kitchen'))
    terms['kitchen_sequence'] = 0. if kitchen_active(plan,room_id,config.get('kitchen')) else _kitchen_sequence(rows,config,bounds)
    terms.update(kitchen['terms'])
    bathroom = bathroom_evaluate(rows,room_id,plan,inner,bounds,front_vector,config.get('bathroom')) if bath_active else None
    if bathroom:terms.update(bathroom['terms'])
    if config.get('adaptive_relations'):
        from adaptive_relations import living_relation_terms
        from bedroom_relations import room_terms as bedroom_terms
        terms.update(bedroom_terms(rows,inner,bounds,front_vector,plan))
        for pose in rows:
            for key,value in living_relation_terms(pose,rows,bounds,front_vector).items():
                terms[key]=terms.get(key,0.)+value
    result = dict(terms={k:round(v,6) for k,v in terms.items()},weighted=round(config['weight']*sum(terms.values()),6),
                  geometry_basis='search_native_aabb_proxy_soft_only')
    if bathroom:result['bathroom']=bathroom
    if kitchen['terms']:result['kitchen']=kitchen
    return result


class RoomImprovement:
    """Keep the first valid room, then at most seven other complete rooms."""
    def __init__(self, config, room_id):
        self.config,self.room_id = config,room_id
        self.assignments = self.chosen = self.baseline = self.best = None
        self.count = 0
        self.started = self.nodes = None
        self.reason = None

    def consider(self, assignments, chosen, penalty, now, nodes):
        if self.baseline is None:
            self.baseline = copy.deepcopy(penalty)
            self.started,self.nodes = now,nodes
        self.count += 1
        if self.best is None or penalty['weighted'] < self.best['weighted']-1e-9:
            self.best = copy.deepcopy(penalty)
            self.assignments = copy.deepcopy(assignments)
            self.chosen = {eid:(candidate,self.assignments[eid],evidence)
                           for eid,(candidate,_,evidence) in chosen.items()}

    def stop_reason(self, now, nodes):
        if self.baseline is None:
            return None
        if self.reason:
            return self.reason
        if self.count >= self.config['max_complete_solutions']:
            return 'max_complete_solutions'
        if nodes-self.nodes >= self.config['max_extra_nodes']:
            return 'max_extra_nodes'
        if now-self.started >= self.config['max_extra_seconds']:
            return 'max_extra_seconds'
        if self.best['weighted'] <= 1e-9:
            return 'zero_soft_penalty'
        return None

    def report(self):
        return dict(baseline_penalty=self.baseline,chosen_penalty=self.best,complete_solutions=self.count,
                    stop_reason=self.reason or 'domain_exhausted',first_feasible_retained=self.baseline is not None)
