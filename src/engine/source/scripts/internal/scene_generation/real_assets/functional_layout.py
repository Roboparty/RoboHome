"""Typed geometry for existing furniture relationships; no slot-size authority."""
import math


def augment(entities,relations):
    by_id={e['entity_id']:e for e in entities}
    bedside_counts={}
    for e in entities:
        target=e.get('front_target_entity_id');text=e.get('layout_relation','')
        if 'stir_fry_cooktop_on_counter' in text:
            parent_id=e.get('supported_by_entity_id') or e.get('support_entity_id')
            if parent_id in by_id:
                relations.append({'kind':'aligned_front','subject':e['entity_id'],'object':parent_id,
                    'source':'cooktop_controls_share_counter_access_side'})
        if target in by_id and e['role']=='dining_chair':
            e['_layout_parent_id']=target;e['_layout_kind']='chair'
            relations.append({'kind':'chair_at_target','subject':e['entity_id'],'object':target,
                              'source':'original_front_target_and_chair_function'})
        elif target in by_id and e['role']=='side_table' and 'nightstand' in text:
            e['_layout_parent_id']=target;e['_layout_kind']='bedside'
            parent=by_id[target];old_side=parent.get('wall_anchor')
            head={'E':(1,0),'W':(-1,0),'N':(0,1),'S':(0,-1)}.get(old_side)
            if head is not None:
                right=(head[1],-head[0]);delta=[e['center_xy_m'][i]-parent['center_xy_m'][i] for i in (0,1)]
                e['_bedside_sign']=1 if sum(delta[i]*right[i] for i in (0,1))>=0 else -1
            else:
                # An adaptive bed has no wall until placement. Number its
                # bedside preferences in the bed's local frame, not from the
                # procedural placeholder positions. Native poses still offer
                # the other side for automatic furniture.
                e['_bedside_sign']=1 if bedside_counts.get(target,0)%2==0 else -1
            bedside_counts[target]=bedside_counts.get(target,0)+1
            relations.append({'kind':'bedside','subject':e['entity_id'],'object':target,
                'source':'nightstand_back_flush_with_bed_head_wall; original front_target is the spatial parent used by the existing bedside reflow'})
        if 'vanity_table_at_bed_foot_wall' in text:
            parent=next(p for p in entities if p['room_id']==e['room_id'] and p['role']=='bed')
            e['_layout_parent_id']=parent['entity_id'];e['_layout_kind']='bed_foot'
            relations.append({'kind':'bed_foot','subject':e['entity_id'],'object':parent['entity_id'],'source':text})
        if e['role']=='range_hood' and 'above_wok_cooktop' in text:
            target=next(p for p in entities if p['room_id']==e['room_id'] and p['role']=='oven')
            e['_layout_parent_id']=target['entity_id'];e['_layout_kind']='hood'
            relations.append({'kind':'above','subject':e['entity_id'],'object':target['entity_id'],'source':text})
            relations.append({'kind':'aligned_front','subject':e['entity_id'],'object':target['entity_id'],
                'source':'hood_controls_share_cooktop_access_side'})
        if e['role']=='rug':
            choices=[p for p in entities if p['room_id']==e['room_id'] and p['role'] in {'bed','dining_table','sofa'}]
            if choices:
                parent=choices[0];e['_layout_parent_id']=parent['entity_id'];e['_layout_kind']='rug'
                relations.append({'kind':'under_center','subject':e['entity_id'],'object':parent['entity_id'],'source':'existing_room_rug_function'})
                e['_layout_targets']=[parent['entity_id']]
                if 'sofa_coffee_table_group' in text:
                    coffee=next(p for p in entities if p['room_id']==e['room_id'] and p['role']=='coffee_table')
                    e['_layout_targets'].append(coffee['entity_id'])
                    relations.append({'kind':'under_center','subject':e['entity_id'],'object':coffee['entity_id'],'source':text})
    for target in entities:
        chairs=[e for e in entities if e.get('_layout_parent_id')==target['entity_id'] and e.get('_layout_kind')=='chair']
        if target['role']=='dining_table' and len(chairs)==2:
            relations.append({'kind':'opposite_seats','subject':chairs[0]['entity_id'],'object':chairs[1]['entity_id'],
                              'target':target['entity_id'],'source':'original_two_chair_dining_group'})


