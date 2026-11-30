"""Soft size ordering of bound prepared records; independent saved-size audit.

No imports from nativeengine, discovery, geometry edits, or asset rescaling.
All dimensional defaults below are configurable design assumptions, not standards.
"""
from __future__ import annotations

import copy
import hashlib
import math


SCHEMA = 'rhg.furnishing-suitability.v1'
LAMP_SUBTYPES = {'floor_lamp': 'floor_lamp', 'table_lamp': 'table_lamp',
    'bedside_lamp': 'table_lamp', 'desk_lamp': 'table_lamp',
    'ceiling_light': 'ceiling_light', 'ceiling_lamp': 'ceiling_light',
    'pendant_light': 'ceiling_light', 'pendant_lamp': 'ceiling_light',
    'hanging_lamp': 'ceiling_light', 'chandelier': 'ceiling_light',
    'wall_lamp': 'wall_lamp', 'wall_light': 'wall_lamp', 'wall_sconce': 'wall_lamp',
    'sconce': 'wall_lamp', 'conflicting_lamp_subtypes': 'conflicting_lamp_subtypes'}
ROOM_ALIASES = {'master': 'bedroom_1', 'guest': 'bedroom_2', 'bath': 'bathroom'}
DEFAULT_POLICY = dict(
    master_bed_target_width_m=1.8, master_bed_min_width_m=1.2,
    adult_bed_target_width_m=1.5, adult_bed_min_width_m=1.2,
    storage_target_width_m=1.8, storage_min_width_m=1.2,
    room_edge_reserve_m=.6, default_seating_zone_dimensions_m=[4.2, 3.6],
    sofa_target_zone_width_ratio=.65, sofa_min_zone_width_ratio=.55,
    sofa_max_zone_width_ratio=.85,
    coffee_table_target_sofa_ratio=.55, coffee_table_min_sofa_ratio=.4,
    coffee_table_max_sofa_ratio=.7,
    dining_table_target_room_long_ratio=.40, dining_table_min_room_long_ratio=.25,
    dining_table_max_room_long_ratio=.55,
    wardrobe_target_room_long_ratio=.40, wardrobe_max_room_long_ratio=.50,
    kitchen_counter_target_width_m=1.6, kitchen_counter_min_width_m=1.0, kitchen_counter_edge_reserve_m=.8,
    table_lamp_height_range_m=[.2, .75], floor_lamp_height_range_m=[1.1, 1.9],
    adult_seat_width_m=.6, sofa_arm_allowance_m=.4, required_living_seats=4,
    desk_min_depth_m=.50, desk_target_depth_m=.60, desk_min_height_m=.68, desk_max_height_m=.78,
    desk_semantic_conflict_cost=50.,
    top_cost_tolerance=.05, dimension_tolerance_m=.01,
    dimension_relative_tolerance=.01, position_tolerance_m=.01,
)


def _numbers(values, count, *, positive=True):
    return (isinstance(values, (list, tuple)) and len(values) == count
            and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                    and math.isfinite(x) and (x > 0 or not positive) for x in values))


def _dimensions(record):
    # An invalid authoritative field must not fall through to a plausible proxy.
    dims = record.get('source_dimensions_m', record.get('dimensions_m'))
    return list(dims) if _numbers(dims, 3) else None


def _bounds(row):
    value = row.get('bounds_xy_m', row.get('bounds_m'))
    if _numbers(value, 4, positive=False) and value[2] > value[0] and value[3] > value[1]:
        return list(value)
    return None


def _room_dimensions(room):
    bounds = _bounds(room)
    dims = room.get('dimensions_m')
    if bounds:
        return [bounds[2]-bounds[0], bounds[3]-bounds[1],
                dims[2] if _numbers(dims, 3) else 3.]
    return list(dims) if _numbers(dims, 3) else None


def _policy(spec, request):
    policy = copy.deepcopy(DEFAULT_POLICY)
    zones, entities, explicit_keys = {}, {}, set()
    for doc in (spec, request):
        config = doc.get('constraints', {}).get('furnishing', {}).get('suitability', {})
        for key, value in config.items():
            if key in DEFAULT_POLICY:
                policy[key] = copy.deepcopy(value)
                explicit_keys.add(key)
        zones.update(copy.deepcopy(config.get('zones', {})))
        entities.update(copy.deepcopy(config.get('entities', {})))
    for key, default in DEFAULT_POLICY.items():
        value = policy[key]
        if isinstance(default, list):
            if not _numbers(value, 2) or (key.endswith('range_m') and value[0] > value[1]):
                raise ValueError('Invalid suitability policy: ' + key)
        elif (not isinstance(value, (int, float)) or isinstance(value, bool)
              or not math.isfinite(value) or value < 0 or (default > 0 and value == 0)):
            raise ValueError('Invalid suitability policy: ' + key)
    if not policy['sofa_min_zone_width_ratio'] <= policy['sofa_target_zone_width_ratio'] <= policy['sofa_max_zone_width_ratio']:
        raise ValueError('Sofa policy ratios must be ordered')
    soft = request.get('search', {}).get('residential_soft_layout') or {}
    policy['adaptive_wardrobe_preference'] = bool(soft.get('enabled', True) and soft.get('adaptive_relations'))
    policy['residential_desk_preference'] = any(bool(doc.get('constraints', {}).get('furnishing', {}).get('quantity_program', {}).get('residential_profile')) for doc in (spec, request))
    if policy['desk_min_height_m'] > policy['desk_max_height_m'] or policy['desk_min_depth_m'] > policy['desk_target_depth_m']:
        raise ValueError('Desk policy bounds must be ordered')
    policy.update(zones=zones, entities=entities, explicit_policy_keys=sorted(explicit_keys))
    return policy


