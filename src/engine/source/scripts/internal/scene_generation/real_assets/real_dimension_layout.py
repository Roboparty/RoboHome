"""Place floor furniture at its measured native size inside the existing rooms.

The room/door topology stays fixed. Candidate selection can move an item along its
wall or locally inside its room, rejecting candidates that cannot keep openings,
other furniture and functional access clear. Supported children follow the parent.
"""
from __future__ import annotations

import math

FLOOR_ROLES = frozenset({'bed', 'wardrobe', 'desk', 'vanity', 'sofa', 'armchair',
    'dining_table', 'coffee_table', 'side_table', 'refrigerator', 'toilet',
    'bookcase', 'media_console', 'dining_chair', 'cabinet', 'laboratory_cabinet'})
SCHEMA = 'rhg.real_dimension_layout.v1'
PRIORITY = {'bed':0,'wardrobe':1,'desk':2,'vanity':2,'bookcase':3,'cabinet':3,'laboratory_cabinet':3,
            'side_table':4,'dining_chair':5,'dining_table':0,'sofa':0,'armchair':1,
            'coffee_table':2,'media_console':1,'refrigerator':0,'toilet':0}


def effective_role(entity):
    role = entity.get('binding_semantic_key') or entity.get('role')
    if role == 'desk' and 'vanity' in str(entity.get('layout_slot_id','')):
        return 'vanity'
    if role == 'cabinet' and 'kitchen' in str(entity.get('layout_slot_id','')):
        return 'kitchen_counter'
    return role


def binding_order(entities):
    """Place large floor objects before movable small proxies, with supports first."""
    from source_support import selection_order
    by_id = {row['entity_id']:row for row in entities}
    index = {row['entity_id']:i for i,row in enumerate(entities)}
    rooms = {name:i for i,name in enumerate(dict.fromkeys(row.get('room_id') for row in entities))}
    def key(row):
        root,seen = row,set()
        while (root.get('supported_by_entity_id') or root.get('support_entity_id')) in by_id:
            parent = root.get('supported_by_entity_id') or root.get('support_entity_id')
            if parent in seen:
                break
            seen.add(parent)
            root = by_id[parent]
        role = effective_role(root)
        rank = PRIORITY.get(role,-1) if applies(root,role) else -1
        return (rooms.get(root.get('room_id'),0),rank,index[root['entity_id']],index[row['entity_id']])
    return selection_order(sorted(entities,key=key))


def applies(entity, role):
    return (role in FLOOR_ROLES and not (entity.get('supported_by_entity_id') or entity.get('support_entity_id'))
            and float(entity.get('base_z_m', 0)) <= .05)


def extent(entity):
    angle = math.radians(float(entity.get('yaw_deg', 0)))
    x, y = map(float, entity['dimensions_m'][:2])
    return [abs(math.cos(angle))*x + abs(math.sin(angle))*y,
            abs(math.sin(angle))*x + abs(math.cos(angle))*y]


def bounds(entity):
    x, y = entity['center_xy_m']
    dx, dy = extent(entity)
    return [x-dx/2, y-dy/2, x+dx/2, y+dy/2]


def intersection(a, b):
    return max(0., min(a[2], b[2])-max(a[0], b[0])) * max(0., min(a[3], b[3])-max(a[1], b[1]))


def is_ground_obstacle(entity):
    if entity.get('supported_by_entity_id') or entity.get('support_entity_id'):
        return False
    if entity.get('role') in {'rug', 'carpet'} or 'rug' in str(entity.get('layout_slot_id', '')):
        return False
    dims = entity.get('dimensions_m') or []
    return len(dims) == 3 and dims[2] > .08 and float(entity.get('base_z_m', 0)) < .15