def dependency_ready(entity,assigned):
    return (all(not entity.get(k) or entity[k] in assigned for k in ('supported_by_entity_id','support_entity_id','_layout_parent_id'))
            and all(target in assigned for target in entity.get('_layout_targets',[])))


def order_priority(entity,assigned,semantic_key):
    role=semantic_key(entity);parent=assigned.get(entity.get('supported_by_entity_id') or entity.get('support_entity_id'))
    if role=='kitchen_sink' and parent and parent.get('native_kitchen_pair'):return -3
    if role=='cooktop':return -2
    if role=='range_hood':return -1
    if role=='upper_cabinet':return 0
    if entity.get('_layout_kind') in {'chair','bedside','bed_foot'}:return 1
    if role in {'bed','dining_table','sofa','kitchen_counter'}:return 0
    if role in {'media_console','wardrobe','desk','vanity','bookcase','refrigerator','sink','toilet'}:return 2
    if entity.get('supported_by_entity_id') or entity.get('support_entity_id'):return 4
    if role=='rug':return 5
    return 3


def head_side(pose,front_vector):
    # The binding contract defines a bed's functional front at its foot.
    # The headboard is therefore on the opposite side of that vector.
    front=[-v for v in front_vector(pose)]
    return ('E' if front[0]>0 else 'W') if abs(front[0])>abs(front[1]) else ('N' if front[1]>0 else 'S')


def requires_wall_back(entity):
    from source_support import explicit_wall_mount
    text=entity.get('layout_relation','')
    return (not (entity.get('supported_by_entity_id') or entity.get('support_entity_id'))
        and (explicit_wall_mount(entity) or any(term in text for term in ('back_against_wall','fixed_counter_run','media_console_on_solid_wall','vanity_table_at_bed_foot_wall'))))


COUNTER_COOKTOP_MAX_HEIGHT_M = .25
FLOOR_RANGE_HEIGHT_M = (.75, 1.10)
FLOOR_RANGE_MAX_DEPTH_M = .90
FLOOR_RANGE_WIDTH_M = (.45, 1.30)
FLOOR_RANGE_COUNTER_GAP_M = .12


def cooking_appliance_mode(dimensions):
    """'counter_cooktop', 'floor_range' or None, from the measured [x, y, z] size alone."""
    if not (isinstance(dimensions, (list, tuple)) and len(dimensions) == 3
            and all(type(v) in (int, float) and v == v and v > 0 for v in dimensions)):
        return None
    height = dimensions[2]
    depth, width = sorted(dimensions[:2])
    if height <= COUNTER_COOKTOP_MAX_HEIGHT_M:
        return 'counter_cooktop'
    if (FLOOR_RANGE_HEIGHT_M[0] <= height <= FLOOR_RANGE_HEIGHT_M[1]
            and FLOOR_RANGE_WIDTH_M[0] <= depth <= FLOOR_RANGE_MAX_DEPTH_M and width <= FLOOR_RANGE_WIDTH_M[1]):
        return 'floor_range'
    return None


def floor_range_entity(entity,candidate):
    """The entity as the room search must see it for THIS candidate: a free-standing range loses its counter parent."""
    parent=entity.get('supported_by_entity_id') or entity.get('support_entity_id')
    if (not parent or entity.get('role')!='oven'
            or cooking_appliance_mode(candidate.get('dimensions_m'))!='floor_range'):
        return entity
    effective={k:v for k,v in entity.items() if k not in ('supported_by_entity_id','support_entity_id')}
    relation=str(effective.get('layout_relation','')).replace('stir_fry_cooktop_on_counter','').strip()
    effective.update(base_z_m=0.,floor_range_counter_id=parent,
        layout_relation=(relation+' wall_flush_back front_clearance_m=0.60 floor_standing_range').strip())
    return effective


