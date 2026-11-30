"""Historical selector extraction for same-input diagnostic replay only.

Copied functions and ALIASES are unchanged from the verified historical binder.
No import, layout, material, or render pipeline is executed here.
"""
import copy
import math
import re

HISTORICAL_BINDER_SHA256 = 'ca4aaaa5ca3fc95bfe17fcd2c408b16a4445907902de5d4c712b31477a78451b'

def semantic_key(entity):
    text = ' '.join(str(entity.get(k, '')) for k in ('procedural_kind', 'layout_slot_id', 'asset_pool_key', 'entity_id')).lower()
    if entity['role'] == 'sink' and 'kitchen' in text:
        return 'kitchen_sink'
    if entity['role'] == 'oven' and 'cooktop' in text:
        return 'cooktop'
    for token, key in [('dining_plate', 'plate'), ('bath_counter_bottle', 'bottle'), ('small_bowl', 'bowl'), ('counter_bowl', 'bowl'), ('upper', 'upper_cabinet'), ('kitchen_counter', 'kitchen_counter'), ('bookcase', 'bookcase'), ('vanity', 'vanity'), ('media_console', 'media_console')]:
        if token in text:
            return key
    return entity['role']


ALIASES = {
    'plate': ('plate', 'dish'), 'bowl': ('bowl',), 'bottle': ('bottle',),
    'cup': ('cup', 'mug'), 'upper_cabinet': ('upper cabinet', 'wall cabinet', 'wallcupboard', 'cabinet002', 'topcabinet'),
    'kitchen_counter': ('kitchen cabinet', 'counter', 'cupboard', 'cabinet001', 'cabinet'),
    'bookcase': ('bookcase', 'bookshelf'), 'vanity': ('vanity', 'dressing table', 'desk'),
    'media_console': ('tv cabinet', 'tvcabinet', 'tv stand', 'media console'),
    'rug': ('rug', 'carpet'), 'range_hood': ('hood', 'extractor'),
    'shower': ('shower', 'showerhead'), 'dining_chair': ('chair',),
    'dining_table': ('dining table', 'dinner table', 'wooden table'),
    'coffee_table': ('coffee table', 'tea table', 'teatable', 'smalltable', 'bigtable'),
    'side_table': ('side table', 'bedside', 'nightstand', 'end table'),
    'refrigerator': ('refrigerator', 'fridge'), 'television': ('television', 'tv panel', 'model_tv', ' tv '),
    'oven': ('stove', 'cooktop', 'hob', 'oven'), 'sink': ('sink', 'basin'),
    'kitchen_sink': ('kitchen sink', 'sink054', 'kitchenroom sink', 'kitchenwithparlor sink'),
    'cooktop': ('cooktop', 'stovetop', 'stovetop012', 'hob'),
    'plant': ('plant', 'flowerpot', 'flowers'), 'lamp': ('lamp',),
    'bed': ('bed',), 'wardrobe': ('wardrobe', 'closet', 'armoire'),
    'sofa': ('sofa', 'couch'), 'toilet': ('toilet', 'closestool'),
    'desk': ('desk', 'writing table'), 'mirror': ('mirror',), 'book': ('book',), 'vase': ('vase',),
    'cabinet': ('cabinet', 'cupboard', 'console'),
}


def semantic_match(key, candidate):
    text = ' ' + ' '.join(str(candidate.get(k, '')) for k in ('category', 'normalized_category', 'display_name', 'asset_id')).lower().replace('_', ' ') + ' '
    if key == 'upper_cabinet' and any(t in text for t in ('floor cabinet', 'base cabinet', 'cabinet001')):
        return False
    if key == 'kitchen_counter' and any(t in text for t in ('upper cabinet', 'wall cabinet', 'cabinet002')):
        return False
    if key == 'kitchen_counter' and any(t in text for t in ('sink', 'basin', 'media console', 'tv stand', 'tvcabinet', 'wardrobe', 'bathroom')):
        return False
    if key == 'bed' and any(t in text for t in ('bedside', 'bed sheet', 'bedcover')):
        return False
    if key == 'vase' and any(t in text for t in ('bowl', 'dishware', 'flowerpot')):
        return False
    if key == 'kitchen_sink' and any(t in text for t in ('bathroom', 'bath sink', 'vanity')):
        return False
    if key == 'dining_chair' and any(t in text for t in ('bar chair', 'bar stool', 'barchair', 'barstool', 'office chair', 'desk chair', 'gaming chair', 'wheelchair')):
        return False
    return any(re.search(r'(?<![a-z0-9])' + re.escape(term.replace('_', ' ').strip()) + r'(?![a-z0-9])', text) for term in ALIASES.get(key, (key.replace('_', ' '),)))


def uniform_fit(source, slot):
    if any(float(v) <= 0 for v in (*source, *slot)):
        raise ValueError('nonpositive asset dimensions')
    scale = min(float(t) / float(s) for s, t in zip(source, slot))
    return scale, [float(v) * scale for v in source]