def _entities(spec, request):
    public = {e['entity_id']: e for e in spec.get('entities', [])}
    return [dict(public.get(e['entity_id'], {}), **e) for e in request.get('entities', [])]


def _room(entity, spec):
    rooms = {r['room_id']: r for r in spec.get('rooms', [])}
    rid = entity.get('room_id')
    if rid in rooms:
        return rooms[rid]
    public = ROOM_ALIASES.get(rid, rid)
    return rooms.get(public, rooms.get(next((k for k, v in ROOM_ALIASES.items() if v == rid), rid), {}))


def _zone(entity, room, request, policy):
    rid = room.get('room_id', ROOM_ALIASES.get(entity.get('room_id'), entity.get('room_id')))
    for declared in request.get('furnishing_zones', []):
        if (ROOM_ALIASES.get(declared.get('room_id'), declared.get('room_id')) == ROOM_ALIASES.get(rid, rid)
                and entity['entity_id'] in declared.get('entity_ids', [])):
            zone = copy.deepcopy(declared)
            bounds = _bounds(zone)
            zone['dimensions_m'] = [bounds[2]-bounds[0], bounds[3]-bounds[1]] if bounds else None
            zone['assumption'] = 'caller_declared_functional_zone'
            return zone
    config = policy['zones'].get(rid, policy['zones'].get(entity.get('room_id')))
    if config:
        zone = copy.deepcopy(config)
        bounds = _bounds(zone)
        if bounds:
            zone['dimensions_m'] = [bounds[2]-bounds[0], bounds[3]-bounds[1]]
        zone.update(zone_id=zone.get('zone_id', str(rid)+'_seating'), room_id=rid,
                    assumption='caller_configured_functional_zone')
        return zone
    dims = _room_dimensions(room)
    seating = entity.get('category') in {'sofa', 'coffee_table', 'armchair'}
    size = ([min(dims[i], policy['default_seating_zone_dimensions_m'][i]) for i in range(2)]
            if dims and seating else dims[:2] if dims else None)
    return dict(zone_id=str(rid)+('_seating' if seating else '_room'), room_id=rid,
                dimensions_m=size, assumption='default_local_seating_extent_no_position' if seating else 'room_extent',
                bounds_xy_m=None)


def _width(entity, dims):
    # Prepared/native readbacks are canonical x(width), y(depth), z(height).
    return dims[0] if entity.get('category', entity.get('role')) == 'bed' else max(dims[:2])


def lamp_subtype(record):
    """Read explicit source taxonomy only; dimensions and prose cannot type a lamp."""
    aliases = LAMP_SUBTYPES
    fields = [record.get(k) for k in ('subtype', 'lamp_subtype', 'category',
              'normalized_category', 'binding_semantic_key', 'role', 'canonical_role', 'primary_role')]
    semantic = record.get('semantic')
    if isinstance(semantic, dict):
        fields.append(semantic.get('fine_type'))
    known = {aliases[value.strip().lower().replace('-', '_').replace(' ', '_')]
             for value in fields if isinstance(value, str)
             and value.strip().lower().replace('-', '_').replace(' ', '_') in aliases}
    if len(known) > 1:
        return 'conflicting_lamp_subtypes'
    return next(iter(known), None)


def required_lamp_subtype(entity):
    category = entity.get('category', entity.get('role'))
    if category in LAMP_SUBTYPES:
        return LAMP_SUBTYPES[category]
    if category != 'lamp':
        return None
    if entity.get('procedural_kind') in LAMP_SUBTYPES:
        return LAMP_SUBTYPES[entity['procedural_kind']]
    table = (entity.get('furnishing_function') == 'bedside_lighting'
             or entity.get('supported_by_entity_id') or entity.get('support_entity_id')
             or entity.get('procedural_kind') in {'bedside_lamp', 'table_lamp', 'desk_lamp'})
    return 'table_lamp' if table else 'floor_lamp'


def lamp_function_rejection(entity, record):
    expected, observed = required_lamp_subtype(entity), lamp_subtype(record)
    if expected and observed and expected != observed:
        return 'lamp_subtype_unsuitable_for_function'
    return None