def dimension_reason(role, candidate):
    dims = candidate.get('dimensions_m')
    if not isinstance(dims, (list, tuple)) or len(dims) != 3 or any(not math.isfinite(float(v)) or v <= 0 for v in dims):
        return 'invalid_native_dimensions'
    width, depth, height = map(float, dims)
    if candidate.get('canonical_front_axis') in {'+X', '-X'}:
        width, depth = depth, width
    ranges = {
        'desk': ((.45, 2.2), (.30, 1.05), (.60, 1.05)),
        'vanity': ((.45, 2.2), (.30, 1.05), (.60, 1.05)),
        'bed': ((.65, 2.6), (1.65, 2.7), (.20, 1.8)),
        'wardrobe': ((.40, 3.2), (.25, 1.0), (1.5, 2.85)),
        'dining_table': ((.55, 2.8), (.45, 1.5), (.65, .95)),
        'coffee_table': ((.30, 1.8), (.25, 1.4), (.28, .65)),
        'side_table': ((.20, 1.1), (.20, .9), (.30, .90)),
        'refrigerator': ((.35, 1.4), (.35, 1.2), (.70, 2.4)),
        'toilet': ((.25, .8), (.35, 1.0), (.35, 1.3)),
        'dining_chair': ((.25, .85), (.25, .9), (.55, 1.35)),
        'sofa': ((.90, 3.8), (.50, 2.8), (.60, 1.5)),
        'armchair': ((.45, 1.6), (.45, 1.5), (.60, 1.6)),
    }
    if role in ranges and any(not lo <= value <= hi for value, (lo, hi) in zip((width, depth, height), ranges[role])):
        return 'native_functional_dimensions_outside_role_range'
    return None


def opening_boxes(plan, room_id):
    boxes = []
    rows = list(plan.get('doors', [])) + [r for r in plan.get('topology_adjacencies', []) if r.get('open_connection')]
    for row in rows:
        if room_id not in row.get('room_ids', []):
            continue
        interval = row.get('door_interval_m') or row.get('open_interval_m')
        if not interval:
            continue
        line = float(row['wall_line_m'])
        a, b = map(float, interval)
        # Reserve the original opening interval and a 0.70 m approach on both
        # sides; this never widens, closes or moves the structural opening.
        if row.get('wall_orientation') == 'V':
            box = [line-.70, a-.025, line+.70, b+.025]
        else:
            box = [a-.025, line-.70, b+.025, line+.70]
        boxes.append((row.get('door_id') or 'open_passage', box))
    return boxes


def _access_box(pose, role, side):
    depth = {'desk': .72, 'vanity': .60, 'wardrobe': .60, 'toilet': .60}.get(role)
    if not depth or side not in {'N', 'S', 'E', 'W'}:
        return None
    a = bounds(pose)
    if side == 'W':
        return [a[2], a[1], a[2]+depth, a[3]]
    if side == 'E':
        return [a[0]-depth, a[1], a[0], a[3]]
    if side == 'S':
        return [a[0], a[3], a[2], a[3]+depth]
    return [a[0], a[1]-depth, a[2], a[1]]


