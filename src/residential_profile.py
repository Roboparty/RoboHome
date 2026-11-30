"""Validated, independent opt-in residential configuration."""
import copy
import hashlib
import json
import math
from pathlib import Path



_CONTRACT = {'schema': 'rhg.residential-profile.v1', 'name': 'balanced_visual_v1', 'severity': 'soft', 'room_rules': {'bedroom': [['sleeping', 'bed', 1, 'bed', 'bed'], ['clothing_storage', 'wardrobe', 1, 'wardrobe', 'wardrobe'], ['bedside_surface', 'nightstand', 1, 'side_table', 'fallback_asset_pool_side_table'], ['bedside_lighting', 'lamp', 1, 'lamp', 'bedside_lamp'], ['work_surface', 'desk', 1, 'desk', 'desk'], ['desk_seating', 'dining_chair', 1, 'dining_chair', 'dining_chair']], 'living_room': [['main_seating', 'sofa', 1, 'sofa', 'sofa'], ['task_surface', 'coffee_table', 1, 'coffee_table', 'coffee_table'], ['media_storage', 'media_console', 1, 'cabinet', 'media_console'], ['media_display', 'television', 1, 'television', 'television'], ['ambient_lighting', 'lamp', 1, 'lamp', 'fallback_asset_pool_lamp'], ['additional_seating', 'armchair', 1, 'armchair', 'armchair'], ['occasional_surface', 'side_table', 1, 'side_table', 'fallback_asset_pool_side_table'], ['reading_storage', 'bookcase', 1, 'cabinet', 'bookcase'], ['greenery', 'plant', 1, 'plant', 'plant'], ['floor_softening', 'rug', 1, 'rug', 'rug']], 'kitchen': [['worktop', 'kitchen_counter', 1, 'cabinet', 'kitchen_counter'], ['overhead_storage', 'upper_cabinet', 1, 'cabinet', 'upper_cabinet'], ['washing', 'sink', 1, 'sink', 'kitchen_sink'], ['cold_storage', 'refrigerator', 1, 'refrigerator', 'refrigerator'], ['cooking', 'stove', 1, 'oven', 'cooktop'], ['extraction', 'range_hood', 1, 'range_hood', 'range_hood']], 'dining_room': [['dining_surface', 'dining_table', 1, 'dining_table', 'dining_table'], ['dining_seating', 'dining_chair', 4, 'dining_chair', 'dining_chair']], 'bathroom': [['sanitation', 'toilet', 1, 'toilet', 'toilet'], ['handwashing', 'sink', 1, 'sink', 'bath_sink'], ['bathing', 'shower', 1, 'shower', 'shower_stall'], ['wash_storage', 'vanity', 1, 'cabinet', 'vanity'], ['grooming_mirror', 'mirror', 1, 'mirror', 'mirror'], ['utility_storage', 'cabinet', 1, 'cabinet', 'cabinet']], 'balcony': [['outdoor_surface', 'dining_table', 1, 'dining_table', 'dining_table'], ['outdoor_seating', 'dining_chair', 2, 'dining_chair', 'dining_chair'], ['outdoor_greenery', 'plant', 1, 'plant', 'plant']], 'study': [['work_surface', 'desk', 1, 'desk', 'desk'], ['desk_seating', 'dining_chair', 1, 'dining_chair', 'dining_chair'], ['reading_storage', 'bookcase', 1, 'cabinet', 'bookcase']]}, 'screens': {'work_surface': [12.0, 3.0], 'desk_seating': [12.0, 3.0], 'additional_seating': [18.0, 3.5], 'occasional_surface': [18.0, 3.5], 'reading_storage': [18.0, 3.5], 'greenery': [18.0, 3.5], 'floor_softening': [18.0, 3.5], 'outdoor_surface': [6, 2], 'outdoor_seating': [6, 2], 'outdoor_greenery': [5.0, 1.8]}, 'operational_defaults': {'retrieval_rounds': 3, 'preparation_budget': 32, 'max_seconds_total': 240, 'max_seconds_per_room': 120, 'max_attempts': 5, 'max_elapsed_s': 900}, 'scoring': {'sofa_coffee_gap': [0.25, 0.6], 'bed_nightstand_gap': [0, 0.2], 'sofa_tv_angle': 25, 'occupancy': {'bedroom': [0.15, 0.45], 'living_room': [0.12, 0.4], 'dining_room': [0.15, 0.5], 'kitchen': [0.15, 0.6], 'bathroom': [0.15, 0.65], 'study': [0.1, 0.45], 'balcony': [0.05, 0.35]}, 'sofa_coffee_penalty_endpoints': [0, 1.2], 'bed_nightstand_penalty_high': 0.6, 'sofa_tv_penalty_angle': 90, 'occupancy_upper_margin': 0.25}, 'adaptations': {'study_storage': {'area': 8, 'short': 2}, 'roomy_bedroom': {'area': 16, 'short': 3.4, 'base_count': 1, 'roomy_count': 2}, 'dining': {'area': 9, 'short': 2.6, 'compact': 2, 'regular': 4}}}