def desk_source_semantics(record):
    """Source taxonomy only. A projected catalog role/name does not certify use."""
    evidence = record.get('source_semantic_evidence') or {}
    authored = evidence.get('authored_source') or record.get('authored_source') or {}
    synset = authored.get('wordnet_synset') or record.get('wordnet_synset')
    source_category = authored.get('source_category')
    values = {str(v).lower().strip() for v in (synset, source_category) if v}
    if values & {'console_table.n.01', 'console_table', 'console table'}:
        return 'source_use_conflict'
    if values & {'desk.n.01', 'desk', 'writing_desk.n.01', 'writing_desk', 'computer_desk'}:
        return 'source_desk_semantics'
    return 'unknown'


def _requirements(entity, room, zone, policy, sofa_width=None):
    category = entity.get('category', entity.get('role'))
    dims = _room_dimensions(room)
    size = zone.get('dimensions_m')
    req = dict(policy_basis='configurable_design_assumptions_not_exact_standards')
    if category == 'bed':
        master = room.get('room_id') in {'master', 'bedroom_1'} or room.get('room_type') == 'master_bedroom'
        prefix = 'master_bed' if master else 'adult_bed'
        req.update(min_width_m=policy[prefix+'_min_width_m'], target_width_m=policy[prefix+'_target_width_m'])
        if dims:
            req['max_width_m'] = max(.01, min(dims[:2])-policy['room_edge_reserve_m'])
    elif category == 'wardrobe' and dims:
        long_side = max(dims[:2])
        req.update(min_width_m=policy['storage_min_width_m'],
                   target_width_m=max(policy['storage_min_width_m'], min(policy['storage_target_width_m'], long_side*policy['wardrobe_target_room_long_ratio'])),
                   max_width_m=max(policy['storage_min_width_m'], long_side*policy['wardrobe_max_room_long_ratio']))
        # The adaptive bedroom cabinet lies on N/S wall, so its useful run is
        # the E/W room span, not half of the room's longest dimension.
        # Defaults stay soft; explicit caller size policies retain precedence.
        explicit = set(policy.get('explicit_policy_keys', []))
        if policy.get('adaptive_wardrobe_preference'):
            if not explicit & {'storage_target_width_m', 'wardrobe_target_room_long_ratio'}:
                req['target_width_m'] = max(policy['storage_min_width_m'], min(2.8, dims[0]*.70))
            if 'wardrobe_max_room_long_ratio' not in explicit:
                req['max_width_m'] = max(policy['storage_min_width_m'], dims[0]-policy['room_edge_reserve_m'])
            req['wall_run_assumption'] = 'north_south_storage_wall_east_west_span_before_native_opening_checks'
            context=entity.get('wardrobe_wall_run_context') or {}
            cap=context.get('available_width_m')
            if isinstance(cap,(int,float)) and math.isfinite(cap) and cap>=0:
                if not explicit & {'storage_target_width_m','wardrobe_target_room_long_ratio'}:
                    req['target_width_m']=min(req['target_width_m'],cap)
                if 'wardrobe_max_room_long_ratio' not in explicit:
                    req['max_width_m']=min(req['max_width_m'],cap)
                req['wall_run_context']=copy.deepcopy(context)
    elif category in {'wardrobe', 'cabinet', 'bookcase', 'media_console'}:
        req.update(min_width_m=policy['storage_min_width_m'], target_width_m=policy['storage_target_width_m'])
        if dims:
            req['max_width_m'] = max(.01, max(dims[:2])-policy['room_edge_reserve_m'])
    elif category == 'kitchen_counter' and dims:
        req.update(min_width_m=policy['kitchen_counter_min_width_m'], target_width_m=policy['kitchen_counter_target_width_m'],
                   max_width_m=max(policy['kitchen_counter_min_width_m'], max(dims[:2])-policy['kitchen_counter_edge_reserve_m']))
    elif category == 'dining_table' and entity.get('furnishing_function') == 'outdoor_surface':
        # the balcony 'outdoor surface' is a bistro table, not a dining table
        req.update(min_width_m=OUTDOOR_TABLE_MIN_M, target_width_m=OUTDOOR_TABLE_TARGET_M, max_width_m=OUTDOOR_TABLE_MAX_M)
    elif category == 'dining_table' and dims:
        long_side = max(dims[:2])
        req.update(min_width_m=long_side*policy['dining_table_min_room_long_ratio'],
                   target_width_m=long_side*policy['dining_table_target_room_long_ratio'],
                   max_width_m=long_side*policy['dining_table_max_room_long_ratio'])
    elif category == 'sofa' and _numbers(size, 2):
        req.update(min_width_m=size[0]*policy['sofa_min_zone_width_ratio'],
                   target_width_m=size[0]*policy['sofa_target_zone_width_ratio'],
                   max_width_m=size[0]*policy['sofa_max_zone_width_ratio'])
    elif category == 'coffee_table':
        req['reference_sofa_width_m'] = sofa_width
        if sofa_width:
            req.update(min_width_m=sofa_width*policy['coffee_table_min_sofa_ratio'],
                       target_width_m=sofa_width*policy['coffee_table_target_sofa_ratio'],
                       max_width_m=sofa_width*policy['coffee_table_max_sofa_ratio'])
        else:
            req['reference_pending'] = True
    elif category == 'desk' and policy.get('residential_desk_preference'):
        req.update(min_depth_m=policy['desk_min_depth_m'], target_depth_m=policy['desk_target_depth_m'],
                   min_height_m=policy['desk_min_height_m'], max_height_m=policy['desk_max_height_m'],
                   target_height_m=(policy['desk_min_height_m']+policy['desk_max_height_m'])/2,
                   desk_semantic_conflict_cost=policy['desk_semantic_conflict_cost'])
    elif required_lamp_subtype(entity):
        subtype = required_lamp_subtype(entity)
        req['preferred_subtype'] = subtype
        if subtype in {'table_lamp', 'floor_lamp'}:
            low, high = policy[subtype+'_height_range_m']
            req.update(min_height_m=low, max_height_m=high, target_height_m=(low+high)/2)
    # Defaults rank choices; only caller-authored bounds are hard limits.
    explicit = set(policy.get('explicit_policy_keys', []))
    mapping = {}
    if category == 'bed':
        mapping = {'min_width_m': prefix+'_min_width_m', 'target_width_m': prefix+'_target_width_m',
                   'max_width_m': 'room_edge_reserve_m'}
    elif category == 'wardrobe':
        mapping = {'min_width_m': 'storage_min_width_m', 'target_width_m': 'wardrobe_target_room_long_ratio',
                   'max_width_m': 'wardrobe_max_room_long_ratio'}
    elif category in {'wardrobe', 'cabinet', 'bookcase', 'media_console'}:
        mapping = {'min_width_m': 'storage_min_width_m', 'target_width_m': 'storage_target_width_m',
                   'max_width_m': 'room_edge_reserve_m'}
    elif category == 'kitchen_counter':
        mapping = {'min_width_m': 'kitchen_counter_min_width_m', 'target_width_m': 'kitchen_counter_target_width_m',
                   'max_width_m': 'kitchen_counter_edge_reserve_m'}
    elif category == 'dining_table':
        mapping = {bound+'_width_m': 'dining_table_'+bound+'_room_long_ratio' for bound in ('min','max','target')}
    elif category == 'sofa':
        mapping = {bound+'_width_m': 'sofa_'+bound+'_zone_width_ratio' for bound in ('min','max','target')}
    elif category == 'coffee_table':
        mapping = {bound+'_width_m': 'coffee_table_'+bound+'_sofa_ratio' for bound in ('min','max','target')}
    elif required_lamp_subtype(entity) in {'table_lamp', 'floor_lamp'}:
        mapping = {bound+'_height_m': subtype+'_height_range_m' for bound in ('min','max')}
    hard = {key: req[key] for key, origin in mapping.items() if origin in explicit and key in req}
    for override in (policy['entities'].get(entity['entity_id'], {}),
                     entity.get('requirements', {}).get('suitability', {})):
        req.update(copy.deepcopy(override))
        hard.update({key: copy.deepcopy(value) for key, value in override.items()
                     if key in {'min_width_m','max_width_m','target_width_m','min_height_m','max_height_m'}})
    req['hard_requirements'] = hard
    if (category == 'coffee_table' and req.get('reference_pending')
            and explicit & {'coffee_table_min_sofa_ratio', 'coffee_table_max_sofa_ratio'}):
        req['hard_reference_pending'] = True
    return req


