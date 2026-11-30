"""Bounded joint asset/pose search on an immutable house and entity graph.

This is a discrete depth-first constraint search, not a global optimum claim.
Every room is solved jointly, including parent/child geometry; a failed child
backtracks into its parent's asset and pose. Budget exhaustion is not infeasibility.
"""
from __future__ import annotations

import copy
from style_attribute_consumer import requires_style_evidence, combination_rejected
import hashlib
import json
import math
import os
import time
from collections import Counter
from pathlib import Path

from real_dimension_layout import bounds as rectangular_bounds, extent, intersection, opening_boxes, _access_box, dimension_reason
from source_support import support_mode, surface_fit, support_geometry_prepared, transform_polygon, explicit_wall_mount
from stage_checkpoint import atomic_json, fingerprint
from functional_front_policy import requires_qualified_front
from semantic_eligibility import candidate_suitability, source_semantic_evidence
from repair_constraints import RepairConstraints, restore_authored_support, floor_cover_inputs
from functional_layout import (
    relation_failure as _relation_failure,
    specialized_points as _specialized_points,
    automatic_bedside_preference as _automatic_bedside_preference,
    bedside_preference_rank as _bedside_preference_rank,
    requires_wall_back as _requires_wall_back,
    requires_wall_flush as _requires_wall_flush,
    head_side as _head_side,
    layout_loss as _layout_loss,
    window_overlap_allowance as _window_overlap_allowance,
    compact_kitchen_level as _compact_kitchen_level,
    stove_fridge_errors as _stove_fridge_errors,
    floor_range_entity as _floor_range_entity,
    floor_range_run_errors as _floor_range_run_errors,
    FLOOR_RANGE_COUNTER_GAP_M as _FLOOR_RANGE_COUNTER_GAP_M,
    dependency_ready as _dependency_ready,
    order_priority as _order_priority,
)
from functional_asset_policy import (
    enabled as _functional_policy_enabled,
    constrain_tv_points as _constrain_tv_points,
    television_pair as _television_pair,
    anchor as _tv_anchor,
    errors as _functional_policy_errors,
)
from storage_access import corner_exception as _corner_exception

_FRONT_AXIS_DEG = {'+X': 0, '+Y': 90, '-X': 180, '-Y': -90}
_COS_5_DEG = math.cos(math.radians(5))


def _room_opening_boxes(plan, room_id):
    cache = plan.get('_opening_boxes_by_room')
    if cache is not None:
        return cache.get(room_id, ())
    return opening_boxes(plan, room_id)

_SUPPORT_CONTACT_PRIORITIES={}
# Mirrors layout_rules.yaml WINDOW_TALL_KEEPOUT_M (GEN-12). Not loaded from the yaml here: this module is also
# imported inside Blender's Python (saved-geometry audit), which has no PyYAML. test_layout_repair_029 checks parity.
WINDOW_TALL_KEEPOUT_M = 0.60


def _search_grid_step(search, key='grid_step_m', *, allow_zero=False, default=.4):
    try:
        value=float(search.get(key,default))
    except (TypeError,ValueError):
        raise ValueError('search.'+key+' must be a finite number')
    if not math.isfinite(value):
        raise ValueError('search.'+key+' must be a finite number')
    minimum=0. if allow_zero else .05
    if value<minimum or value>2:
        suffix='[0,2]' if allow_zero else '[0.05,2]'
        raise ValueError('search.'+key+' must lie in '+suffix)
    return float(value)


def _fine_grid_fallback_step(search, *, status, budget_exhausted, attempted):
    """Return the one permitted fallback step for a failed room, if any."""
    if attempted or budget_exhausted or status!='infeasible_on_declared_pose_grid':
        return None
    declared=_search_grid_step(search, default=.4)
    fine=_search_grid_step(search, 'fine_grid_step_m', allow_zero=True, default=.2)
    if fine<=0 or fine>=declared:
        return None
    return fine


def _fine_grid_fallback_report(step_m, passed, nodes, elapsed_s):
    return dict(step_m=float(step_m), passed=bool(passed), nodes=int(nodes),
                elapsed_s=float(elapsed_s))


class SearchDeadline:
    """Cooperative whole-solve cap; omission preserves existing caller budgets."""
    def __init__(self, search, started_at):
        value=search.get('max_seconds_total')
        if value is not None and (type(value) not in (int,float) or not math.isfinite(value) or value<=0):
            raise ValueError('search.max_seconds_total must be a positive finite number')
        self.seconds=value
        self.expires_at=None if value is None else started_at+value

    def expired(self, now):
        return self.expires_at is not None and now>=self.expires_at


def furnishing_zone_bounds(entity, request):
    """Intersect explicit furniture regions without treating them as walls."""
    result=None
    for zone in request.get('furnishing_zones',[]):
        if entity['entity_id'] not in zone.get('entity_ids',[]):continue
        values=zone.get('bounds_xy_m')
        if (zone.get('room_id')!=entity['room_id'] or not isinstance(values,(list,tuple))
                or len(values)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in values)
                or values[0]>=values[2] or values[1]>=values[3]):
            raise ValueError('Invalid furnishing zone for '+entity['entity_id'])
        result=(list(values) if result is None else
                [max(result[0],values[0]),max(result[1],values[1]),
                 min(result[2],values[2]),min(result[3],values[3])])
        if result[0]>=result[2] or result[1]>=result[3]:
            raise ValueError('Disjoint furnishing zones for '+entity['entity_id'])
    return result


def validate_furnishing_zones(entities, request):
    by_id={e['entity_id']:e for e in entities}
    for zone in request.get('furnishing_zones',[]):
        members=zone.get('entity_ids')
        if (not isinstance(members,list) or not members or
                any(not isinstance(eid,str) for eid in members) or
                len(set(members))!=len(members) or set(members)-set(by_id)):
            raise ValueError('Invalid furnishing zone members')
        for eid in members:furnishing_zone_bounds(by_id[eid],request)


def furnishing_zone_errors(poses, request):
    errors=[]
    for pose in poses.values():
        zone=furnishing_zone_bounds(pose,request)
        if zone is None:continue
        box=bounds(pose)
        if any((box[i]<zone[i]-1e-6 if i<2 else box[i]>zone[i]+1e-6) for i in range(4)):
            errors.append({'reason':'furnishing_zone_outside','entity_id':pose['entity_id']})
    return errors


def annotation_blocker_reason(candidate, evidence=None, attribute_reader=None, *, request=None, entity=None):
    """A current source-bound front can resolve an older direction-only label."""
    blockers=list(candidate.get('annotation_replacement_blockers') or [])
    if request is not None and entity is not None:
        from functional_front_policy import direction_optional
        if direction_optional(request,entity):
            blockers=[reason for reason in blockers if reason!='placement_direction_unresolved']
    if 'placement_direction_unresolved' in blockers and evidence is not None and attribute_reader is not None:
        # A successful consumer alone permits older certificate-free reviews.
        # Clearing a stale negative label requires the stronger current proof.
        from source_attribute_consumer import source_rows,qualified_front_value
        import hashlib
        from pathlib import Path
        try:
            reader=(attribute_reader.by_candidate.get(candidate.get('pool_candidate_key'))
                    if hasattr(attribute_reader,'by_candidate') else attribute_reader)
            if reader is None:raise ValueError('consumed_attribute_release_member_missing')
            row,reason=source_rows(reader,candidate)
            if reason:raise ValueError(reason)
            source=reader.field(row,'identity','source',{'verified','measured'})
            runtime=reader.field(row,'identity','runtime',{'verified','measured'})
            transform=reader.field(row,'identity','canonical_transform',{'verified','measured'})
            front,axis=qualified_front_value(reader,row,source,runtime,transform)
            key=front.get('certificate')
            if not key:raise ValueError('review_certificate_required_for_stale_annotation')
            ref=row['evidence_registry'][key]
            if hashlib.sha256(Path(ref['uri']).read_bytes()).hexdigest()!=ref['sha256']:
                raise ValueError('review_certificate_hash_changed')
            blockers=[reason for reason in blockers if reason!='placement_direction_unresolved']
        except (ValueError,OSError,KeyError,TypeError,AttributeError):
            pass
    return 'annotation_blocker:'+str(blockers[0]) if blockers else None


def surface_contact_demand(children, domains):
    """Use valid footprint hints without changing the candidate domains."""
    from shapely.geometry import Polygon
    areas=[];heights=[]
    for child in children:
        usable=[]
        for _,_,candidate,_ in domains[child['entity_id']]:
            hull=candidate.get('_layout_contact_hull')
            if not hull or len(hull)<3:continue
            if any(len(p)!=2 or any(not math.isfinite(v) for v in p) for p in hull):continue
            polygon=Polygon(hull)
            if not polygon.is_valid or polygon.area<=1e-12:continue
            usable.append((polygon.area,candidate['dimensions_m'][2]))
        if usable:
            areas.append(min(p[0] for p in usable))
            heights.append(min(p[1] for p in usable))
    return (max(areas),max(heights)) if areas else None


def support_contact_priority(candidate, required_area, child_height):
    """Prefer measured planar capacity; this never qualifies or removes a pose."""
    row=candidate.get('_surface_feedback')
    if not row or required_area<=0:return 0
    key=(row['evidence_sha256'],json.dumps(row['identity'],sort_keys=True),
         row.get('functional_surface_height_m'),required_area,child_height)
    if key not in _SUPPORT_CONTACT_PRIORITIES:
        from support_regions import regions, _upward_triangle, CONTACT_TOLERANCE_M
        from shapely.geometry import Polygon
        from shapely.ops import unary_union
        capacity=0.
        for patch in regions(row,child_height):
            faces=[]
            for triangle in row['triangles_xyz_m']:
                heights=[p[2] for p in triangle]
                if (_upward_triangle(triangle) and
                        max(abs(z-patch['height_m']) for z in heights)<=.004 and
                        max(heights)-min(heights)<=CONTACT_TOLERANCE_M):
                    polygon=Polygon([(p[0],p[1]) for p in triangle])
                    if polygon.is_valid and polygon.area>1e-12:faces.append(polygon)
            capacity=max(capacity,unary_union(faces).intersection(patch['geometry']).area)
        _SUPPORT_CONTACT_PRIORITIES[key]=int(capacity<required_area)
    return _SUPPORT_CONTACT_PRIORITIES[key]


class JointLayoutFailure(ValueError):
    pass


def _footprint_bounds(points, entity):
    world=transform_polygon(points,entity)
    return [min(p[i] for p in world) for i in (0,1)]+[max(p[i] for p in world) for i in (0,1)]


COFFEE_SOFA_MIN_CLEARANCE_M=.25   # legroom between a coffee table and the sofa's actual outline (functional_layout PAIR_GAP_M)
COFFEE_SOFA_MAX_CLEARANCE_M=.60
DEEP_SOFA_DEPTH_M=1.2             # deeper than a straight sofa: L-shaped / chaise sectional


def _point_rect_distance(point, box):
    dx=max(box[0]-point[0],0.,point[0]-box[2]);dy=max(box[1]-point[1],0.,point[1]-box[3])
    return math.hypot(dx,dy)


def _segment_point_distance(point, first, second):
    ex,ey=second[0]-first[0],second[1]-first[1];length=ex*ex+ey*ey
    if length<=1e-18:return math.dist(point,first)
    t=max(0.,min(1.,((point[0]-first[0])*ex+(point[1]-first[1])*ey)/length))
    return math.dist(point,(first[0]+t*ex,first[1]+t*ey))


def _segment_hits_rect(first, second, box):
    """Liang-Barsky clip: does the segment touch the closed axis-aligned box?"""
    t0,t1=0.,1.;dx,dy=second[0]-first[0],second[1]-first[1]
    for p,q in ((-dx,first[0]-box[0]),(dx,box[2]-first[0]),(-dy,first[1]-box[1]),(dy,box[3]-first[1])):
        if abs(p)<1e-15:
            if q<0:return False
            continue
        r=q/p
        if p<0:t0=max(t0,r)
        else:t1=min(t1,r)
        if t0>t1:return False
    return True


_FOOTPRINT_EDGES_CACHE={}


def _footprint_edges(entity):
    """World footprint polygon and edges, cached by every value the transform reads (hot path in relation checks)."""
    points=entity.get('source_visual_footprint_polygon_xy_m')
    center=entity['center_xy_m']
    pts_key=entity.get('_footprint_tuple') if points else None
    if points and pts_key is None:
        pts_key=points if type(points) is tuple else tuple(tuple(p) for p in points)
    key=(pts_key,entity.get('uniform_scale',1),entity.get('yaw_deg',0),
         center[0],center[1],tuple(entity.get('dimensions_m') or ()) if not points else None)
    value=_FOOTPRINT_EDGES_CACHE.get(key)
    if value is None:
        polygon=transform_polygon(points,entity) if points else None
        if not polygon:
            b=rectangular_bounds(entity);polygon=[(b[0],b[1]),(b[2],b[1]),(b[2],b[3]),(b[0],b[3])]
        polygon=[tuple(map(float,p[:2])) for p in polygon]
        value=(polygon,list(zip(polygon,polygon[1:]+polygon[:1])))
        if len(_FOOTPRINT_EDGES_CACHE)>=_BOUNDS_CACHE_LIMIT:_FOOTPRINT_EDGES_CACHE.clear()
        _FOOTPRINT_EDGES_CACHE[key]=value
    return value


def footprint_rect_clearance(entity, box):
    """Distance from an axis-aligned box to an entity's actual footprint (visual polygon when known, else its rectangle)."""
    polygon,edges=_footprint_edges(entity)
    # Cheap reject: the footprint's bounding box already gives a lower bound on the distance.
    pb=(min(p[0] for p in polygon),min(p[1] for p in polygon),max(p[0] for p in polygon),max(p[1] for p in polygon))
    gap=max(pb[0]-box[2],box[0]-pb[2],pb[1]-box[3],box[1]-pb[3],0.)
    if gap>COFFEE_SOFA_MAX_CLEARANCE_M:return gap
    if any(_segment_hits_rect(a,b,box) for a,b in edges):return 0.
    corners=[(box[0],box[1]),(box[2],box[1]),(box[2],box[3]),(box[0],box[3])]
    # A box wholly inside the polygon has no edge contact; treat it as overlapping.
    x,y=corners[0];inside=False
    for (x1,y1),(x2,y2) in edges:
        if (y1>y)!=(y2>y) and x<x1+(y-y1)*(x2-x1)/(y2-y1):inside=not inside
    if inside:return 0.
    return min(min(_point_rect_distance(p,box) for p in polygon),
               min(_segment_point_distance(c,a,b) for c in corners for a,b in edges))


# Search tests the same footprint at the same pose many times (assigned furniture is
# re-measured for every candidate pose). The key holds every value _footprint_bounds
# reads, by content, so a hit returns the result of the identical computation.
_BOUNDS_CACHE = {}
_BOUNDS_CACHE_LIMIT = 200000
_BOUNDS_CACHE_STATS = {'calls': 0, 'hits': 0, 'verified': 0}


def bounds(entity):
    points=entity.get('source_visual_footprint_polygon_xy_m')
    if not points:return rectangular_bounds(entity)
    center=entity['center_xy_m']
    pts_key=entity.get('_footprint_tuple')
    if pts_key is None:
        pts_key=points if type(points) is tuple else tuple(tuple(p) for p in points)
    key=(pts_key,entity.get('uniform_scale',1),entity.get('yaw_deg',0),center[0],center[1])
    _BOUNDS_CACHE_STATS['calls']+=1
    value=_BOUNDS_CACHE.get(key)
    if value is None:
        value=_footprint_bounds(points,entity)
        if len(_BOUNDS_CACHE)>=_BOUNDS_CACHE_LIMIT:_BOUNDS_CACHE.clear()
        _BOUNDS_CACHE[key]=value
    else:
        _BOUNDS_CACHE_STATS['hits']+=1
        if os.environ.get('RHG_BOUNDS_CACHE_VERIFY')=='1':
            fresh=_footprint_bounds(points,entity)
            if fresh!=value:
                raise AssertionError('bounds_cache_mismatch: %r cached=%r fresh=%r'%(entity.get('entity_id'),value,fresh))
            _BOUNDS_CACHE_STATS['verified']+=1
    return list(value)


def door_motion_obstacles(pose, plan):
    """Use producer-expanded continuous motion bounds at the body's full height."""
    base=pose.get('base_z_m',0);top=base+pose['dimensions_m'][2]
    for zone in plan.get('_door_motion_volumes',[]):
        lo,hi=zone['bounds_xyz_m']
        if min(top,hi[2])>max(base,lo[2]):
            yield zone,[lo[0],lo[1],hi[0],hi[1]]


DOOR_FRAME_CLEARANCE_M=.003


def door_frame_obstacles(pose, plan):
    """Measured solid frames, including flanges missed by the plan opening.

    Horizontal clearance is conservative at native-body AABB level; independent
    saved-mesh acceptance remains mandatory. Vertical contact is not waived.
    """
    base=pose.get('base_z_m',0);top=base+pose['dimensions_m'][2]
    for frame in plan.get('_door_frame_bounds',[]):
        lo,hi=frame['bbox_m']
        if min(top,hi[2])>=max(base,lo[2])-1e-9:
            yield frame,[lo[0]-DOOR_FRAME_CLEARANCE_M,lo[1]-DOOR_FRAME_CLEARANCE_M,
                         hi[0]+DOOR_FRAME_CLEARANCE_M,hi[1]+DOOR_FRAME_CLEARANCE_M]


def door_frame_contact(box, obstacle):
    """Touching a clearance boundary is blocked, even with zero overlap area."""
    return all(min(box[i+2],obstacle[i+2])>=max(box[i],obstacle[i])-1e-9
               for i in (0,1))


def structure_pose_blocked(pose, plan):
    """Prune only poses the unchanged structural placement gate must reject."""
    box=bounds(pose);base=pose.get('base_z_m',0)
    if base<2.1 and any(intersection(box,opening)>1e-6
                       for _,opening in _room_opening_boxes(plan,pose['room_id'])):
        return True
    for zone in plan.get('_door_swing_keepouts',[]):
        lo,hi=zone['bbox_m']
        if (min(base+pose['dimensions_m'][2],hi[2])-max(base,lo[2])>.005
                and intersection(box,[lo[0],lo[1],hi[0],hi[1]])>1e-6):
            return True
    if any(door_frame_contact(box,obstacle) for _,obstacle in door_frame_obstacles(pose,plan)):
        return True
    return any(all(min(box[i+2],obstacle[i+2])>max(box[i],obstacle[i])
                   for i in (0,1)) for _,obstacle in door_motion_obstacles(pose,plan))


def load_request(path):
    raw = Path(path).read_bytes()
    request = json.loads(raw)
    from style_attribute_consumer import soft_style
    soft_style(request)
    if request.get('schema') != 'rhg.scene_request.v1':
        raise ValueError('Expected rhg.scene_request.v1')
    if request.get('mode') not in ('locked', 'pool'):
        raise ValueError('mode must be locked or pool')
    collision_policy=request.get('collision_admission_policy',os.environ.get('RHG_COLLISION_ADMISSION_POLICY','disabled'))
    if (collision_policy not in (None,'disabled','source_solid_v1') or
            'collision_admission_policy' in request and collision_policy is None):
        raise ValueError('Unsupported collision_admission_policy')
    if collision_policy is not None:
        request.setdefault('collision_admission_policy',collision_policy)
    if request.get('functional_front_policy','legacy_strict') not in {'prefer_visual','legacy_strict'}:
        raise ValueError('Unsupported functional_front_policy')
    if not isinstance(request.get('task_text'), str) or not request['task_text'].strip():
        raise ValueError('Original task_text is required')
    furniture = request.get('furniture')
    if not isinstance(furniture, list) or not furniture:
        raise ValueError('Explicit furniture requirements are required')
    ids = [row['entity_id'] for row in furniture]
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate furniture entity_id')
    for row in furniture:
        key = 'asset_id' if request['mode'] == 'locked' else 'candidate_asset_ids'
        if not row.get(key):
            raise ValueError('Missing '+key+' for '+row['entity_id'])
    RepairConstraints(request)
    request['_sha256'] = hashlib.sha256(raw).hexdigest()
    surface_index=os.environ.get('RHG_PREPARED_SUPPORT_SURFACES')
    if surface_index:
        prepared=json.loads(Path(surface_index).read_text())
        if prepared.get('schema')!='rhg.prepared_support_surfaces.v1':
            raise ValueError('Unsupported prepared support surface index')
        refs=request.setdefault('support_surface_feedback',[])
        for ref in prepared['sources']:
            if ref not in refs:refs.append(ref)
    request.setdefault('support_region_policy','mesh_union')
    request.setdefault('floor_cover_policy','measured_support')
    floor_index=os.environ.get('RHG_PREPARED_FLOOR_BODY_GEOMETRY')
    if floor_index:
        request.setdefault('floor_body_geometry_index',{'path':floor_index,
            'sha256':hashlib.sha256(Path(floor_index).read_bytes()).hexdigest()})
    search=request.setdefault('search',{})
    for key,value in {'grid_step_m':.4,'fine_grid_step_m':.2,'max_nodes_per_room':80000,'max_seconds_per_room':180,
                      'critical_boundary_poses':True,'chair_tangent_offsets_m':[0,-.1,.1,-.2,.2,-.3,.3],
                      'rug_center_offsets_m':[0,-.1,.1,-.2,.2,-.3,.3],
                      'living_wall_pair_ordering':True,'living_tv_pair_ordering':True,
                      'living_tv_pose_memo':True,
                      'kitchen_fridge_first':False,'kitchen_counter_reserve':True,
                      'bathroom_shower_reserve':True,'living_pair_decor_pruning':True}.items():
        search.setdefault(key,value)
    _search_grid_step(search)
    _search_grid_step(search,'fine_grid_step_m',allow_zero=True,default=.2)
    return request