def placement(entity, candidate, proposed, entities, plan, role, *, allow_reanchor=True):
    """Return an explicit placement or a local layout rejection, without scaling."""
    room = next((r for r in (plan or {}).get('rooms', []) if r['room_id'] == entity.get('room_id')), None)
    if room is None:
        return None, {'reason': 'native_layout_room_missing'}
    reason = dimension_reason(role, candidate)
    if reason:
        return None, {'reason': reason, 'source_dimensions_m': candidate.get('dimensions_m')}
    if role == 'bed' and entity['dimensions_m'][0] < 1.1:
        width = candidate['dimensions_m'][1 if candidate.get('canonical_front_axis') in {'+X','-X'} else 0]
        if width > 1.4:
            return None, {'reason':'single_bed_slot_requires_native_single_bed_width_at_most_1.4m',
                          'source_dimensions_m':candidate['dimensions_m']}
    wall = float(plan.get('wall_thickness_m', .2))/2 + .005
    x0, y0, x1, y1 = map(float, room['bounds_m'])
    inner = [x0+wall, y0+wall, x1-wall, y1-wall]
    parent_id = entity.get('dining_parent_entity_id') or entity.get('front_target_entity_id')
    seating_parent = next((row for row in entities if row['entity_id'] == parent_id),None)
    desk_seat = role == 'dining_chair' and seating_parent is not None and not entity.get('dining_parent_entity_id')
    if desk_seat:
        parent_side = seating_parent.get('wall_anchor')
        if parent_side in {'N','S','E','W'}:
            contract_yaw = float(seating_parent.get('contract_yaw_deg',seating_parent.get('yaw_deg',0)))+180
            front_angle = {'+X':0,'+Y':90,'-X':180,'-Y':-90}[candidate.get('canonical_front_axis') or '+Y']
            proposed = dict(proposed,yaw_deg=(contract_yaw+90-front_angle+180)%360-180,
                            contract_yaw_deg=contract_yaw)
            entity = dict(entity,contract_yaw_deg=contract_yaw)
    dx, dy = extent(proposed)
    lower, upper = [inner[0]+dx/2, inner[1]+dy/2], [inner[2]-dx/2, inner[3]-dy/2]
    if any(a > b for a, b in zip(lower, upper)):
        return None, {'reason': 'native_asset_exceeds_room', 'source_dimensions_m': candidate['dimensions_m']}
    original = list(entity['center_xy_m'])
    dining_parent = seating_parent if entity.get('dining_parent_entity_id') else None
    if role == 'dining_chair' and dining_parent is not None:
        axis = int(entity['dining_seat_axis'])
        original = list(dining_parent['center_xy_m'])
        original[axis] += int(entity['dining_seat_sign'])*(extent(dining_parent)[axis]/2+[dx,dy][axis]/2+.04)
    elif desk_seat and seating_parent.get('wall_anchor') in {'N','S','E','W'}:
        parent_side = seating_parent['wall_anchor']
        axis = 0 if parent_side in {'E','W'} else 1
        sign = 1 if parent_side in {'W','S'} else -1
        original = list(seating_parent['center_xy_m'])
        original[axis] += sign*(extent(seating_parent)[axis]/2+[dx,dy][axis]/2+.04)
    center = [min(upper[i], max(lower[i], original[i])) for i in range(2)]
    # Chair placement_side describes which side it faces, not wall attachment.
    side = entity.get('wall_anchor') or (entity.get('placement_side') if role != 'dining_chair' else None)
    fixed = 0 if side in {'E', 'W'} else 1 if side in {'N', 'S'} else None
    preserved_setback = 0.
    if fixed is not None and role in {'sofa','armchair','side_table','media_console'}:
        original_box = bounds(entity)
        gap = ((inner[2]-original_box[2]) if side == 'E' else
               (inner[3]-original_box[3]) if side == 'N' else
               (original_box[0]-inner[0]) if side == 'W' else
               (original_box[1]-inner[1]))
        # Some living-room contracts use wall_anchor for facing while placing the
        # sofa away from a doorway. Preserve that authored setback, not a false
        # wall flush which would push every real sofa into the doorway.
        if gap > .25:
            preserved_setback = gap
    if fixed is not None:
        center[fixed] = (upper[fixed]-preserved_setback if side in {'N', 'E'}
                         else lower[fixed]+preserved_setback)
    alternatives = {tuple(center)}
    if fixed is not None:
        axis = 1-fixed
        for offset in (.10, -.10, .25, -.25, .5, -.5, .75, -.75, 1., -1., 1.5, -1.5):
            test = list(center)
            test[axis] = min(upper[axis], max(lower[axis], original[axis]+offset))
            alternatives.add(tuple(test))
        for value in (lower[axis], upper[axis], (lower[axis]+upper[axis])/2):
            test = list(center)
            test[axis] = value
            alternatives.add(tuple(test))
    else:
        for x in (0., -.15, .15, -.30, .30, -.5, .5):
            for y in (0., -.15, .15, -.30, .30, -.5, .5):
                alternatives.add((min(upper[0], max(lower[0], center[0]+x)),
                                  min(upper[1], max(lower[1], center[1]+y))))
    companions = [other for other in entities if role == 'bed' and other.get('room_id') == entity.get('room_id')
                  and other.get('role') == 'side_table' and any(word in
                      (str(other.get('entity_id',''))+' '+str(other.get('layout_relation',''))).lower()
                      for word in ('nightstand','bedside'))]
    if role == 'dining_table':
        companions = [other for other in entities if other.get('room_id') == entity.get('room_id')
                      and other.get('role') == 'dining_chair' and not other.get('supported_by_entity_id')]
    companion_ids = {other['entity_id'] for other in companions}
    # Once a bed has placed its bedside group, later wardrobes/desks must retain
    # those reserved footprints even before the side tables bind real sources.
    # Otherwise a reanchored vanity can consume every feasible bedside position.
    others = [other for other in entities if other['entity_id'] != entity['entity_id']
              and other['entity_id'] not in companion_ids
              and other.get('room_id') == entity.get('room_id') and is_ground_obstacle(other)
              and (other.get('real_dimension_layout') or other.get('bedside_relation_reflow')
                   or not applies(other,effective_role(other))
                   or PRIORITY.get(effective_role(other),-1) <= PRIORITY.get(role,-1))]
    doors = opening_boxes(plan, entity['room_id'])
    # A bed must leave the declared bed-foot vanity usable. Its later native
    # binding still repeats all measured-size checks; this reservation prevents
    # a greedy bed placement from consuming the only functional desk position.
    future_vanities = [other for other in entities if role == 'bed'
                       and other.get('room_id') == entity.get('room_id')
                       and other.get('layout_relation') == 'vanity_table_at_bed_foot_wall'
                       and not other.get('real_dimension_layout')]
    failures = {}
    for point in sorted(alternatives, key=lambda p: ((p[0]-original[0])**2+(p[1]-original[1])**2, p)):
        pose = dict(proposed, center_xy_m=list(point))
        box = bounds(pose)
        access = _access_box(pose, role, side)
        blocked = []
        if (box[0] < inner[0]-1e-6 or box[1] < inner[1]-1e-6
                or box[2] > inner[2]+1e-6 or box[3] > inner[3]+1e-6):
            blocked.append('native_furniture_outside_room')
        for future in future_vanities:
            future_side = future.get('wall_anchor') or future.get('placement_side')
            future_access = _access_box(future, 'vanity', future_side)
            if intersection(box,bounds(future)) > 1e-5:
                blocked.append('required_bed_foot_vanity:' + future['entity_id'])
            if future_access and intersection(box,future_access) > 1e-5:
                blocked.append('required_bed_foot_vanity_access:' + future['entity_id'])
        companion_poses = []
        if companions and fixed is not None:
            tangent = 1-fixed
            for index, companion in enumerate(sorted(companions,key=lambda row:row['center_xy_m'][tangent])):
                width = extent(companion)
                sign = -1 if (companion['center_xy_m'][tangent] < original[tangent]
                               or len(companions)>1 and index==0) else 1
                companion_center = list(companion['center_xy_m'])
                companion_center[tangent] = point[tangent]+sign*(extent(pose)[tangent]/2+width[tangent]/2+.05)
                companion_center[fixed] = (inner[fixed+2]-width[fixed]/2 if side in {'E','N'}
                                           else inner[fixed]+width[fixed]/2)
                child_pose = dict(companion,center_xy_m=companion_center)
                child_box = bounds(child_pose)
                if (child_box[0] < inner[0]-1e-6 or child_box[1] < inner[1]-1e-6
                        or child_box[2] > inner[2]+1e-6 or child_box[3] > inner[3]+1e-6):
                    blocked.append('bedside_companion_outside_room:'+companion['entity_id'])
                for name, door in doors:
                    if intersection(child_box,door)>1e-6:
                        blocked.append('bedside_companion_opening:'+name)
                for other in others:
                    if intersection(child_box,bounds(other))>1e-5:
                        blocked.append('bedside_companion_furniture:'+other['entity_id'])
                companion_poses.append({'entity_id':companion['entity_id'],'center_xy_m':companion_center,
                                        'original_center_xy_m':list(companion['center_xy_m']),
                                        'scope':'bedside_relation_reflow_followed_by_actual_companion_binding'})
        elif companions and role == 'dining_table':
            # Two-seat dining groups can use either pair of table sides. The
            # actual chair is subsequently placed against this same measured
            # table using its own depth, instead of the old proxy offset.
            if len(companions) != 2:
                blocked.append('unsupported_dining_companion_count')
            else:
                groups = []
                for seat_axis in (0,1):
                    group, group_blocks = [], []
                    for index, companion in enumerate(sorted(companions,key=lambda row:row['entity_id'])):
                        sign = -1 if index == 0 else 1
                        contract_yaw = (-90 if sign < 0 else 90) if seat_axis == 0 else (0 if sign < 0 else 180)
                        child_pose = dict(companion,yaw_deg=contract_yaw,contract_yaw_deg=contract_yaw,
                                          dimensions_m=[max(.60,companion['dimensions_m'][0]),
                                                        max(.60,companion['dimensions_m'][1]),companion['dimensions_m'][2]])
                        child_center = list(point)
                        child_center[seat_axis] += sign*(extent(pose)[seat_axis]/2+extent(child_pose)[seat_axis]/2+.04)
                        child_pose['center_xy_m'] = child_center
                        child_box = bounds(child_pose)
                        if (child_box[0] < inner[0]-1e-6 or child_box[1] < inner[1]-1e-6
                                or child_box[2] > inner[2]+1e-6 or child_box[3] > inner[3]+1e-6):
                            group_blocks.append('dining_chair_outside_room')
                        if any(intersection(child_box,door)>1e-6 for _,door in doors):
                            group_blocks.append('dining_chair_opening')
                        if any(intersection(child_box,bounds(other))>1e-5 for other in others):
                            group_blocks.append('dining_chair_furniture')
                        group.append({'entity_id':companion['entity_id'],'center_xy_m':child_center,
                                      'original_center_xy_m':list(companion['center_xy_m']),
                                      'contract_yaw_deg':contract_yaw,'yaw_deg':contract_yaw,
                                      'dining_parent_entity_id':entity['entity_id'],
                                      'dining_seat_axis':seat_axis,'dining_seat_sign':sign,
                                      'scope':'dining_group_reflow_with_final_measured_chair_depth'})
                    if not group_blocks:
                        cost = sum(math.dist(row['center_xy_m'],row['original_center_xy_m']) for row in group)
                        groups.append((cost,seat_axis,group))
                if groups:
                    companion_poses = min(groups,key=lambda row:row[:2])[2]
                else:
                    blocked.append('dining_group_no_clear_seat_pair')
        for name, door in doors:
            if intersection(box, door) > 1e-6:
                blocked.append('opening:' + name)
        for other in others:
            obstacle = bounds(other)
            if intersection(box, obstacle) > 1e-5:
                blocked.append('furniture:' + other['entity_id'])
            if access and other.get('role') not in {'dining_chair', 'desk_chair', 'chair'} and intersection(access, obstacle) > 1e-5:
                blocked.append('functional_access:' + other['entity_id'])
            other_access = other.get('real_dimension_layout', {}).get('access_box_xy_m')
            if other_access and role not in {'dining_chair'} and intersection(box, other_access) > 1e-5:
                blocked.append('existing_access:' + other['entity_id'])
        if access and (access[0] < inner[0]-1e-6 or access[1] < inner[1]-1e-6 or
                       access[2] > inner[2]+1e-6 or access[3] > inner[3]+1e-6):
            blocked.append('functional_access_outside_room')
        if blocked:
            for value in blocked:
                failures[value] = failures.get(value, 0)+1
            continue
        contract = {'schema': SCHEMA, 'scale_policy': 'native_metres_no_slot_shrink', 'uniform_scale': 1.0,
                    'original_center_xy_m': original, 'center_xy_m': list(point),
                    'delta_xy_m': [point[i]-original[i] for i in range(2)],
                    'yaw_deg': pose['yaw_deg'], 'dimensions_m': list(candidate['dimensions_m']),
                    'contract_yaw_deg': entity.get('contract_yaw_deg',entity.get('yaw_deg',0)),
                    'original_slot_dimensions_m': list(entity['dimensions_m']),
                    'room_inner_bounds_m': inner, 'wall_anchor': side, 'access_box_xy_m': access,
                    'preserved_layout_setback_m':preserved_setback,
                    'future_vanity_access_reservations': [row['entity_id'] for row in future_vanities],
                    'opening_checks': len(doors), 'obstacle_checks': len(others),
                    'companion_placements': companion_poses,
                    'dimensions_authority': 'measured_source' if candidate.get('source_geometry_probe_key') else 'provisional_source_pending_measurement'}
        return contract, None
    # A procedural proxy's wall is a preference, not a reason to shrink a real
    # wardrobe or desk. Re-anchor flexible bedroom furniture if that wall has no
    # full-size solution; keep other furniture relations and room topology fixed.
    if allow_reanchor and role == 'dining_table':
        adapted = dict(entity,yaw_deg=float(entity.get('yaw_deg',0))+90,
                       contract_yaw_deg=float(entity.get('contract_yaw_deg',entity.get('yaw_deg',0)))+90)
        choice, _ = placement(adapted,candidate,dict(proposed,yaw_deg=proposed['yaw_deg']+90),
                              entities,plan,role,allow_reanchor=False)
        if choice:
            choice['dining_table_quarter_turn_for_room_fit'] = True
            return choice, None
    if allow_reanchor and side in {'N','S','E','W'} and role in {'desk','vanity','wardrobe','bookcase','cabinet'}:
        front_angle = {'+X':0,'+Y':90,'-X':180,'-Y':-90}[candidate.get('canonical_front_axis') or '+Y']
        successes = []
        for new_side in ('N','S','E','W'):
            if new_side == side:
                continue
            contract_yaw = {'N':180,'S':0,'E':90,'W':-90}[new_side]
            yaw = (contract_yaw+90-front_angle+180)%360-180
            adapted = dict(entity,wall_anchor=new_side,placement_side=new_side,contract_yaw_deg=contract_yaw)
            choice, _ = placement(adapted,candidate,dict(proposed,yaw_deg=yaw),entities,plan,role,allow_reanchor=False)
            if choice:
                choice['reanchored_from_side'] = side
                choice['original_contract_yaw_deg'] = entity.get('contract_yaw_deg',entity.get('yaw_deg',0))
                successes.append(choice)
        if successes:
            return min(successes,key=lambda p:(math.hypot(*p['delta_xy_m']),p['wall_anchor'])), None
    return None, {'reason': 'native_layout_no_clear_placement', 'positions_checked': len(alternatives),
                  'blocking_counts': failures, 'source_dimensions_m': list(candidate['dimensions_m'])}