OUTDOOR_TABLE_MIN_M, OUTDOOR_TABLE_TARGET_M, OUTDOOR_TABLE_MAX_M = .4, .7, .9
OUTDOOR_TABLE_HARD_MAX_M = 1.0


def outdoor_table_size_rejection(entity, dims):
    """Reuse the native source-size gate; dimensions are canonical metres.

    Unknown dimensions cannot establish a pre-preparation rejection. The soft
    target upper bound is deliberately not used as an admission threshold.
    """
    if (entity.get('furnishing_function') == 'outdoor_surface'
            and _numbers(dims, 3) and all(v > 0 for v in dims)
            and max(dims[:2]) > OUTDOOR_TABLE_HARD_MAX_M):
        return 'outdoor_table_too_large_for_balcony'
    return None


def _hard_size_reasons(entity, record, room, zone, req):
    dims, room_dims = _dimensions(record), _room_dimensions(room)
    if dims is None or room_dims is None or not _numbers(zone.get('dimensions_m'), 2):
        return ['dimensions_unavailable_or_invalid']
    reasons = []
    if req.get('hard_reference_pending'):
        reasons.append('explicit_sofa_reference_unavailable')
    for name, observed in [('width', _width(entity, dims)), ('height', dims[2])]:
        for bound, violates in [('min', lambda a,b: a < b), ('max', lambda a,b: a > b)]:
            limit = req.get('hard_requirements', {}).get(bound+'_'+name+'_m')
            if limit is not None and violates(observed, limit):
                reasons.append('explicit_'+bound+'_'+name+'_violated')
    for name, extent in [('room', room_dims[:2]), ('zone', zone.get('dimensions_m'))]:
        if name == 'zone' and zone.get('assumption') == 'default_local_seating_extent_no_position':
            continue  # A soft ranking reference is not a placement boundary.
        if not any(dims[i] <= extent[0] and dims[1-i] <= extent[1] for i in (0, 1)):
            reasons.append('footprint_exceeds_'+name)
    if dims[2] > room_dims[2]: reasons.append('height_exceeds_room')
    outdoor_reason = outdoor_table_size_rejection(entity, dims)
    if outdoor_reason: reasons.append(outdoor_reason)
    if ((entity.get('category') or entity.get('role')) == 'kitchen_counter' and req.get('max_width_m') is not None
            and max(dims[:2]) > req['max_width_m'] + 1e-9):
        reasons.append('kitchen_counter_wider_than_room_window')
    subtype = lamp_subtype(record)
    if req.get('preferred_subtype') and subtype and subtype != req['preferred_subtype']:
        reasons.append('lamp_subtype_unsuitable_for_function')
    return reasons


