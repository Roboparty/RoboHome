"""Resolve an approved task input using an explicit robot and residential profile.

This is scene preparation, not an IK, grasp or dynamics certificate. The native
generator still owns asset geometry and final placement.
"""
from __future__ import annotations

import copy
import json
import math
import os


ROOM_MAP = {'bedroom_1': 'master', 'bedroom_2': 'guest', 'bathroom': 'bath'}


def residential_plan():
    """New eight-region home: three bedrooms and an open living/dining area."""
    rows = [
        ('living', 'living_room', [0., 0., 8.6, 5.5]),
        ('dining', 'dining_room', [8.8, 0., 13., 5.5]),
        ('kitchen', 'kitchen', [0., -4.2, 4.2, -.2]),
        ('bath', 'bathroom', [4.4, -3.2, 7.2, -.2]),
        ('master', 'master_bedroom', [0., 5.7, 4.2, 10.]),
        ('guest', 'guest_bedroom', [4.4, 5.7, 8.6, 10.]),
        ('bedroom_3', 'guest_bedroom', [8.8, 5.7, 13., 10.]),
        ('balcony', 'balcony', [7.4, -2.2, 13., -.2]),
    ]
    return dict(plan_id='task_input_three_bedroom_cup_lift_20261028',
                source='task_input_residential_template_v1',
                rooms=[dict(room_id=i, room_type=t, bounds_m=b) for i,t,b in rows],
                open_room_type_pairs=[['living_room', 'dining_room'],
                                      ['kitchen', 'living_room'], ['living_room', 'balcony']],
                wall_thickness_m=.2, wall_height_m=3.)


def configure_scene(spec, profile, profile_sha256, lift_height_m=.10, hold_duration_s=2.):
    for value in (lift_height_m, hold_duration_s):
        if isinstance(value, bool) or not isinstance(value, (int,float)) or not math.isfinite(value) or value <= 0:
            raise ValueError('Lift height and duration must be positive finite values')
    result = copy.deepcopy(spec)
    if result['constraints'].get('robot') is not None:
        robot = result['constraints']['robot']
        # Caller thresholds take precedence over explicitly labelled test defaults.
        lift_height_m = robot.get('lift_height_m') or lift_height_m
        hold_duration_s = robot.get('hold_duration_s') or hold_duration_s
        robot.update(model='unitree_g1_43dof', profile_key='g1',
                     footprint_m=[profile['body_width_m'], profile['body_depth_m']],
                     reach_m=profile['depth_model']['arm_total_to_tool_m'],
                     lift_height_m=lift_height_m, hold_duration_s=hold_duration_s,
                     profile=copy.deepcopy(profile), profile_sha256=profile_sha256,
                     profile_selection='explicit_user_selection',
                     parameter_status='source_dimension_rules_require_saved_geometry_and_ik_validation',
                     physical_execution_passed=False)
        spaces = result['constraints']['robot_space']
        spaces['navigation'].update(clearance_m=profile['carry_corridor_width_m'],
                                    turn_diameter_m=profile['carry_turn_diameter_m'])
        # Docking radius includes the carried-turn envelope. Manipulation still
        # needs the native shoulder/posture depth rule and eventually actual IK.
        spaces['docking'].update(clearance_m=profile['carry_turn_diameter_m'])
        spaces['manipulation'].update(reach_m=robot['reach_m'],
                                     max_grip_dimension_m=profile['max_grip_dimension_m'],
                                     support_height_range_m=profile['support_height_range_m'])
        for task in result['tasks']:
            if task['kind'] == 'lift':
                task['parameters'].update(lift_height_m=lift_height_m, hold_duration_s=hold_duration_s)
                for predicate in task['success_predicates']:
                    if predicate['predicate'] == 'above_initial_height':
                        predicate.update(min_height_m=lift_height_m, hold_duration_s=hold_duration_s)
    entities = result['entities']
    for entity in entities:
        category = entity['category']
        if category == 'nightstand': entity['role'] = 'side_table'
        if category == 'kitchen_counter': entity['role'] = 'cabinet'
        if category == 'stove': entity['role'] = 'oven'
        if category == 'lamp' and entity['room_id'].startswith('bedroom'):
            parent = next(e for e in entities if e['room_id'] == entity['room_id'] and e['category'] == 'nightstand')
            entity['support_entity_id'] = parent['entity_id']
        if entity['room_id'] == 'kitchen' and category in ('sink', 'stove'):
            parent = next(e for e in entities if e['room_id'] == 'kitchen' and e['category'] == 'kitchen_counter')
            entity['support_entity_id'] = parent['entity_id']
    if any(e['category'] == 'television' and e['room_id'] == 'living' for e in entities):
        parent = next((e for e in entities if e['room_id'] == 'living' and e['category'] == 'media_console'), None)
        if parent is None:
            parent = dict(entity_id='media_console', room_id='living', category='media_console', role='cabinet',
                          requirements={'best_effort_furnishing':True})
            entities.append(parent)
        for entity in entities:
            if entity['category'] == 'television' and entity['room_id'] == 'living':
                entity['support_entity_id'] = parent['entity_id']
    if result['constraints'].get('robot') is not None:
        result['constraints']['experiment_parameters'] = dict(
            source='explicit_test_defaults_v1', lift_height_m=lift_height_m,
            hold_duration_s=hold_duration_s, robot_execution_passed=False)
    return result


