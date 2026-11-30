"""Missing-function residential furnishing requirements, before native_request.

This dependency-free program adds asset requirements, not measured placements.
Existing entities/tasks/profiles remain verbatim. Native asset/installation and
saved-layout gates must still resolve every inventory row; counts are not proof.
"""
from __future__ import annotations

import copy
import math


REVISION = 'rhg.full-furnishing-program.v1'

# function, public category, quantity, native role, procedural semantic
BEDROOM = (
    ('sleeping','bed',1,'bed','bed'),
    ('clothing_storage','wardrobe',1,'wardrobe','wardrobe'),
    ('bedside_surface','nightstand',1,'side_table','fallback_asset_pool_side_table'),
    ('bedside_lighting','lamp',1,'lamp','bedside_lamp'),
    ('work_surface','desk',1,'desk','desk'),
    ('desk_seating','dining_chair',1,'dining_chair','dining_chair'),
)
LIVING = (
    ('main_seating','sofa',1,'sofa','sofa'),
    ('task_surface','coffee_table',1,'coffee_table','coffee_table'),
    ('media_storage','media_console',1,'cabinet','media_console'),
    ('media_display','television',1,'television','television'),
    ('ambient_lighting','lamp',1,'lamp','fallback_asset_pool_lamp'),
    ('additional_seating','armchair',1,'armchair','armchair'),
    ('occasional_surface','side_table',1,'side_table','fallback_asset_pool_side_table'),
    ('reading_storage','bookcase',1,'cabinet','bookcase'),
    ('greenery','plant',1,'plant','plant'),
    ('floor_softening','rug',1,'rug','rug'),
)
KITCHEN = (
    ('worktop','kitchen_counter',1,'cabinet','kitchen_counter'),
    ('overhead_storage','upper_cabinet',1,'cabinet','upper_cabinet'),
    ('washing','sink',1,'sink','kitchen_sink'),
    ('cold_storage','refrigerator',1,'refrigerator','refrigerator'),
    ('cooking','stove',1,'oven','cooktop'),
    ('extraction','range_hood',1,'range_hood','range_hood'),
)
DINING = (('dining_surface','dining_table',1,'dining_table','dining_table'),
          ('dining_seating','dining_chair',4,'dining_chair','dining_chair'))
BATHROOM = (
    ('sanitation','toilet',1,'toilet','toilet'),
    ('handwashing','sink',1,'sink','bath_sink'),
    ('bathing','shower',1,'shower','shower_stall'),
    ('wash_storage','vanity',1,'cabinet','vanity'),
    ('grooming_mirror','mirror',1,'mirror','mirror'),
    ('utility_storage','cabinet',1,'cabinet','cabinet'),
)
BALCONY = (('outdoor_surface','dining_table',1,'dining_table','dining_table'),
           ('outdoor_seating','dining_chair',2,'dining_chair','dining_chair'),
           ('outdoor_greenery','plant',1,'plant','plant'))
WALL_INSTALLED = {'upper_cabinet','range_hood','mirror'}
OPTIONAL_SPACE = {
    'work_surface':(12.,3.), 'desk_seating':(12.,3.),
    'additional_seating':(18.,3.5), 'occasional_surface':(18.,3.5),
    'reading_storage':(18.,3.5), 'greenery':(18.,3.5), 'floor_softening':(18.,3.5),
    'outdoor_surface':(5.,1.8), 'outdoor_seating':(5.,1.8), 'outdoor_greenery':(5.,1.8),
}


def _room_kind(room):
    kind=room.get('room_type','')
    if kind in {'bedroom','master_bedroom','guest_bedroom'} or room['room_id'].startswith('bedroom_'):
        return 'bedroom'
    return {'living':'living_room','bath':'bathroom'}.get(kind,kind)


def _room_area(room):
    bounds=room.get('bounds_m')
    if isinstance(bounds,(list,tuple)) and len(bounds)==4:
        if not all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in bounds):
            return None
        width,depth=bounds[2]-bounds[0],bounds[3]-bounds[1]
    else:
        dims=room.get('dimensions_m')
        if not isinstance(dims,(list,tuple)) or len(dims)<2:return None
        width,depth=dims[:2]
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v<=0 for v in (width,depth)):
        return None
    return width*depth,min(width,depth)