def apply_floor_range_pose(selected,pose):
    """Bind step for a free-standing range. The original request entity still names the counter as its support; once the room
    search has placed it on the floor, that link must go, or later stages treat it as a counter-top cooktop at floor height.
    Returns True when the pose was a floor-range pose (and `selected` was changed)."""
    if not pose.get('floor_range_counter_id'):return False
    for key in ('supported_by_entity_id','support_entity_id'):
        selected.pop(key,None)
    selected['base_z_m']=pose.get('base_z_m',0.)
    selected['layout_relation']=pose.get('layout_relation')
    selected['floor_range_counter_id']=pose['floor_range_counter_id']
    selected['cooking_appliance_mode']='floor_range'
    # the authored 'on_top' relation would otherwise make the saved-scene support contract expect a surface parent
    selected['support_type']='floor'
    return True


def floor_range_run_errors(pose,assigned,bounds):
    """A free-standing range stands in the counter's run: same wall, touching or within a hand's width of it."""
    counter=assigned.get(pose.get('floor_range_counter_id')) if pose.get('floor_range_counter_id') else None
    if counter is None:return []
    a,b=bounds(pose),bounds(counter)
    gap=max(a[0]-b[2],b[0]-a[2],a[1]-b[3],b[1]-a[3],0.)
    if counter.get('wall_anchor') and pose.get('wall_anchor') and counter['wall_anchor']!=pose['wall_anchor']:
        return [{'reason':'floor_range_not_in_counter_run','other':counter['entity_id'],'detail':'different_wall'}]
    if gap>FLOOR_RANGE_COUNTER_GAP_M:
        return [{'reason':'floor_range_not_in_counter_run','other':counter['entity_id'],'gap_m':round(gap,4)}]
    return []


STOVE_FRIDGE_MIN_GAP_M = .10
COOKING_ROLES = frozenset({'oven', 'cooktop', 'stove'})


def compact_kitchen_level(entity, compact_kitchen=None):
    """Relax only explicitly named rooms; missing, zero or invalid settings do nothing."""
    if not isinstance(compact_kitchen, dict):
        return 0
    level = compact_kitchen.get('level', 0)
    rooms = compact_kitchen.get('room_ids', [])
    if (type(level) is not int or level not in (1, 2, 3)
            or not isinstance(rooms, (list, tuple)) or entity.get('room_id') not in rooms):
        return 0
    return level


def stove_fridge_errors(pose, assigned, bounds, compact_kitchen=None):
    """A stove (counter cooktop or free-standing range) and a refrigerator of one kitchen keep a minimum gap."""
    role = pose.get('role')
    if role in COOKING_ROLES:
        others = [o for o in assigned.values() if o.get('role') == 'refrigerator']
    elif role == 'refrigerator':
        others = [o for o in assigned.values() if o.get('role') in COOKING_ROLES]
    else:
        return []
    a = bounds(pose); errors = []
    minimum_gap = .05 if compact_kitchen_level(pose, compact_kitchen) >= 2 else STOVE_FRIDGE_MIN_GAP_M
    for other in others:
        if other.get('room_id') != pose.get('room_id'):
            continue
        b = bounds(other)
        gap = (max(a[0] - b[2], b[0] - a[2], 0.) ** 2 + max(a[1] - b[3], b[1] - a[3], 0.) ** 2) ** .5
        if gap < minimum_gap - 1e-9:
            errors.append({'reason': 'stove_fridge_too_close', 'other': other['entity_id'], 'gap_m': round(gap, 4)})
    return errors


def requires_wall_flush(entity):
    """Conventional layout: these fixtures stand with their back on a wall. Opt-in through layout_relation, so it does not
    need the single measured wall mesh that requires_wall_back() aligns to."""
    return (not (entity.get('supported_by_entity_id') or entity.get('support_entity_id'))
            and 'wall_flush_back' in str(entity.get('layout_relation','')))


def window_overlap_allowance(entity):
    """Metres by which an opt-in fixture's top may rise into a window's visible height (a counter under a window)."""
    import re
    match=re.search(r'window_sill_overlap_m=([0-9.]+)',str(entity.get('layout_relation','')))
    return float(match.group(1)) if match else 0.