def room_search_budget(search, room):
    """Return ``(max_nodes, max_seconds)`` for one room of ``plan['rooms']``.

    Global values come from ``search['max_nodes_per_room']`` (default 30000) and
    ``search['max_seconds_per_room']`` (default 120), exactly as before. If
    ``search['room_budget_overrides']`` has an entry for ``room['room_id']`` (checked
    first) or else ``room.get('room_type')``, each key it gives lowers the global
    value: the result is ``min(global, override)``; an override never raises a
    budget. Without a matching entry the global pair is returned unchanged.
    ``max_nodes`` is an int and ``max_seconds`` a float.
    """
    max_nodes=int(search.get('max_nodes_per_room',30000))
    seconds=float(search.get('max_seconds_per_room',120))
    overrides=search.get('room_budget_overrides',{})
    if room['room_id'] in overrides:
        entry=overrides[room['room_id']]
    else:
        entry=overrides.get(room.get('room_type'),{})
    if 'max_nodes_per_room' in entry:
        max_nodes=int(min(max_nodes,entry['max_nodes_per_room']))
    if 'max_seconds_per_room' in entry:
        seconds=float(min(seconds,entry['max_seconds_per_room']))
    return max_nodes,seconds


def front_vector(entity):
    axis = entity.get('canonical_front_axis')
    offset = _FRONT_AXIS_DEG.get(axis)
    if offset is None:
        raise ValueError('Unknown functional front: '+entity['entity_id'])
    angle = math.radians(entity['yaw_deg'] + offset)
    return [math.cos(angle), math.sin(angle)]


def overlap_3d(a, b):
    if a.get('role') in ('rug','carpet') or b.get('role') in ('rug','carpet'):
        return False
    az, bz = a.get('base_z_m', 0), b.get('base_z_m', 0)
    return min(az+a['dimensions_m'][2], bz+b['dimensions_m'][2])-max(az,bz) > .005 and intersection(bounds(a),bounds(b)) > 1e-5


def relation_errors(poses, relations):
    errors = []
    for relation in relations:
        if relation['subject'] not in poses or relation['object'] not in poses:
            continue
        a,b = poses[relation['subject']],poses[relation['object']]
        dx = b['center_xy_m'][0]-a['center_xy_m'][0]
        dy = b['center_xy_m'][1]-a['center_xy_m'][1]
        distance = math.hypot(dx,dy)
        kind = relation['kind']
        special=_relation_failure(relation,a,b,poses,bounds,front_vector)
        if special is not None:
            if special:errors.append({'reason':'entity_relation','relation':relation,'distance_m':distance})
            continue
        if kind == 'inset':
            # Child-to-parent relation requires the source-certified authored pose.
            # Saved mesh collision and native installation checks still apply.
            ok = certified_inset_bbox_overlap(b,a)
        elif kind == 'faces':
            f = front_vector(a)
            ok = distance > 1e-6 and (f[0]*dx+f[1]*dy)/distance >= math.cos(math.radians(relation.get('tolerance_deg',30)))
        elif kind == 'in_front_of':
            f = front_vector(b)
            forward = -dx*f[0]-dy*f[1]
            lateral = abs(dx*f[1]-dy*f[0])
            ok = forward > 0 and lateral <= relation.get('lateral_tolerance_m',.6)
            if ok and a.get('role')=='coffee_table' and b.get('role')=='sofa' and os.environ.get('RHG_COFFEE_LEGROOM','1')!='0':
                # Centre distance alone lets a table touch an L-sofa's chaise; keep legroom to the sofa's real outline.
                ok = footprint_rect_clearance(b,bounds(a)) >= COFFEE_SOFA_MIN_CLEARANCE_M-1e-6
        elif kind == 'near':
            ok = distance <= relation['maximum_m']
        elif kind == 'distance':
            ok = relation['minimum_m'] <= distance <= relation['maximum_m']
            if not ok and {a.get('role'),b.get('role')}=={'coffee_table','sofa'} and os.environ.get('RHG_COFFEE_LEGROOM','1')!='0':
                # The fixed centre band assumes a ~1 m deep sofa. A deep (L/chaise) sofa's centre sits inside the chaise,
                # so measure the same intent as legroom from the table to the sofa's actual outline instead.
                sofa,table=(a,b) if a.get('role')=='sofa' else (b,a)
                if float(sofa.get('dimensions_m',[0,0])[1])>DEEP_SOFA_DEPTH_M:
                    clearance=footprint_rect_clearance(sofa,bounds(table))
                    ok = COFFEE_SOFA_MIN_CLEARANCE_M-1e-6 <= clearance <= COFFEE_SOFA_MAX_CLEARANCE_M+1e-6
        else:
            raise ValueError('Unsupported relation '+kind)
        if not ok:
            errors.append({'reason':'entity_relation','relation':relation,'distance_m':distance})
    return errors


def centered_tv_relation_errors(parent, assigned, television_domains, relations, request, constraints=None):
    """Reject a parent only if every possible centered TV front fails faces.

    mesh_union contact resolves only Z. Fixed children and legacy support can
    have another XY, so their actual poses remain the authority. The TV front
    may differ from its parent's by five degrees: retain every source-specific
    preferred/cardinal yaw accepted by the same functional point generator.
    """
    if not _functional_policy_enabled(request) or request.get('support_region_policy')=='legacy_vertex':return []
    parent_id=parent['entity_id']
    pf0,pf1=front_vector(parent)
    px,py=_tv_anchor(parent)
    errors=[]
    for television,candidates in television_domains:
        eid=television['entity_id']
        if (television.get('role')!='television' or support_mode(television)!='surface'
                or eid in assigned or (constraints is not None and eid in constraints.fixed)
                or not _television_pair(television)):continue
        ready=[r for r in relations if r['kind']=='faces' and (
            (r['subject']==eid and (r['object']==parent_id or r['object'] in assigned)) or
            (r['object']==eid and (r['subject']==parent_id or r['subject'] in assigned)))]
        if not ready:continue
        base_contract=float(television.get('contract_yaw_deg',television.get('yaw_deg',0)))
        seen_axes=set()
        seen_world_angles=set()
        valid_fronts=[]
        for candidate in candidates:
            axis=candidate['canonical_front_axis']
            front_angle=_FRONT_AXIS_DEG[axis]
            if axis in seen_axes:continue
            seen_axes.add(axis)
            preferred=(base_contract+90-front_angle)%360
            for yaw in dict.fromkeys(round(a%360,5) for a in (preferred,0.,90.,180.,270.)):
                world_deg=round((yaw+front_angle)%360,5)
                if world_deg in seen_world_angles:continue
                seen_world_angles.add(world_deg)
                rad=math.radians(yaw+front_angle)
                fx,fy=math.cos(rad),math.sin(rad)
                if fx*pf0+fy*pf1>=_COS_5_DEG:
                    valid_fronts.append((fx,fy))
        if not valid_fronts:continue
        # Pre-evaluate object-side faces (independent of TV yaw) and vector terms for subject-side faces.
        obj_failed=[]
        subj_checks=[]
        for r in ready:
            cos_tol=math.cos(math.radians(r.get('tolerance_deg',30)))
            if r['subject']==eid:
                if r['object']==eid:
                    subj_checks.append((r,0.,0.,0.,cos_tol))
                else:
                    other=parent if r['object']==parent_id else assigned[r['object']]
                    dx=other['center_xy_m'][0]-px;dy=other['center_xy_m'][1]-py
                    subj_checks.append((r,dx,dy,math.hypot(dx,dy),cos_tol))
            else:
                other=parent if r['subject']==parent_id else assigned[r['subject']]
                af0,af1=front_vector(other)
                dx=px-other['center_xy_m'][0];dy=py-other['center_xy_m'][1]
                dist=math.hypot(dx,dy)
                if not (dist>1e-6 and (af0*dx+af1*dy)/dist>=cos_tol):
                    obj_failed.append(r)
        compatible=False
        failed=[]
        if not obj_failed:
            for fx,fy in valid_fronts:
                this_failed=[r for r,dx,dy,dist,cos_tol in subj_checks
                             if not (dist>1e-6 and (fx*dx+fy*dy)/dist>=cos_tol)]
                if not this_failed:
                    compatible=True;break
                failed.extend(this_failed)
        else:
            # At least one object-side relation always fails; gather all failing relations across valid fronts.
            obj_failed_ids={id(r) for r in obj_failed}
            for fx,fy in valid_fronts:
                for r in ready:
                    if id(r) in obj_failed_ids:
                        failed.append(r)
                for r,dx,dy,dist,cos_tol in subj_checks:
                    if not (dist>1e-6 and (fx*dx+fy*dy)/dist>=cos_tol):
                        failed.append(r)
        if not compatible:
            for relation in failed:
                error={'reason':'centered_tv_relation_forward_check','relation':relation}
                if error not in errors:errors.append(error)
    return errors


_RELATION_SCOPE_STATS = {'frames': 0, 'fast_calls': 0, 'verified_calls': 0, 'fixed_error_frames': 0}


class FrameRelationErrors:
    """relation_errors for one depth-first search frame, split by what each relation reads.

    Inside one frame of search() every other assignment is restored before the next pose of
    the moving entity is tested, so a relation that does not read the moving entity has one
    fixed result for the whole frame. It is evaluated once here; only relations that read the
    moving entity (subject, object, or the opposite_seats target) are evaluated per pose.
    errors() returns exactly relation_errors(dict(assigned, **{eid: pose}), relations),
    element for element and in the same order. RHG_RELATION_SCOPE_VERIFY=1 recomputes the
    full result on every call and raises on any difference.
    """

    def __init__(self, eid, assigned, relations):
        self.eid = eid
        self.relations = relations
        self.moving = []
        fixed = []
        for index, relation in enumerate(relations):
            reads = {relation['subject'], relation['object']}
            if relation.get('kind') == 'opposite_seats' and relation.get('target') is not None:
                reads.add(relation['target'])
            (self.moving if eid in reads else fixed).append((index, relation))
        others = {key: value for key, value in assigned.items() if key != eid}
        self.fixed_errors = [(index, error) for index, relation in fixed
                             for error in relation_errors(others, [relation])]
        self.moving_relations = [relation for _, relation in self.moving]
        self.verify = os.environ.get('RHG_RELATION_SCOPE_VERIFY') == '1'
        _RELATION_SCOPE_STATS['frames'] += 1
        if self.fixed_errors:
            _RELATION_SCOPE_STATS['fixed_error_frames'] += 1

    def errors(self, pose, assigned):
        if pose['entity_id'] != self.eid:
            raise ValueError('FrameRelationErrors used for another entity')
        poses = dict(assigned, **{pose['entity_id']: pose})
        if not self.fixed_errors:
            result = relation_errors(poses, self.moving_relations)
        else:
            rows = list(self.fixed_errors)
            for index, relation in self.moving:
                rows.extend((index, error) for error in relation_errors(poses, [relation]))
            result = [error for _, error in sorted(rows, key=lambda row: row[0])]
        _RELATION_SCOPE_STATS['fast_calls'] += 1
        if self.verify:
            full = relation_errors(poses, self.relations)
            if full != result:
                raise AssertionError('frame_relation_scope_mismatch: entity=%s full=%r fast=%r'
                                     % (self.eid, full, result))
            _RELATION_SCOPE_STATS['verified_calls'] += 1
        return result


def compile_relations(entities, request):
    relations = copy.deepcopy(request.get('relations', []))
    by_id = {e['entity_id']:e for e in entities}
    for e in entities:
        target = e.get('front_target_entity_id')
        if target in by_id and not (e['role']=='side_table' and 'nightstand' in e.get('layout_relation','')):
            relations.append({'kind':'faces','subject':e['entity_id'],'object':target,'source':'original_front_target'})
    from functional_layout import augment
    augment(entities,relations)
    # Preserve named living-room semantics even when the old slots had only prose.
    for room in sorted({e.get('room_id') for e in entities}):
        rows = [e for e in entities if e.get('room_id') == room]
        sofa = next((e for e in rows if e.get('role') == 'sofa'),None)
        tv = next((e for e in rows if e.get('role') == 'television'),None)
        coffee = next((e for e in rows if e.get('role') == 'coffee_table'),None)
        if sofa and tv:
            relations.append({'kind':'faces','subject':sofa['entity_id'],'object':tv['entity_id'],'source':'living_function'})
        if sofa and coffee:
            relations.append({'kind':'in_front_of','subject':coffee['entity_id'],'object':sofa['entity_id'],'source':'living_function'})
    for rel in relations:
        if rel['subject'] not in by_id or rel['object'] not in by_id:
            raise ValueError('Relation references absent furniture: '+str(rel))
        if by_id[rel['subject']].get('room_id') != by_id[rel['object']].get('room_id'):
            raise ValueError('Cross-room furniture relation requires a whole-house solver: '+str(rel))
    return relations


def pose_access_box(pose, side, compact_kitchen=None):
    access=_access_box(pose,pose.get('binding_semantic_key',pose.get('role')),side)
    import re
    explicit=re.search(r'front_clearance_m=([0-9.]+)',str(pose.get('layout_relation','')))
    if explicit:
        depth=float(explicit.group(1));a=bounds(pose)
        access=({'W':[a[2],a[1],a[2]+depth,a[3]],'E':[a[0]-depth,a[1],a[0],a[3]],
                 'S':[a[0],a[3],a[2],a[3]+depth],'N':[a[0],a[1]-depth,a[2],a[1]]})[side]
    from functional_layout import compact_kitchen_level, COOKING_ROLES
    if access and compact_kitchen_level(pose,compact_kitchen)>=1:
        from bind_fixed_layout import semantic_key
        role=pose.get('binding_semantic_key') or semantic_key(pose)
        cap=.50 if role in COOKING_ROLES else .60 if role in {'kitchen_counter','refrigerator'} else None
        if cap is not None:
            axis=0 if side in {'W','E'} else 1
            depth=min(access[axis+2]-access[axis],cap)
            if side in {'W','S'}:access[axis+2]=access[axis]+depth
            else:access[axis]=access[axis+2]-depth
    return access


LARGE_FLOOR_ANCHOR_ROLES=frozenset({'wardrobe'})
PARTNER_BOUND_ROLES=frozenset({'coffee_table'})   # placed right after the pieces it is related to (sofa, TV cabinet), before loose decor
PARTNER_BOUND_PRIORITY=2.5
WALL_FLUSH_RELAX_MAX_GAP_M=.40
FLOOR_COVER_DEAD_LIMIT=6000   # a rug that failed this many poses against its neighbours without ever fitting
DEAD_PAIR_LIMIT=300   # a supported item that never once found a pose on this parent source after this many tries
WALL_FLUSH_RELAX_PENALTY=10.
FROZEN_DERIVED_KEYS=('derived_support_relation','floor_cover_contact_evidence','floor_cover_ancestor_height_delta_m')


def _living_search_enabled(request, key):
    """Return a living-room search-ordering switch without changing defaults."""
    search=request.get('search',{})
    return bool(search.get(key,True))


def _search_switch(request, key, default=True):
    """Read a task-scoped ordering switch; omitted switches are enabled."""
    return bool(request.get('search',{}).get(key,default))


def _room_has_type(plan, room_id, room_types):
    return any(r.get('room_id')==room_id and r.get('room_type') in room_types
               for r in plan.get('rooms',[]))


def _kitchen_priority_override(entity, assigned, plan, request):
    if not _search_switch(request,'kitchen_fridge_first',False):
        return None
    if not _room_has_type(plan,entity.get('room_id'),{'kitchen'}):
        return None
    from kitchen_relations import semantic as kitchen_semantic
    kind=kitchen_semantic(entity)
    return {'fridge':-.65,'counter':-.55,'sink':-.45,'stove':-.35}.get(kind)


def _bathroom_priority_override(entity, assigned, plan, request):
    if not _search_switch(request,'bathroom_shower_reserve'):
        return None
    if not _room_has_type(plan,entity.get('room_id'),{'bathroom','bath','washroom','toilet','wc'}):
        return None
    from bathroom_relations import semantic as bathroom_semantic
    kind=bathroom_semantic(entity)
    return {'shower':-.65,'bathtub':-.60,'sink':-.20,'toilet':-.10}.get(kind)


def _pose_wall_sides(pose, room, tolerance=1e-6):
    x0,y0,x1,y1=[float(v) for v in room['bounds_m']]
    box=bounds(pose)
    gaps={'W':abs(box[0]-x0),'E':abs(x1-box[2]),'S':abs(box[1]-y0),'N':abs(y1-box[3])}
    return tuple(side for side,gap in gaps.items() if gap<=tolerance)


def _remaining_wall_runs(pose, room, plan):
    runs=[]
    box=bounds(pose)
    sides=_pose_wall_sides(pose,room)
    for side,segments in _living_wall_segments(plan,room).items():
        axis=0 if side in {'N','S'} else 1
        occupied=(box[axis],box[axis+2]) if side in sides else None
        for lo,hi in segments:
            pieces=[(float(lo),float(hi))]
            if occupied:
                a,b=occupied;next_pieces=[]
                for start,end in pieces:
                    if b<=start or a>=end:
                        next_pieces.append((start,end));continue
                    if start<a:next_pieces.append((start,min(a,end)))
                    if b<end:next_pieces.append((max(b,start),end))
                pieces=next_pieces
            runs.extend((side,max(0.,end-start)) for start,end in pieces if end-start>1e-6)
    return runs


def _kitchen_counter_reserve_key(pose, room, plan):
    """Rank counter poses by whether a native fridge still has a wall run."""
    runs=_remaining_wall_runs(pose,room,plan)
    room_bounds=room['bounds_m'];width=room_bounds[2]-room_bounds[0];depth=room_bounds[3]-room_bounds[1]
    required_span=.90  # .75m fridge body plus the minimum stove separation margin.
    required_depth=.75+.60  # body depth plus its functional access strip.
    max_run=max((length for _,length in runs),default=0.)
    total=sum(length for _,length in runs)
    feasible=max_run+1e-6>=required_span and total+1e-6>=required_span and max(width,depth)+1e-6>=required_depth
    return (0 if feasible else 1, round(-max_run,6), round(-total,6), pose.get('_cost',0.),
            tuple(round(v,6) for v in pose.get('center_xy_m',())))


def _bathroom_shower_reserve_key(pose, room, plan):
    """Rank showers by corner placement and remaining fixture wall capacity."""
    runs=_remaining_wall_runs(pose,room,plan)
    max_run=max((length for _,length in runs),default=0.)
    total=sum(length for _,length in runs)
    fixture_span=1.35  # sink + toilet footprints with a compact separating gap.
    feasible=max_run+1e-6>=.60 and total+1e-6>=fixture_span
    corner=1 if len(_pose_wall_sides(pose,room))<2 else 0
    return (corner, 0 if feasible else 1, round(-max_run,6), round(-total,6),
            pose.get('_cost',0.),tuple(round(v,6) for v in pose.get('center_xy_m',())))


def _living_decor_key(assigned):
    rows=[]
    for eid,pose in sorted(assigned.items()):
        rows.append((eid,pose.get('asset_id'),
                     tuple(round(float(v),4) for v in pose.get('center_xy_m',())),
                     round(float(pose.get('yaw_deg',0.))%360,3),
                     tuple(round(float(v),4) for v in pose.get('dimensions_m',())),
                     round(float(pose.get('base_z_m',0.)),4)))
    return tuple(rows)


def _living_decor_cache_key(room_id, assignments):
    """Key the decor forward check by every currently visible assignment.

    The probe calls placement and relation checks with the full assignment map,
    so a sofa/TV-only key could reuse a dead result after another furniture item
    changed the available coffee-table space.
    """
    return (room_id, _living_decor_key(assignments))


def _living_wall_side(entity):
    role=str(entity.get('role',''))
    category=str(entity.get('category',''))
    slot=str(entity.get('layout_slot_id',''))
    text=str(entity.get('layout_relation',''))
    if role=='sofa':return 'sofa'
    if role=='television':return 'television'
    if role=='media_console' or category=='media_console' or 'media_console' in slot or 'media_console' in text:
        return 'media_console'
    return None