def _assess(entity, record, room, zone, req):
    dims = _dimensions(record)
    room_dims = _room_dimensions(room)
    hard_reasons = _hard_size_reasons(entity, record, room, zone, req)
    hard = dict(hard_size_eligible=not hard_reasons, hard_size_reasons=hard_reasons)
    if dims is None or room_dims is None or not _numbers(zone.get('dimensions_m'), 2) or req.get('reference_pending'):
        return dict(cost=300., size_fit='unknown', reasons=['dimensions_or_function_reference_unavailable'], **hard)
    width = _width(entity, dims)
    reasons, shortfall, oversized, deviation = [], False, False, 0.
    front_axis=record.get('canonical_front_axis')
    depth=dims[0] if front_axis in {'+X','-X'} else dims[1] if front_axis in {'+Y','-Y'} else None
    unknown_depth='min_depth_m' in req and depth is None
    if unknown_depth:reasons.append('desk_depth_unverified_front_axis')
    for axis, observed in [('width', width), ('height', dims[2]), ('depth', depth)]:
        if observed is None:continue
        minimum, maximum, target = (req.get(f'{p}_{axis}_m') for p in ('min', 'max', 'target'))
        if minimum is not None and observed < minimum:
            shortfall = True
            reasons.append(axis+'_below_function_target')
        if maximum is not None and observed > maximum:
            oversized = True
            reasons.append(axis+'_above_function_target')
        if target:
            deviation += abs(observed-target)/target
    # This is only an extent screen, never a free-space or clearance certificate.
    for name, extent in [('room', room_dims[:2]), ('zone', zone.get('dimensions_m'))]:
        if _numbers(extent, 2) and not any(dims[i] <= extent[0] and dims[1-i] <= extent[1] for i in (0, 1)):
            oversized = True
            reasons.append('footprint_exceeds_'+name)
    if dims[2] > room_dims[2]:
        oversized = True
        reasons.append('height_exceeds_room')
    subtype = lamp_subtype(record)
    if req.get('preferred_subtype') and subtype and subtype != req['preferred_subtype']:
        oversized = True
        reasons.append('lamp_subtype_unsuitable_for_function')
    semantic_cost = 0.
    if 'desk_semantic_conflict_cost' in req and desk_source_semantics(record) == 'source_use_conflict':
        semantic_cost = req['desk_semantic_conflict_cost']
        reasons.append('source_use_conflict_soft_preference')
    fit = 'unknown' if unknown_depth else 'oversized' if oversized else 'shortfall' if shortfall else 'fit'
    return dict(cost=round({'fit': 0., 'shortfall': 100., 'oversized': 200., 'unknown': 300.}[fit]+min(deviation, 99.)+semantic_cost, 8),
                size_fit=fit, reasons=reasons, observed_width_m=width,
                **(dict(observed_depth_m=depth,depth_status='unknown_front' if depth is None else 'measured_canonical_front')
                   if 'min_depth_m' in req else {}), **hard)


def _pin_reason(rule, candidate, record_id):
    if rule.get('record_id') and rule['record_id'] != record_id:
        return 'record_pin_mismatch'
    if rule.get('asset_id') and rule['asset_id'] != candidate.get('asset_id'):
        return 'asset_pin_mismatch'
    if rule.get('candidate_asset_ids') and candidate.get('asset_id') not in rule['candidate_asset_ids']:
        return 'asset_domain_mismatch'
    for key, field in [('source_sha256', 'asset_sha256'), ('asset_sha256', 'asset_sha256'),
                       ('runtime_sha256', 'runtime_sha256'), ('canonical_transform', 'canonical_transform')]:
        if key in rule and rule[key] != candidate.get(field):
            return key+'_mismatch'
    if candidate.get('qualification_error') or candidate.get('prepared') is False:
        return 'prepared_record_unqualified'
    return None


def _report(rows, policy):
    return dict(schema=SCHEMA, entities=rows, per_entity={r['entity_id']: r for r in rows},
                policy=copy.deepcopy(policy), policy_basis='configurable_design_assumptions_not_standards',
                geometry_qualified=False, whole_house_acceptance=False)