def chair_symmetry_errors(pose,assigned):
    """Identical chairs of one table are interchangeable: accept only the ordering where the chair with the larger id also has
    the larger (x, y, yaw). Every feasible arrangement has exactly one such labelling, so nothing feasible is lost."""
    parent=pose.get('_layout_parent_id')
    if pose.get('_layout_kind')!='chair' or not parent:return []
    key=lambda p:(round(p['center_xy_m'][0],4),round(p['center_xy_m'][1],4),round(p['yaw_deg']%360,4))
    for other in assigned.values():
        if (other.get('_layout_kind')=='chair' and other.get('_layout_parent_id')==parent
                and other['entity_id']!=pose['entity_id'] and other.get('asset_id')==pose.get('asset_id')
                and other.get('dimensions_m')==pose.get('dimensions_m')):
            if (pose['entity_id']>other['entity_id'])!=(key(pose)>key(other)):
                return [{'reason':'chair_symmetry','other':other['entity_id']}]
    return []


def chair_edge_offsets(parent_box,local,axis,center,step,configured):
    """Chair centres along the tangent axis: the configured offsets plus the whole table edge every `step` metres.

    parent_box/local are [x0,y0,x1,y1] boxes (table in the room, chair about its own centre). A chair may stand anywhere its
    own extent stays within the table's extent on that axis; its ends are always included."""
    offsets={float(value) for value in configured}
    if step:
        step=float(step)
        low=parent_box[axis]-local[axis]-center
        high=parent_box[axis+2]-local[axis+2]-center
        if high>=low:
            offsets.update((low,high))
            offsets.update(low+index*step for index in range(int((high-low)/step)+1))
    return sorted(offsets,key=lambda value:(abs(value),value))


# ----- single-room layout loss (same terms and weights as the generator's residential constraint-first loss) -----
LAYOUT_LOSS_WEIGHTS = {'L_glo': 2.2, 'L_pos': 1.2, 'L_dis': 2.0, 'L_ali': .8, 'L_rot': 1.3}
WALL_BACKED_ROLES = frozenset({'bed', 'wardrobe', 'cabinet', 'desk', 'sink', 'refrigerator', 'toilet', 'shower', 'bathtub', 'sofa',
                               'television', 'media_console'})
CENTRE_ROLES = frozenset({'dining_table', 'rug'})
CENTRE_MIN_ROOM_SIDE_M = 2.5
# role pair -> comfortable gap range (m) between the two footprints
PAIR_GAP_M = {('coffee_table', 'sofa'): (.25, .60), ('television', 'sofa'): (1.8, 4.5), ('media_console', 'sofa'): (1.8, 4.5),
              ('side_table', 'bed'): (0., .20), ('dining_chair', 'dining_table'): (0., .12)}
# role pair -> the entity should sit on the other one's front axis
PAIR_AXIS = {('coffee_table', 'sofa'), ('television', 'sofa'), ('media_console', 'sofa')}


def _rect_gap(a, b):
    return max(a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3], 0.)