def _living_wall_segments(plan, room):
    """Return windowless wall runs after reserving structural portals and windows.

    This is a ranking aid only. Placement admission continues to use the existing
    opening/window checks in ``placement_errors``.
    """
    cache=plan.get('_living_wall_segments_by_room')
    if cache is not None and room['room_id'] in cache:
        return cache[room['room_id']]
    x0,y0,x1,y1=[float(v) for v in room['bounds_m']]
    walls={
        'W':{'orientation':'V','line':x0,'interval':(y0,y1),'occupied':[]},
        'E':{'orientation':'V','line':x1,'interval':(y0,y1),'occupied':[]},
        'S':{'orientation':'H','line':y0,'interval':(x0,x1),'occupied':[]},
        'N':{'orientation':'H','line':y1,'interval':(x0,x1),'occupied':[]},
    }
    def side_for(row):
        orientation=row.get('wall_orientation')
        line=float(row.get('wall_line_m',0.))
        choices=[s for s,w in walls.items() if w['orientation']==orientation]
        return min(choices,key=lambda s:abs(walls[s]['line']-line)) if choices else None
    def reserve(row, interval, margin):
        if not interval or room['room_id'] not in row.get('room_ids',[row.get('room_id')]):return
        side=side_for(row)
        if side is None:return
        lo,hi=walls[side]['interval']
        start=max(lo,float(interval[0])-margin);end=min(hi,float(interval[1])+margin)
        if end>start+1e-9:walls[side]['occupied'].append((start,end))
    explicit_pairs={frozenset(d.get('room_ids',[])) for d in plan.get('doors',[])}
    for row in plan.get('doors',[]):
        reserve(row,row.get('door_interval_m'),.1)
    for row in plan.get('topology_adjacencies',[]):
        if row.get('open_connection'):
            reserve(row,row.get('open_interval_m') or row.get('overlap_interval_m'),.1)
        elif row.get('door_interval_m') and frozenset(row.get('room_ids',[])) not in explicit_pairs:
            reserve(row,row.get('door_interval_m'),.1)
    for row in plan.get('windows',[]):
        if row.get('room_id')==room['room_id']:
            reserve(row,row.get('window_interval_m'),0.)
    result={}
    for side,wall in walls.items():
        lo,hi=wall['interval'];cursor=lo;free=[]
        for start,end in sorted(wall['occupied']):
            start=max(lo,start);end=min(hi,end)
            if end<=start:continue
            if start>cursor+1e-9:free.append((round(cursor,6),round(start,6)))
            cursor=max(cursor,end)
        if cursor<hi-1e-9:free.append((round(cursor,6),round(hi,6)))
        result[side]=free
    return result


def _living_front_side(pose):
    front=front_vector(pose)
    return ('E' if front[0]>0 else 'W') if abs(front[0])>abs(front[1]) else ('N' if front[1]>0 else 'S')


def _living_candidate_span(candidate, wall_side):
    dims=candidate.get('dimensions_m') or [0.,0.,0.]
    front_axis=candidate.get('canonical_front_axis')
    tangent_axis=0 if wall_side in {'N','S'} else 1
    if front_axis in {'+X','-X'}:
        tangent_axis=1-tangent_axis
    return float(dims[tangent_axis])


def _living_pair_score(sofa_pose, room, plan, console_candidates, tv_candidates):
    """Score a sofa pose by whether its facing wall can center the TV group."""
    wall_side=_living_front_side(sofa_pose)
    tangent_axis=0 if wall_side in {'N','S'} else 1
    center=float(sofa_pose['center_xy_m'][tangent_axis])
    console_span=min((_living_candidate_span(c,wall_side) for c in console_candidates),default=0.)
    tv_span=min((_living_candidate_span(c,wall_side) for c in tv_candidates),default=0.)
    required=max(console_span,tv_span)
    segments=_living_wall_segments(plan,room).get(wall_side,[])
    fits=[min(center-required/2.-lo,hi-(center+required/2.)) for lo,hi in segments]
    best=max(fits,default=-float('inf'))
    return (0 if best>=-1e-6 else 1, round(best,6), wall_side)


def _living_pose_wall_side(pose, room):
    x0,y0,x1,y1=[float(v) for v in room['bounds_m']]
    inner=[x0,y0,x1,y1];box=bounds(pose)
    gaps={'W':abs(box[0]-inner[0]),'S':abs(box[1]-inner[1]),
          'E':abs(inner[2]-box[2]),'N':abs(inner[3]-box[3])}
    return min(gaps,key=gaps.get)


def _living_console_pose_key(pose, sofa_pose, room, plan, tv_candidates):
    target=_living_front_side(sofa_pose)
    actual=_living_pose_wall_side(pose,room)
    opposite={'N':'S','S':'N','E':'W','W':'E'}
    facing_bad=0 if _living_front_side(pose)==opposite[target] else 1
    tangent_axis=0 if target in {'N','S'} else 1
    delta=abs(float(pose['center_xy_m'][tangent_axis])-float(sofa_pose['center_xy_m'][tangent_axis]))
    required=max(_living_candidate_span(pose,target),
                 min((_living_candidate_span(c,target) for c in tv_candidates),default=0.))
    fits=[min(float(pose['center_xy_m'][tangent_axis])-required/2.-lo,
              hi-(float(pose['center_xy_m'][tangent_axis])+required/2.))
          for lo,hi in _living_wall_segments(plan,room).get(target,[])]
    fit=max(fits,default=-float('inf'))
    return (0 if actual==target else 1, facing_bad, 0 if fit>=-1e-6 else 1,
            round(delta,6), round(-fit,6), pose.get('_cost',0.))


def _living_tv_memo_key(parent_pose, assigned, tv_asset_ids):
    context=[]
    for eid,row in sorted(assigned.items()):
        context.append((eid,row.get('asset_id'),tuple(round(float(v),4) for v in row.get('center_xy_m',())),
                        round(float(row.get('yaw_deg',0.))%360,3),row.get('wall_anchor'),
                        tuple(round(float(v),4) for v in row.get('dimensions_m',()))))
    return (parent_pose.get('entity_id'),parent_pose.get('asset_id'),
            tuple(round(float(v),4) for v in parent_pose.get('center_xy_m',())),
            round(float(parent_pose.get('yaw_deg',0.))%360,3),parent_pose.get('wall_anchor'),
            tuple(round(float(v),4) for v in parent_pose.get('dimensions_m',())),
            tuple(sorted(tv_asset_ids)),tuple(context))


def _living_priority_override(entity, assigned, context, request):
    if not context or not _living_search_enabled(request,'living_tv_pair_ordering'):
        return None
    sofa_id=context['sofa']['entity_id']
    if entity['entity_id']==sofa_id:
        return -.25
    if entity['entity_id'] in context['console_ids'] and sofa_id in assigned:
        return .05
    parent_id=entity.get('supported_by_entity_id') or entity.get('support_entity_id')
    if (entity['entity_id'] in context['television_ids'] and parent_id in assigned
            and parent_id in context['console_ids']):
        return .06
    if entity.get('role')=='coffee_table' and sofa_id in assigned:
        if any(cid in assigned for cid in context['console_ids']):return .12
    return None


WALL_ONLY_BACK_GAP_M=.10   # back of a wall-only piece may stand at most this far from the inner wall face


def _wall_only_roles():
    raw=os.environ.get('RHG_WALL_ONLY_ROLES','')   # off by default (= verified 036); 038 A/B pending
    return {r.strip() for r in raw.split(',') if r.strip()}


def _is_wall_only(entity):
    roles=_wall_only_roles()
    return bool(roles) and (str(entity.get('category') or '') in roles or str(entity.get('role') or '') in roles
                            or str(entity.get('normalized_category') or '') in roles)


def wall_backed_gap(pose, room, plan):
    """Distance from the back face of a pose to the inner face of the wall behind it (inf when undefined)."""
    try:
        f=front_vector(pose)
    except ValueError:
        return float('inf')
    wall=float(plan.get('wall_thickness_m',.2))/2
    x0,y0,x1,y1=room['bounds_m'];inner=[x0+wall,y0+wall,x1-wall,y1-wall];box=bounds(pose)
    if abs(f[0])>=abs(f[1]):
        return box[0]-inner[0] if f[0]>0 else inner[2]-box[2]
    return box[1]-inner[1] if f[1]>0 else inner[3]-box[3]


def positions(entity, candidate, room, plan, assigned, request, constraints=None, soft_deadline=None,
              skip_static_xy=None, skipped_static=None):
    """Native-size poses; a wall-only piece (default: bookcase) keeps only poses whose back stands on a wall.

    A free-standing bookcase was the most common unreasonable layout (59% off the wall, often 0.6 m in front of a
    window). Such pieces are best-effort furnishing, so when no wall pose exists the recovery may omit them instead."""
    poses=_positions_impl(entity,candidate,room,plan,assigned,request,constraints=constraints,
                          soft_deadline=soft_deadline,skip_static_xy=skip_static_xy,skipped_static=skipped_static)
    if poses and _is_wall_only(entity) and not (constraints and constraints.fixed.get(entity['entity_id'])):
        poses=[p for p in poses if wall_backed_gap(p,room,plan)<=WALL_ONLY_BACK_GAP_M+1e-6]
    return poses