# Conventional home layout: fixtures that stand with their back on a wall, with the front clearance a person needs.
WALL_FLUSH_FRONT_CLEARANCE_M = dict(shower=.40, bathroom_sink=.50, kitchen_counter=.75)
# A counter may stand under a window whose sill is slightly below the counter top (typical kitchens).
WINDOW_SILL_OVERLAP_M = dict(kitchen_counter=.10)


def apply_layout_conventions(entity):
    """Add the wall-flush token (and front clearance) to the entities that conventionally stand against a wall."""
    category = entity.get('category', entity['role'])
    if category == 'sink':
        kind = 'bathroom_sink' if entity.get('room_id') != 'kitchen' else None
    else:
        kind = category if category in ('wardrobe', 'refrigerator', 'toilet', 'shower', 'kitchen_counter', 'media_console') else None
    if kind is None or entity.get('supported_by_entity_id') or entity.get('support_entity_id'):
        return entity
    token = 'wall_flush_back'
    if kind in WALL_FLUSH_FRONT_CLEARANCE_M:
        token += ' front_clearance_m=%.2f' % WALL_FLUSH_FRONT_CLEARANCE_M[kind]
    if kind in WINDOW_SILL_OVERLAP_M:
        token += ' window_sill_overlap_m=%.2f' % WINDOW_SILL_OVERLAP_M[kind]
    existing = str(entity.get('layout_relation') or '').strip()
    if 'wall_flush_back' not in existing:
        entity['layout_relation'] = (existing + ' ' + token).strip()
    return entity