def layout_loss(pose, entity, assigned, inner, bounds, front_vector, enabled=None):
    """Per-term values in [0, 1] and their weighted sum for one candidate pose. Reads only poses already assigned in the room."""
    role = pose.get('role')
    box = bounds(pose)
    width, depth = max(inner[2] - inner[0], 1e-6), max(inner[3] - inner[1], 1e-6)
    terms = dict.fromkeys(LAYOUT_LOSS_WEIGHTS, 0.)
    try:
        front = front_vector(pose)
    except Exception:
        front = None
    back = None
    if front is not None:
        back = ('W' if front[0] > 0 else 'E') if abs(front[0]) > abs(front[1]) else ('S' if front[1] > 0 else 'N')
    if role in WALL_BACKED_ROLES and back is not None:
        gap = {'W': box[0] - inner[0], 'S': box[1] - inner[1], 'E': inner[2] - box[2], 'N': inner[3] - box[3]}[back]
        terms['L_glo'] = min(1., max(0., gap) / min(width, depth))
        wanted = entity.get('wall_anchor')
        if wanted in ('W', 'E', 'N', 'S') and back in ('W', 'E', 'N', 'S'):
            terms['L_pos'] = 0. if wanted == back else 1. if {wanted, back} in ({'W', 'E'}, {'N', 'S'}) else .5
    elif role in CENTRE_ROLES and min(width, depth) >= CENTRE_MIN_ROOM_SIDE_M:
        cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
        diagonal = (width ** 2 + depth ** 2) ** .5 / 2
        terms['L_glo'] = min(1., ((pose['center_xy_m'][0] - cx) ** 2 + (pose['center_xy_m'][1] - cy) ** 2) ** .5 / diagonal)
    excess, pairs, off_axis, axes = 0., 0, 0., 0
    for other in assigned.values():
        if other.get('room_id') != pose.get('room_id') or other.get('entity_id') == pose.get('entity_id'):
            continue
        key = (role, other.get('role'))
        reverse = (other.get('role'), role)
        if key in PAIR_GAP_M or reverse in PAIR_GAP_M:
            low, high = PAIR_GAP_M.get(key) or PAIR_GAP_M[reverse]
            gap = _rect_gap(box, bounds(other))
            excess += (max(0., low - gap) + max(0., gap - high)) / max(high, 1e-6)
            pairs += 1
        if key in PAIR_AXIS:
            try:
                f = front_vector(other)
            except Exception:
                continue
            dx, dy = pose['center_xy_m'][0] - other['center_xy_m'][0], pose['center_xy_m'][1] - other['center_xy_m'][1]
            lateral = abs(dx * f[1] - dy * f[0])
            off_axis += min(1., lateral / max(.5 * max(other['dimensions_m'][:2]), 1e-6))
            axes += 1
    if pairs:
        terms['L_dis'] = min(1., excess / pairs)
    if axes:
        terms['L_ali'] = off_axis / axes
    target = assigned.get(entity.get('front_target_entity_id'))
    if target is not None and front is not None:
        if role == 'side_table' and (entity.get('_layout_kind') == 'bedside' or 'nightstand' in entity.get('layout_relation','')):
            # A bedside's target is its spatial parent, not the direction of
            # its drawers. Its access front follows the bed's foot direction.
            wanted = front_vector(target)
            terms['L_rot'] = math.acos(max(-1.,min(1.,sum(a*b for a,b in zip(front,wanted)))))/math.pi
        elif not ray_hits_box(pose['center_xy_m'], front, bounds(target)):
            dx, dy = target['center_xy_m'][0] - pose['center_xy_m'][0], target['center_xy_m'][1] - pose['center_xy_m'][1]
            norm = math.hypot(dx, dy) or 1.
            cosine = max(-1., min(1., (front[0] * dx + front[1] * dy) / norm))
            terms['L_rot'] = math.acos(cosine) / math.pi
    if enabled is not None:
        terms = {name: (value if name in enabled else 0.) for name, value in terms.items()}
    weighted = sum(LAYOUT_LOSS_WEIGHTS[name] * value for name, value in terms.items())
    return dict(terms={k: round(v, 5) for k, v in terms.items()}, weighted=round(weighted, 5))


def is_seat_facing_table(seat,table):
    """A dining seat facing a dining table. Decided from the two poses only, so the room search and the post-binding
    verification (which does not carry search-time flags) always agree."""
    return (seat.get('role')=='dining_chair' and table.get('role')=='dining_table'
            and (seat.get('binding_semantic_key') in (None,'dining_chair')))


def ray_hits_box(origin,direction,box):
    """2-D slab test: does the ray origin + t*direction (t >= 0) reach the axis-aligned box [x0,y0,x1,y1]?"""
    near,far=0.,float('inf')
    for axis in (0,1):
        start,step,low,high=origin[axis],direction[axis],box[axis],box[axis+2]
        if abs(step)<1e-12:
            if start<low or start>high:return False
            continue
        first,second=(low-start)/step,(high-start)/step
        if first>second:first,second=second,first
        near,far=max(near,first),min(far,second)
        if near>far:return False
    return True