def rank_furnishing(request: dict, spec: dict, catalog: dict[str, dict]) -> tuple[dict, dict]:
    """Rank only exact already-bound record domains in a sealed prepared catalog.

    Returns a deep-copied request and JSON-safe audit. Generated preferences cover
    the best size/cost cohort; native candidate backups and all pins are retained.
    No catalogue authentication or native qualification is replaced here.
    """
    result = copy.deepcopy(request)
    policy = _policy(spec, request)
    definitions = {e['entity_id']: e for e in _entities(spec, request)}
    rules = {r['entity_id']: r for r in result.get('furniture', [])}
    rows, sofa_widths = {}, {}
    # Coffee tables need their room-local sofa, regardless of input row order.
    ordered = sorted(definitions.values(), key=lambda e: (e.get('category') != 'sofa', e['entity_id']))
    for entity in ordered:
        eid = entity['entity_id']
        rule = rules.get(eid, {})
        room = _room(entity, spec)
        zone = _zone(entity, room, request, policy)
        rid = room.get('room_id', entity.get('room_id'))
        req = _requirements(entity, room, zone, policy, sofa_widths.get((rid, zone['zone_id']), sofa_widths.get(rid)))
        candidates = []
        # Empty or missing domains are unresolved, never an instruction to expand.
        for record_id in sorted(set(rule.get('candidate_record_ids', []))):
            candidate = catalog.get(record_id)
            reason = _pin_reason(rule, candidate, record_id) if candidate is not None else 'record_absent_from_prepared_catalog'
            row = dict(record_id=record_id, eligible=reason is None)
            if candidate is not None:
                row.update(asset_id=candidate.get('asset_id'), source_dimensions_m=_dimensions(candidate),
                           asset_sha256=candidate.get('asset_sha256'), runtime_sha256=candidate.get('runtime_sha256'),
                           canonical_transform=copy.deepcopy(candidate.get('canonical_transform')),
                           subtype=lamp_subtype(candidate),canonical_front_axis=candidate.get('canonical_front_axis'),
                           source_semantic_evidence=copy.deepcopy(candidate.get('source_semantic_evidence')),
                           authored_source=copy.deepcopy(candidate.get('authored_source')),wordnet_synset=candidate.get('wordnet_synset'))
            row.update(_assess(entity, candidate, room, zone, req) if reason is None
                       else dict(cost=None, size_fit='ineligible', reasons=[reason]))
            candidates.append(row)
        seed = request.get('seed', 0)
        def key(row):
            tie = hashlib.sha256(f'{seed}|{eid}|{row["record_id"]}'.encode()).hexdigest()
            return (row['cost'] if row['eligible'] else math.inf, tie, row['record_id'])
        candidates.sort(key=key)
        eligible = [c for c in candidates if c['eligible']]
        best = eligible[0] if eligible else None
        cohort = [c['record_id'] for c in eligible if best and best['size_fit'] != 'unknown' and c['size_fit'] == best['size_fit']
                  and c['cost'] <= best['cost']+policy['top_cost_tolerance']]
        user_preference = 'preferred_candidate_record_ids' in rule and not rule.get('suitability_preference_generated', False)
        if not user_preference and cohort and eid in rules:
            rule['preferred_candidate_record_ids'] = list(cohort)
            rule['suitability_preference_generated'] = True
        status = ('no_eligible_records' if best is None else
                  {'fit': 'preferred_size_fit', 'shortfall': 'capacity_shortfall',
                   'oversized': 'size_excess', 'unknown': 'pending_dimensions'}[best['size_fit']])
        rows[eid] = dict(entity_id=eid, room_id=rid, category=entity.get('category'),
                         room_dimensions_m=_room_dimensions(room), zone=zone, requirements=req,
                         candidates=candidates, top_suitability_cohort=cohort, status=status,
                         preference_origin='user' if user_preference else 'generated' if cohort else 'none',
                         fallback_allowed=True, fallback_receipt_required=True,
                         geometry_status='pending_saved_geometry')
        if entity.get('category') == 'sofa':
            preferences = rule.get('preferred_candidate_record_ids', [])
            fitting=[c for c in eligible if c.get('hard_size_eligible')]
            preferred = next((c for ref in preferences for c in fitting if c['record_id'] == ref), fitting[0] if fitting else None)
            if preferred and preferred.get('source_dimensions_m'):
                width = _width(entity, preferred['source_dimensions_m'])
                sofa_widths.setdefault((rid, zone['zone_id']), width)
                sofa_widths.setdefault(rid, width)
    audit = _report([rows[e['entity_id']] for e in definitions.values()], policy)
    audit.update(stage='prepared_ranking', native_eligibility_authority='already_bound_native_candidate_record_ids',
                 raw_discovery_admitted=False, status='soft_preferences_pending_final_geometry')
    # Carry identity-bound native dimensions to the post-execution audit without
    # replacing the request's original entity/source/constraint fields.
    result['furnishing_suitability'] = copy.deepcopy(audit)
    return result, audit


def _bbox(readback):
    box = readback.get('world_bbox_m')
    if (isinstance(box, (list, tuple)) and len(box) == 2
            and all(_numbers(v, 3, positive=False) for v in box)
            and all(box[1][i] > box[0][i] for i in range(3))):
        return box
    return None