def native_request(request):
    """Map public roles/rooms onto the frozen native generator's role vocabulary."""
    result = copy.deepcopy(request)
    result['task_text'] = request.get('source_prompt', request['task_text'])
    result.update(support_policy='verify_during_assembly',
                  collision_admission_policy='disabled',
                  functional_front_policy='prefer_visual',
                  functional_layout_policy='source_attributes_v1')
    for entity in result['entities']:
        entity['room_id'] = ROOM_MAP.get(entity['room_id'], entity['room_id'])
        category = entity.get('category', entity['role'])
        entity['procedural_kind'] = {'nightstand': 'fallback_asset_pool_side_table',
                                    'stove': 'cooktop', 'shower': 'shower_stall',
                                    'cup': 'table_cup'}.get(category, category)
        if category == 'sink':
            entity['procedural_kind'] = 'kitchen_sink' if entity['room_id'] == 'kitchen' else 'bath_sink'
            if entity['room_id'] == 'kitchen':
                entity['layout_slot_id'] = 'kitchen_sink'
        if category == 'stove':
            entity['layout_relation'] = 'stir_fry_cooktop_on_counter'
        if category == 'lamp':
            entity['procedural_kind'] = 'bedside_lamp' if entity.get('supported_by_entity_id') else 'fallback_asset_pool_lamp'
        if category == 'bed':
            entity.update(sleeping_population='adult', layout_relation='headboard_against_wall_not_access_side')
        apply_layout_conventions(entity)
        if category in ('dining_table', 'dining_chair') and entity['room_id'] == 'kitchen':
            entity['room_id'] = 'dining'
        if category == 'dining_chair':
            from furnishing_fulfillment import set_automatic_front_target
            set_automatic_front_target(entity,'dining_table')
    # Keep deterministic node budgets, plus a cooperative whole-solve safety cap.
    # 1800 s leaves half of the pipeline's 3600 s stage limit for input loading,
    # native setup and structured failure/report finalization. Wall-clock cutoffs
    # remain load-sensitive and are reported as incomplete search, not infeasibility.
    result['search'] = dict(grid_step_m=.4, fine_grid_step_m=fine_grid_step_m(), max_nodes_per_room=80000, chair_edge_offset_step_m=.30, chair_symmetry_breaking=True, large_anchors_first=True, layout_loss_ordering=True,
                            envelope_layout=os.environ.get('RHG_ENVELOPE_LAYOUT')=='1',
                            max_seconds_per_room=3600, max_seconds_total=1800, functional_children_first=True,
                            # [claude C13] envelope cap (placed rooms used <= 489 nodes), partner-bound order, fewer 13 MB snapshots
                            # envelope budget: 40000 made living rooms fail (A/B V4 vs V6, 2026-11-25); 2000 is the C13 value
                            envelope_node_budget=int(os.environ.get('RHG_ENVELOPE_NODE_BUDGET', 2000)), partner_bound_after_partners=True, progress_snapshot_nodes=20000,
                            relation_prefilter=True, static_pose_memo=True, bedside_after_bed=True,
                            dead_pair_limit=20, static_dead_frames=5)   # [claude C14]
    # An explicit smaller caller budget is a constraint, not a default to replace.
    supplied_search = request.get('search', {})
    if not isinstance(supplied_search, dict):
        raise ValueError('search must be an object')
    if 'compact_kitchen' in supplied_search:
        result['search']['compact_kitchen'] = copy.deepcopy(supplied_search['compact_kitchen'])
    for key in ('max_seconds_total', 'max_seconds_per_room'):
        if key in supplied_search:
            value = supplied_search[key]
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError('search.'+key+' must be a positive finite number')
            result['search'][key] = min(result['search'][key], value)
    if 'max_nodes_per_room' in supplied_search:
        value = supplied_search['max_nodes_per_room']
        if type(value) is not int or value <= 0:
            raise ValueError('search.max_nodes_per_room must be a positive integer')
        result['search']['max_nodes_per_room'] = min(result['search']['max_nodes_per_room'], value)
    profile = layout_rules_profile()
    if profile:
        result['search']['layout_rules_profile'] = profile
    budgets = room_search_budgets()
    if budgets is not None:
        result['search']['room_budget_overrides'] = budgets
    return result


LAYOUT_RULES_PROFILES = ('current', 'proposed', 'proposed_passage')   # profiles of real_assets/layout_rules.yaml


def room_search_budgets():
    """Per-room search caps from ``RHG_ROOM_SEARCH_BUDGETS`` (JSON), or None when unset/empty.

    Format: ``{"<room_id or room_type>": {"max_nodes_per_room": int>0, "max_seconds_per_room": number>0}}``;
    each room entry may give either or both keys and nothing else. Keys are matched by
    ``joint_layout.room_search_budget``. Invalid JSON, a non-object, an empty room
    entry, unknown keys or non-positive / non-finite / wrongly typed values raise
    ``ValueError``. Returns a normalized dict (room keys sorted is not required).
    """
    raw = os.environ.get('RHG_ROOM_SEARCH_BUDGETS')
    if not raw:
        return None
    budgets = json.loads(raw)
    if not isinstance(budgets, dict):
        raise ValueError('RHG_ROOM_SEARCH_BUDGETS must be an object')
    allowed = {'max_nodes_per_room', 'max_seconds_per_room'}
    for room, entry in budgets.items():
        if not isinstance(entry, dict) or not entry or set(entry) - allowed:
            raise ValueError('Invalid room search budget entry: '+room)
        for key, value in entry.items():
            if key == 'max_nodes_per_room':
                valid = type(value) is int and value > 0
            else:
                valid = (type(value) in (int, float) and value > 0
                         and (type(value) is int or math.isfinite(value)))
            if not valid:
                raise ValueError('Invalid room search budget: '+room+'.'+key)
    return budgets


def layout_rules_profile():
    """RHG_LAYOUT_RULES: rule-table profile of the envelope layout. Like RHG_ENVELOPE_LAYOUT it must travel in the request (the chain's
    children get a whitelisted environment); unset = no key, so requests stay byte-identical to the ones made without the table."""
    profile = os.environ.get('RHG_LAYOUT_RULES')
    if not profile:
        return None
    if profile not in LAYOUT_RULES_PROFILES:
        raise ValueError('RHG_LAYOUT_RULES must be one of %s, got %r' % (', '.join(LAYOUT_RULES_PROFILES), profile))
    return profile