def choose_candidate(entity, candidates):
    key = semantic_key(entity)
    accepted, rejected = [], []
    for original_candidate in candidates:
        candidate = copy.deepcopy(original_candidate)
        reason = None
        if candidate.get('probe_rejected'):
            reason = candidate['probe_rejected']
        elif candidate.get('runtime_material_fidelity_unverified'):
            reason = 'runtime_source_material_fidelity_unverified'
        elif not semantic_match(key, candidate):
            reason = 'semantic_mismatch'
        elif candidate.get('procedural_kind') or str(candidate.get('asset_id', '')).startswith(('procedural:', 'astra_generated:')):
            reason = 'not_real_source'
        elif not candidate.get('canonical_path'):
            reason = 'missing_source_path'
        elif key == 'kitchen_counter' and '/ArtVIP/Scenes/kitchen/cupboard/' in candidate['canonical_path'] and not candidate.get('source_component_provenance'):
            reason = 'integrated_sink_faucet_bundle_requires_verified_cabinet_component'
        if reason:
            rejected.append({'asset_id': candidate.get('asset_id'), 'reason': reason})
            continue
        source = list(candidate['dimensions_m'])
        if candidate.get('canonical_front_axis', '+Y').upper() in ('+X', '-X'):
            source[0], source[1] = source[1], source[0]
        fit_slot = list(entity['dimensions_m'])
        if key == 'mirror' and fit_slot[0] < fit_slot[1]:
            fit_slot[0], fit_slot[1] = fit_slot[1], fit_slot[0]
        if key == 'bed':
            fit_slot[2] = max(fit_slot[2], 1.35)
            if fit_slot[0] < 1.1:
                fit_slot[0] += .35
        if key == 'wardrobe':
            fit_slot[1] = min(.60, fit_slot[1] + .08)
        if key == 'cooktop':
            fit_slot[2] = .10
        if key == 'kitchen_counter' and candidate.get('source_component_provenance'):
            fit_slot[0] += .40
            fit_slot[1] += .16
        scale, frame_dims = uniform_fit(source, fit_slot)
        dims = [float(v) * scale for v in candidate['dimensions_m']]
        minimum_height = 1.5 if key == 'wardrobe' else (.75 if key == 'kitchen_counter' else (.65 * entity['dimensions_m'][2] if key == 'mirror' else .45 * entity['dimensions_m'][2]))
        if key == 'coffee_table':
            minimum_height = .32
        if key == 'kitchen_sink':
            minimum_height = .12
        if key == 'kitchen_counter' and float(candidate.get('source_support_plane_offset_m', candidate['dimensions_m'][2])) * scale < .75:
            rejected.append({'asset_id':candidate.get('asset_id'), 'reason':'functional_worktop_height_too_low', 'dimensions_m':dims})
            continue
        if key == 'bed' and frame_dims[1] < min(1.65, .9 * entity['dimensions_m'][1]):
            rejected.append({'asset_id':candidate.get('asset_id'), 'reason':'sleeping_length_too_short', 'dimensions_m':dims})
            continue
        if scale < .1 or scale > 5 or (key not in ('plate', 'bowl', 'bottle', 'cup', 'book', 'rug', 'cooktop') and dims[2] < minimum_height) or (key == 'shower' and not .5 <= scale <= 1.5):
            rejected.append({'asset_id': candidate.get('asset_id'), 'reason': 'uniform_fit_functional_dimensions', 'uniform_scale': scale, 'dimensions_m': dims})
            continue
        fill = math.prod(dims) / math.prod(entity['dimensions_m'])
        score = -math.log(max(fill, 1e-12)) + .2 * abs(math.log(scale))
        if candidate.get('provisional_previous_pass') or candidate.get('source_geometry_probe_key'):
            score -= 1.0
        if key in ('plate','bowl','cup') and candidate.get('source_derivation_provenance', {}).get('original_material_parameters_preserved'):
            score -= 10.0
        if key == 'kitchen_sink' and '/Locomotion/KitchenRoom/Sink054/' in candidate['canonical_path']:
            score -= 10.0
        if key == 'kitchen_counter' and candidate.get('source_component_provenance'):
            score -= 10.0
        if key == 'sink' and '112dc87e26450400941c6eaff60866bc19badc64.glb' in candidate['canonical_path']:
            score -= 10.0
        if key == 'vanity' and '112dc87e26450400941c6eaff60866bc19badc64.glb' in candidate['canonical_path']:
            score += 10.0
        if key == 'vase' and str(candidate.get('asset_id','')).startswith('hssd:'):
            score -= 5.0
        if key == 'mirror' and '/kujiale_0035/Meshes/mirror_0000.usd' in candidate['canonical_path']:
            score -= 10.0
        if key == 'mirror' and '0392aac9912e9cc1420355e1c03c89df342c2e39.glb' in candidate['canonical_path']:
            score -= 10.0
        if key == 'bed' and 'GothicBed' in str(candidate.get('asset_id')):
            score += 1.0
        accepted.append((score, str(candidate['asset_id']), candidate, scale, dims))
    if not accepted:
        raise ValueError(f"no real candidate for {entity['entity_id']} ({key})")
    _, _, candidate, scale, dims = min(accepted, key=lambda row: row[:2])
    return candidate, scale, dims, rejected