def _inside(box, bounds, tolerance):
    return all(box[0][i] >= bounds[i]-tolerance and box[1][i] <= bounds[i+2]+tolerance for i in (0, 1))


def _source_binding(entity, rule, readback, candidates):
    identity = dict(readback.get('collision_representation') or {})
    identity.update({k: readback[k] for k in ('record_id', 'asset_id', 'asset_sha256',
                     'source_sha256', 'runtime_sha256', 'canonical_transform') if k in readback})
    if 'source_sha256' in identity:
        identity['asset_sha256'] = identity['source_sha256']
    refs = rule.get('candidate_record_ids', [])
    ref = identity.get('record_id')
    if ref and ref not in refs:
        return None, 'source_identity_mismatch'
    selected = [c for c in candidates if c.get('eligible') and (not ref or c['record_id'] == ref)]
    if not ref and not identity.get('asset_id'):
        return None, 'pending_source_binding'
    keys = ('asset_id', 'asset_sha256', 'runtime_sha256', 'canonical_transform')
    selected = [c for c in selected if all(k not in identity or c.get(k) == identity[k] for k in keys)]
    if not selected:
        return None, 'source_identity_mismatch' if candidates else 'pending_source_binding'
    if len(selected) != 1:
        return None, 'pending_source_binding'
    source = selected[0]
    if _pin_reason(rule, source, source['record_id']):
        return source, 'source_identity_mismatch'
    # A record reference alone does not verify source bytes in the saved scene.
    if not all(identity.get(k) and source.get(k) for k in ('asset_id', 'asset_sha256', 'runtime_sha256')):
        return source, 'pending_source_binding'
    return source, None