def fine_grid_step_m():
    """Return the persisted per-room fine-grid fallback step."""
    raw = os.environ.get('RHG_FINE_GRID_STEP_M')
    if raw is None:
        return .2
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError('RHG_FINE_GRID_STEP_M must be a finite number in [0,2]')
    if not math.isfinite(value) or value < 0 or value > 2:
        raise ValueError('RHG_FINE_GRID_STEP_M must be a finite number in [0,2]')
    return value


def task_workspace():
    """Declared G1 spaces to enforce in native layout; require later measurement."""
    return [
        dict(room_id='living', purpose='g1_start_to_coffee_table_corridor',
             bounds_xy_m=[.6,.6,3.65,1.4]),
        dict(room_id='living', purpose='g1_coffee_table_docking',
             support_entity_id='coffee_table', bounds_xy_m=[-.65,-1.65,.65,-.35],
             exempt_entity_ids=['coffee_table', 'cup']),
        dict(room_id='living', purpose='cup_grasp_and_lift_workspace',
             support_entity_id='coffee_table', bounds_xy_m=[-.25,-.30,.25,.30],
             z_range_m=[.40,1.55], exempt_entity_ids=['coffee_table', 'cup']),
    ]


def preferred_task_anchors(request, floor_plan=None):
    result = copy.deepcopy(request)
    adaptive_config = result.get('search',{}).get('residential_soft_layout') or {}
    adaptive = bool(adaptive_config.get('enabled',True) and adaptive_config.get('adaptive_relations'))
    anchors = dict(coffee_table=[3.9,3.], sofa=[3.9,4.5], cup=[3.9,2.8],
                   media_console=[3.9,.315], television=[3.9,.315], lamp=[.6,4.6])
    target_rooms = ({room['room_id']: room for room in floor_plan.get('rooms', [])}
                    if isinstance(floor_plan, dict) else {})
    reference_rooms = {room['room_id']: room for room in residential_plan()['rooms']}
    for entity in result['entities']:
        eid = entity['entity_id']
        if not adaptive and eid in anchors:
            xy = anchors[eid]
            rid = entity['room_id']
            if rid in target_rooms and rid in reference_rooms:
                rx0, ry0, rx1, ry1 = reference_rooms[rid]['bounds_m']
                x0, y0, x1, y1 = target_rooms[rid]['bounds_m']
                xy = [x0 + (xy[0] - rx0) / (rx1 - rx0) * (x1 - x0),
                      y0 + (xy[1] - ry0) / (ry1 - ry0) * (y1 - y0)]
            entity['preferred_center_xy_m'] = xy
            # Request yaw is the functional contract yaw. The solver converts
            # it using each candidate's canonical front; do not preconvert it.
            entity['preferred_yaw_deg'] = 180. if eid == 'sofa' else 0.
        if not adaptive and eid in ('sofa', 'media_console'):
            entity['wall_anchor'] = 'N' if eid == 'sofa' else 'S'
            # These require a single measured wall mesh spanning the asset.
            # The present shell's segmented walls cannot fit the wide console.
            if entity.get('layout_relation') in ('back_against_wall', 'media_console_on_solid_wall'):
                entity.pop('layout_relation')
        if eid == 'media_console':
            # e194 has source-qualified no_unique_front. A faces subject must
            # have a unique front; let the qualified TV face the sofa instead.
            entity.pop('front_target_entity_id', None)
        if eid in ('sofa', 'television'):
            from furnishing_fulfillment import set_automatic_front_target
            set_automatic_front_target(entity,'television' if eid == 'sofa' else 'sofa')
    ids = {e['entity_id'] for e in result['entities']}
    if not adaptive and {'sofa', 'coffee_table'} <= ids:
        # in_front_of only checks forward/lateral placement. Keep this center
        # distance consistent with the docking-compatible 4.5/3.0 m anchors.
        existing=[r for r in result.get('relations',[]) if r.get('kind')=='distance' and
                  {r.get('subject'),r.get('object')}=={'coffee_table','sofa'}]
        if not existing:
            relation=dict(kind='distance',subject='coffee_table',object='sofa',
                          minimum_m=1.4,maximum_m=1.6)
            result.setdefault('relations',[]).append(relation)
            result.setdefault('automatic_furnishing_relations',[]).append(copy.deepcopy(relation))
    return result
