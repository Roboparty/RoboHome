"""Read-only group-use evidence. Static envelopes are not dynamic certificates.

Every requested function slot remains in the coverage denominator, even if its
physical use is unverified or its specific evaluator has not been implemented.
Geometry scores average measured soft losses only; unknowns never become passes.
"""
import copy
import math
from collections import Counter
from shapely.geometry import box
from layout_conventions_audit import footprint, free_depth
from furnishing_suitability import desk_source_semantics
from task_scene_setup import ROOM_MAP

SCHEMA = 'rhg.residential-group-use.v1'
DEFAULTS = dict(chair_rear_target_m=.45, toilet_side_target_m=.20,
                kitchen_prep_target_m=.45, kitchen_run_gap_m=.12, probe_depth_m=3.,
                desk_min_depth_m=.50, desk_target_depth_m=.60,
                desk_min_height_m=.68, desk_max_height_m=.78, desk_height_penalty_span_m=.1)


def validate_config(config=None):
    result = dict(DEFAULTS)
    if config is not None and not isinstance(config, dict):
        raise ValueError('use_quality must be a mapping')
    for key,value in (config or {}).items():
        if key not in DEFAULTS:
            raise ValueError('unknown use_quality setting: '+key)
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0:
            raise ValueError('invalid use_quality setting: '+key)
        result[key]=value
    if result['desk_min_height_m']>result['desk_max_height_m']:
        raise ValueError('desk height bounds must be ordered')
    if result['desk_min_depth_m']>result['desk_target_depth_m']:
        raise ValueError('desk depth bounds must be ordered')
    if result['probe_depth_m']<max(result['chair_rear_target_m'],result['toilet_side_target_m']):
        raise ValueError('probe depth must cover clearance targets')
    return result


def _front(e):
    value=e.get('world_front_vector_xy',e.get('applied_world_front_vector_xy'))
    if not isinstance(value,(list,tuple)) or len(value)!=2:return None
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in value):return None
    norm=math.hypot(*value)
    return tuple(v/norm for v in value) if norm>1e-9 else None


def _poly(e):
    if e.get('_conflicting_duplicate') or e.get('_missing'):return None
    try:
        dims=e['dimensions_m']; center=e['center_xy_m']
        if len(dims)!=3 or min(dims)<=0 or len(center)!=2:return None
        if not all(math.isfinite(v) for v in list(dims)+list(center)+[e.get('yaw_deg',0)]):return None
        p=footprint(e)
        return p if p.is_valid and p.area>0 and all(math.isfinite(v) for v in p.bounds) else None
    except (KeyError,TypeError,ValueError,IndexError):return None


def _span(p, axis):
    values=[x*axis[0]+y*axis[1] for x,y in p.exterior.coords]
    return min(values),max(values)


def _role(e):
    return e.get('category') or e.get('role')


def _roomid(e):
    return ROOM_MAP.get(e.get('room_id'),e.get('room_id'))


def _shortfall(value,target):
    return max(0.,min(1.,(target-value)/target))


def _subtract(interval, occupied):
    segments=[interval]
    for low,high in sorted(occupied):
        new=[]
        for a,b in segments:
            if high<=a or low>=b:new.append((a,b))
            else:
                if low>a:new.append((a,min(low,b)))
                if high<b:new.append((max(high,a),b))
        segments=new
    return segments