def apply_placement(bound, plan):
    bound['center_xy_m'] = list(plan['center_xy_m'])
    bound['yaw_deg'] = plan['yaw_deg']
    bound['contract_yaw_deg'] = plan.get('contract_yaw_deg',bound.get('contract_yaw_deg',0))
    if plan.get('wall_anchor'):
        bound['wall_anchor'] = plan['wall_anchor']
        bound['placement_side'] = plan['wall_anchor']
    front_angle = {'+X':0,'+Y':90,'-X':180,'-Y':-90}[bound.get('canonical_front_axis') or '+Y']
    front = math.radians(bound['yaw_deg']+front_angle)
    bound['world_front_vector_xy'] = [math.cos(front),math.sin(front)]
    bound['real_dimension_layout'] = dict(plan)
    bound['wall_fit_correction_xy_m'] = list(plan['delta_xy_m'])
    bound['wall_fit_remaining_gap_m'] = 0.
    if plan.get('access_box_xy_m'):
        bound['front_clearance_box_xy_m'] = list(plan['access_box_xy_m'])


def transform_with_parent(child, parent, old_parent):
    turn = float(parent.get('contract_yaw_deg',parent.get('yaw_deg',0)))-float(old_parent.get('contract_yaw_deg',old_parent.get('yaw_deg',0)))
    angle = math.radians(turn)
    x,y = [child['center_xy_m'][i]-old_parent['center_xy_m'][i] for i in range(2)]
    return dict(child,center_xy_m=[parent['center_xy_m'][0]+math.cos(angle)*x-math.sin(angle)*y,
                                  parent['center_xy_m'][1]+math.sin(angle)*x+math.cos(angle)*y],
                yaw_deg=float(child.get('yaw_deg',0))+turn,
                contract_yaw_deg=float(child.get('contract_yaw_deg',child.get('yaw_deg',0)))+turn)