def _positions_impl(entity, candidate, room, plan, assigned, request, constraints=None, soft_deadline=None,
                    skip_static_xy=None, skipped_static=None):
    """Native-size poses on a declared grid; old centers are ordering preferences."""
    from residential_soft_layout import validate_config,enabled,chair_slot_points,chair_template_points,room_penalty,meaningful_for_improvement
    soft_config=validate_config(request.get('search',{}).get('residential_soft_layout'))
    compact_kitchen=request.get('search',{}).get('compact_kitchen')
    dims = candidate['dimensions_m']
    if entity.get('_envelope_m') and os.environ.get('RHG_ENVELOPE_CONTRACT','hard')!='soft':
        # hard (default): the semantic envelope is the size contract. soft: the envelope centre/yaw stay ordering
        # preferences (below) but no candidate is excluded by size, so a full-coverage envelope cannot starve the search.
        from envelope_layout import fits_envelope
        if not fits_envelope(candidate, entity['_envelope_m']):return []
    frozen_pose = constraints.fixed.get(entity['entity_id']) if constraints else None
    parent_id = entity.get('supported_by_entity_id') or entity.get('support_entity_id')
    mode = support_mode(entity)
    original = entity['center_xy_m']
    front_angle={'+X':0,'+Y':90,'-X':180,'-Y':-90}[candidate['canonical_front_axis']]
    original_contract=float(entity.get('contract_yaw_deg',entity.get('yaw_deg',0)))
    preferred_yaw=(original_contract+90-front_angle+(180 if entity.get('role')=='bed' else 0))%360
    angles = [preferred_yaw] + [0.,90.,180.,270.]
    native_pose=None
    if mode=='inset_sink' and parent_id in assigned and assigned[parent_id].get('native_kitchen_pair'):
        from native_kitchen_contract import native_child_pose
        native_pose=native_child_pose(assigned[parent_id],candidate)
        if native_pose is None:return []
        angles=[native_pose['yaw_deg']]
        if frozen_pose and (abs(frozen_pose['yaw_deg']-native_pose['yaw_deg'])>1e-6
                or math.dist(frozen_pose['center_xy_m'],native_pose['center_xy_m'])>1e-6
                or abs(frozen_pose['base_z_m']-native_pose['base_z_m'])>1e-6):return []
    search=request.get('search',{})
    declared_step=_search_grid_step(search, default=.40)
    active_step=request.get('_active_grid_step_m', search.get('_active_grid_step_m', declared_step))
    step = _search_grid_step({'_active_grid_step_m': active_step},
                             '_active_grid_step_m', default=declared_step)
    wall = float(plan.get('wall_thickness_m',.2))/2+.005
    x0,y0,x1,y1 = room['bounds_m']
    inner = [x0+wall,y0+wall,x1-wall,y1-wall]
    zone=furnishing_zone_bounds(entity,request)
    search_inner=(inner if zone is None else
                  [max(inner[0],zone[0]),max(inner[1],zone[1]),
                   min(inner[2],zone[2]),min(inner[3],zone[3])])
    poses=[]
    for yaw in ([frozen_pose['yaw_deg']] if frozen_pose else dict.fromkeys(round(a % 360,5) for a in angles)):
        if soft_deadline is not None and time.monotonic()>=soft_deadline:break
        pose=dict(entity,dimensions_m=list(dims),source_dimensions_m=list(dims),uniform_scale=1.,
                  canonical_front_axis=candidate['canonical_front_axis'],yaw_deg=yaw,
                  source_visual_footprint_polygon_xy_m=candidate.get('source_visual_footprint_polygon_xy_m'),
                  source_support_geometry=candidate.get('source_support_geometry'),
                  source_support_plane_offset_m=candidate.get('source_support_plane_offset_m'))
        if enabled(soft_config) and not frozen_pose:pose.pop('_residential_soft_penalty',None)
        pose['_layout_contact_hull']=candidate.get('_layout_contact_hull')
        pose['_layout_contact_points']=candidate.get('_layout_contact_points')
        pose['_layout_support_ready']=candidate.get('_layout_support_ready',False)
        pose['_floor_body_geometry']=candidate.get('_floor_body_geometry')
        pose['_support_obstacles']=candidate.get('_support_obstacles')
        if '_footprint_tuple' in candidate:pose['_footprint_tuple']=candidate['_footprint_tuple']
        for key in ('native_kitchen_pair','canonical_path','runtime_path','asset_sha256','runtime_sha256','canonical_transform','source_component_provenance','_surface_feedback','source_functional_layout','storage_access_certificate'):
            if key in candidate:pose[key]=candidate[key]
        pose['asset_id']=candidate['asset_id']
        if (candidate.get('source_functional_layout') or {}).get('seating',{}).get('backrest_to_layout_boundary'):
            from functional_asset_policy import seating_boundary
            pose['seating_back_wall'],pose['seating_boundary_basis']=seating_boundary(entity,room,plan)
        pose['_original_center']=list(original)
        pose['_original_yaw']=preferred_yaw
        pose['_original_contract_yaw']=original_contract
        pose['contract_yaw_deg']=yaw+front_angle-90-(180 if entity['role']=='bed' else 0)
        local=bounds(dict(pose,center_xy_m=[0,0]))
        low=[search_inner[i]-local[i] for i in (0,1)];high=[search_inner[i+2]-local[i+2] for i in (0,1)]
        if any(a>b for a,b in zip(low,high)):
            continue
        if frozen_pose:
            # A singleton needs native support metadata, but no placement grid.
            points=[frozen_pose['center_xy_m']]
            if parent_id:
                if parent_id not in assigned:continue
                parent=assigned[parent_id]
                if mode=='surface':
                    plane=parent.get('source_support_plane_offset_m')
                    if plane is None:
                        if request.get('support_policy')!='verify_during_assembly':continue
                        plane=parent['dimensions_m'][2]
                        pose['support_height_hypothesis']={'status':'unverified','basis':'measured_parent_top_bound',
                            'required_gate':'actual_imported_support_contact_rays','value_m':plane}
                    pose['base_z_m']=parent.get('base_z_m',0)+plane
                elif mode=='wall':
                    front=front_vector(pose)
                    side=('W' if front[0]>0 else 'E') if abs(front[0])>abs(front[1]) else ('S' if front[1]>0 else 'N')
                    if parent.get('wall_anchor') and side!=parent['wall_anchor']:continue
                elif native_pose:
                    pose['base_z_m']=native_pose['base_z_m']
                else:
                    rim_offset=candidate.get('source_support_plane_offset_m')
                    if rim_offset is None:continue
                    pose['base_z_m']=parent.get('base_z_m',0)+parent['dimensions_m'][2]-rim_offset
                if mode in ('surface','inset_sink') and abs(frozen_pose['base_z_m']-pose.get('base_z_m',0))>.001:
                    continue
            pose['base_z_m']=frozen_pose['base_z_m']
            for key in FROZEN_DERIVED_KEYS:
                if key in frozen_pose:pose[key]=copy.deepcopy(frozen_pose[key])
        elif parent_id:
            if parent_id not in assigned:
                continue
            parent=assigned[parent_id]
            # Test the center and offsets within the actual parent; never use
            # the proxy dimensions to certify support or shrink the child.
            offset=[original[i]-parent['_original_center'][i] for i in (0,1)]
            turn=math.radians(parent['contract_yaw_deg']-parent['_original_contract_yaw'])
            points=[[parent['center_xy_m'][0]+math.cos(turn)*offset[0]-math.sin(turn)*offset[1],
                     parent['center_xy_m'][1]+math.sin(turn)*offset[0]+math.cos(turn)*offset[1]],parent['center_xy_m']]
            for ox in (-.25,0,.25):
                for oy in (-.25,0,.25):
                    points.append([parent['center_xy_m'][0]+ox,parent['center_xy_m'][1]+oy])
            if mode == 'surface':
                plane=parent.get('source_support_plane_offset_m')
                if plane is None:
                    if request.get('support_policy')!='verify_during_assembly':
                        continue
                    plane=parent['dimensions_m'][2]
                    pose['support_height_hypothesis']={'status':'unverified','basis':'measured_parent_top_bound',
                        'required_gate':'actual_imported_support_contact_rays','value_m':plane}
                pose['base_z_m']=parent.get('base_z_m',0)+plane
                pb=bounds(parent);child_local=bounds(dict(pose,center_xy_m=[0,0]))
                limits=[(pb[i]-child_local[i]+.005,pb[i+2]-child_local[i+2]-.005) for i in (0,1)]
                if all(a<=b for a,b in limits):
                    spacing=max(.04,min(.10,min(dims[:2])/2))
                    axes=[sorted({a,b,(a+b)/2,*[a+j*spacing for j in range(int((b-a)/spacing)+1)]}) for a,b in limits]
                    points.extend((x,y) for x in axes[0] for y in axes[1])
                if request.get('support_region_policy')!='legacy_vertex':
                    from functional_search_order import surface_points
                    points=surface_points(parent,pose,entity,points,request,front_vector)
            elif mode == 'wall':
                pose['base_z_m']=entity['base_z_m']
            else:
                if native_pose:
                    points=[native_pose['center_xy_m']];pose['base_z_m']=native_pose['base_z_m']
                else:
                    rim_offset=candidate.get('source_support_plane_offset_m')
                    if rim_offset is None:continue
                    pose['base_z_m']=parent.get('base_z_m',0)+parent['dimensions_m'][2]-rim_offset
            if mode=='wall':
                front=front_vector(pose)
                side=('W' if front[0]>0 else 'E') if abs(front[0])>abs(front[1]) else ('S' if front[1]>0 else 'N')
                if parent.get('wall_anchor') and side!=parent['wall_anchor']:continue
                fixed=0 if side in ('W','E') else 1;tangent=1-fixed
                points=[]
                pb=bounds(parent)
                tangent_low=max(low[tangent],pb[tangent]);tangent_high=min(high[tangent],pb[tangent+2])
                offsets={0,-.15,.15,-.3,.3,-.5,.5}
                if tangent_low<=tangent_high:
                    offsets.update(value-parent['center_xy_m'][tangent] for value in
                        [tangent_low,tangent_high,*[tangent_low+j*.10 for j in range(int((tangent_high-tangent_low)/.10)+1)]])
                for offset in sorted(offsets):
                    point=list(parent['center_xy_m']);point[fixed]=(low if side in ('W','S') else high)[fixed]
                    point[tangent]=min(high[tangent],max(low[tangent],parent['center_xy_m'][tangent]+offset))
                    points.append(point)
                if entity.get('_layout_kind')=='hood' and entity.get('_layout_parent_id') in assigned:
                    target=assigned[entity['_layout_parent_id']]
                    points.sort(key=lambda point:math.dist(point,target['center_xy_m']))
                    for offset in (0,-.10,.10):
                        point=list(parent['center_xy_m']);point[fixed]=(low if side in ('W','S') else high)[fixed]
                        point[tangent]=min(high[tangent],max(low[tangent],target['center_xy_m'][tangent]+offset));points.insert(0,point)
                top=parent.get('base_z_m',0)+(parent.get('source_support_plane_offset_m') or parent['dimensions_m'][2])
                clearances=request.get('mounting_clearances',{})
                if entity.get('_layout_kind')=='hood':
                    target=assigned[entity['_layout_parent_id']]
                    top=target.get('base_z_m',0)+target['dimensions_m'][2]
                    gaps=clearances.get('hood_above_cooktop_m',[.60,.70,.80])
                elif entity.get('layout_slot_id')=='kitchen_upper_cabinet':
                    gaps=clearances.get('upper_above_worktop_m',[.45,.55,.65])
                elif entity['role']=='mirror':gaps=clearances.get('mirror_above_parent_m',[.05,.10,.20])
                elif entity['role']=='television':gaps=clearances.get('tv_above_parent_m',[.15,.30,.45])
                else:gaps=[max(0.,entity['base_z_m']-top)]
                heights=sorted({top+float(gap) for gap in gaps})
                if heights and entity['base_z_m']>=heights[0]:heights.append(entity['base_z_m'])
                points=[[*point,z] for point in points for z in heights if z+dims[2]<=float(plan['wall_height_m'])-.005]
        else:
            xs={low[0],high[0],(low[0]+high[0])/2,min(high[0],max(low[0],original[0]))}
            ys={low[1],high[1],(low[1]+high[1])/2,min(high[1],max(low[1],original[1]))}
            xs.update(low[0]+i*step for i in range(int((high[0]-low[0])/step)+1))
            ys.update(low[1]+i*step for i in range(int((high[1]-low[1])/step)+1))
            if request.get('search',{}).get('critical_boundary_poses'):
                critical_events=[{low[i],high[i]} for i in (0,1)]
                obstacles=[b for _,b in _room_opening_boxes(plan,entity['room_id'])]
                obstacles += [[z['bbox_m'][0][0],z['bbox_m'][0][1],z['bbox_m'][1][0],z['bbox_m'][1][1]] for z in plan.get('_door_swing_keepouts',[])]
                obstacles += [box for _,box in door_motion_obstacles(pose,plan)]
                obstacles += [box for _,box in door_frame_obstacles(pose,plan)]
                for box in obstacles:
                    if not intersection(box,inner):continue
                    for axis,values in enumerate((xs,ys)):
                        for value in (box[axis]-local[axis+2]-.005,box[axis+2]-local[axis]+.005):
                            if low[axis]<=value<=high[axis]:
                                values.add(value);critical_events[axis].add(value)
                # Access is native geometry too: room-access and assigned
                # body/access contacts can bound intervals far narrower than
                # the declared grid. Add their exact events and interiors.
                front=front_vector(pose)
                access_side=('W' if front[0]>0 else 'E') if abs(front[0])>abs(front[1]) else ('S' if front[1]>0 else 'N')
                local_access=pose_access_box(dict(pose,center_xy_m=[0,0]),access_side,compact_kitchen)
                pairs=[]
                if local_access:
                    for axis,values in enumerate((xs,ys)):
                        for value in (inner[axis]-local_access[axis],inner[axis+2]-local_access[axis+2]):
                            if low[axis]<=value<=high[axis]:
                                values.add(value);critical_events[axis].add(value)
                for other in assigned.values():
                    if other.get('room_id')!=entity.get('room_id'):continue
                    pairs.append((local,bounds(other)))
                    if other.get('base_z_m',0)<.15:
                        if local_access and other.get('role') not in ('dining_chair','desk_chair','chair','rug'):
                            pairs.append((local_access,bounds(other)))
                        if other.get('_access') and entity.get('role') not in ('dining_chair','desk_chair','chair','rug'):
                            pairs.append((local,other['_access']))
                for own,obstacle in pairs:
                    for axis,values in enumerate((xs,ys)):
                        for value in (obstacle[axis]-own[axis+2],obstacle[axis+2]-own[axis]):
                            if low[axis]<=value<=high[axis]:
                                values.add(value);critical_events[axis].add(value)
                # A finite event partition augments the declared grid. The
                # original distance/yaw/wall cost still orders both old and new
                # samples, so narrow intervals are reachable within the budget.
                for axis,values in enumerate((xs,ys)):
                    events=sorted(critical_events[axis])
                    values.update((a+b)/2 for a,b in zip(events,events[1:]))
            ordered_ys=sorted(ys)
            points=[(x,y) for x in sorted(xs) for y in ordered_ys]
        critical_boxes=[]
        if not frozen_pose and _automatic_bedside_preference(entity):
            critical_boxes=[b for _,b in _room_opening_boxes(plan,entity['room_id'])]
            critical_boxes += [[z['bbox_m'][0][0],z['bbox_m'][0][1],z['bbox_m'][1][0],z['bbox_m'][1][1]] for z in plan.get('_door_swing_keepouts',[])]
            critical_boxes += [box for _,box in door_motion_obstacles(pose,plan)]
            critical_boxes += [box for _,box in door_frame_obstacles(pose,plan)]
        special=None if frozen_pose else _specialized_points(entity,pose,assigned,inner,low,high,bounds,front_vector,critical_boxes)
        if enabled(soft_config) and soft_config.get('adaptive_relations') and not frozen_pose and special is None:
            from adaptive_relations import points as adaptive_points
            points=adaptive_points(pose,assigned,inner,bounds,front_vector,plan)+points
        if enabled(soft_config) and soft_config.get('bathroom') is not None and not frozen_pose and special is None:
            from bathroom_relations import points as bathroom_points
            points= bathroom_points(pose,assigned,inner,bounds,front_vector,plan,soft_config['bathroom'])+points
        if enabled(soft_config) and soft_config.get('kitchen') is not None and not frozen_pose:
            from kitchen_relations import points as kitchen_points
            extra=kitchen_points(pose,assigned,inner,bounds,front_vector,plan,soft_config['kitchen'])
            if special is not None:special=extra+special
            else:points=extra+points
        if special is not None:
            points=special
            if entity.get('_layout_kind')=='rug' and request.get('search',{}).get('rug_center_offsets_m'):
                points=[]
                obstacles=[b for _,b in opening_boxes(plan,entity['room_id'])]
                obstacles += [[z['bbox_m'][0][0],z['bbox_m'][0][1],z['bbox_m'][1][0],z['bbox_m'][1][1]] for z in plan.get('_door_swing_keepouts',[])]
                obstacles += [box for _,box in door_motion_obstacles(pose,plan)]
                obstacles += [box for _,box in door_frame_obstacles(pose,plan)]
                for origin in special:
                    axes=[{origin[i]+float(offset) for offset in request['search']['rug_center_offsets_m']} for i in (0,1)]
                    targets=[assigned[k] for k in entity.get('_layout_targets',[]) if k in assigned]
                    group={e['entity_id']:e for e in targets}
                    group.update({e['entity_id']:e for e in assigned.values() if e.get('_layout_parent_id') in group})
                    for axis in (0,1):
                        axes[axis].update((low[axis],high[axis]))
                        for e in group.values():
                            contact=e.get('_layout_contact_hull')
                            if not contact:
                                from source_support import polygon_hull
                                contact=polygon_hull([(x,y) for x,y,z in (e.get('source_support_geometry') or {}).get('bottom_vertices_xyz_m',[]) if z<=.005])
                            if not contact:continue
                            vertices=transform_polygon(contact,e)
                            for edge in (min(p[axis] for p in vertices),max(p[axis] for p in vertices)):
                                axes[axis].update((edge-local[axis],edge-local[axis+2]))
                    for obstacle in obstacles:
                        if not intersection(obstacle,inner):continue
                        for axis in (0,1):
                            axes[axis].update((obstacle[axis]-local[axis+2]-.005,obstacle[axis+2]-local[axis]+.005))
                    for axis in (0,1):
                        minimum=max([low[axis]]+[e['center_xy_m'][axis]-local[axis+2] for e in targets])
                        maximum=min([high[axis]]+[e['center_xy_m'][axis]-local[axis] for e in targets])
                        axes[axis].update((minimum,maximum))
                        axes[axis]={p for p in axes[axis] if minimum<=p<=maximum}
                    points.extend((x,y) for x in sorted(axes[0]) for y in sorted(axes[1]))
            if entity.get('_layout_kind')=='chair' and request.get('search',{}).get('chair_tangent_offsets_m'):
                f=front_vector(pose);axis=1 if abs(f[0])>abs(f[1]) else 0
                points=[]
                from functional_layout import chair_edge_offsets
                table=assigned.get(entity.get('_layout_parent_id'))
                for original_point in special:
                    offsets=(chair_edge_offsets(bounds(table),local,axis,original_point[axis],
                                                request['search'].get('chair_edge_offset_step_m'),
                                                request['search']['chair_tangent_offsets_m'])
                             if table is not None else request['search']['chair_tangent_offsets_m'])
                    for offset in offsets:
                        point=list(original_point);point[axis]+=float(offset);points.append(point)
        if enabled(soft_config) and not frozen_pose and not parent_id and entity.get('_layout_kind')=='chair':
            table=assigned.get(entity.get('_layout_parent_id'))
            if table is not None:
                points.extend(chair_slot_points(pose,table,bounds,front_vector))
                points.extend(chair_template_points(pose,table,bounds,front_vector))
        if not frozen_pose and not parent_id and special is None:
            from functional_search_order import distance_band_points
            points.extend(distance_band_points(entity,assigned,request.get('relations',[]),front_vector))
        if not frozen_pose and _functional_policy_enabled(request) and parent_id and parent_id in assigned:
            points=_constrain_tv_points(entity,pose,assigned[parent_id],points,front_vector)
        if not frozen_pose and not parent_id and points:
            active_rels=(plan.get('_compiled_relations_by_entity') or {}).get(entity['entity_id'])
            if active_rels:
                eid_self=entity['entity_id']
                in_front_checks=[]
                dist_checks=[]
                coffee_legroom=os.environ.get('RHG_COFFEE_LEGROOM','1')!='0'
                for rel in active_rels:
                    kind=rel['kind']
                    if kind=='in_front_of':
                        if rel['subject']==eid_self and rel['object'] in assigned:
                            other=assigned[rel['object']]
                            fx,fy=front_vector(other)
                            ox,oy=other['center_xy_m']
                            in_front_checks.append((ox,oy,fx,fy,float(rel.get('lateral_tolerance_m',.6))+1e-6))
                    elif kind=='near':
                        partner_id=rel['object'] if rel['subject']==eid_self else rel['subject']
                        if partner_id in assigned:
                            ox,oy=assigned[partner_id]['center_xy_m']
                            dist_checks.append((ox,oy,0.,(float(rel['maximum_m'])+1e-6)**2))
                    elif kind=='distance':
                        partner_id=rel['object'] if rel['subject']==eid_self else rel['subject']
                        if partner_id in assigned:
                            other=assigned[partner_id]
                            ox,oy=other['center_xy_m']
                            min_m=float(rel['minimum_m']);max_m=float(rel['maximum_m'])
                            if coffee_legroom and {entity.get('role'),other.get('role')}=={'coffee_table','sofa'}:
                                sofa,table=(pose,other) if entity.get('role')=='sofa' else (other,pose)
                                if float(sofa.get('dimensions_m',[0,0])[1])>DEEP_SOFA_DEPTH_M:
                                    s_diag=math.hypot(float(sofa['dimensions_m'][0]),float(sofa['dimensions_m'][1]))*.5
                                    t_diag=math.hypot(float(table['dimensions_m'][0]),float(table['dimensions_m'][1]))*.5
                                    max_m=max(max_m,s_diag+t_diag+COFFEE_SOFA_MAX_CLEARANCE_M+.05)
                                    min_m=0.
                            dist_checks.append((ox,oy,max(0.,min_m-1e-6)**2,(max_m+1e-6)**2))
                if in_front_checks or dist_checks:
                    rel_filtered=[]
                    for pt in points:
                        px,py=pt[0],pt[1]
                        ok_pt=True
                        for ox,oy,fx,fy,lat_tol in in_front_checks:
                            dx=ox-px;dy=oy-py
                            if -dx*fx-dy*fy<=-1e-9 or abs(dx*fy-dy*fx)>lat_tol:
                                ok_pt=False;break
                        if not ok_pt:continue
                        for ox,oy,min_sq,max_sq in dist_checks:
                            d2=(px-ox)**2+(py-oy)**2
                            if d2<min_sq or d2>max_sq:
                                ok_pt=False;break
                        if ok_pt:rel_filtered.append(pt)
                    # Retain one sample when all points fail so search still logs entity_relation conflict evidence.
                    points=rel_filtered if rel_filtered else points[:1]
        floor_range_counter=None
        floor_range_side=None
        if not frozen_pose and entity.get('floor_range_counter_id') and entity['floor_range_counter_id'] in assigned:
            floor_range_counter=assigned[entity['floor_range_counter_id']]
            cb=bounds(floor_range_counter)
            floor_range_side=floor_range_counter.get('wall_anchor')
            # Add exact counter-run adjacent points on the counter's wall so narrow
            # kitchen slots (<=0.12 m gap) are never missed by the coarse grid,
            # and prune points guaranteed to fail floor_range_run_errors.
            run_points=[]
            if floor_range_side in ('W','E','S','N'):
                fixed_axis=0 if floor_range_side in ('W','E') else 1
                tangent_axis=1-fixed_axis
                wall_coord=low[fixed_axis] if floor_range_side in ('W','S') else high[fixed_axis]
                for gap in (.002,.01,.04,.08,.115):
                    for t_val in (cb[tangent_axis]-local[tangent_axis+2]-gap,
                                  cb[tangent_axis+2]-local[tangent_axis]+gap):
                        if low[tangent_axis]-1e-6<=t_val<=high[tangent_axis]+1e-6:
                            t_clamped=min(high[tangent_axis],max(low[tangent_axis],t_val))
                            pt=[0.,0.];pt[fixed_axis]=wall_coord;pt[tangent_axis]=t_clamped
                            run_points.append((pt[0],pt[1]))
            max_gap=_FLOOR_RANGE_COUNTER_GAP_M+1e-6
            filtered=[]
            for pt in run_points+points:
                px,py=pt[0],pt[1]
                ax0,ay0,ax1,ay1=px+local[0],py+local[1],px+local[2],py+local[3]
                if max(ax0-cb[2],cb[0]-ax1,ay0-cb[3],cb[1]-ay1,0.)<=max_gap:
                    filtered.append(pt)
            points=filtered
        align_back=not parent_id and mode!='wall' and _requires_wall_back(entity)
        flush_back=not align_back and mode!='wall' and _requires_wall_flush(entity)
        yaw_key=round(float(yaw)%360,3)
        can_skip_static=(skip_static_xy is not None and not frozen_pose and not parent_id
                         and mode!='wall' and not align_back)
        req_wall_back=_requires_wall_back(entity)
        use_layout_loss=bool(request.get('search',{}).get('layout_loss_ordering'))
        layout_loss_terms=request.get('search',{}).get('layout_loss_terms') if use_layout_loss else None
        soft_is_enabled=enabled(soft_config)
        use_adaptive_pen=soft_is_enabled and bool(soft_config.get('adaptive_relations')) and not frozen_pose
        use_kitchen_pen=soft_is_enabled and soft_config.get('kitchen') is not None and not frozen_pose
        if mode=='surface' and parent_id in assigned and request.get('support_region_policy')!='legacy_vertex':
            from support_regions import contact_pose as _contact_pose
        else:
            _contact_pose=None
        if mode=='wall' or align_back:
            from wall_mount_layout import align as _wall_align
        else:
            _wall_align=None
        if use_adaptive_pen:
            from adaptive_relations import penalty as _adaptive_penalty
        if use_kitchen_pen:
            from kitchen_relations import parent_assembly_loss as _kitchen_parent_loss
        for point in points:
            if soft_deadline is not None and time.monotonic()>=soft_deadline:break
            if can_skip_static and len(point)==2 and (round(float(point[0]),4),round(float(point[1]),4),yaw_key) in skip_static_xy:
                if skipped_static is not None:skipped_static[0]+=1
                continue
            center=list(point[:2]);p=dict(pose,center_xy_m=center)
            if len(point)==3:
                p['base_z_m']=point[2]
                p['mounting_height_policy']={'status':'suggested','basis':'declared_scene_mounting_clearance_rule',
                    'original_height_preference_m':entity['base_z_m'],'selected_height_m':point[2],
                    'manufacturer_mounting_qualification':'unknown'}
            if _contact_pose is not None:
                resolved,failures=_contact_pose(assigned[parent_id],p)
                if failures:continue
                if frozen_pose:
                    if abs(resolved['base_z_m']-p['base_z_m'])>1e-5:continue
                else:
                    p=resolved
            placement_inner=inner
            flush_relaxed=False
            if align_back or flush_back:
                front=front_vector(p)
                back_side=('W' if front[0]>0 else 'E') if abs(front[0])>abs(front[1]) else ('S' if front[1]>0 else 'N')
                original_box=bounds(p)
                back_gap={'W':original_box[0]-inner[0],'S':original_box[1]-inner[1],'E':inner[2]-original_box[2],'N':inner[3]-original_box[3]}[back_side]
                # Retain the existing wall-back grid before aligning it to the
                # measured shell, so interior samples do not collapse to duplicates.
                if back_gap>.035:
                    if not flush_back or (not frozen_pose and back_gap>WALL_FLUSH_RELAX_MAX_GAP_M):continue
                    flush_relaxed=True
            if _wall_align is not None:
                mounted=_wall_align(p,room,plan,inner,bounds,front_vector)
                if mounted is None:continue
                p,placement_inner=mounted
                center=p['center_xy_m']
                if align_back:
                    aligned_box=bounds(p)
                    room_error=max(x0-aligned_box[0],y0-aligned_box[1],aligned_box[2]-x1,aligned_box[3]-y1,0)
                    if room_error>.12:continue
            box=bounds(p)
            if zone is not None and any((box[i]<zone[i]-1e-6 if i<2 else box[i]>zone[i]+1e-6) for i in range(4)):
                continue
            if any((box[i]<placement_inner[i]-1e-6 if i<2 else box[i]>placement_inner[i]+1e-6) for i in range(4)):
                continue
            side=min(('W','S','E','N'),key=lambda s:{'W':abs(box[0]-placement_inner[0]),'S':abs(box[1]-placement_inner[1]),'E':abs(box[2]-placement_inner[2]),'N':abs(box[3]-placement_inner[3])}[s])
            p['wall_anchor']=side
            p['_inner']=placement_inner
            # Facing determines access; wall proximity itself is a preference.
            front=front_vector(p)
            access_side=('W' if front[0]>0 else 'E') if abs(front[0])>abs(front[1]) else ('S' if front[1]>0 else 'N')
            if entity.get('wall_anchor') and entity.get('role') in {'sofa','cabinet','wardrobe','desk','armchair','television','refrigerator','toilet','sink'}:
                # The anchor is the wall behind the functional front. Choosing
                # merely the closest wall rewards sofas whose side faces it and
                # can consume the space needed by the television group.
                side=access_side
                p['wall_anchor']=side
            if floor_range_side and side!=floor_range_side:
                continue
            p['_access']=pose_access_box(p,access_side,compact_kitchen)
            preferred_side=entity.get('wall_anchor')
            wall_gap={'W':box[0]-placement_inner[0],'S':box[1]-placement_inner[1],'E':placement_inner[2]-box[2],'N':placement_inner[3]-box[3]}[side]
            if entity['role']=='bed' and entity.get('layout_relation')=='headboard_against_wall_not_access_side':
                side=_head_side(p,front_vector);p['wall_anchor']=side
                wall_gap={'W':box[0]-inner[0],'S':box[1]-inner[1],'E':inner[2]-box[2],'N':inner[3]-box[3]}[side]
                if wall_gap>.035:continue
            if entity.get('_layout_kind')=='bed_foot' and wall_gap>.035:continue
            if req_wall_back and wall_gap>.035:continue
            if mode=='wall' and (wall_gap>.035 or access_side!=side):
                continue
            turn_cost=abs((yaw-preferred_yaw+180)%360-180)/180
            p['_cost']=.05*math.dist(center,original)+.05*abs(p.get('base_z_m',0)-entity.get('base_z_m',0))+.15*turn_cost+(.25*wall_gap if preferred_side else 0)+(.05 if preferred_side and side!=preferred_side else 0)
            if flush_relaxed:
                p['_wall_flush_relaxed']=True
                if not frozen_pose:p['_cost']+=WALL_FLUSH_RELAX_PENALTY
            if use_layout_loss:
                # same terms and weights as the generator's residential loss; only the ORDER of feasible-by-construction
                # poses changes, never what is allowed
                loss=_layout_loss(p,entity,assigned,placement_inner,bounds,front_vector,layout_loss_terms)
                p['_loss']=loss;p['_cost']+=loss['weighted']
            if not (mode=='surface' and request.get('support_region_policy')=='legacy_vertex'):
                if structure_pose_blocked(p,plan):continue
                p['_structure_checked']=(tuple(p['center_xy_m']),p.get('base_z_m',0),p.get('yaw_deg',0))
            if use_adaptive_pen:
                p['_cost']+=_adaptive_penalty(p,assigned,placement_inner,bounds,front_vector,plan)
            if use_kitchen_pen:
                p['_cost']+=_kitchen_parent_loss(p,placement_inner,bounds,front_vector,plan,soft_config['kitchen'])
            poses.append(p)
    if enabled(soft_config) and not frozen_pose:
        from bathroom_relations import active as bathroom_active
        from kitchen_relations import active as kitchen_active
        if bathroom_active(plan,entity['room_id'],soft_config.get('bathroom')) or kitchen_active(plan,entity['room_id'],soft_config.get('kitchen')):
            # New seeds can coincide with grid points or align to the same wall.
            # Do not spend the bounded complete-solution budget on duplicates.
            unique={}
            for p in poses:
                key=tuple(round(float(v),7) for v in (*p['center_xy_m'],p['base_z_m'],p['yaw_deg']%360))
                if key not in unique or p['_cost']<unique[key]['_cost']:unique[key]=p
            poses=list(unique.values())
    from functional_layout import bedside_preference_rank,automatic_bedside_preference
    def gap_rank(p):
        if frozen_pose or not automatic_bedside_preference(entity):return 0
        parent=assigned.get(entity.get('_layout_parent_id'))
        if not parent:return 0
        axis=1 if parent['wall_anchor'] in ('E','W') else 0
        a,b=bounds(p),bounds(parent)
        gap=max(a[axis]-b[axis+2],b[axis]-a[axis+2])
        return 0 if abs(gap-.04)<1e-7 else 1
    if enabled(soft_config) and not frozen_pose:
        poses=sorted(poses,key=lambda p:(p['_cost'],bedside_preference_rank(entity,p,assigned),
                                        gap_rank(p),p['yaw_deg'],p['center_xy_m']))
        if meaningful_for_improvement(entity,soft_config):
            # Bound expensive route/clearance evaluation even on a dense native
            # grid: retain all poses, prioritize a sampled prefix, then preserve
            # the original-cost order of the remaining fallback domain.
            limit=soft_config['max_scored_poses_per_domain']
            half=max(1,limit//2)
            indices=set(range(min(half,len(poses))))
            if len(poses)>half:
                count=min(limit-half,len(poses)-half)
                indices.update(half+i*(len(poses)-half-1)//max(1,count-1) for i in range(count))
            ranked=[];scored_indices=set()
            for index in sorted(indices):
                if soft_deadline is not None and time.monotonic()>=soft_deadline:break
                p=poses[index]
                penalty=room_penalty(dict(assigned,**{entity['entity_id']:p}),entity['room_id'],plan,
                                     soft_config,bounds,front_vector,lookahead=True,
                                     structure_blocked=lambda trial:structure_pose_blocked(trial,plan))
                if soft_config.get('adaptive_relations'):
                    from adaptive_relations import retrieval_penalty
                    p['_cost']+=retrieval_penalty(p,assigned,placement_inner,bounds,front_vector,plan)
                p['_residential_soft_penalty']=penalty
                p['_cost']+=penalty['weighted']
                ranked.append(p)
                scored_indices.add(index)
            ranked.sort(key=lambda p:(p['_cost'],p['yaw_deg'],p['center_xy_m']))
            return ranked+[p for index,p in enumerate(poses) if index not in scored_indices]
        return poses
    return sorted(poses,key=lambda p:(0 if frozen_pose else bedside_preference_rank(entity,p,assigned),
                                     gap_rank(p),p['_cost'],p['yaw_deg'],p['center_xy_m']))


def measured_support_updates(updates, assigned, plan, relations, compact_kitchen=None):
    """Check ancestor height changes atomically before committing the assignment."""
    from support_regions import contact_pose, errors as support_errors
    proposed_updates={eid:dict(pose) for eid,pose in updates.items()}
    proposed=dict(assigned,**proposed_updates)
    failures=[]
    for eid,pose in proposed_updates.items():
        parent=pose.get('supported_by_entity_id') or pose.get('support_entity_id')
        if support_mode(pose)=='surface':
            if parent not in proposed:
                failures.append({'reason':'actual_support_parent_missing','entity_id':eid})
            else:
                _,unknown=contact_pose(proposed[parent],pose)
                failures.extend(unknown or support_errors(proposed[parent],pose))
        failures.extend(placement_errors(pose,{k:v for k,v in proposed.items() if k!=eid},plan,relations,
            compact_kitchen=compact_kitchen))
    return (None,failures) if failures else (proposed_updates,[])


def certified_inset_bbox_overlap(parent, child):
    """A certified sink occupies its parent's opening, not its solid box.

    This only defers a coarse enclosing-box test. Saved mesh collision and the
    native installation readback remain mandatory independent checks.
    """
    if ((child.get('supported_by_entity_id') or child.get('support_entity_id'))
            != parent['entity_id'] or support_mode(child) != 'inset_sink'
            or not parent.get('native_kitchen_pair') or not child.get('native_kitchen_pair')
            or parent.get('uniform_scale',1.) != 1. or child.get('uniform_scale',1.) != 1.):
        return False
    from native_kitchen_contract import native_child_pose
    expected = native_child_pose(parent, child)
    if expected is None:return False
    return (math.dist(expected['center_xy_m'],child['center_xy_m']) <= 1e-6
        and abs(expected['base_z_m']-child.get('base_z_m',0)) <= 1e-6
        and abs((expected['yaw_deg']-child['yaw_deg']+180)%360-180) <= 1e-6)


def qualified_tv_bay_bbox_overlap(parent, child):
    """Defer only a directly supported TV inside its source-qualified native bay.

    Arguments are ordered parent/child. Call in both orders at an unordered
    pair check. True is NOT mesh collision, dynamics, or robot acceptance.
    This function is self-contained for intentional insertion into joint_layout.
    """
    import copy
    import math
    from layout_surface_feedback import identity
    from source_support import support_mode
    from support_regions import errors as support_errors
    from functional_asset_policy import errors as functional_errors
    from joint_layout import front_vector

    def number(value):
        return type(value) in (int, float) and math.isfinite(value)

    def vector(value, size):
        return isinstance(value, (list, tuple)) and len(value) == size and all(number(v) for v in value)

    try:
        if (child.get('role') != 'television'
                or parent.get('binding_semantic_key', parent.get('layout_slot_id')) != 'media_console'
                or not parent.get('entity_id') or parent['entity_id'] == child.get('entity_id')
                or not parent.get('room_id') or parent['room_id'] != child.get('room_id')
                or (child.get('supported_by_entity_id') or child.get('support_entity_id')) != parent['entity_id']
                or support_mode(child) != 'surface'):
            return False
        for pose in (parent, child):
            if (not number(pose.get('uniform_scale')) or pose['uniform_scale'] != 1.
                    or not vector(pose.get('dimensions_m'), 3) or min(pose['dimensions_m']) <= 0
                    or not vector(pose.get('center_xy_m'), 2)
                    or not number(pose.get('base_z_m')) or not number(pose.get('yaw_deg'))):
                return False
        row = parent.get('_surface_feedback') or {}
        expected = identity(parent)
        if (not all(expected.get(k) for k in ('asset_id', 'asset_sha256', 'runtime_sha256', 'canonical_transform'))
                or not vector(expected['canonical_transform'], 16)
                or row.get('identity') != expected
                or row.get('method') not in ('actual_imported_upward_triangles_at_identity_pose',
                                              'actual_imported_upward_triangles_inverse_rigid_pose')
                or not number(row.get('source_scale')) or row['source_scale'] != 1.
                or not row.get('evidence_sha256') or not row.get('evidence_path')):
            return False
        triangles = row.get('triangles_xyz_m')
        if (not isinstance(triangles, list) or not triangles
                or any(not isinstance(t, (list, tuple)) or len(t) != 3
                       or any(not vector(p, 3) for p in t) for t in triangles)):
            return False
        bay = (parent.get('source_functional_layout') or {}).get('television_support') or {}
        height = bay.get('height_m')
        selected = row.get('functional_surface_height_m')
        volume = bay.get('free_volume_bounds_xyz_m')
        if (not number(height) or not number(selected) or abs(height-selected) > .001
                or not vector(bay.get('center_xy_m'), 2)
                or not isinstance(volume, (list, tuple)) or len(volume) != 2
                or not all(vector(v, 3) for v in volume)
                or any(volume[0][i] >= volume[1][i] for i in range(3))
                or not any(number(p.get('height_m')) and number(p.get('area_m2'))
                           and p['area_m2'] >= .05 and abs(p['height_m']-height) < .001
                           for p in row.get('upward_planes', []))):
            return False
        checked = copy.deepcopy(child)
        if support_errors(parent, checked):
            return False
        if functional_errors(checked, {parent['entity_id']: parent}, {'rooms': []}, front_vector):
            return False
        return True
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        # Incomplete/invalid evidence stays unqualified; never bypass a gate.
        return False


def measured_surface_bbox_overlap(parent, child):
    """Resolve a parent's enclosing box using its actual supporting geometry."""
    if ((child.get('supported_by_entity_id') or child.get('support_entity_id'))
            != parent['entity_id'] or support_mode(child) != 'surface'
            or parent.get('uniform_scale',1.) != 1. or child.get('uniform_scale',1.) != 1.):
        return False
    surface=parent.get('_surface_feedback') or {}
    obstacle=parent.get('_support_obstacles') or {}
    from layout_surface_feedback import identity
    expected=identity(parent)
    if (surface.get('identity') != expected or obstacle.get('identity') != expected
            or obstacle.get('method') != 'all_native_faces_clipped_above_measured_support_plane_plus_5mm'
            or obstacle.get('contact_tolerance_m') != .005):
        return False
    height=obstacle.get('plane_height_m')
    local_z=child.get('base_z_m',0)-parent.get('base_z_m',0)
    if (type(height) not in (int,float) or not math.isfinite(height)
            or not math.isfinite(local_z) or abs(height-local_z)>.004):
        return False
    from support_regions import errors as support_errors
    return not support_errors(parent,dict(child))


BED_SIDE_ACCESS_MIN_M=.40
BED_SIDE_IGNORED_ROLES=frozenset({'rug','carpet','lamp','plant','side_table','bed'})


def bed_side_access_errors(pose,assigned):
    """After `pose` is added, some side of each bed in its room still has BED_SIDE_ACCESS_MIN_M of free floor along the bed's length."""
    if pose.get('role') in BED_SIDE_IGNORED_ROLES or pose.get('base_z_m',0)>.05:return []
    errors=[]
    for bed in assigned.values():
        if bed.get('role')!='bed' or bed.get('room_id')!=pose.get('room_id') or not bed.get('_inner'):continue
        front=front_vector(bed);b=bounds(bed);inner=bed['_inner']
        along=0 if abs(front[0])>abs(front[1]) else 1;across=1-along   # bed length runs along `along`; its sides face +/- `across`
        obstacles=[bounds(o) for o in list(assigned.values())+[pose]
                   if o is not bed and o.get('room_id')==bed.get('room_id') and o.get('role') not in BED_SIDE_IGNORED_ROLES
                   and o.get('base_z_m',0)<=.05]
        def free(low_side):
            start=b[across] if low_side else b[across+2]
            room_gap=(start-inner[across]) if low_side else (inner[across+2]-start)
            gap=min(room_gap,1.6)
            for o in obstacles:
                if min(o[along+2],b[along+2])-max(o[along],b[along])<=.02:continue
                distance=(start-o[across+2]) if low_side else (o[across]-start)
                if distance>=-1e-6:gap=min(gap,max(0.,distance))
                elif (o[across]<start<o[across+2]):gap=0.
            return gap
        if max(free(True),free(False))<BED_SIDE_ACCESS_MIN_M-1e-6:
            errors.append({'reason':'bed_side_access','other':bed['entity_id'],'left_m':round(free(True),3),'right_m':round(free(False),3)})
    return errors


# [claude C14] reasons placement_errors derives from the pose and the frozen plan only
STATIC_POSE_REASONS=frozenset({'native_furniture_outside_room','native_furniture_outside_vertical_room_bounds',
    'measured_floor_contact_geometry_unknown','measured_floor_support_missing','opening',
    'door_frame_clearance','retained_window','functional_access_outside_room'})


def static_pose_reason(reason):
    return isinstance(reason,str) and (reason in STATIC_POSE_REASONS or reason.startswith('actual_'))


def static_pose_key(eid,candidate,pose):
    return (eid,candidate['asset_id'],candidate.get('pool_candidate_key'),
        tuple(round(float(v),4) for v in pose['center_xy_m']),round(float(pose.get('yaw_deg',0))%360,3),
        round(float(pose.get('base_z_m',0)),4),pose.get('wall_anchor'),
        tuple(round(float(v),4) for v in pose['dimensions_m']),round(float(pose.get('uniform_scale',1.)),4))


def parent_id_of(entity):
    return entity.get('supported_by_entity_id') or entity.get('support_entity_id')


def floor_contact_geometry(pose, cache=None):
    """Reuse geometry facts, never world positions, for this solve's read-only sources.

    Source support geometry is immutable throughout solve. Holding the original
    object in each entry prevents Python id reuse; a copied/replaced source is a
    miss. No request-provided ready flag is trusted. Direct callers default to
    the original validation, and the cache never survives a solve invocation.
    """
    geometry=pose.get('source_support_geometry') or {}
    entry=cache['items'].get(id(geometry)) if cache is not None else None
    if entry is not None and entry[0] is geometry:
        cache['hits']+=1
        if cache.get('verify'):
            fresh=floor_contact_geometry(pose)
            if fresh!=(entry[1],entry[2]):
                raise AssertionError('floor_contact_cache_source_mutated')
            cache['verified']+=1
        return entry[1],entry[2]
    # Preserve original evaluation order, including malformed-source errors.
    points=[(x,y) for x,y,z in geometry.get('bottom_vertices_xyz_m',[]) if z<=.005]
    ready=support_geometry_prepared(pose)
    if cache is not None:
        cache['misses']+=1
        aabb=((min(p[0] for p in points),min(p[1] for p in points),
               max(p[0] for p in points),max(p[1] for p in points)) if points else None)
        cache['items'][id(geometry)]=(geometry,ready,points,aabb)
    return ready,points


def placement_errors(pose, assigned, plan, relations, relation_cache=None, floor_contact_cache=None, compact_kitchen=None):
    errors=[];box=bounds(pose);access=pose.get('_access');inner=pose['_inner']
    struct_ok=(pose.get('_structure_checked')==(tuple(pose['center_xy_m']),pose.get('base_z_m',0),pose.get('yaw_deg',0)))
    if not struct_ok and any((box[i]<inner[i]-1e-6 if i<2 else box[i]>inner[i]+1e-6) for i in range(4)):
        errors.append({'reason':'native_furniture_outside_room'})
    if pose.get('base_z_m',0)<-.005 or pose.get('base_z_m',0)+pose['dimensions_m'][2]>float(plan['wall_height_m'])+.001:
        errors.append({'reason':'native_furniture_outside_vertical_room_bounds'})
    floors=plan.get('_floor_mesh_bounds')
    if (floors is not None and pose.get('base_z_m',0)<=.005001
            and not support_mode(pose) and not explicit_wall_mount(pose)):
        # Measured slab envelopes can reject missing ground, but cannot certify
        # support across holes. Independent saved-mesh rays remain authoritative.
        geometry_ready,points=floor_contact_geometry(pose,floor_contact_cache)
        if not geometry_ready or not points:
            errors.append({'reason':'measured_floor_contact_geometry_unknown'})
        else:
            base=pose.get('base_z_m',0)
            all_surfaces=plan.get('_floor_surfaces')
            if all_surfaces is None:
                all_surfaces=[(lo,hi) for name,(lo,hi) in floors.items()
                              if name.startswith(('floor__','floor_connection__','threshold__'))]
            surfaces=[(lo,hi) for lo,hi in all_surfaces if abs(base-hi[2])<=.005001]
            angle=math.radians(pose['yaw_deg']);co,si=math.cos(angle),math.sin(angle)
            cx,cy=pose['center_xy_m'];scale=pose.get('uniform_scale',1.)
            aabb_contained=False
            if surfaces and floor_contact_cache is not None:
                geometry=pose.get('source_support_geometry') or {}
                cached_entry=floor_contact_cache['items'].get(id(geometry))
                if cached_entry is not None and cached_entry[0] is geometry and len(cached_entry)>=4 and cached_entry[3] is not None:
                    lx0,ly0,lx1,ly1=cached_entry[3]
                    sc,ss=scale*co,scale*si
                    wx0=cx+min(sc*lx0,sc*lx1)+min(-ss*ly0,-ss*ly1)
                    wx1=cx+max(sc*lx0,sc*lx1)+max(-ss*ly0,-ss*ly1)
                    wy0=cy+min(ss*lx0,ss*lx1)+min(sc*ly0,sc*ly1)
                    wy1=cy+max(ss*lx0,ss*lx1)+max(sc*ly0,sc*ly1)
                    if any(lo[0]-1e-6<=wx0 and wx1<=hi[0]+1e-6 and lo[1]-1e-6<=wy0 and wy1<=hi[1]+1e-6
                           for lo,hi in surfaces):
                        aabb_contained=True
            if not aabb_contained:
                for x,y in points:
                    wx,wy=cx+scale*(co*x-si*y),cy+scale*(si*x+co*y)
                    if not any(lo[0]-1e-6<=wx<=hi[0]+1e-6 and lo[1]-1e-6<=wy<=hi[1]+1e-6
                               for lo,hi in surfaces):
                        errors.append({'reason':'measured_floor_support_missing',
                            'contact_xy_m':[wx,wy],'bottom_z_m':base,
                            'scope':'measured_slab_envelope_rejection_only_saved_mesh_rays_still_required'})
                        break
    if not struct_ok:
        for name,door in _room_opening_boxes(plan,pose['room_id']):
            if pose.get('base_z_m',0)<2.1 and intersection(box,door)>1e-6:
                errors.append({'reason':'opening','opening_id':name})
        for zone in plan.get('_door_swing_keepouts',[]):
            lo,hi=zone['bbox_m'];zone_xy=[lo[0],lo[1],hi[0],hi[1]]
            base=pose.get('base_z_m',0)
            if min(base+pose['dimensions_m'][2],hi[2])-max(base,lo[2])>.005 and intersection(box,zone_xy)>1e-6:
                errors.append({'reason':'actual_'+zone.get('kind','authored_door_swing_keepout'),'opening_id':zone['portal_id']})
        for frame,frame_xy in door_frame_obstacles(pose,plan):
            if door_frame_contact(box,frame_xy):
                errors.append({'reason':'door_frame_clearance','opening_id':frame['portal_id'],
                    'frame_object':frame['object_name'],'frame_role':frame['frame_role'],
                    'minimum_horizontal_clearance_m':DOOR_FRAME_CLEARANCE_M,
                    'method':'native_body_bounds_against_measured_solid_door_frame'})
        for zone,zone_xy in door_motion_obstacles(pose,plan):
            if all(min(box[i+2],zone_xy[i+2])>max(box[i],zone_xy[i]) for i in (0,1)):
                errors.append({'reason':'actual_door_motion_volume','opening_id':zone['door_id'],
                    'opening_range_deg':zone['opening_range_deg'],'bounds_xyz_m':zone['bounds_xyz_m'],
                    'method':'native_body_bounds_against_measured_continuous_door_motion'})
    windows_by_room=plan.get('_windows_by_room')
    room_windows=(windows_by_room.get(pose['room_id'],()) if windows_by_room is not None
                  else [w for w in plan.get('windows',[]) if w.get('room_id')==pose['room_id']])
    if room_windows:
        window_geom=plan.get('_window_geometry',{})
        legacy_keepout=os.environ.get('RHG_WINDOW_KEEPOUT_LEGACY')=='1'
        base=pose.get('base_z_m',0)
        pose_top_adj=base+pose['dimensions_m'][2]-_window_overlap_allowance(pose)
        is_compact_fridge_eligible=(pose.get('role')=='refrigerator' and _compact_kitchen_level(pose,compact_kitchen)>=3)
        for window in room_windows:
            axis=0 if window['wall_orientation']=='H' else 1
            lo,hi=window['window_interval_m']
            full_overlap=min(hi,box[axis+2])-max(lo,box[axis])>.001
            actual=window_geom.get(window['window_id'])
            visible_lo,visible_hi=actual['visible_interval_m'] if actual else (lo,hi)
            visible_bottom,visible_top=actual['visible_vertical_interval_m'] if actual else (window.get('sill_height_m',.9),window.get('head_height_m',2.4))
            overlap_width=min(visible_hi,box[axis+2])-max(visible_lo,box[axis])
            overlaps=overlap_width>.001
            same_wall=pose.get('wall_anchor')==window.get('side')
            tall=min(pose_top_adj,visible_top)-max(base,visible_bottom)>.001
            side=window.get('side')
            if side == 'W':
                wall_distance=box[0]-inner[0]
            elif side == 'E':
                wall_distance=inner[2]-box[2]
            elif side == 'S':
                wall_distance=box[1]-inner[1]
            elif side == 'N':
                wall_distance=inner[3]-box[3]
            else:
                wall_distance=float('inf')
            near=wall_distance < WINDOW_TALL_KEEPOUT_M
            if legacy_keepout:   # A/B switch: pre-029 rule (0.4 m from the wall centre line)
                near=abs((box[1] if side=='S' else box[3]) - window['wall_line_m'])<.4 if axis==0 else abs((box[0] if side=='W' else box[2])-window['wall_line_m'])<.4
            compact_fridge=(is_compact_fridge_eligible and overlap_width<=(visible_hi-visible_lo)/3.+1e-9)
            if (full_overlap and same_wall and pose.get('role')=='bed') or (overlaps and near and tall and not compact_fridge):
                errors.append({'reason':'retained_window','window_id':window['window_id']})
    if access and any((access[i]<inner[i]-1e-6 if i<2 else access[i]>inner[i]+1e-6) for i in range(4)):
        errors.append({'reason':'functional_access_outside_room'})
    parent_id=pose.get('supported_by_entity_id') or pose.get('support_entity_id')
    if parent_id in assigned and support_mode(pose)=='surface' and assigned[parent_id].get('native_kitchen_pair'):
        from native_kitchen_contract import certificate
        parent=assigned[parent_id];cert=certificate(parent)
        for opening in cert['source_openings']:
            points=transform_polygon(opening['polygon_xy_m'],parent)
            hole=[min(p[i] for p in points) for i in (0,1)]+[max(p[i] for p in points) for i in (0,1)]
            if intersection(box,hole)>1e-6:errors.append({'reason':'supported_prop_over_authored_sink_opening'})
    pose_room=pose.get('room_id')
    pose_role=pose.get('role')
    for other in assigned.values():
        if other.get('room_id')!=pose_room:continue
        if (other['entity_id'] != parent_id and overlap_3d(pose,other)
                and not certified_inset_bbox_overlap(pose,other)
                and not measured_surface_bbox_overlap(pose,other)
                and not qualified_tv_bay_bbox_overlap(pose,other)
                and not qualified_tv_bay_bbox_overlap(other,pose)):
            errors.append({'reason':'furniture_collision','other':other['entity_id']})
        if not parent_id and other.get('base_z_m',0)<.15:
            if (access and other.get('role') not in ('dining_chair','desk_chair','chair','rug') and intersection(access,bounds(other))>1e-5
                    and not _corner_exception(pose,other,assigned,bounds,front_vector)):
                errors.append({'reason':'functional_access','other':other['entity_id']})
            if (other.get('_access') and pose_role not in ('dining_chair','desk_chair','chair','rug') and intersection(box,other['_access'])>1e-5
                    and not _corner_exception(other,pose,assigned,bounds,front_vector)):
                errors.append({'reason':'existing_functional_access','other':other['entity_id']})
    errors.extend(bed_side_access_errors(pose,assigned))
    errors.extend(_stove_fridge_errors(pose,assigned,bounds,compact_kitchen))
    if pose.get('floor_range_counter_id'):
        errors.extend(_floor_range_run_errors(pose,assigned,bounds))
    if relation_cache is None:
        errors.extend(relation_errors(dict(assigned,**{pose['entity_id']:pose}),relations))
    else:
        errors.extend(relation_cache.errors(pose,assigned))
    return errors



_REFERENCE_FIELDS=frozenset({'entity_id','entity_ids','entities','other','parent',
                               'support_parent','subject','object','rug'})
_CONFLICT_INDEX_CACHE={}


def _collect_conflict_participants(value, field, declared_entity_ids, participants):
    if isinstance(value,dict):
        for key,child in value.items():
            _collect_conflict_participants(child,key,declared_entity_ids,participants)
    elif isinstance(value,(list,tuple)):
        for child in value:
            _collect_conflict_participants(child,field,declared_entity_ids,participants)
    elif (field in _REFERENCE_FIELDS or (isinstance(field,str)
            and field.endswith(('_entity_id','_entity_ids')))):
        if isinstance(value,str) and value in declared_entity_ids and value not in participants:
            participants.append(value)


def record_conflict_evidence(stats, actor, errors, declared_entity_ids):
    """Count exact actor/reason/participant sets, never retain pose logs.

    Only semantic entity-reference fields can contribute declared IDs. Asset
    identities, paths and arbitrary strings that happen to match an entity are
    not references. Rows are bounded by room entity subsets and reason kinds,
    independent of pose/candidate count. Ordering is first observation, with the
    actor always first; different participant sets never share a count.
    """
    rows=stats.setdefault('conflict_evidence',[])
    actor=actor if actor in declared_entity_ids else None
    rows_id=id(rows)
    cached=_CONFLICT_INDEX_CACHE.get(rows_id)
    if cached is not None and cached[0] is rows and len(cached[1])==len(rows):
        index=cached[1]
    else:
        index={(row.get('entity_id'),row['reason'],frozenset(row['entity_ids'])):row for row in rows}
        if len(_CONFLICT_INDEX_CACHE)>=256:_CONFLICT_INDEX_CACHE.clear()
        _CONFLICT_INDEX_CACHE[rows_id]=(rows,index)
    for error in errors:
        participants=[actor] if actor is not None else []
        if isinstance(error,dict):
            for key,child in error.items():
                if isinstance(child,str):
                    if (key in _REFERENCE_FIELDS or key.endswith(('_entity_id','_entity_ids'))) and child in declared_entity_ids and child not in participants:
                        participants.append(child)
                elif isinstance(child,(dict,list,tuple)):
                    _collect_conflict_participants(child,key,declared_entity_ids,participants)
        else:
            _collect_conflict_participants(error,None,declared_entity_ids,participants)
        if not participants:
            continue
        reason=error['reason']
        key=(actor,reason,frozenset(participants))
        row=index.get(key)
        if row is None:
            row={'entity_ids':list(participants),'reason':reason,'count':1}
            if actor is not None:row['entity_id']=actor
            rows.append(row)
            index[key]=row
        else:
            row['count']+=1
            if len(row['entity_ids'])<len(participants):
                for eid in participants:
                    if eid not in row['entity_ids']:row['entity_ids'].append(eid)


def record_completed_room_assignments(report, room_id, rows, chosen, success):
    """Snapshot only a complete successful room; final native gates still apply."""
    if not success:
        return
    ids = [row['entity_id'] for row in rows]
    if any(eid not in chosen for eid in ids):
        raise ValueError('Completed room is missing a native assignment: ' + room_id)
    snapshot = {}
    for eid in ids:
        candidate, pose, evidence = chosen[eid]
        if pose.get('room_id') != room_id:
            raise ValueError('Completed room assignment belongs to another room: ' + eid)
        row = {key: copy.deepcopy(candidate.get(key)) for key in (
            'asset_id', 'pool_candidate_key', 'asset_sha256', 'runtime_sha256',
            'canonical_path', 'runtime_path', 'canonical_transform',
            'canonical_front_axis', 'source_geometry_probe_key', 'dimensions_m')}
        row['record_id'] = candidate.get('pool_candidate_key')
        row['source_dimensions_m'] = copy.deepcopy(candidate.get('source_dimensions_m') or candidate['dimensions_m'])
        row['pose'] = copy.deepcopy(pose)
        snapshot[eid] = row
    report.setdefault('completed_room_assignments', {})[room_id] = snapshot


def solve(manifest,candidates,request,output,attribute_reader=None,committed_counts=None):
    from bind_fixed_layout import (semantic_key, semantic_match, prepared_candidate,
        measured_sink_aperture_failure,_counter_requires_verified_component,_verified_counter_component)
    start=time.monotonic(); entities=copy.deepcopy(manifest['entities']);plan=copy.deepcopy(manifest['floor_plan'])
    from residential_soft_layout import validate_config,enabled as soft_enabled,RoomImprovement,room_penalty,meaningful_for_improvement
    soft_config=validate_config(request.get('search',{}).get('residential_soft_layout'))
    compact_kitchen=request.get('search',{}).get('compact_kitchen')
    deadline=SearchDeadline(request.get('search',{}),start)
    constraints=RepairConstraints(request,manifest)
    if constraints.enabled and request.get('floor_cover_policy')=='measured_support':
        restore_authored_support(entities)
    original_plan_sha256=fingerprint(plan)
    if compact_kitchen is not None:
        # Runtime hint for the envelope solver; set after the frozen-plan fingerprint so the shell readback still binds.
        plan['_compact_kitchen']=copy.deepcopy(compact_kitchen)
    from floor_body_geometry import load as load_floor_bodies,attach as attach_floor_body,has_support_obstacles
    requested_assets=set()
    for row in request.get('furniture',[]):
        if row.get('asset_id'):requested_assets.add(row['asset_id'])
        requested_assets.update(row.get('candidate_asset_ids') or ())
    wanted_floor_keys={c.get('pool_candidate_key') for c in candidates
                       if c.get('pool_candidate_key') and (not requested_assets or c.get('asset_id') in requested_assets)}
    floor_bodies=(load_floor_bodies(request.get('floor_body_geometry_index'),wanted_keys=wanted_floor_keys)
                  if getattr(load_floor_bodies,'_supports_wanted_keys',False)
                  else load_floor_bodies(request.get('floor_body_geometry_index')))
    plan['_floor_body_required']=bool(request.get('floor_body_geometry_index'))
    require_support_obstacles=(any(r.get('_support_obstacles') for r in floor_bodies.values())
                               or has_support_obstacles(request.get('floor_body_geometry_index')))
    shell_path=os.environ.get('RHG_WINDOW_GEOMETRY')
    if shell_path:
        shell=json.loads(Path(shell_path).read_text())
        if shell['floor_plan_sha256']!=original_plan_sha256:raise ValueError('Actual window readback belongs to another frozen plan')
        windows={w['window_id']:w for w in plan.get('windows',[])}
        for value in shell['window_glazing']:
            if fingerprint(windows[value['window_id']])!=value['plan_record_sha256']:raise ValueError('Window geometry record changed')
        plan['_window_geometry']={w['window_id']:w for w in shell['window_glazing']}
        plan['_door_swing_keepouts']=shell.get('door_swing_keepouts',[])
        plan['_door_frame_bounds']=shell.get('door_frame_bounds',[])
        plan['_door_motion_volumes']=shell.get('door_motion_volumes',[])
        plan['_wall_mesh_bounds']=shell.get('wall_mesh_bounds')
        plan['_floor_mesh_bounds']=shell.get('floor_mesh_bounds')
        if plan['_floor_mesh_bounds'] is not None:
            plan['_floor_surfaces']=[(lo,hi) for name,(lo,hi) in plan['_floor_mesh_bounds'].items()
                                     if name.startswith(('floor__','floor_connection__','threshold__'))]
    plan['_opening_boxes_by_room']={r['room_id']:tuple(opening_boxes(plan,r['room_id'])) for r in plan.get('rooms',[])}
    windows_by_room={}
    for w in plan.get('windows',[]):
        windows_by_room.setdefault(w.get('room_id'),[]).append(w)
    plan['_windows_by_room']={rid:tuple(ws) for rid,ws in windows_by_room.items()}
    plan['_living_wall_segments_by_room']={r['room_id']:_living_wall_segments(plan,r) for r in plan.get('rooms',[])}
    from required_passage import RequiredPassage
    passage=RequiredPassage(copy.deepcopy(manifest['floor_plan']),shell if shell_path else None,bounds)
    requirements={r['entity_id']:r for r in request['furniture']}
    ids={e['entity_id'] for e in entities}
    validate_furnishing_zones(entities,request)
    if set(requirements)!=ids:
        raise JointLayoutFailure('Request must explicitly cover every task entity; missing='+str(sorted(ids-set(requirements)))+' extra='+str(sorted(set(requirements)-ids)))
    relations=compile_relations(entities,request)
    rel_by_entity={}
    for rel in relations:
        if rel.get('kind') in ('in_front_of','near','distance'):
            for end in (rel.get('subject'),rel.get('object')):
                if end:rel_by_entity.setdefault(end,[]).append(rel)
    plan['_compiled_relations_by_entity']=rel_by_entity
    from static_rug_domain import first_proven_rug_failure
    static_rug_failure=first_proven_rug_failure(entities,candidates,request,plan,
        shell if shell_path else None,bounds,opening_boxes,
        floor_plan_sha256=original_plan_sha256,fixed_entity_ids=constraints.fixed)
    envelope_report=None
    if static_rug_failure is None and request.get('search',{}).get('envelope_layout'):
        # Room as a 3-D grid of semantic envelopes: procedural poses first; the search below only treats them as ordering preferences.
        from envelope_layout import apply_to_entities
        pools={e['entity_id']:[c for c in candidates if c['asset_id'] in (set(requirements[e['entity_id']].get('candidate_asset_ids') or [])
                or {requirements[e['entity_id']].get('asset_id')})] for e in entities}
        envelope_report=apply_to_entities(entities,plan,request.get('relations') or relations,pools,frozen=constraints.fixed,
                                          node_budget=int(request.get('search',{}).get('envelope_node_budget',40000)),   # [claude C13]
                                          profile=request.get('search',{}).get('layout_rules_profile'))   # layout_rules.yaml profile
    attribute_request=dict(request,relations=relations)
    report={'schema':'rhg.joint_layout_search.v1','request_sha256':request['_sha256'],'mode':request['mode'],
            'effective_policies':{k:request[k] for k in ('search','support_region_policy','floor_cover_policy')},
            'method':'room_factorized_discrete_depth_first_backtracking','optimality_proven':False,
            'pose_domain_pruning':'opening_swing_motion_and_measured_frame_constraints_before_search',
            'task_text':request['task_text'],'original_entities':copy.deepcopy(manifest['entities']),'relations':relations,
            'floor_plan_sha256':original_plan_sha256,'window_geometry_readback':shell_path,
            'structural_constraint_evidence':{
                'shell_input_path':shell_path,
                'shell_input_sha256':hashlib.sha256(Path(shell_path).read_bytes()).hexdigest() if shell_path else None,
                'door_swing_keepouts':plan.get('_door_swing_keepouts',[]),
                'door_frame_bounds':plan.get('_door_frame_bounds',[]),
                'door_frame_clearance_m':DOOR_FRAME_CLEARANCE_M,
                'door_motion_volumes':plan.get('_door_motion_volumes',[]),
                'wall_mesh_bounds':plan.get('_wall_mesh_bounds'),
                'floor_mesh_bounds':plan.get('_floor_mesh_bounds'),
                'floor_body_geometry_index':request.get('floor_body_geometry_index'),
                'unknown_hinge_dynamics':'not_tested'},
            'candidate_rejections':{},'domain_sizes':{},'rooms':[],'completed_room_assignments':{},
            'status':'searching','passed':False}
    if constraints.enabled:report['search_constraints']=constraints.report()
    if envelope_report is not None:report['envelope_layout']=envelope_report
    diversity=request.get('asset_diversity',{})
    diversity_roles=set(diversity.get('roles',[])) if request['mode']=='pool' else set()
    report['asset_diversity']={'roles':sorted(diversity_roles),'seed':diversity.get('seed',0),
        'policy':'prefer_unused_source_then_seeded_order_with_existing_hard_constraints',
        'distinct_assets_guaranteed':False}
    from layout_surface_feedback import load as load_surfaces,attach as attach_surface
    surfaces=load_surfaces(request)
    domains={};counter=Counter();chosen={};assignments={};contact_cache={};static_dead={};static_dead_xy={};living_tv_dead={};living_decor_dead={}
    floor_contact_cache=(None if os.environ.get('RHG_FLOOR_CONTACT_CACHE')=='off' else
        dict(items={},hits=0,misses=0,verified=0,verify=os.environ.get('RHG_FLOOR_CONTACT_CACHE_VERIFY')=='1'))
    static_dead_frames=Counter();static_alive=set()   # [claude C14] per (entity, asset)
    collision_qualifier=None
    if request.get('collision_admission_policy')=='source_solid_v1':
        from asset_collision_qualification import CollisionQualifier
        candidate_cache=Path(os.environ.get('RHG_CANDIDATE_CACHE_DIR',str(Path(output)/'cache')))
        collision_qualifier=CollisionQualifier(candidate_cache.parent/'collision_qualification')
    surface_parents={e.get('supported_by_entity_id') or e.get('support_entity_id') for e in entities if support_mode(e)=='surface'}
    def save():
        if floor_contact_cache is not None:
            report['floor_contact_cache']={k:floor_contact_cache[k] for k in ('hits','misses','verified','verify')}
        report['elapsed_s']=round(time.monotonic()-start,3)
        report['required_home_passage']=passage.report()
        atomic_json(Path(output)/'joint_search_report.json',report)
    def check_passage(poses,room_id,stats,complete=False):
        errors=passage.errors(poses,complete=complete,room_id=room_id)
        fixed=next((e for e in errors if e['reason']=='required_home_passage_fixed_context_blocked'),None)
        if fixed:
            stats.update(passed=False,last_conflict=fixed)
            report.update(status='required_home_passage_fixed_context_blocked',
                          required_passage_fixed_context_failure=fixed)
            save()
            raise JointLayoutFailure('Required passage is blocked only by other-room context; no local candidate rejection')
        return errors
    def check_preparation_deadline(entity):
        if not deadline.expired(time.monotonic()):return
        report['rooms'].append(dict(room_id=entity['room_id'],nodes=0,backtracks=0,
            rejections={},budget_exhausted=True,budget_reason='max_seconds_total',
            budget_phase='candidate_preparation',assignment_at_budget={},conflict_evidence=[],
            passed=False,elapsed_s=round(time.monotonic()-start,3)))
        report.update(status='search_budget_exhausted',failed_entity=entity['entity_id'])
        save()
        raise JointLayoutFailure('search_budget_exhausted during candidate preparation; see joint_search_report.json')
    structural_passage=passage.structure_error()
    if structural_passage:
        report.update(status='required_home_passage_structure_blocked',required_passage_structure_failure=structural_passage)
        save()
        raise JointLayoutFailure('Empty measured shell has no required home passage; see joint_search_report.json')
    if static_rug_failure is not None:
        failure=static_rug_failure
        conflict={'entity_ids':[failure['entity_id']], 'reason':failure['reason'], 'count':1}
        report['rooms'].append(dict(room_id=failure['room_id'],nodes=0,backtracks=0,
            rejections={failure['reason']:1},budget_exhausted=False,passed=False,
            elapsed_s=round(time.monotonic()-start,3),conflict_evidence=[conflict],
            last_conflict=conflict,static_rug_domain=failure))
        report.update(status='infeasible_on_declared_pose_grid',failed_entity=failure['entity_id'],
                      failure_phase='static_rug_domain_preflight')
        save()
        raise JointLayoutFailure('Static native rug domain is structurally empty; see joint_search_report.json')
    for entity in entities:
        check_preparation_deadline(entity)
        eid=entity['entity_id'];req=requirements[eid];allowed={req['asset_id']} if request['mode']=='locked' else set(req['candidate_asset_ids'])
        domain=[];rejected=[];seen=set()
        for candidate in candidates:
            if candidate['asset_id'] not in allowed:continue
            check_preparation_deadline(entity)
            candidate=attach_surface(candidate,surfaces)
            candidate=attach_floor_body(candidate,floor_bodies)
            if req.get('record_id') and candidate.get('pool_candidate_key')!=req['record_id']:continue
            if req.get('candidate_record_ids') and candidate.get('pool_candidate_key') not in req['candidate_record_ids']:continue
            seen.add(candidate['asset_id'])
            reason=None
            if request.get('support_region_policy')!='legacy_vertex' and eid in surface_parents and not candidate.get('_surface_feedback'):
                reason='actual_parent_support_region_unknown'
            elif require_support_obstacles and eid in surface_parents and not candidate.get('_support_obstacles'):
                reason='support_obstacle_geometry_unknown'
            elif any(value!='placement_direction_unresolved' for value in candidate.get('annotation_replacement_blockers',[])):
                reason=annotation_blocker_reason(candidate,request=attribute_request,entity=entity)
            elif not semantic_match(semantic_key(entity),candidate):reason='semantic_mismatch'
            elif not prepared_candidate(candidate):reason='measured_source_preparation_required'
            elif candidate.get('canonical_front_axis') not in ('+X','-X','+Y','-Y'):reason='functional_front_unknown'
            elif candidate.get('runtime_material_fidelity_unverified'):reason='material_fidelity_unverified'
            elif semantic_key(entity)=='cooktop' and candidate.get('catalog_formal_role')=='oven' and not candidate.get('source_component_provenance'):
                reason='whole_formal_oven_cannot_fill_native_countertop_cooktop_relation'
            elif req.get('source_sha256') and candidate.get('asset_sha256')!=req['source_sha256']:reason='locked_source_hash_mismatch'
            elif _counter_requires_verified_component(entity,entities) and not _verified_counter_component(candidate):reason='sink_counter_pair_requires_verified_component'
            if not reason:
                source_evidence=source_semantic_evidence(attribute_reader,candidate)
                reason=candidate_suitability(entity,candidate,attribute_request,source_evidence)
                if not reason and source_evidence:
                    candidate=dict(candidate,source_semantic_evidence=source_evidence)
            style_cost=0.;evidence=None
            if not reason and attribute_reader:
                evidence,reason=attribute_reader.consume(candidate,attribute_request,entity,verify_files=False)
                style_cost=(evidence or {}).get('cost',0)
                resolution=(evidence or {}).get('functional_front_resolution') or {}
                if resolution.get('effective_axis'):
                    candidate=copy.deepcopy(candidate)
                    candidate['functional_front_resolution']=resolution
                    candidate['canonical_front_axis']=resolution['effective_axis']
                    # Only the inferred semantic axis changes. Native geometry,
                    # canonical matrix, dimensions and source probe stay fixed.
                    candidate['prior_prepared_source_frame_contract']=copy.deepcopy(candidate.get('prepared_source_frame_contract'))
                    candidate['prepared_source_frame_contract']['canonical_front_axis']=resolution['effective_axis']
                surface_parent=any((child.get('supported_by_entity_id') or child.get('support_entity_id'))==eid
                    and support_mode(child)=='surface' for child in entities)
                if (evidence and surface_parent and candidate.get('source_support_plane_offset_m') is None
                        and evidence.get('measured_support_planes')):
                    # Use the same significant-plane criterion as the actual
                    # imported worktop check; arbitrary upward faces on beds
                    # and other non-support objects are not certified worktops.
                    minimum_area=candidate['dimensions_m'][0]*candidate['dimensions_m'][1]*.10
                    planes=[p for p in evidence['measured_support_planes'] if p.get('area_m2',0)>=minimum_area]
                    if planes:
                        plane=max(planes,key=lambda p:p['height_m'])
                        candidate=copy.deepcopy(candidate)
                        candidate['source_support_plane_offset_m']=plane['height_m']
                        candidate['source_support_plane_evidence']=dict(plane,
                            provenance='shared_attribute_measured_upward_plane',record_id=evidence['record_id'],
                            release_sha256=evidence['release_sha256'])
            elif not reason and requires_qualified_front(attribute_request,entity):
                reason='functional_front_attribute_evidence_required'
            elif not reason and requires_style_evidence(request):
                reason='style_attribute_release_required'
            if not reason:
                reason=annotation_blocker_reason(candidate,evidence,attribute_reader,
                                                 request=attribute_request,entity=entity)
            if not reason:
                reason=dimension_reason(semantic_key(entity),candidate)
            if not reason and collision_qualifier is not None:
                verdict=collision_qualifier.qualify(candidate)
                candidate=dict(candidate,collision_qualification=verdict)
                if verdict.get('eligible') is not True:
                    reason='collision_representation_unqualified:'+verdict['reason']
                elif verdict.get('representation') not in {'source_meshes','source_frame_nodes'}:
                    reason='qualified_native_colliders_not_delivered_by_this_importer'
            if reason:
                rejected.append({'asset_id':candidate['asset_id'],'record_id':candidate.get('pool_candidate_key'),'reason':reason});continue
            candidate=attach_surface(candidate,surfaces) # imported mesh evidence takes precedence
            from functional_asset_policy import attach as attach_functions
            candidate=attach_functions(candidate,evidence,request)
            reason=constraints.candidate_error(eid,candidate)
            if reason:
                rejected.append({'asset_id':candidate['asset_id'],
                    'record_id':candidate.get('pool_candidate_key'),'reason':reason})
                continue
            if support_mode(entity)=='surface' or request.get('floor_cover_policy')=='measured_support':
                from source_support import polygon_hull,CONTACT_BAND_M
                cache_key=candidate.get('source_geometry_probe_key') or candidate['asset_id']
                if cache_key not in contact_cache:
                    ready=support_geometry_prepared(candidate)
                    hull=polygon_hull([(x,y) for x,y,z in candidate['source_support_geometry']['bottom_vertices_xyz_m'] if z<=CONTACT_BAND_M]) if ready else None
                    contact_cache[cache_key]=(ready,hull)
                ready,hull=contact_cache[cache_key]
                points=[(x,y) for x,y,z in candidate['source_support_geometry']['bottom_vertices_xyz_m'] if z<=CONTACT_BAND_M] if ready else []
                candidate=dict(candidate,_layout_support_ready=ready,_layout_contact_hull=hull,_layout_contact_points=points)
            fp=candidate.get('source_visual_footprint_polygon_xy_m')
            if fp and '_footprint_tuple' not in candidate:
                candidate=dict(candidate,_footprint_tuple=tuple(tuple(p) for p in fp))
            domain.append((style_cost,str(candidate.get('pool_candidate_key',candidate['asset_id'])),candidate,evidence))
        rejected.extend({'asset_id':asset,'record_id':req.get('record_id'),
            'reason':'requested_asset_or_variant_unavailable_in_prepared_pool'} for asset in sorted(allowed-seen))
        domains[eid]=sorted(domain,key=lambda r:r[:2])
        report['domain_sizes'][eid]=len(domain)
        report['candidate_rejections'][eid]=rejected
        if not domain:
            report.update(status='no_evidence_qualified_candidate',failed_entity=eid,requested_assets=sorted(allowed));save()
            raise JointLayoutFailure('No qualified candidate for '+eid+'; see joint_search_report.json')
        if request['mode']=='locked' and len({fingerprint([[float(v) for v in r[2]['canonical_transform']],r[2].get('runtime_sha256'),r[2].get('canonical_front_axis')]) for r in domain})>1 and not req.get('record_id'):
            report.update(status='ambiguous_locked_asset_variant',failed_entity=eid,
                available_variants=[{k:r[2].get(k) for k in ('asset_id','pool_candidate_key','asset_sha256','runtime_sha256','canonical_transform','canonical_front_axis','dimensions_m')} for r in domain]);save()
            raise JointLayoutFailure('Locked asset has multiple transforms/derivatives; specify record_id for '+eid)
    television_domains={}
    for entity in entities:
        if entity.get('role')=='television' and support_mode(entity)=='surface':
            parent=entity.get('supported_by_entity_id') or entity.get('support_entity_id')
            television_domains.setdefault(parent,[]).append(
                (entity,[row[2] for row in domains[entity['entity_id']]]))
    living_context={}
    for room in plan['rooms']:
        rows=[e for e in entities if e.get('room_id')==room['room_id']]
        sofas=[e for e in rows if _living_wall_side(e)=='sofa']
        consoles=[e for e in rows if _living_wall_side(e)=='media_console']
        televisions=[e for e in rows if _living_wall_side(e)=='television']
        if room.get('room_type')=='living_room' and sofas and consoles and televisions:
            living_context[room['room_id']]={
                'sofa':sofas[0],
                'console_ids':tuple(e['entity_id'] for e in consoles),
                'television_ids':tuple(e['entity_id'] for e in televisions),
                'console_candidates':tuple(row[2] for e in consoles for row in domains[e['entity_id']]),
                'television_candidates':tuple(row[2] for e in televisions for row in domains[e['entity_id']]),
            }
    contact_demands={}
    if request.get('support_region_policy')!='legacy_vertex':
        for parent in entities:
            children=[e for e in entities if support_mode(e)=='surface' and
                (e.get('supported_by_entity_id') or e.get('support_entity_id'))==parent['entity_id']]
            demand=surface_contact_demand(children,domains)
            if demand:contact_demands[parent['entity_id']]=demand
    if soft_enabled(soft_config):
        report['effective_policies']['residential_soft_layout']=soft_config
        for table in entities:
            if table.get('role')=='bed':
                bedsides=[e for e in entities if e.get('_layout_kind')=='bedside' and e.get('_layout_parent_id')==table['entity_id']]
                table['_residential_bedside_count']=len(bedsides)
                if bedsides:table['_residential_bedside_sign']=bedsides[0].get('_bedside_sign',1)
            if table.get('role')!='dining_table':continue
            chairs=[e for e in entities if e.get('_layout_kind')=='chair' and e.get('_layout_parent_id')==table['entity_id']]
            if chairs:
                # A finite lookahead hint from an admitted native child source.
                # Actual seats still select their own admitted candidates.
                representative=domains[chairs[0]['entity_id']][0][2]
                table['_residential_chair_count']=len(chairs)
                table['_residential_chair_ids']=sorted(e['entity_id'] for e in chairs)
                table['_residential_chair_shape']={k:representative[k] for k in ('dimensions_m','canonical_front_axis')}
                if representative.get('source_visual_footprint_polygon_xy_m'):
                    table['_residential_chair_shape']['source_visual_footprint_polygon_xy_m']=representative['source_visual_footprint_polygon_xy_m']
    # Room search is factorized: prior rooms remain frozen in assignments,
    # while the current room is rechecked against the same plan and passages.
    fine_attempted_rooms=set()
    room_index=0
    while room_index < len(plan['rooms']):
        room=plan['rooms'][room_index]
        max_nodes,seconds=room_search_budget(request.get('search',{}),room)
        rows=[e for e in entities if e['room_id']==room['room_id']]
        if not rows:
            room_index+=1
            continue
        fine_attempted=room['room_id'] in fine_attempted_rooms
        declared_step=_search_grid_step(request.get('search',{}),default=.4)
        fine_step=_search_grid_step(request.get('search',{}),'fine_grid_step_m',allow_zero=True,default=.2)
        request['_active_grid_step_m']=fine_step if fine_attempted else declared_step
        room_start=time.monotonic();stats={'room_id':room['room_id'],'nodes':0,'backtracks':0,'rejections':{},'budget_exhausted':False,'conflict_evidence':[]}
        stats['node_budget']=max_nodes
        stats['seconds_budget']=seconds
        report['rooms'].append(stats);failures=Counter()
        # Observability only (no early cut-off: a long failing run of one entity does not prove
        # infeasibility, the same room can succeed after later backtracks). `tried` counts pose
        # attempts per entity, `entered` the attempts that survived the checks and were recursed into.
        tried=Counter();entered=Counter();dead_pairs=Counter();alive_pairs=set()
        snapshot_every=int(request.get('search',{}).get('progress_snapshot_nodes',5000))
        room_entity_ids={e['entity_id'] for e in rows}
        improvement=RoomImprovement(soft_config,room['room_id']) if soft_enabled(soft_config) else None
        def soft_stopped():
            if improvement is None:return False
            reason=improvement.stop_reason(time.monotonic(),stats['nodes'])
            if reason:improvement.reason=reason
            return bool(reason)
        def exhausted(reason):
            stats['budget_exhausted']=True
            stats['budget_reason']=reason
            stats['assignment_at_budget']={k:{f:v.get(f) for f in ('asset_id','center_xy_m','dimensions_m','yaw_deg','base_z_m','wall_anchor','binding_semantic_key')} for k,v in assignments.items() if v['room_id']==room['room_id']}
            return False
        def living_decor_dead_for(pending):
            if not _search_switch(request,'living_pair_decor_pruning') or os.environ.get('RHG_LIVING_DECOR_PRUNING','1')=='0':
                return False
            living=living_context.get(room['room_id'])
            if not living:
                return False
            required=[living['sofa']['entity_id'],*living['console_ids'],*living['television_ids']]
            if any(eid not in assignments for eid in required):
                return False
            target=next((e for e in pending if e.get('role')=='coffee_table'),None)
            if target is None:
                return False
            key=_living_decor_cache_key(room['room_id'],assignments)
            if key in living_decor_dead:
                return living_decor_dead[key]
            viable=False
            target_id=target['entity_id']
            relation_cache=FrameRelationErrors(target_id,assignments,relations)
            for _,_,candidate,evidence in domains[target_id]:
                pose_domain=positions(target,candidate,room,plan,assignments,request,
                                      constraints=constraints)
                for probe in pose_domain:
                    probe=dict(probe,asset_id=candidate['asset_id'],
                               binding_semantic_key=semantic_key(target))
                    errors=placement_errors(probe,assignments,plan,relations,relation_cache,
                                            floor_contact_cache,compact_kitchen)
                    if errors:
                        continue
                    if relation_errors(dict(assignments,**{target_id:probe}),relations):
                        continue
                    viable=True
                    break
                if viable:
                    break
            living_decor_dead[key]=not viable
            if not viable:
                stats['living_decor_prefiltered']=stats.get('living_decor_prefiltered',0)+1
                failures['living_decor_forward_check']+=1
                record_conflict_evidence(stats,target_id,[{'reason':'living_decor_forward_check',
                    'entity_ids':required}],room_entity_ids)
            return not viable
        def search(pending):
            if stats.get('abort_dead_pair'):return False
            if soft_stopped():return False
            if deadline.expired(time.monotonic()):return exhausted('max_seconds_total')
            if not pending:
                completed=dict(assignments)
                if request.get('floor_cover_policy')=='measured_support':
                    from floor_cover_layout import resolve
                    floor_input=floor_cover_inputs(assignments,room['room_id']) if constraints.enabled else assignments
                    updated,error=resolve(floor_input,room['room_id'],plan)
                    if error:
                        failures[error['reason']]+=1;stats['last_floor_cover_conflict']=error
                        record_conflict_evidence(stats,None,[error],room_entity_ids)
                        return False
                    if request.get('support_region_policy')!='legacy_vertex':
                        updated,errors=measured_support_updates(updated,assignments,plan,relations,compact_kitchen)
                        if errors:
                            failures.update(e['reason'] for e in errors)
                            record_conflict_evidence(stats,None,errors,room_entity_ids)
                            stats['last_floor_cover_conflict']={'reason':'completed_support_assignment_invalid',
                                'errors':errors[:8]}
                            return False
                    completed.update(updated)
                    errors=relation_errors(completed,relations)
                    if errors:
                        failures['floor_cover_relation_conflict']+=1
                        record_conflict_evidence(stats,None,errors,room_entity_ids)
                        return False
                errors=constraints.assignment_errors(completed)
                if errors:
                    failures.update(e['reason'] for e in errors)
                    record_conflict_evidence(stats,None,errors,room_entity_ids)
                    stats['last_search_constraints_conflict']=errors[:8]
                    return False
                passage_errors=check_passage(completed,room['room_id'],stats,complete=True)
                if passage_errors:
                    failures.update(e['reason'] for e in passage_errors)
                    record_conflict_evidence(stats,None,passage_errors,room_entity_ids)
                    stats['last_conflict']=passage_errors[0]
                    return False
                if improvement is not None:
                    # Snapshot the completed support solution, without leaking
                    # its height updates into the backtracked branch.
                    completed_choices={eid:(c,completed[eid],ev) for eid,(c,p,ev) in chosen.items()}
                    penalty=room_penalty(completed,room['room_id'],plan,soft_config,bounds,front_vector)
                    improvement.consider(completed,completed_choices,penalty,time.monotonic(),stats['nodes'])
                    return False
                if request.get('floor_cover_policy')=='measured_support':
                    for eid,p in updated.items():
                        c,_,ev=chosen[eid];chosen[eid]=(c,p,ev);assignments[eid]=p
                return True
            if stats['nodes']>=max_nodes:return exhausted('max_nodes_per_room')
            if time.monotonic()-room_start>=seconds:return exhausted('max_seconds_per_room')
            from functional_layout import dependency_ready,order_priority
            available=[e for e in pending if dependency_ready(e,assignments)]
            if not available:raise JointLayoutFailure('Support cycle or cross-room parent')
            if living_decor_dead_for(pending):
                return False
            def priority(e):
                living=living_context.get(e.get('room_id'))
                living_priority=_living_priority_override(e,assignments,living,request)
                if living_priority is not None:
                    return living_priority
                kitchen_priority=_kitchen_priority_override(e,assignments,plan,request)
                if kitchen_priority is not None:
                    return kitchen_priority
                bathroom_priority=_bathroom_priority_override(e,assignments,plan,request)
                if bathroom_priority is not None:
                    return bathroom_priority
                if soft_enabled(soft_config) and soft_config.get('kitchen') is not None:
                    from kitchen_relations import active as kitchen_active, semantic as kitchen_semantic
                    if kitchen_active(plan,e['room_id'],soft_config['kitchen']):
                        kind=kitchen_semantic(e)
                        if kind in ('counter','sink','stove','fridge'):
                            return {'counter':-.5,'sink':-.4,'stove':-.3,'fridge':-.2}[kind]

                if soft_enabled(soft_config) and soft_config.get('bathroom') is not None:
                    from bathroom_relations import active as bathroom_active, semantic as bathroom_semantic
                    if bathroom_active(plan,e['room_id'],soft_config['bathroom']):
                        kind=bathroom_semantic(e)
                        if kind in ('shower','bathtub','sink','toilet'):
                            return {'shower':-.3,'bathtub':-.3,'sink':-.2,'toilet':-.1}[kind]
                if soft_enabled(soft_config) and soft_config.get('adaptive_relations'):
                    from adaptive_relations import sofa_side_item
                    from bedroom_relations import role as bedroom_role
                    if bedroom_role(e)=='wardrobe' and any(p.get('role')=='bed' and p.get('room_id')==e['room_id'] for p in entities):
                        # Beds have ordinary priority 0. Resolve the cabinet's
                        # real front edge before generating bed offsets.
                        return -.1
                    if sofa_side_item(e) and any(p.get('role')=='sofa' and p.get('room_id')==e['room_id'] for p in entities):
                        # Ordering only: resolve the sofa before its optional
                        # side pieces so both end candidates can be generated.
                        return 5.
                # Bedroom floor anchors constrain the rug and each other;
                # resolve them before enumerating floor-cover offsets.
                if e.get('_layout_kind')=='bed_foot':return .025
                if support_mode(e)=='wall':
                    parent_id=e.get('supported_by_entity_id') or e.get('support_entity_id')
                    parent=assignments.get(parent_id,{})
                    if parent.get('_layout_kind')=='bed_foot':return .05
                if (e.get('role')=='refrigerator'
                        and not (e.get('supported_by_entity_id') or e.get('support_entity_id'))
                        and _room_has_type(plan,e.get('room_id'),{'kitchen'})
                        and any(semantic_key(p)=='kitchen_counter' and p.get('room_id')==e.get('room_id')
                                for p in assignments.values())):
                    # Place floor refrigerator right after kitchen_counter (before countertop stove)
                    # so infeasible counter poses fail once instead of multiplying by every cooktop pose.
                    return -2.5
                if (request.get('search',{}).get('large_anchors_first') and e.get('role') in LARGE_FLOOR_ANCHOR_ROLES
                        and not (e.get('supported_by_entity_id') or e.get('support_entity_id'))):return .07
                if e.get('_layout_kind')=='bedside':
                    # [claude C14] nightstand right after its bed, before the wardrobe enumerates
                    if (request.get('search',{}).get('bedside_after_bed') and e.get('_layout_targets')
                            and all(t in assignments for t in e['_layout_targets'])):return .065
                    return .075
                # Its target anchors are already ready. Reject rug/door and
                # anchor-foot conflicts before enumerating chair arrangements.
                if request.get('floor_cover_policy')=='measured_support' and e['role']=='rug':return .1
                if request.get('search',{}).get('dependent_furniture_first') and e.get('_layout_kind') in {'bedside','chair'}:
                    return .25
                value=order_priority(e,assignments,semantic_key)
                if (request.get('search',{}).get('large_anchors_first') and e.get('role') in PARTNER_BOUND_ROLES
                        and not (e.get('supported_by_entity_id') or e.get('support_entity_id'))):
                    if request.get('search',{}).get('partner_bound_after_partners'):
                        # [claude C13] once its partners (sofa) and the room rug stand, test the coffee table
                        # next, so a dead sofa/rug pose backtracks at once instead of under every
                        # bookcase/console/TV permutation. Ordering only; no rule is relaxed.
                        partners={r['object'] for r in relations if r.get('subject')==e['entity_id']}|{
                            r['subject'] for r in relations if r.get('object')==e['entity_id']}
                        rug_pending=any(p.get('role')=='rug' and p.get('room_id')==e['room_id'] for p in pending)
                        if partners and partners<=assignments.keys() and not rug_pending:return .12
                    value=min(value,PARTNER_BOUND_PRIORITY)
                if request.get('search',{}).get('functional_children_first') and (
                        e.get('supported_by_entity_id') or e.get('support_entity_id')):
                    # Keep surface props after the floor-cover group, including
                    # chairs checked after the rug has already been assigned.
                    if (request.get('floor_cover_policy')=='measured_support'
                            and support_mode(e)=='surface'
                            and e.get('role')!='television'
                            and (any(p['role']=='rug' for p in pending)
                                 or any(p.get('role')=='rug' and p.get('room_id')==e['room_id']
                                        for p in assignments.values()))):
                        return max(value,4)
                    # Reject an unusable parent/child pair before enumerating
                    # unrelated furniture arrangements around that parent.
                    return min(value,.5)
                return value
            def ordering_domain(e):
                domain=domains[e['entity_id']]
                original=set(requirements[e['entity_id']].get('eligible_declared_record_ids',[]))
                preferred=[d for d in domain if d[2].get('pool_candidate_key') in original]
                return preferred or domain
            # Adding reserve candidates must not reorder the initial search of
            # otherwise unchanged entities. They remain available on backtracking.
            entity=min(available,key=lambda e:(e['entity_id'] not in constraints.fixed,priority(e),len(ordering_domain(e)),-max(math.prod(d[2]['dimensions_m']) for d in ordering_domain(e)),e['entity_id']))
            eid=entity['entity_id'];rest=[e for e in pending if e['entity_id']!=eid]
            relation_cache=FrameRelationErrors(eid,assignments,relations)
            def coherence(entry):
                from style_attribute_consumer import combination_distance
                own=entry[3]
                prior=[value[2] for other,value in chosen.items() if assignments[other]['room_id']==room['room_id'] and value[2]]
                pair=[combination_distance(own,p) for p in prior] if own else []
                return sum(pair)/len(pair) if pair else 0
            def combination_cost(entry):
                capacity=0.
                if semantic_key(entity)=='kitchen_counter':
                    children=[e for e in entities if (e.get('supported_by_entity_id') or e.get('support_entity_id'))==eid and support_mode(e) in ('surface','inset_sink')]
                    demand=sum(min(c[2]['dimensions_m'][0]*c[2]['dimensions_m'][1] for c in domains[e['entity_id']]) for e in children)
                    capacity=.5*demand/max(1e-6,entry[2]['dimensions_m'][0]*entry[2]['dimensions_m'][1])
                ordinary=entry[0]+capacity+coherence(entry),entry[1]
                if semantic_key(entity) in diversity_roles:
                    source=entry[2]['asset_id']
                    uses=sum(c['asset_id']==source for c,_,_ in chosen.values())
                    seeded=hashlib.sha256(json.dumps([diversity.get('seed',0),eid,source]).encode()).hexdigest()
                    ordinary=(uses,seeded,*ordinary)
                    from functional_asset_policy import enabled as functional_enabled,diversity_rank
                    if functional_enabled(request):
                        ordinary=(*diversity_rank(entry[2],eid,diversity.get('seed',0),chosen,committed_counts or {}),entry[0]+capacity+coherence(entry),entry[1])
                preferred=requirements[eid].get('preferred_candidate_record_ids',[])
                capacity_priority=support_contact_priority(entry[2],*contact_demands[eid]) if eid in contact_demands else 0
                if preferred:
                    record=entry[2].get('pool_candidate_key')
                    return (0 if record in preferred else 1,
                            preferred.index(record) if record in preferred else 0,capacity_priority,*ordinary)
                return (capacity_priority,*ordinary)
            for cost,key,candidate,evidence in sorted(domains[eid],key=combination_cost):
                if soft_stopped():return False
                if deadline.expired(time.monotonic()):return exhausted('max_seconds_total')
                if combination_rejected(request,evidence,coherence((cost,key,candidate,evidence))):
                    failures['combination_material_color_shape_incompatible']+=1
                    record_conflict_evidence(stats,eid,[{'reason':'combination_material_color_shape_incompatible'}],room_entity_ids)
                    continue
                effective=_floor_range_entity(entity,candidate)
                pose_kwargs={'constraints':constraints}
                if improvement is not None:
                    pose_kwargs['soft_deadline']=min(room_start+seconds,
                        deadline.expires_at if deadline.expires_at is not None else float('inf'),
                        improvement.started+soft_config['max_extra_seconds'] if improvement.started is not None else float('inf'))
                static_memo=(static_dead if request.get('search',{}).get('static_pose_memo')
                    and not parent_id_of(effective) else None)
                dead_cand_key=(eid,candidate['asset_id'],candidate.get('pool_candidate_key'))
                skipped_static=[0]
                if static_memo is not None and dead_cand_key in static_dead_xy:
                    pose_kwargs['skip_static_xy']=static_dead_xy[dead_cand_key]
                    pose_kwargs['skipped_static']=skipped_static
                pose_domain=positions(effective,candidate,room,plan,assignments,request,**pose_kwargs)
                if skipped_static[0]:
                    stats['static_prefiltered']=stats.get('static_prefiltered',0)+skipped_static[0]
                    tried[eid]+=skipped_static[0]
                living=living_context.get(room['room_id'])
                if living and pose_domain and _living_search_enabled(request,'living_wall_pair_ordering'):
                    if eid==living['sofa']['entity_id']:
                        pose_domain=sorted(pose_domain,key=lambda p: (
                            _living_pair_score(p,room,plan,living['console_candidates'],
                                                living['television_candidates']),
                            p.get('_cost',0.),p.get('yaw_deg',0.),p.get('center_xy_m',())))
                    elif (eid in living['console_ids'] and
                          living['sofa']['entity_id'] in assignments and
                          _living_search_enabled(request,'living_tv_pair_ordering')):
                        sofa_pose=assignments[living['sofa']['entity_id']]
                        pose_domain=sorted(pose_domain,key=lambda p: _living_console_pose_key(
                            p,sofa_pose,room,plan,living['television_candidates']))
                if pose_domain and _search_switch(request,'kitchen_counter_reserve'):
                    from kitchen_relations import semantic as kitchen_semantic
                    if (kitchen_semantic(entity)=='counter' and
                            _room_has_type(plan,entity.get('room_id'),{'kitchen'})):
                        pose_domain=sorted(pose_domain,key=lambda p:
                            _kitchen_counter_reserve_key(p,room,plan))
                if pose_domain and _search_switch(request,'bathroom_shower_reserve'):
                    from bathroom_relations import semantic as bathroom_semantic
                    if (bathroom_semantic(entity)=='shower' and
                            _room_has_type(plan,entity.get('room_id'),{'bathroom','bath','washroom','toilet','wc'})):
                        pose_domain=sorted(pose_domain,key=lambda p:
                            _bathroom_shower_reserve_key(p,room,plan))
                if soft_stopped():return False
                if deadline.expired(time.monotonic()):return exhausted('max_seconds_total')
                if improvement is not None and time.monotonic()-room_start>=seconds:return exhausted('max_seconds_per_room')
                support_parent_id=entity.get('supported_by_entity_id') or entity.get('support_entity_id')
                support_pair=(eid,candidate['asset_id'],(assignments.get(support_parent_id) or {}).get('asset_id')) if support_parent_id else None
                if support_pair and pose_domain:alive_pairs.add(support_pair)
                if not pose_domain and not skipped_static[0]:
                    failures['no_native_pose_domain']+=1
                    if support_pair and support_pair not in alive_pairs:
                        dead_pairs[support_pair]+=1
                        if dead_pairs[support_pair]>=int(request.get('search',{}).get('dead_pair_limit',DEAD_PAIR_LIMIT)):   # [claude C14]
                            # the pair, not the parent's pose, has no pose domain: stop re-enumerating the parent's poses
                            stats['abort_dead_pair']=dict(entity_id=eid,asset_id=candidate['asset_id'],parent_entity_id=support_parent_id,parent_asset_id=support_pair[2],tries=dead_pairs[support_pair])
                    record_conflict_evidence(stats,eid,[{'reason':'no_native_pose_domain',
                        'support_parent':entity.get('supported_by_entity_id') or entity.get('support_entity_id'),
                        'parent_entity_id':entity.get('_layout_parent_id'),
                        'entity_ids':entity.get('_layout_targets',[])}],room_entity_ids)
                    stats['last_conflict']={'entity_id':eid,'asset_id':candidate['asset_id'],
                        'reason':'no_native_pose_domain','source_dimensions_m':candidate['dimensions_m'],
                        'room_bounds_m':room['bounds_m'],'wall_thickness_m':plan.get('wall_thickness_m',.2),
                        'support_parent':entity.get('supported_by_entity_id') or entity.get('support_entity_id'),
                        'support_policy':request.get('support_policy'),'scaling_allowed':False}
                relation_prefilter=(request.get('search',{}).get('relation_prefilter')
                    and not (parent_id_of(effective) and support_mode(effective)=='surface'))
                frame_static_only=True
                for pose in pose_domain:
                    if soft_stopped():return False
                    if stats.get('abort_dead_pair'):return False
                    skey=static_pose_key(eid,candidate,pose) if static_memo is not None else None
                    if skey is not None and skey in static_memo:
                        # [claude C14] same static rejection as before; no node, no geometry re-check
                        hit=static_memo[skey]
                        stats['static_prefiltered']=stats.get('static_prefiltered',0)+1
                        tried[eid]+=1;failures.update(e['reason'] for e in hit)
                        record_conflict_evidence(stats,eid,hit,room_entity_ids)
                        if stats['static_prefiltered']%2000==0 and deadline.expired(time.monotonic()):
                            return exhausted('max_seconds_total')
                        continue
                    if relation_prefilter:
                        if deadline.expired(time.monotonic()):return exhausted('max_seconds_total')
                        if time.monotonic()-room_start>=seconds:return exhausted('max_seconds_per_room')
                        early_pose=dict(pose,asset_id=candidate['asset_id'],binding_semantic_key=semantic_key(entity))
                        living_memo_key=None
                        living=living_context.get(room['room_id'])
                        if (living and _living_search_enabled(request,'living_tv_pose_memo')
                                and eid in living['console_ids'] and eid in television_domains):
                            tv_ids=[c['asset_id'] for _,candidates in television_domains[eid] for c in candidates]
                            living_memo_key=_living_tv_memo_key(early_pose,assignments,tv_ids)
                        if living_memo_key in living_tv_dead:
                            early=copy.deepcopy(living_tv_dead[living_memo_key])
                            stats['living_tv_memo_hits']=stats.get('living_tv_memo_hits',0)+1
                        else:
                            early=relation_cache.errors(early_pose,assignments)
                        if not early and eid in television_domains:
                            # positions already supplies the source front and functional
                            # anchor. Placement checks do not alter this relation input.
                            early.extend(centered_tv_relation_errors(early_pose,assignments,
                                television_domains[eid],relations,request,constraints))
                            if living_memo_key is not None:
                                centered=[e for e in early if e.get('reason')=='centered_tv_relation_forward_check']
                                if centered:living_tv_dead[living_memo_key]=copy.deepcopy(centered)
                        if early:
                            # [claude C13] same rejection placement_errors would make; no node spent
                            stats['relation_prefiltered']=stats.get('relation_prefiltered',0)+1
                            frame_static_only=False
                            tried[eid]+=1;failures.update(e['reason'] for e in early)
                            record_conflict_evidence(stats,eid,early,room_entity_ids)
                            if stats['relation_prefiltered']%2000==0 and deadline.expired(time.monotonic()):
                                return exhausted('max_seconds_total')
                            continue
                    stats['nodes']+=1
                    if deadline.expired(time.monotonic()):return exhausted('max_seconds_total')
                    if stats['nodes']>max_nodes:return exhausted('max_nodes_per_room')
                    if time.monotonic()-room_start>=seconds:return exhausted('max_seconds_per_room')
                    tried[eid]+=1
                    if snapshot_every>0 and stats['nodes']%snapshot_every==0:
                        stats['rejections']=dict(failures);stats['elapsed_s']=round(time.monotonic()-room_start,3)
                        stats['entity_tries']=dict(tried);stats['entity_entered']=dict(entered);save()
                    pose.update(asset_id=candidate['asset_id'],binding_semantic_key=semantic_key(entity))
                    errors=placement_errors(pose,assignments,plan,relations,relation_cache,floor_contact_cache,compact_kitchen)
                    if not errors and request.get('search',{}).get('chair_symmetry_breaking'):
                        from functional_layout import chair_symmetry_errors
                        errors=chair_symmetry_errors(pose,assignments)
                    if not errors and not relation_prefilter and eid in television_domains:
                        errors.extend(centered_tv_relation_errors(pose,assignments,
                            television_domains[eid],relations,request,constraints))
                    parent_id=effective.get('supported_by_entity_id') or effective.get('support_entity_id')
                    if parent_id and support_mode(effective)=='surface':
                        if not pose['_layout_support_ready']:errors.append({'reason':'support_geometry_unknown'})
                        elif request.get('support_region_policy')=='legacy_vertex':
                            from functional_layout import cached_surface_fit
                            pair=cached_surface_fit(assignments[parent_id],pose)
                            if not pair['passed']:errors.append({'reason':'support_pair','detail':pair})
                            elif pair.get('required_correction_m',0)>.001:
                                pose['center_xy_m']=[pose['center_xy_m'][i]+pair['delta_xy_m'][i] for i in (0,1)]
                                pose['support_contact_layout_correction']=pair
                                errors=placement_errors(pose,assignments,plan,relations,relation_cache,floor_contact_cache,compact_kitchen)
                    if parent_id and support_mode(effective)=='surface' and not errors:
                        if request.get('support_region_policy')=='legacy_vertex':
                            from layout_surface_feedback import errors as surface_errors
                        else:
                            from support_regions import errors as surface_errors
                        errors.extend(surface_errors(assignments[parent_id],pose))
                    if parent_id and semantic_key(effective)=='kitchen_sink':
                        failure=measured_sink_aperture_failure(candidate,assignments[parent_id],pose,1.)
                        if failure:errors.append({'reason':'sink_aperture','detail':failure})
                    if not errors and attribute_reader:
                        errors.extend(attribute_reader.placement_errors(candidate,pose,assignments,plan))
                    from functional_asset_policy import enabled as functional_enabled,errors as functional_errors
                    if not errors and functional_enabled(request):
                        errors.extend(functional_errors(pose,assignments,plan,front_vector))
                    floor_updates={}
                    if (not errors and request.get('floor_cover_policy')=='measured_support'
                            and (pose['role']=='rug' or (not support_mode(pose)
                                 and any(p.get('role')=='rug' and p.get('room_id')==pose['room_id']
                                         for p in assignments.values())))):
                        from floor_cover_layout import resolve
                        floor_input=dict(assignments,**{eid:pose})
                        if constraints.enabled:floor_input=floor_cover_inputs(floor_input,room['room_id'])
                        floor_updates,error=resolve(floor_input,room['room_id'],plan)
                        if error:
                            errors.append(error);stats['last_floor_cover_conflict']=error
                        else:
                            if request.get('support_region_policy')!='legacy_vertex':
                                checked,update_errors=measured_support_updates(floor_updates,assignments,plan,relations,compact_kitchen)
                                errors.extend(update_errors)
                                if checked is not None:floor_updates=checked
                            proposed=dict(assignments,**floor_updates)
                            errors.extend(constraints.assignment_errors(proposed))
                            errors.extend(relation_errors(proposed,relations))
                            pose=floor_updates.pop(eid)
                    if not errors:
                        errors.extend(furnishing_zone_errors(dict(floor_updates,**{eid:pose}),request))
                        errors.extend(constraints.assignment_errors(dict(assignments,**floor_updates,**{eid:pose})))
                    if not errors:
                        errors.extend(check_passage(dict(assignments,**floor_updates,**{eid:pose}),room['room_id'],stats))
                    if skey is not None and not any(static_pose_reason(e.get('reason')) for e in errors):
                        frame_static_only=False;static_alive.add((eid,candidate['asset_id']))
                    if errors:
                        failures.update(e['reason'] for e in errors)
                        if skey is not None:
                            static_hit=[e for e in errors if static_pose_reason(e.get('reason'))]
                            if static_hit:
                                static_memo[skey]=static_hit
                                if support_mode(effective)!='wall' and not _requires_wall_back(effective):
                                    static_dead_xy.setdefault(dead_cand_key,set()).add(
                                        (round(float(pose['center_xy_m'][0]),4),
                                         round(float(pose['center_xy_m'][1]),4),
                                         round(float(pose.get('yaw_deg',0))%360,3)))
                        if entity.get('role')=='rug' and (eid,candidate['asset_id']) not in alive_pairs and any(str(e.get('reason','')).startswith('floor_cover_') for e in errors):
                            dead_pairs[(eid,candidate['asset_id'])]+=1
                            if dead_pairs[(eid,candidate['asset_id'])]>=FLOOR_COVER_DEAD_LIMIT:
                                # no pose of this rug fits the furniture already standing: re-enumerating them cannot help
                                stats['abort_dead_pair']=dict(entity_id=eid,asset_id=candidate['asset_id'],reason='floor_cover_never_fits',tries=dead_pairs[(eid,candidate['asset_id'])])
                        record_conflict_evidence(stats,eid,errors,room_entity_ids)
                        stats['last_conflict']={'entity_id':eid,'asset_id':candidate['asset_id'],'pose':{k:pose[k] for k in ('center_xy_m','yaw_deg','dimensions_m')},'errors':errors[:8]}
                        continue
                    restored={k:(assignments[k],chosen[k]) for k in floor_updates} if floor_updates else {}
                    for key,value in (floor_updates or {}).items():
                        c,_,ev=chosen[key];assignments[key]=value;chosen[key]=(c,value,ev)
                    assignments[eid]=pose;chosen[eid]=(candidate,pose,evidence)
                    if entity.get('role')=='rug':alive_pairs.add((eid,candidate['asset_id']))
                    entered[eid]+=1
                    if search(rest):return True
                    assignments.pop(eid);chosen.pop(eid);stats['backtracks']+=1
                    for key,(previous_pose,previous_choice) in restored.items():assignments[key]=previous_pose;chosen[key]=previous_choice
                    if stats['budget_exhausted']:return False
                    if improvement is not None and improvement.baseline is not None:
                        if soft_stopped():return False
                        # Do not spend the complete-room limit on lamp/rug/decor
                        # permutations while the same furniture group is fixed.
                        if not meaningful_for_improvement(entity,soft_config):return False
                if static_memo is not None and (pose_domain or skipped_static[0]) and frame_static_only:
                    dead_key=(eid,candidate['asset_id'])
                    static_dead_frames[dead_key]+=1
                    if (dead_key not in static_alive and static_dead_frames[dead_key]
                            >=int(request.get('search',{}).get('static_dead_frames',5))):
                        # [claude C14] every pose of this source failed a pose+plan-only rule in every frame
                        stats['abort_dead_pair']=dict(entity_id=eid,asset_id=candidate['asset_id'],
                            reason='static_pose_domain_empty',frames=static_dead_frames[dead_key])
                        return False
            return False
        success=search(rows)
        if improvement is not None and improvement.baseline is not None:
            assignments.clear();assignments.update(improvement.assignments)
            chosen.clear();chosen.update(improvement.chosen)
            success=True
            improvement.reason=improvement.reason or stats.get('budget_reason') or ('abort_dead_pair' if stats.get('abort_dead_pair') else 'domain_exhausted')
            stats['residential_soft_layout']=improvement.report()
            stats['residential_soft_layout']['extra_nodes']=stats['nodes']-improvement.nodes
            stats['residential_soft_layout']['extra_elapsed_s']=round(time.monotonic()-improvement.started,4)
        stats['rejections']=dict(failures);stats['entity_tries']=dict(tried);stats['entity_entered']=dict(entered);stats['elapsed_s']=round(time.monotonic()-room_start,3);stats['passed']=success
        if fine_attempted:
            stats['fine_grid_fallback']=_fine_grid_fallback_report(
                fine_step, success, stats['nodes'], stats['elapsed_s'])
        if not success:
            status=('infeasible_on_declared_pose_grid' if fine_attempted else
                    ('search_budget_exhausted' if stats['budget_exhausted']
                     else 'infeasible_on_declared_pose_grid'))
            retry_step=_fine_grid_fallback_step(
                request.get('search',{}), status=status,
                budget_exhausted=stats['budget_exhausted'], attempted=fine_attempted)
            if retry_step is not None:
                report['rooms'].pop()
                for row in rows:
                    assignments.pop(row['entity_id'],None)
                    chosen.pop(row['entity_id'],None)
                fine_attempted_rooms.add(room['room_id'])
                request['_active_grid_step_m']=retry_step
                continue
            request.pop('_active_grid_step_m',None)
            report['status']=status;save()
            raise JointLayoutFailure(report['status']+' in '+room['room_id']+'; see joint_search_report.json')
        if soft_enabled(soft_config) and soft_config.get('adaptive_relations') and any(r.get('role')=='bed' for r in rows):
            from bedroom_relations import audit as bedroom_audit
            placed=[assignments[r['entity_id']] for r in rows if r['entity_id'] in assignments]
            inner=next((r['_inner'] for r in placed if r.get('_inner')),None)
            if inner is not None:stats['bedroom_layout']=bedroom_audit(placed,inner,bounds,front_vector,plan)
        record_completed_room_assignments(report,room['room_id'],rows,chosen,success)
        relaxed=sorted(r['entity_id'] for r in rows if r['entity_id'] in chosen and chosen[r['entity_id']][1].get('_wall_flush_relaxed'))
        if relaxed:report.setdefault('wall_flush_relaxed',{})[room['room_id']]=relaxed
        losses={row['entity_id']:chosen[row['entity_id']][1].get('_loss') for row in rows
                if row['entity_id'] in chosen and chosen[row['entity_id']][1].get('_loss')}
        if losses:
            report.setdefault('layout_loss',{})[room['room_id']]=dict(entities=losses,
                total=round(sum(v['weighted'] for v in losses.values()),5))
        request.pop('_active_grid_step_m',None)
        room_index+=1
        save()
    if collision_qualifier is not None:
        for eid,(candidate,pose,evidence) in list(chosen.items()):
            verdict=collision_qualifier.qualify(candidate,fresh_source_verification=True)
            if verdict.get('eligible') is not True or verdict.get('representation') not in {'source_meshes','source_frame_nodes'}:
                report.update(status='selected_collision_evidence_invalid',failed_entity=eid,
                    evidence_failure=verdict);save()
                raise JointLayoutFailure('Selected collision evidence changed: '+eid)
            candidate=dict(candidate,collision_qualification=verdict)
            chosen[eid]=(candidate,pose,evidence)
    if attribute_reader:
        originals={e['entity_id']:e for e in entities}
        for eid,(candidate,pose,evidence) in list(chosen.items()):
            checked,reason=attribute_reader.consume(candidate,attribute_request,originals[eid],verify_files=True)
            if not reason:
                source_evidence=source_semantic_evidence(attribute_reader,candidate,verify_files=True)
                reason=candidate_suitability(originals[eid],candidate,attribute_request,source_evidence)
                if not reason:
                    candidate=dict(candidate,source_semantic_evidence=source_evidence)
                    checked=dict(checked,source_semantic_evidence=source_evidence)
            if reason:
                report.update(status='selected_attribute_evidence_invalid',failed_entity=eid,evidence_failure=reason);save()
                raise JointLayoutFailure('Selected source/style evidence changed: '+eid+': '+reason)
            chosen[eid]=(candidate,pose,checked)
    report['asset_preference_results']=[{'entity_id':eid,'preferred_record_ids':requirements[eid]['preferred_candidate_record_ids'],
        'selected_record_id':c.get('pool_candidate_key'),'selected_asset_id':c['asset_id'],
        'selected_from_preferred':c.get('pool_candidate_key') in requirements[eid]['preferred_candidate_record_ids'],
        'selection_authority':'existing_joint_geometry_and_style_search'}
        for eid,(c,p,e) in chosen.items() if requirements[eid].get('preferred_candidate_record_ids')]
    report['asset_diversity']['selected']=[{'entity_id':eid,'role':semantic_key(p),'asset_id':c['asset_id'],
        'record_id':c.get('pool_candidate_key'),'shape_family':c.get('shape_family')} for eid,(c,p,e) in chosen.items() if semantic_key(p) in diversity_roles]
    from functional_asset_policy import enabled as functional_enabled
    report['asset_diversity']['history_counts_consumed']=dict(committed_counts or {}) if functional_enabled(request) else {}
    report['asset_diversity']['policy']=('shape_family_then_source_with_committed_history' if functional_enabled(request)
        else 'prefer_unused_source_then_seeded_order_with_existing_hard_constraints')
    errors=constraints.assignment_errors(assignments,complete=True)
    if errors:
        report.update(status='search_constraints_failed',search_constraints_errors=errors);save()
        raise JointLayoutFailure('Final native assignment violates repair constraints; see joint_search_report.json')
    if constraints.enabled:report['search_constraints']=constraints.report(enforced=True)
    atomic_json(Path(output)/'functional_layout_requirements.json',{
        'schema':'rhg.functional_layout_requirements.v1','policy':request.get('functional_layout_policy','source_attributes_v1'),
        'request_sha256':request.get('_sha256'),'entity_denominator':len(chosen),
        'criteria':{'television_lateral_center_tolerance_m':.03,'front_alignment_deg':5,
            'unclassified_tv_support_max_height_m':1.2,'seating_interior_angle_max_deg':60},
        'entities':{eid:{'asset_id':c['asset_id'],'asset_sha256':c['asset_sha256'],
            'runtime_sha256':c['runtime_sha256'],'functional_layout':c.get('source_functional_layout',{}),
            'seating_back_wall':p.get('seating_back_wall'),
            'seating_boundary_basis':p.get('seating_boundary_basis'),
            'functional_patch_sha256':(ev or {}).get('functional_patch_sha256')}
            for eid,(c,p,ev) in chosen.items()}})
    report.update(passed=True,status='feasible',selected=[{'entity_id':eid,'asset_id':c['asset_id'],'record_id':c.get('pool_candidate_key'),'center_xy_m':p['center_xy_m'],'base_z_m':p.get('base_z_m',0),'yaw_deg':p['yaw_deg'],'uniform_scale':1.,'attribute_consumption':e,'support_height_hypothesis':p.get('support_height_hypothesis'),'mounting_height_policy':p.get('mounting_height_policy')} for eid,(c,p,e) in chosen.items()])
    save()
    return chosen,report
