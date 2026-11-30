"""Pure adapter design intent; no asset discovery, native style switch or certification.

build_style_plan(spec, request) returns a reusable category palette plus explicit
entity overrides. Its semantic ID excludes the house, entity roster/IDs, geometry,
seed, assets, caches and entity exceptions. needs_for_entity returns soft targets
and a separate hard explicit appearance payload. The caller retains any legacy
request/spec style requirement and performs full-SQLite discovery and qualification.

Precedence per appearance dimension: public spec entity requirements.appearance,
public entity.appearance, request entity requirements.appearance, request
entity.appearance, then the entity passed to needs_for_entity. Missing dimensions
retain defaults; explicit empty lists clear that dimension without becoming hard
empty-value requirements. Empty dimensions are omitted from retrieval needs. Unsupported explicit
appearance fields fail rather than being silently discarded. No size/ratio/task
policy is read or changed. All functions return detached JSON-compatible values.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math


SCHEMA = 'rhg.style_combination.v1'
DIMENSIONS = ('style_tags', 'colors', 'materials', 'shapes')

# Appearance vocabulary denotes desired visual qualities, not physical composition.
# These are category palettes, never source/model IDs or candidate domains.
_PALETTES = {
    'sofa': (['cream', 'beige', 'warm_gray'], ['fabric_look', 'wood_look'], ['clean_lines', 'soft_edges']),
    'armchair': (['beige', 'warm_gray'], ['fabric_look', 'wood_look'], ['clean_lines', 'soft_edges']),
    'coffee_table': (['light_brown', 'cream'], ['wood_look', 'stone_look'], ['rectangular', 'oval']),
    'side_table': (['light_brown', 'cream'], ['wood_look', 'stone_look'], ['simple', 'compact']),
    'nightstand': (['light_brown', 'cream'], ['wood_look'], ['rectangular', 'clean_lines']),
    'bed': (['beige', 'cream'], ['wood_look', 'fabric_look'], ['rectangular', 'simple_headboard']),
    'wardrobe': (['light_brown', 'cream'], ['wood_look'], ['rectangular', 'flat_front']),
    'bookcase': (['light_brown', 'cream'], ['wood_look'], ['rectangular', 'open_shelves']),
    'desk': (['light_brown', 'cream'], ['wood_look', 'metal_look'], ['rectangular', 'clean_lines']),
    'dining_table': (['light_brown', 'cream'], ['wood_look', 'stone_look'], ['rectangular', 'oval']),
    'dining_chair': (['beige', 'light_brown'], ['wood_look', 'fabric_look'], ['clean_lines', 'soft_edges']),
    'chair': (['beige', 'light_brown'], ['wood_look', 'fabric_look'], ['clean_lines']),
    'media_console': (['light_brown', 'cream'], ['wood_look'], ['low_rectangular', 'clean_lines']),
    'cabinet': (['cream', 'light_brown'], ['wood_look'], ['rectangular', 'flat_front']),
    'kitchen_counter': (['cream', 'warm_gray'], ['wood_look', 'stone_look'], ['rectangular', 'flat_front']),
    'upper_cabinet': (['cream', 'light_brown'], ['wood_look'], ['rectangular', 'flat_front']),
    'vanity': (['cream', 'light_brown'], ['wood_look', 'stone_look'], ['rectangular', 'clean_lines']),
    'lamp': (['cream', 'black'], ['metal_look', 'fabric_look'], ['simple', 'soft_shade']),
    'floor_lamp': (['cream', 'black'], ['metal_look', 'fabric_look'], ['slender', 'simple']),
    'table_lamp': (['cream', 'beige'], ['ceramic_look', 'fabric_look'], ['simple', 'soft_shade']),
    'rug': (['beige', 'cream', 'warm_gray'], ['textile_look'], ['rectangular', 'subtle_pattern']),
    'plant': (['green', 'cream'], ['foliage_look', 'ceramic_look'], ['natural', 'simple_pot']),
    'curtain': (['cream', 'beige'], ['textile_look'], ['plain', 'soft_folds']),
    'mirror': (['black', 'light_brown'], ['glass_look', 'wood_look'], ['simple_frame']),
    'television': (['black'], ['glass_look', 'metal_look'], ['flat_rectangular']),
    'refrigerator': (['white', 'gray'], ['metal_look'], ['rectangular', 'clean_lines']),
    'stove': (['black', 'gray'], ['metal_look', 'glass_look'], ['rectangular', 'clean_lines']),
    'cooktop': (['black', 'gray'], ['glass_look', 'metal_look'], ['flat_rectangular']),
    'range_hood': (['gray', 'black'], ['metal_look'], ['clean_lines']),
    'sink': (['white', 'gray'], ['ceramic_look', 'metal_look'], ['simple_basin']),
    'toilet': (['white'], ['ceramic_look'], ['simple', 'soft_edges']),
    'shower': (['gray', 'transparent'], ['glass_look', 'metal_look'], ['clean_lines']),
    'cup': (['cream', 'white'], ['ceramic_look', 'glass_look'], ['simple']),
}


def _labels(value):
    if isinstance(value, str):
        value = [value]
    if (not isinstance(value, list) or
            any(not isinstance(v, str) or not v.strip() for v in value)):
        raise ValueError('Appearance targets must be strings or lists of nonempty strings')
    return list(dict.fromkeys(v.strip() for v in value))


def _appearance(entity):
    requirements = entity.get('requirements', {})
    if not isinstance(requirements, dict):
        raise ValueError('Entity requirements must be a mapping')
    result = {}
    for owner in (requirements, entity):
        if 'appearance' not in owner:
            continue
        appearance = owner['appearance']
        if not isinstance(appearance, dict) or set(appearance) - set(DIMENSIONS):
            raise ValueError('Explicit appearance must map style_tags/colors/materials/shapes')
        result.update({key: _labels(value) for key, value in appearance.items()})
    return result


def _style_targets(style):
    if not style:
        return {}
    if isinstance(style, (str, list)):
        return {'style_tags': _labels(style)}
    if not isinstance(style, dict):
        raise ValueError('Style intent must be a string, string list or mapping')
    result = {key: _labels(style[key]) for key in DIMENSIONS if key in style}
    if 'style_tags' not in result:
        tags = []
        for key in ('name', 'design_style', 'compatible_labels'):
            if style.get(key):
                value = style[key]
                if key == 'compatible_labels' and isinstance(value, dict):
                    value = [label for label, weight in value.items()
                             if type(weight) in (int, float) and math.isfinite(weight) and weight > 0]
                tags.extend(_labels(value))
        if tags:
            result['style_tags'] = list(dict.fromkeys(tags))
    return result


def appearance_targets(style):
    """Extract only explicitly supplied dimensions, without palette defaults."""
    return copy.deepcopy(_style_targets(style))


def _entity_rows(document):
    rows = document.get('entities', [])
    if not isinstance(rows, list):
        raise ValueError('Entities must be a list')
    found = set()
    for entity in rows:
        if not isinstance(entity, dict) or not isinstance(entity.get('entity_id'), str) or not entity['entity_id']:
            raise ValueError('Entity requires a nonempty entity_id')
        if entity['entity_id'] in found:
            raise ValueError('Duplicate entity ID: ' + entity['entity_id'])
        found.add(entity['entity_id'])
    return rows


def _digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def build_style_plan(spec, request):
    """Build reusable appearance intent without mutating either input.

    Nonempty legacy request.style is retained verbatim as an explicit global
    requirement; recognized dimensions also override public spec.style targets.
    That legacy requirement must still be enforced by the caller. This adapter
    never writes a default native request.style or certifies any real asset.
    """
    global_targets = _style_targets(spec.get('style'))
    global_targets.update(_style_targets(request.get('style')))
    roles = {}
    for category, (colors, materials, shapes) in _PALETTES.items():
        roles[category] = dict(style_tags=['modern', 'contemporary'],
                               colors=list(colors), materials=list(materials), shapes=list(shapes))
        roles[category].update(copy.deepcopy(global_targets))
    from children_room_policy import is_children_room, PALETTE
    room_preferences={room['room_id']:copy.deepcopy(PALETTE)
                      for room in spec.get('rooms',[]) if is_children_room(room)}
    for target in room_preferences.values():
        target.update({key:copy.deepcopy(value) for key,value in global_targets.items()
                       if key!='style_tags' or request.get('style_policy','hard')=='hard'})
    overrides = {}
    for document in (spec, request):
        for entity in _entity_rows(document):
            appearance = _appearance(entity)
            if appearance:
                overrides.setdefault(entity['entity_id'], {}).update(appearance)
    semantic = {category: {key: sorted({v.casefold() for v in values})
                           for key, values in target.items()} for category, target in roles.items()}
    return dict(schema=SCHEMA, name='custom_design_intent' if global_targets else 'modern_warm_neutral',
                style_plan_id=_digest(dict(schema=SCHEMA, roles=semantic,
                    room_preferences={rid:{key:sorted(set(values)) for key,values in target.items()}
                                      for rid,target in room_preferences.items()},style_tag_match='any')),
                roles=roles, entity_overrides=overrides, room_preferences=room_preferences,
                appearance_preference_locks=[key for key in global_targets if key!='style_tags'],
                legacy_explicit_style=copy.deepcopy(request.get('style') or spec.get('style')),
                style_selection_mode='combination_first', style_tag_match='any',
                evidence_status='unknown', style_certified=False,
                scope='design_intent_not_asset_certification')


def needs_for_entity(plan, entity):
    """Return soft appearance preferences, hard overrides and a stable pair group.

    Deliberately omits ``style``: updating a retrieval need with this return value
    must neither switch on default native style certification nor erase an existing
    explicit request/spec style requirement. pair_group groups intent by plan,
    room and public category, without assigning or qualifying an asset.
    """
    if plan.get('schema') != SCHEMA:
        raise ValueError('Unsupported style combination schema')
    category = entity.get('category') or entity.get('role', '')
    target = copy.deepcopy(plan['roles'].get(category, {key: [] for key in DIMENSIONS}))
    target.update(copy.deepcopy(plan.get('room_preferences',{}).get(entity.get('room_id'),{})))
    explicit = copy.deepcopy(plan['entity_overrides'].get(entity.get('entity_id'), {}))
    explicit.update(_appearance(entity))
    target.update(copy.deepcopy(explicit))
    return dict(style_preferences={key: value for key, value in target.items() if value},
                explicit_appearance={key: value for key, value in explicit.items() if value},
                style_selection_mode='combination_first',
                appearance_preference_locks=copy.deepcopy(plan.get('appearance_preference_locks',[])),
                pair_group=_digest([plan['style_plan_id'], entity.get('room_id'), category]))