def relation_failure(relation,a,b,poses,bounds,front_vector):
    kind=relation['kind']
    if kind=='faces' and is_seat_facing_table(a,b):
        # A seat faces its table when it looks at the table's centre within the tolerance, or when its front ray reaches the
        # table's footprint (a seat at the end of a long edge looks straight at the table, yet is far off its centre line).
        delta=[b['center_xy_m'][i]-a['center_xy_m'][i] for i in (0,1)];distance=math.hypot(*delta);front=front_vector(a)
        if distance>1e-6 and sum(front[i]*delta[i] for i in (0,1))/distance>=math.cos(math.radians(relation.get('tolerance_deg',30))):
            return False
        return not ray_hits_box(a['center_xy_m'],front,bounds(b))
    delta=[a['center_xy_m'][i]-b['center_xy_m'][i] for i in (0,1)]
    if kind=='aligned_front':
        return sum(x*y for x,y in zip(front_vector(a),front_vector(b))) < math.cos(math.radians(relation.get('tolerance_deg',5)))
    if kind=='above':
        return math.dist(a['center_xy_m'],b['center_xy_m'])>.30 or a.get('base_z_m',0)<b.get('base_z_m',0)+b['dimensions_m'][2]-.005
    if kind in ('chair_at_target','bedside','bed_foot'):
        ab,bb=bounds(a),bounds(b)
    if kind=='chair_at_target':
        gap=max(ab[0]-bb[2],bb[0]-ab[2],ab[1]-bb[3],bb[1]-ab[3],0)
        return gap>.20
    if kind=='opposite_seats':
        parent=poses.get(relation['target'])
        if parent is None:return False
        da=[a['center_xy_m'][i]-parent['center_xy_m'][i] for i in (0,1)]
        db=[b['center_xy_m'][i]-parent['center_xy_m'][i] for i in (0,1)]
        return sum(x*y for x,y in zip(da,db))>-.5*math.hypot(*da)*math.hypot(*db)
    if kind=='bedside':
        side=b['wall_anchor'];fixed=0 if side in ('E','W') else 1;tangent=1-fixed
        gap=max(ab[tangent]-bb[tangent+2],bb[tangent]-ab[tangent+2],0)
        edge=fixed+2 if side in ('E','N') else fixed
        return gap>.20 or abs(ab[edge]-bb[edge])>.04
    if kind=='bed_foot':
        opposite={'E':'W','W':'E','N':'S','S':'N'}[b['wall_anchor']]
        tangent=1 if b['wall_anchor'] in ('E','W') else 0
        overlap=min(ab[tangent+2],bb[tangent+2])-max(ab[tangent],bb[tangent])
        return a.get('wall_anchor')!=opposite or overlap<.20
    if kind=='under_center':
        ab=bounds(a)
        return not (ab[0]<=b['center_xy_m'][0]<=ab[2] and ab[1]<=b['center_xy_m'][1]<=ab[3])
    return None



def automatic_bedside_preference(entity):
    """Only the generic, automatically linked nightstand has a preferred side."""
    requirements=entity.get('requirements') or {}
    return (entity.get('_layout_kind')=='bedside'
        and entity.get('layout_relation')=='nightstand_back_flush_with_bed_head_wall'
        and requirements.get('best_effort_furnishing') is True
        and requirements.get('automatic_front_target_entity_id')==entity.get('_layout_parent_id')
        and entity.get('front_target_entity_id')==entity.get('_layout_parent_id'))


def bedside_preference_rank(entity,pose,assigned):
    """Keep the inferred side ahead of its backup after native pose cost sorting."""
    parent=assigned.get(entity.get('_layout_parent_id'))
    if not automatic_bedside_preference(entity) or parent is None:return 0
    head={'E':(1,0),'W':(-1,0),'N':(0,1),'S':(0,-1)}[parent['wall_anchor']]
    right=(head[1],-head[0])
    delta=[pose['center_xy_m'][i]-parent['center_xy_m'][i] for i in (0,1)]
    return int(entity['_bedside_sign']*sum(delta[i]*right[i] for i in (0,1))<0)