def move_supported_children(parent, old_parent, collections):
    delta = [parent['center_xy_m'][i]-old_parent['center_xy_m'][i] for i in range(2)]
    turn = float(parent.get('contract_yaw_deg',parent.get('yaw_deg',0)))-float(old_parent.get('contract_yaw_deg',old_parent.get('yaw_deg',0)))
    if math.hypot(*delta) < 1e-9 and abs(turn) < 1e-9:
        return
    for entities in collections:
        descendants = {parent['entity_id']}
        while True:
            found = {row['entity_id'] for row in entities
                     if (row.get('supported_by_entity_id') or row.get('support_entity_id')) in descendants}
            if found <= descendants:
                break
            descendants.update(found)
        for row in entities:
            if row['entity_id'] in descendants and row['entity_id'] != parent['entity_id']:
                updated = transform_with_parent(row,parent,old_parent)
                for key in ('center_xy_m','yaw_deg','contract_yaw_deg'):
                    row[key] = updated[key]
                row['real_dimension_parent_translation'] = {'parent_entity_id': parent['entity_id'], 'delta_xy_m': delta,'yaw_delta_deg':turn}
                for option in row.get('_support_fit_options', []):
                    updated = transform_with_parent(option,parent,old_parent)
                    for key in ('center_xy_m','yaw_deg','contract_yaw_deg'):
                        option[key] = updated[key]


def move_bedside_companions(parent, collections):
    for target in parent.get('real_dimension_layout',{}).get('companion_placements',[]):
        for entities in collections:
            row = next((item for item in entities if item['entity_id']==target['entity_id']),None)
            if row is None:
                continue
            original = dict(row,center_xy_m=list(row['center_xy_m']))
            updates = {key:target[key] for key in ('center_xy_m','yaw_deg','contract_yaw_deg',
                       'dining_parent_entity_id','dining_seat_axis','dining_seat_sign') if key in target}
            moved = dict(row,**updates)
            move_supported_children(moved,original,[entities])
            row.update(updates)
            row['bedside_relation_reflow'] = {'bed_entity_id':parent['entity_id'],**target}