def audit_furnishing_geometry(spec: dict, request: dict, geometry: dict) -> dict:
    """Audit actual native entity_readbacks, never spec proxy furniture sizes.

    `qualified` covers this dimension/proportion audit only. Callers still own
    provenance/current-scene authentication, native geometry and physics gates.
    Missing source binding/readbacks produce pending rather than acceptance.
    """
    policy = _policy(spec, request)
    entities = _entities(spec, request)
    rules = {r['entity_id']: r for r in request.get('furniture', [])}
    ranking = request.get('furnishing_suitability', {})
    ranked = ranking.get('per_entity') or {r['entity_id']: r for r in ranking.get('entities', [])}
    readbacks = geometry.get('entity_readbacks', {})
    rows, actual_sofas = [], {}
    for entity in entities:
        dims = _dimensions(readbacks.get(entity['entity_id'], {}))
        room = _room(entity, spec)
        zone = _zone(entity, room, request, policy)
        rid = room.get('room_id', entity.get('room_id'))
        if entity.get('category') == 'sofa' and dims:
            actual_sofas.setdefault((rid, zone['zone_id']), _width(entity, dims))
            actual_sofas.setdefault(rid, _width(entity, dims))
    for entity in entities:
        eid = entity['entity_id']
        readback = readbacks.get(eid, {})
        # Saved dimensions_m are the native canonical/local measurement. A
        # world AABB is used only for containment; yaw must not swap source axes.
        dims = list(readback['dimensions_m']) if _numbers(readback.get('dimensions_m'), 3) else None
        room = _room(entity, spec)
        rid = room.get('room_id', entity.get('room_id'))
        zone = _zone(entity, room, request, policy)
        req = _requirements(entity, room, zone, policy, actual_sofas.get((rid, zone['zone_id']), actual_sofas.get(rid)))
        assessment = _assess(entity, {'dimensions_m': dims}, room, zone, req)
        row = dict(entity_id=eid, room_id=rid, category=entity.get('category'),
                   actual_dimensions_m=dims, room_dimensions_m=_room_dimensions(room),
                   zone=zone, requirements=req, **assessment)
        row.update(qualified=False, source_binding_status='pending_source_binding',
                   position_status='pending_saved_bounds', fallback_allowed=True)
        source, binding_error = _source_binding(entity, rules.get(eid, {}), readback,
                                               ranked.get(eid, {}).get('candidates', []))
        status = binding_error
        if source:
            row.update(record_id=source['record_id'], source_dimensions_m=source.get('source_dimensions_m'))
            if not binding_error:
                row.update(_assess(entity, dict(source,source_dimensions_m=dims,dimensions_m=dims),
                                   room, zone, req))
        row['source_binding_status'] = binding_error or 'matched'
        box = _bbox(readback)
        bounds = [_bounds(room), _bounds(zone)]
        if box and any(bounds):
            row['position_status'] = ('inside_room_and_zone' if all(_inside(box, b, policy['position_tolerance_m'])
                                      for b in bounds if b) else 'outside_room_or_zone')
        elif box:
            row['position_status'] = 'extent_only_no_declared_position_bounds'
        placeholder = entity.get('procedural_placeholder')
        placeholder_dimensions = (placeholder.get('dimensions_m')
                                 if isinstance(placeholder, dict) else None)
        if placeholder_dimensions is not None:
            from procedural_placeholder_contract import dimension_match
            row['procedural_placeholder_dimensions_m'] = copy.deepcopy(placeholder_dimensions)
            row['procedural_placeholder_tolerance_m'] = placeholder.get('tolerance_m')
            row['procedural_placeholder_tolerance_ratio'] = placeholder.get('tolerance_ratio')
            row['procedural_placeholder_dimension_match'] = (
                None if dims is None else dimension_match(
                    dims, placeholder_dimensions, placeholder.get('tolerance_m'),
                    tolerance_ratio=placeholder.get('tolerance_ratio', .10)))
            if dims is not None:
                row['procedural_placeholder_delta_m'] = [
                    round(abs(float(actual) - float(expected)), 6)
                    for actual, expected in zip(dims, placeholder_dimensions)]
        if dims is None:
            status = 'pending_saved_geometry'
        elif not binding_error:
            expected = source.get('source_dimensions_m')
            if not expected:
                status = 'pending_source_dimensions'
            elif any(abs(a-b) > max(policy['dimension_tolerance_m'], policy['dimension_relative_tolerance']*b)
                     for a, b in zip(dims, expected)):
                status = 'source_dimension_mismatch'
            elif row['position_status'] == 'outside_room_or_zone':
                status = 'outside_room_or_zone'
            elif not row.get('hard_size_eligible'):
                status = 'hard_size_constraint_failed'
            elif box is None:
                status = 'pending_saved_bounds'
            else:
                status = 'suitable'
        if (placeholder_dimensions is not None and dims is not None
                and row.get('procedural_placeholder_dimension_match') is False):
            status = 'procedural_placeholder_dimension_mismatch'
        row['status'] = status
        row['qualified'] = status == 'suitable'
        preferences = rules.get(eid, {}).get('preferred_candidate_record_ids', [])
        nonpreferred = bool(source and preferences and source['record_id'] != preferences[0])
        row['fallback_receipt'] = dict(required=status != 'suitable' or nonpreferred,
            reason='native_selected_nonpreferred_record' if status == 'suitable' and nonpreferred else status,
            geometry_failure_implied=False,
            preferred_candidate_record_ids=copy.deepcopy(preferences),
            selected_record_id=source['record_id'] if source else None)
        rows.append(row)
    audit = _report(rows, policy)
    zones = []
    for declared in request.get('furnishing_zones', []):
        bounds = _bounds(declared)
        members = [r for r in rows if r['entity_id'] in declared.get('entity_ids', [])]
        room = _room({'room_id': declared.get('room_id')}, spec)
        room_dims = _room_dimensions(room)
        seats, unknown_seats = 0, []
        for row in members:
            if row.get('category') not in {'sofa', 'armchair'}:
                continue
            dims = row['actual_dimensions_m']
            if not dims or row['source_binding_status'] != 'matched' or row['status'] == 'source_dimension_mismatch':
                unknown_seats.append(row['entity_id'])
            else:
                seats += (max(0, math.floor((max(dims[:2])-policy['sofa_arm_allowance_m'])/policy['adult_seat_width_m']))
                          if row['category'] == 'sofa' else 1)
        positions = {r['position_status'] for r in members}
        missing = sorted(set(declared.get('entity_ids', []))-{r['entity_id'] for r in members})
        required = declared.get('required_seats')
        if required is None and 'required_living_seats' in policy.get('explicit_policy_keys', []):
            required = policy['required_living_seats']
        capacity_status = ('not_requested' if required is None else 'pending' if unknown_seats or missing
                           else 'sufficient' if seats >= required else 'shortfall')
        zone_status = ('outside_zone' if 'outside_room_or_zone' in positions else
                       'pending_saved_bounds' if not bounds or not members or missing or 'pending_saved_bounds' in positions
                       else 'inside_zone')
        zones.append(dict(zone_id=declared.get('zone_id'), room_id=declared.get('room_id'),
            room_area_m2=room_dims[0]*room_dims[1] if room_dims else None,
            zone_area_m2=(bounds[2]-bounds[0])*(bounds[3]-bounds[1]) if bounds else None,
            bounds_xy_m=bounds, position_status=zone_status, missing_entity_ids=missing,
            seat_capacity_screen=dict(observed_seats=seats, required_seats=required, status=capacity_status,
                unknown_entity_ids=unknown_seats,
                basis='width_minus_arm_allowance_divided_by_adult_seat_width_plus_armchairs_assumption',
                seating_function_qualified=False)))
    native_passed = geometry.get('geometry_passed') is True
    native_complete = geometry.get('complete') is True
    audit.update(stage='saved_geometry_audit', zones=zones, native_geometry_passed=native_passed,
                 native_geometry_complete=native_complete,
                 qualified=native_passed and native_complete and bool(rows) and all(r['qualified'] for r in rows)
                     and all(z['position_status'] == 'inside_zone' and z['seat_capacity_screen']['status'] in {'sufficient', 'not_requested'}
                             for z in zones),
                 scope='saved_dimensions_source_consistency_and_functional_extent_screen_only',
                 physical_qualified=False, geometry_qualified=False)
    audit['status'] = 'suitable_within_audit_scope' if audit['qualified'] else 'unqualified_or_pending'
    return audit