def validate_profile(data):
    """Reject malformed or unsupported configuration with intentional ValueError."""
    def check(value, template, path):
        if isinstance(template, dict):
            if not isinstance(value, dict) or set(value) != set(template):
                raise ValueError('invalid mapping: '+path)
            for key in template: check(value[key], template[key], path+'.'+key)
        elif isinstance(template, list):
            if not isinstance(value, list) or len(value)!=len(template):
                raise ValueError('invalid list: '+path)
            for i,item in enumerate(template): check(value[i],item,path+'.'+str(i))
        elif isinstance(template, str):
            if value != template: raise ValueError('unsupported enum: '+path)
        else:
            if type(value) not in (int,float) or not math.isfinite(value) or value<0:
                raise ValueError('invalid number: '+path)
            if ('operational_defaults' in path or 'room_rules' in path or path.endswith(('_count','.compact','.regular'))):
                if type(value) is not int or value<=0: raise ValueError('invalid positive integer: '+path)
    if not isinstance(data, dict):
        raise ValueError('invalid mapping: profile')
    # Optional v2 extensions preserve the meaning of frozen v1 profiles.
    extensions = {'group_layout', 'use_quality', 'window_scenery'}
    check({k: v for k, v in data.items() if k not in extensions}, _CONTRACT, 'profile')
    if 'window_scenery' in data:
        rule = data['window_scenery']
        if (not isinstance(rule, dict) or set(rule) != {'enabled', 'manifest'}
                or type(rule['enabled']) is not bool
                or not isinstance(rule['manifest'], str) or not rule['manifest'].strip()):
            raise ValueError('invalid window_scenery rule: boolean enabled and manifest path required')
    if 'group_layout' in data:
        from engine.source.scripts.internal.scene_generation.real_assets.residential_soft_layout import validate_config
        validate_config(data['group_layout'])
    if 'use_quality' in data:
        from residential_use_quality import validate_config
        validate_config(data['use_quality'])
    for limits in data['screens'].values():
        if min(limits)<=0 or limits[0]<limits[1]**2: raise ValueError('invalid screen dimensions')
    for adaptation in data['adaptations'].values():
        if adaptation['short']<=0 or adaptation['area']<adaptation['short']**2: raise ValueError('invalid adaptation dimensions')
    a=data['adaptations']
    if a['roomy_bedroom']['base_count']>a['roomy_bedroom']['roomy_count'] or a['dining']['compact']>a['dining']['regular']: raise ValueError('unordered counts')
    s=data['scoring']
    for limits in [s['sofa_coffee_gap'],s['bed_nightstand_gap'],*s['occupancy'].values()]:
        if limits[0]>=limits[1]: raise ValueError('unordered scoring range')
    if any(v[1]>1 for v in s['occupancy'].values()): raise ValueError('invalid occupancy')
    if not (s['sofa_coffee_penalty_endpoints'][0]<=s['sofa_coffee_gap'][0]<s['sofa_coffee_gap'][1]<s['sofa_coffee_penalty_endpoints'][1]): raise ValueError('invalid coffee endpoints')
    if not (s['bed_nightstand_gap'][1]<s['bed_nightstand_penalty_high'] and s['sofa_tv_angle']<s['sofa_tv_penalty_angle']<=180 and 0<s['occupancy_upper_margin']<=1): raise ValueError('invalid penalty endpoints')
    return copy.deepcopy(data)


def load_profile(name='balanced_visual_v1'):
    if name != 'balanced_visual_v1':
        raise ValueError('unsupported residential profile')
    raw=Path(__file__).with_name('residential_rules.json').read_bytes()
    profile=json.loads(raw)
    validate_profile(profile)
    profile['config_sha256']=hashlib.sha256(raw).hexdigest()
    return copy.deepcopy(profile)