def _validate(spec):
    if not isinstance(spec,dict) or not isinstance(spec.get('rooms'),list) or not spec['rooms']:
        raise ValueError('configured spec requires rooms')
    rooms=[r.get('room_id') for r in spec['rooms']]
    if any(not isinstance(r,str) or not r for r in rooms) or len(rooms)!=len(set(rooms)):
        raise ValueError('missing or duplicate room_id')
    entities=spec.get('entities',[])
    if not isinstance(entities,list):raise ValueError('entities must be a list')
    ids=[e.get('entity_id') for e in entities]
    if any(not isinstance(e,str) or not e for e in ids) or len(ids)!=len(set(ids)):
        raise ValueError('missing or duplicate entity_id')
    for entity in entities:
        if entity.get('room_id') not in rooms:raise ValueError('entity references unknown room')
        for key in ('support_entity_id','supported_by_entity_id'):
            if entity.get(key) is not None and entity[key] not in ids:
                raise ValueError('entity references unknown support')


def enrich_furnishing(spec, residential_profile=None):
    """Return a deep copy with quantity/function requirements and public entities.

    Optional constraints.furnishing.native_capabilities maps native semantic key
    to {candidate_count, evidence_sha256?}; an explicit zero blocks new requests
    but leaves their unmet inventory. Positive counts are hints, never admission.
    No new rooms, assets, dimensions, positions, reach values or approvals.
    """
    profile=None
    if residential_profile is not None:
        from residential_profile import load_profile
        profile=load_profile(residential_profile)
    adaptive=bool(profile and (profile.get('group_layout') or {}).get('enabled',True)
                  and (profile.get('group_layout') or {}).get('adaptive_relations'))
    _validate(spec)
    from children_room_policy import apply_children_room_policy
    result=apply_children_room_policy(spec)
    entities=result.setdefault('entities',[])
    constraints=result.setdefault('constraints',{})
    furnishing=constraints.setdefault('furnishing',{})
    previous=furnishing.get('quantity_program')
    if previous and previous.get('schema')!=REVISION:
        raise ValueError('unsupported existing furnishing quantity program')
    rows=[]
    assigned_uses=set()
    ids={e['entity_id'] for e in entities}
    capabilities=furnishing.get('native_capabilities',{})
    dining_rooms=[r for r in result['rooms'] if _room_kind(r)=='dining_room']
    kitchens=[r for r in result['rooms'] if _room_kind(r)=='kitchen']
    dining_room=dining_rooms[0]['room_id'] if dining_rooms else (kitchens[0]['room_id'] if kitchens else None)
    dining_options={r['room_id'] for r in dining_rooms+kitchens}
    prior_tables=[e for e in entities if e.get('category')=='dining_table' and e['room_id'] in dining_options]
    if prior_tables:dining_room=prior_tables[0]['room_id']

    def request(room,rule):
        function,category,target,role,procedural=rule
        rid=room['room_id']
        matching=[e for e in entities if e['room_id']==rid and e.get('category')==category]
        # Different seat functions share the native chair category, but only
        # their room-local functional rows count for this program slot.
        matching=[e for e in matching if e.get('furnishing_function',function)==function
                  and e['entity_id'] not in assigned_uses]
        selected=matching[:target]
        gate=capabilities.get(procedural,capabilities.get(category,{}))
        screen=(profile["screens"] if profile else OPTIONAL_SPACE).get(function)
        if profile and _room_kind(room)=="study":
            screen=(profile["adaptations"]["study_storage"]["area"],profile["adaptations"]["study_storage"]["short"]) if function=="reading_storage" else None
        measured_room=_room_area(room)
        adaptive_fit=adaptive and (( _room_kind(room)=='bedroom' and function in ('work_surface','desk_seating'))
                     or (_room_kind(room)=='living_room' and function in ('reading_storage','additional_seating','occasional_surface')))
        reason=None
        if isinstance(gate,dict) and gate.get('candidate_count')==0:
            reason='blocked_native_candidate_domain'
        elif screen and measured_room is None:
            reason='requires_room_dimensions'
        elif screen and not adaptive_fit and (measured_room[0]<screen[0] or measured_room[1]<screen[1]):
            reason='blocked_room_size_screen'
        while len(selected)<target and reason is None:
            if profile and _room_kind(room)=='bedroom' and function in ('bedside_surface','bedside_lighting') and measured_room is None and len(selected)>=profile['adaptations']['roomy_bedroom']['base_count']:
                reason='requires_room_dimensions'
                break
            index=1
            while f'{rid}__{function}__{index:02d}' in ids:index+=1
            eid=f'{rid}__{function}__{index:02d}'
            entity=dict(entity_id=eid,room_id=rid,category=category,role=role,
                        procedural_kind=procedural,furnishing_function=function,
                        furnishing_program=REVISION,
                        requirements={'native_asset_required':True,'saved_layout_required':True,
                                      'best_effort_furnishing':True})
            if category in WALL_INSTALLED:
                entity['furnishing_installation']=dict(status='requires_native_installation_evidence',
                    kind='source_qualified_installation',physical_qualified=False)
            if category=='vanity':
                entity['requirements']['washroom_storage_subtype_required']=True
            if category=='rug':
                entity['requirements']['measured_floor_cover_support_required']=True
            entities.append(entity);selected.append(entity);ids.add(eid)
        row=dict(room_id=rid,function=function,category=category,native_role=role,
                 native_semantic=procedural,required_count=target,target_count=target,
                 fulfillment_policy='best_effort_automatic_targets_explicit_entities_protected',entity_ids=[e['entity_id'] for e in selected],
                 requested_count=len(selected),missing_count=max(0,target-len(selected)),
                 status=reason if reason and (len(selected)<target or reason=='blocked_native_candidate_domain')
                        else 'requires_native_asset_and_layout',
                 native_asset_status='unverified',layout_status='unverified',
                 support_conflicts=[],functional_bindings=[])
        if gate:row['native_capability_evidence']=copy.deepcopy(gate)
        if screen:
            row['room_size_screen']=dict(min_area_m2=screen[0],min_short_side_m=screen[1],
                observed_area_m2=measured_room[0] if measured_room else None,
                status='deferred_to_measured_group_fit' if adaptive_fit else 'not_a_fit_or_clearance_certificate')
        assigned_uses.update(row['entity_ids'])
        rows.append(row)
        return selected,row

    for room in result['rooms']:
        kind=_room_kind(room)
        rules={'bedroom':BEDROOM,'living_room':LIVING,'kitchen':KITCHEN,
               'bathroom':BATHROOM,'balcony':BALCONY}.get(kind,())
        if profile:
            # Dining is applied below once, to the selected dining room.
            rules=() if kind=='dining_room' else profile['room_rules'].get(kind,())
            adjusted=[]
            size=_room_area(room)
            study=any(_room_kind(r)=='study' for r in result['rooms'])
            for rule in rules:
                function,category,target,role,semantic=rule
                if kind=='bedroom' and function in ('bedside_surface','bedside_lighting'):
                    adapt=profile["adaptations"]["roomy_bedroom"]
                    target=adapt["roomy_count"] if adaptive or size is None or (size[0]>=adapt["area"] and size[1]>=adapt["short"]) else adapt["base_count"]
                if not adaptive and kind=='bedroom' and study and function in ('work_surface','desk_seating'):target=0
                adjusted.append((function,category,target,role,semantic))
            rules=adjusted
        for rule in rules:request(room,rule)
        if room['room_id']==dining_room:
            dining_rules=profile['room_rules']['dining_room'] if profile else DINING
            for rule in dining_rules:
                if profile and rule[0]=='dining_seating':
                    size=_room_area(room)
                    rule=list(rule)
                    adapt=profile['adaptations']['dining']
                    rule[2]=adapt['compact'] if size is None or size[0]<adapt['area'] or size[1]<adapt['short'] else adapt['regular']
                request(room,rule)

    by_id={e['entity_id']:e for e in entities}
    by_function={(r['room_id'],r['function']):r for r in rows}

    def group(rid,function):
        row=by_function.get((rid,function))
        return ([by_id[eid] for eid in row['entity_ids']] if row else []),row

    def bind(rid,child_function,parent_function,*,surface):
        children,row=group(rid,child_function);parents,_=group(rid,parent_function)
        if not row:return
        parent_ids={e['entity_id'] for e in parents}
        occupied={e.get('support_entity_id') or e.get('supported_by_entity_id') for e in children
                  if e.get('furnishing_program')!=REVISION} if surface else set()
        available=[p for p in parents if p['entity_id'] not in occupied]
        assigned=set()
        for index,child in enumerate(children):
            if not parents:
                row['status']='requires_support_parent';row['support_conflicts'].append(child['entity_id']);continue
            declared=child.get('support_entity_id') or child.get('supported_by_entity_id')
            parent=(by_id[declared] if surface and declared in parent_ids
                    and not (child_function=='bedside_lighting' and declared in assigned)
                    else available.pop(0) if surface and available else parents[min(index,len(parents)-1)])
            assigned.add(parent['entity_id'])
            binding=dict(entity_id=child['entity_id'])
            binding['support_entity_id' if surface else 'front_target_entity_id']=parent['entity_id']
            if surface:binding['support_relation']='on_top'
            row['functional_bindings'].append(binding)
            # Original rows are immutable. Missing/conflicting caller support
            # remains explicitly unresolved rather than silently repaired.
            if child.get('furnishing_program')!=REVISION:
                if surface and declared!=parent['entity_id']:
                    row['support_conflicts'].append(child['entity_id'])
                    row['status']='requires_explicit_support_resolution'
                continue
            if surface:
                child.update(support_entity_id=parent['entity_id'],support_relation='on_top')
            else:
                from furnishing_fulfillment import set_automatic_front_target
                set_automatic_front_target(child,parent['entity_id'])
        row['support_conflicts']=sorted(set(row['support_conflicts']))

    for room in result['rooms']:
        rid=room['room_id'];kind=_room_kind(room)
        if kind=='bedroom':
            bind(rid,'bedside_lighting','bedside_surface',surface=True)
            bind(rid,'desk_seating','work_surface',surface=False)
        elif kind=='study':bind(rid,'desk_seating','work_surface',surface=False)
        elif kind=='living_room':bind(rid,'media_display','media_storage',surface=True)
        elif kind=='balcony':bind(rid,'outdoor_seating','outdoor_surface',surface=False)
        if rid==dining_room:bind(rid,'dining_seating','dining_surface',surface=False)
        if kind=='kitchen':
            worktops,_=group(rid,'worktop')
            for function in ('washing','cooking'):
                children,row=group(rid,function)
                for child in children:
                    if child.get('furnishing_program')!=REVISION:continue
                    if not worktops:
                        row['status']='requires_support_parent'
                        row['support_conflicts'].append(child['entity_id'])
                        continue
                    # Match configure_scene's sink/stove parent declaration.
                    # native_request selects inset_sink/cooktop semantics; the
                    # source-native installation still needs its real contract.
                    child['support_entity_id']=worktops[0]['entity_id']
        # A kitchen parent is an installation request, not qualification.
        # Do not invent on_top relationships for a sink/vanity or an extractor.
        for function in ('washing','handwashing','cooking'):
            children,row=group(rid,function)
            if row:row['installation_status']='requires_native_installation_contract'
        for function,target in (('extraction','cooking'),('overhead_storage','worktop'),
                                ('grooming_mirror','wash_storage')):
            _,row=group(rid,function);parents,_=group(rid,target)
            if row:
                row['installation_status']='requires_native_installation_contract'
                row['installation_target_entity_ids']=[e['entity_id'] for e in parents]
        _,vanity=group(rid,'wash_storage')
        if vanity:
            vanity['subtype_status']='requires_washroom_storage_semantics_not_dressing_desk_alias'
            vanity['basin_installation_qualified']=False

    claimed={eid for r in rows for eid in r['entity_ids']}
    additional=[e['entity_id'] for e in entities if e['entity_id'] not in claimed]
    # Over-target original furniture and task objects count as retained extras.
    target_count=sum(r['required_count'] for r in rows)+len(additional)
    coverage_gaps=[dict(function=function, status='not_requested_no_verified_native_role_or_pool',
                        missing_count=1) for function in ('curtains','laundry')]
    missing_functions=sum(r['missing_count']>0 for r in rows)+len(coverage_gaps)
    furnishing['quantity_program']=dict(schema=REVISION,resident_count=4,
        requirements=rows,target_entity_count=target_count,requested_entity_count=len(entities),
        functional_bindings=[copy.deepcopy(b) for row in rows for b in row['functional_bindings']],
        retained_extra_entity_ids=additional,
        unresolved_requirements=[dict(room_id=r['room_id'],function=r['function'],
            status=r['status'],missing_count=r['missing_count']) for r in rows],
        coverage_gaps=coverage_gaps,
        function_coverage=dict(required_function_count=len(rows)+len(coverage_gaps),
            requested_function_count=sum(r['missing_count']==0 for r in rows),
            missing_function_count=missing_functions,
            fulfilled_function_count=0,
            pending_verification_function_count=sum(r['missing_count']==0 for r in rows),
            measurement='room_function_inventory_not_native_or_layout_acceptance',
            native_assets_qualified=False,layout_qualified=False),
        native_assets_qualified=False,layout_qualified=False,whole_house_acceptance=False,
        integration='v27_quantity_program_before_native_request; preserve_function_targets_and_installation_gates')
    if profile:
        furnishing['quantity_program']['residential_profile']=dict(name=profile['name'],config_sha256=profile['config_sha256'])
    return result