def evaluate_group_use(manifest, spec, config=None):
    cfg=validate_config(config); measurements=[]
    actual={}
    for entity in manifest.get('entities',[]):
        eid=entity.get('entity_id')
        if eid in actual and actual[eid]!=entity:actual[eid]['_conflicting_duplicate']=True
        else:actual.setdefault(eid,copy.deepcopy(entity))
    planned=spec.get('constraints',{}).get('furnishing',{}).get('quantity_program',{}) or {}
    slots=[]; entities=copy.deepcopy(actual)
    # Desired slots, including omitted and not-yet-implemented functions, are
    # declared before looking at observed geometry; this fixes the denominator.
    for n,req in enumerate(planned.get('requirements',[])):
        ids=list(dict.fromkeys(req.get('entity_ids',[])))
        bindings={b['entity_id']:b for b in req.get('functional_bindings',[])}
        for i in range(req.get('target_count',req.get('required_count',1))):
            eid=ids[i] if i<len(ids) else '__missing_%s_%s_%s'%(req.get('room_id'),n,i)
            expected=dict(entity_id=eid,room_id=req.get('room_id'),category=req.get('category'),
                          role=req.get('category'),furnishing_function=req.get('function'),_missing=True)
            saved=actual.get(eid)
            if saved and _roomid(saved)==_roomid(req):
                expected.update(saved); expected.pop('_missing',None)
            for key,value in bindings.get(eid,{}).items():
                if key=='front_target_entity_id':
                    # Requested association is useful for detecting a missing
                    # group member, but is not saved relationship evidence.
                    expected['_planned_front_target_entity_id']=value
                    if expected.get('_missing'):expected.setdefault(key,value)
                else:expected.setdefault(key,value)
            entities[eid]=expected;slots.append((expected,req.get('function')))
    for n,gap in enumerate(planned.get('coverage_gaps',[])):
        for i in range(gap.get('missing_count',1)):
            slots.append((dict(entity_id='__gap_%s_%s'%(n,i),room_id=gap.get('room_id'),_missing=True),gap.get('function')))
    es=list(entities.values())
    def add(e,metric,value=None,loss=None,status=None,ids=None,**extra):
        row=dict(room_id=e.get('room_id'),metric=metric,value=value,loss=loss,
                 status=status or ('measured' if value is not None else 'not_verified'),
                 entity_ids=ids or [e.get('entity_id')],evidence_kind='saved_static_envelope_proxy',
                 scope='soft_design_preference_not_native_or_dynamic_acceptance')
        row.update(extra); measurements.append(row); return row
    for e,function in slots:
        add(e,'functional_use_evidence',function=function,evidence_kind='physical_function_not_verified',
            reason='requested_entity_absent' if e.get('_missing') else 'inventory_presence_does_not_verify_function')
    rooms={_roomid(r):r for r in manifest.get('floor_plan',{}).get('rooms',[])}
    def obstacles(e):
        room=rooms.get(_roomid(e)); polys=[]
        if not room:return None
        try:
            x0,y0,x1,y1=room['bounds_m']; inset=manifest.get('floor_plan',{}).get('wall_thickness_m',.2)/2
            if not all(math.isfinite(v) for v in [x0,y0,x1,y1,inset]) or min(x1-x0,y1-y0)<=2*inset:return None
            inner=box(x0+inset,y0+inset,x1-inset,y1-inset)
            # Room rectangle is a labelled conservative boundary proxy. Portals
            # and exact shell surfaces belong to the separate circulation audit.
            polys.append(inner.buffer(cfg['probe_depth_m']+1).difference(inner))
        except (KeyError,TypeError,ValueError):return None
        for other in es:
            if other['entity_id']==e['entity_id'] or _roomid(other)!=_roomid(e) or other.get('_missing'):continue
            if _role(other) in {'rug','carpet','plant','lamp','table_lamp','ceiling_light'} or other.get('role') in {'rug','carpet','plant','lamp'}:continue
            if any(other.get(k)==e['entity_id'] for k in ('support_entity_id','supported_by_entity_id','supported_by')):continue
            poly=_poly(other)
            if poly is None:return None
            polys.append(poly)
        return polys
    chairs=[e for e in es if _role(e) in {'chair','dining_chair','desk_chair'}]
    for e in es:
        role=_role(e); p=_poly(e); f=_front(e)
        if role in {'dining_table','desk','work_table'}:
            seats=[c for c in chairs if c.get('front_target_entity_id')==e['entity_id'] and _roomid(c)==_roomid(e)]
            if role=='dining_table':
                seating_function='outdoor_seating' if e.get('furnishing_function')=='outdoor_surface' else 'dining_seating'
                room_chairs=[c for c in chairs if _roomid(c)==_roomid(e)]
                missing_seats=any(c.get('_missing') and c.get('furnishing_function')==seating_function for c in room_chairs)
                targets={o['entity_id'] for o in es if _roomid(o)==_roomid(e) and _role(o) in {'dining_table','desk','work_table'}}
                group_targets={o['entity_id'] for o in es if _roomid(o)==_roomid(e) and _role(o)=='dining_table'
                               and (o.get('furnishing_function')=='outdoor_surface')==(seating_function=='outdoor_seating')}
                unresolved=[]
                for chair in room_chairs:
                    observed=chair.get('front_target_entity_id')
                    requested=chair.get('_planned_front_target_entity_id')
                    if ((requested==e['entity_id'] and observed!=requested) or
                        (observed==e['entity_id'] and requested not in (None,observed)) or
                        (chair.get('furnishing_function')==seating_function and observed not in group_targets) or
                        (observed not in targets and chair.get('furnishing_function') in (None,seating_function))):
                        unresolved.append(chair['entity_id'])
                if p is None or f is None or not seats or missing_seats or unresolved or any(_poly(c) is None for c in seats):
                    add(e,'seating_distribution',unresolved_binding_entity_ids=unresolved,
                        reason='incomplete_or_conflicting_seating_bindings' if unresolved else 'group_geometry_or_members_unverified')
                else:
                    left=(-f[1],f[0]); center=p.centroid; counts=dict(front=0,back=0,left=0,right=0)
                    for c in seats:
                        q=_poly(c).centroid; dx=q.x-center.x;dy=q.y-center.y
                        u=dx*f[0]+dy*f[1];v=dx*left[0]+dy*left[1]
                        fu=_span(p,f);lv=_span(p,left)
                        if abs(u)/(fu[1]-fu[0])>=abs(v)/(lv[1]-lv[0]):side='front' if u>=0 else 'back'
                        else:side='left' if v>=0 else 'right'
                        counts[side]+=1
                    # Four chairs: 1/1/1/1 or 2/2/0/0 are both balanced. Two
                    # chairs may share adjacent sides; symmetry is not mandatory.
                    imbalance=(abs(counts['front']-counts['back'])+abs(counts['left']-counts['right']))/len(seats)
                    penalty=imbalance if len(seats)>=4 else 0.
                    add(e,'seating_distribution',dict(side_counts=counts,seat_count=len(seats)),penalty,
                        ids=[e['entity_id']]+[c['entity_id'] for c in seats])
        if e in chairs:
            obs=obstacles(e)
            value=free_depth(p,f,obs,cfg['probe_depth_m'],direction='back') if p is not None and f and obs is not None else None
            add(e,'chair_rear_clearance',value,_shortfall(value,cfg['chair_rear_target_m']) if value is not None else None,
                probe_limit_m=cfg['probe_depth_m'],boundary_proxy='inner_room_rectangle')
            add(e,'chair_side_entry',status='not_checked',reason='lateral_seated_entry_path_evaluator_not_implemented')
        if role=='toilet':
            obs=obstacles(e)
            for direction in ('left','right'):
                value=free_depth(p,f,obs,cfg['probe_depth_m'],direction=direction) if p is not None and f and obs is not None else None
                add(e,'toilet_'+direction+'_clearance',value,_shortfall(value,cfg['toilet_side_target_m']) if value is not None else None,
                    probe_limit_m=cfg['probe_depth_m'],boundary_proxy='inner_room_rectangle')
        if role=='desk':
            depth=None
            if p is not None and f:
                a,b=_span(p,f);depth=b-a
            add(e,'desk_depth',depth,_shortfall(depth,cfg['desk_min_depth_m']) if depth is not None else None,
                reason='envelope_depth_not_effective_desktop_area')
            height=e['dimensions_m'][2] if p is not None else None
            penalty=(min(1.,max(cfg['desk_min_height_m']-height,height-cfg['desk_max_height_m'],0.)/cfg['desk_height_penalty_span_m'])
                     if height is not None else None)
            add(e,'desk_height',height,penalty,reason='asset_envelope_height_not_verified_working_surface')
            semantic=desk_source_semantics(e)
            add(e,'desk_source_semantics',semantic if semantic!='unknown' else None,
                1. if semantic=='source_use_conflict' else 0. if semantic=='source_desk_semantics' else None,
                evidence_kind='source_taxonomy_not_physical_use_certificate')
            for metric in ('desk_knee_space','desk_seat_fit','desk_effective_surface'):
                add(e,metric,evidence_kind='component_or_ergonomic_evidence_unavailable')
        if role in {'sink','kitchen_sink','bathroom_sink','bath_sink'}:
            add(e,'faucet_component_evidence',confirmed_missing=False,
                evidence_kind='component_mesh_inspection_not_verified',reason='no_bound_component_inspection_contract')
        if role in {'refrigerator','oven','stove','cooktop','shower'}:
            add(e,'appliance_operation',evidence_kind='dynamic_operation_not_verified',
                reason='static_pose_and_front_clearance_do_not_verify_door_motion')
        if role=='bed' or e.get('furnishing_function')=='bedside_surface':
            add(e,'bedside_route',status='not_checked',reason='see_separate_circulation_diagnostics')
        if role=='kitchen_counter':
            # Continuous lengths along a saved counter front's perpendicular
            # axis, clipped to the counter. These are nominal envelope segments.
            sinks=[o for o in es if _roomid(o)==_roomid(e) and _role(o) in {'sink','kitchen_sink'}]
            stoves=[o for o in es if _roomid(o)==_roomid(e) and _role(o) in {'stove','oven','cooktop'}]
            peers=[o for o in es if _roomid(o)==_roomid(e) and not o.get('_missing')]
            valid=p is not None and f and all(_poly(o) is not None for o in peers+sinks+stoves)
            if not valid or not sinks or not stoves:
                add(e,'worktop_continuous_prep');add(e,'worktop_sink_stove_prep');continue
            axis=(-f[1],f[0]);base=_span(p,axis);occupied=[]
            for o in es:
                if _roomid(o)!=_roomid(e) or o['entity_id']==e['entity_id'] or o.get('_missing'):continue
                q=_poly(o)
                if q is not None and q.intersection(p).area>1e-8:occupied.append(_span(q,axis))
            segments=_subtract(base,occupied)
            longest=max((b-a for a,b in segments),default=0.)
            gaps=[]
            for sink in sinks:
                for stove in stoves:
                    # Different worktop rows cannot establish a straight sequence.
                    if _poly(sink).distance(p)>cfg['kitchen_run_gap_m'] or _poly(stove).distance(p)>cfg['kitchen_run_gap_m']:continue
                    s=_span(_poly(sink),axis);t=_span(_poly(stove),axis)
                    lo,hi=(s[1],t[0]) if s[0]<=t[0] else (t[1],s[0])
                    gaps.append(max((max(0.,min(b,hi)-max(a,lo)) for a,b in segments),default=0.))
            add(e,'worktop_continuous_prep',longest,_shortfall(longest,cfg['kitchen_prep_target_m']),segments_m=segments,
                reason='nominal_counter_envelope_not_verified_effective_worktop')
            gap=max(gaps) if gaps else None
            add(e,'worktop_sink_stove_prep',gap,_shortfall(gap,cfg['kitchen_prep_target_m']) if gap is not None else None,
                reason='longest_continuous_nominal_segment_between_same_run_sink_and_stove')
    statuses=Counter(r['status'] for r in measurements)
    expected=sum(r['status']!='not_applicable' for r in measurements)
    scored=[r['loss'] for r in measurements if r['status']=='measured' and r['loss'] is not None]
    return dict(schema=SCHEMA,score=100*(1-sum(scored)/len(scored)) if scored else None,
        score_scope='measured_soft_group_proxies_only; unknowns_excluded_from_score_but_included_in_coverage',
        coverage=dict(expected=expected,measured=statuses['measured'],not_verified=statuses['not_verified'],
            not_checked=statuses['not_checked'],not_applicable=statuses['not_applicable'],
            ratio=statuses['measured']/expected if expected else None,scored=len(scored)),
        measurements=measurements,policy=cfg,policy_basis='configurable_design_assumptions_not_standards',
        functional_use_verified=False,native_acceptance_changed=False)