def apply_policy(request, runtime, profile, environment=None):
    """Apply bounded operational defaults without adding recovery loops."""
    import os
    env = os.environ if environment is None else environment
    scenery = profile.get('window_scenery')
    if scenery is not None:
        if not scenery['enabled']:
            runtime['window_scenery'] = None
        elif not runtime.get('window_scenery'):
            # Historical runtime templates carry null. Residential generation
            # explicitly enables the bundled exterior images before assembly.
            manifest = Path(scenery['manifest']).expanduser()
            if not manifest.is_absolute():
                manifest = Path(__file__).resolve().parent / manifest
            runtime['window_scenery'] = str(manifest.resolve())
    search = request.setdefault('search', {})
    if 'group_layout' in profile and 'residential_soft_layout' not in search:
        search['residential_soft_layout'] = copy.deepcopy(profile['group_layout'])
    if search.get('residential_soft_layout') is not None:
        from engine.source.scripts.internal.scene_generation.real_assets.residential_soft_layout import validate_config
        search['residential_soft_layout'] = validate_config(search['residential_soft_layout'])
    if 'use_quality' in profile:
        from residential_use_quality import validate_config
        quality = validate_config(profile['use_quality'])
        suitability = request.setdefault('constraints', {}).setdefault('furnishing', {}).setdefault('suitability', {})
        for key in ('desk_min_depth_m', 'desk_target_depth_m', 'desk_min_height_m', 'desk_max_height_m'):
            suitability.setdefault(key, quality[key])
    for key, value, variable in [('layout_loss_ordering', True, 'RHG_LAYOUT_LOSS_ORDERING'),
                                 ('envelope_layout', True, 'RHG_ENVELOPE_LAYOUT'),
                                 ('layout_rules_profile', 'proposed', 'RHG_LAYOUT_RULES')]:
        if variable not in env:
            search[key] = value
    defaults = profile['operational_defaults']
    for key in ('max_seconds_total', 'max_seconds_per_room'):
        value = search.get(key, defaults[key])
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError('invalid search budget: ' + key)
        search[key] = min(value, defaults[key])
    recovery = runtime.setdefault('layout_recovery_budget', {})
    recovery_overrides = {}
    attempts_override = 'RHG_RECOVERY_MAX_ATTEMPTS' in env
    elapsed_override = 'RHG_RECOVERY_MAX_ELAPSED_S' in env
    if attempts_override:
        value = recovery.get('max_attempts', defaults['max_attempts'])
        if type(value) is not int or value <= 0:
            raise ValueError('max_attempts must be a positive integer')
        recovery['max_attempts'] = value
        recovery_overrides['max_attempts'] = 'RHG_RECOVERY_MAX_ATTEMPTS'
    else:
        value = recovery.get('max_attempts', defaults['max_attempts'])
        if type(value) is not int or value <= 0:
            raise ValueError('max_attempts must be a positive integer')
        recovery['max_attempts'] = min(value, defaults['max_attempts'])
    if elapsed_override:
        raw = env['RHG_RECOVERY_MAX_ELAPSED_S']
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError('invalid recovery budget: max_elapsed_s') from None
        if not math.isfinite(value) or not 1 <= value <= 21600:
            raise ValueError('invalid recovery budget: max_elapsed_s')
        recovery['max_elapsed_s'] = int(value) if value.is_integer() else value
        recovery_overrides['max_elapsed_s'] = 'RHG_RECOVERY_MAX_ELAPSED_S'
    else:
        value = recovery.get('max_elapsed_s', defaults['max_elapsed_s'])
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError('invalid recovery budget: max_elapsed_s')
        recovery['max_elapsed_s'] = min(value, defaults['max_elapsed_s'])
    if 'RHG_RECOVERY_SEARCH_BUDGET_POLICY' not in env:
        recovery['search_policy'] = 'shared_recovery_budget_v1'
    return dict(profile=copy.deepcopy(profile), effective_search=copy.deepcopy(search),
                effective_window_scenery=runtime.get('window_scenery'),
                effective_recovery=copy.deepcopy(recovery), recovery_overrides=recovery_overrides,
                scope='soft defaults; native acceptance unchanged')