def specialized_points(entity,pose,assigned,inner,low,high,bounds,front_vector,critical_boxes=()):
    parent=assigned.get(entity.get('_layout_parent_id'));kind=entity.get('_layout_kind')
    if parent is None:return None
    if kind=='rug':
        targets=[assigned[k]['center_xy_m'] for k in entity.get('_layout_targets',[parent['entity_id']])]
        return [[sum(p[i] for p in targets)/len(targets) for i in (0,1)]]
    if kind=='chair':
        front=front_vector(pose);axis=0 if abs(front[0])>abs(front[1]) else 1
        sign=1 if front[axis]>0 else -1
        if parent.get('binding_semantic_key') in {'desk','vanity'}:
            pf=front_vector(parent)
            if sum(front[i]*pf[i] for i in (0,1))>-.99:return []
        pb=bounds(parent);local=bounds(dict(pose,center_xy_m=[0,0]));point=list(parent['center_xy_m'])
        point[axis]=(pb[axis]-.04-local[axis+2]) if sign>0 else (pb[axis+2]+.04-local[axis])
        return [point]
    if kind=='bedside':
        side=parent['wall_anchor'];head={'E':(1,0),'W':(-1,0),'N':(0,1),'S':(0,-1)}[side]
        facing=front_vector(pose)
        if sum(facing[i]*head[i] for i in (0,1))>-.99:return []
        right=(head[1],-head[0]);fixed=0 if side in ('E','W') else 1;tangent=1-fixed
        sign=entity['_bedside_sign']*right[tangent];pb=bounds(parent);local=bounds(dict(pose,center_xy_m=[0,0]))
        points=[]
        automatic=automatic_bedside_preference(entity)
        for direction in ([sign,-sign] if automatic else [sign]):
            point=list(parent['center_xy_m']);point[fixed]=(high if side in ('E','N') else low)[fixed]
            origin=(pb[tangent+2]-local[tangent]) if direction>0 else (pb[tangent]-local[tangent+2])
            gaps={.04}
            if automatic:
                # The generic relation permits [0,.20]. Sample its geometry
                # events and interval interiors; .04 remains the preference.
                gaps.update((0.,.20))
                centers=[low[tangent],high[tangent]]
                boxes=list(critical_boxes)+[bounds(other) for other in assigned.values()
                    if other.get('room_id')==entity.get('room_id')]
                for box in boxes:
                    centers.extend((box[tangent]-local[tangent+2],box[tangent+2]-local[tangent]))
                gaps.update(direction*(value-origin) for value in centers if 0<=direction*(value-origin)<=.20)
                events=sorted(gaps)
                gaps.update((a+b)/2 for a,b in zip(events,events[1:]))
            for gap in sorted(gaps,key=lambda value:(value!=.04,abs(value-.04),value)):
                sample=list(point)
                sample[tangent]=((pb[tangent+2]+gap-local[tangent]) if direction>0 else
                    (pb[tangent]-gap-local[tangent+2])) if not automatic else origin+direction*gap
                if automatic and gap==.20:
                    # Keep the closed upper endpoint inside under float addition.
                    sample[tangent]=math.nextafter(sample[tangent],origin)
                points.append(sample)
        return points
    return None


def cached_surface_fit(parent,child):
    from source_support import (parent_footprint,transform_polygon,minimum_translation,
        SURFACE_MARGIN_M,MAX_CORRECTION_M,surface_fit)
    hull=child.get('_layout_contact_hull')
    if hull is None:return surface_fit(parent,child)
    parent_polygon=parent_footprint(parent);child_polygon=transform_polygon(hull,child)
    result={'classification':'layout_pair_incompatible','global_source_rejection':False,
        'parent_entity_id':parent['entity_id'],'supported_entity_id':child['entity_id'],
        'parent_asset_id':parent.get('asset_id'),'supported_asset_id':child.get('asset_id'),
        'parent_footprint_polygon_xy_m':parent_polygon,'child_contact_footprint_polygon_xy_m':child_polygon,
        'child_footprint_basis':'actual_source_contact_band','parent_footprint_basis':'actual_source_visual_hull',
        'surface_margin_m':SURFACE_MARGIN_M,'maximum_correction_m':MAX_CORRECTION_M,
        'passed':False,'required_correction_m':None,'optimization':'same_measured_contact_hull_cached_before_rigid_transform'}
    if len(parent_polygon)<3 or len(child_polygon)<3:
        result['support_reason']='insufficient_actual_support_contact_geometry';return result
    delta=minimum_translation(parent_polygon,child_polygon)
    if delta is None:result['support_reason']='prop_body_larger_than_support_surface';return result
    required=math.hypot(*delta);result.update(required_correction_m=required,delta_xy_m=list(delta))
    if required>MAX_CORRECTION_M+1e-9:result['support_reason']='support_correction_exceeds_0.10m';return result
    result.update(passed=True,classification='support_pair_compatible',support_reason=None)
    return result
