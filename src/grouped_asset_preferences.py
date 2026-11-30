"""Reproducible soft source preferences, preserving furniture sets and pins.

Preferences never admit records or guarantee the solver's final choice. A set
shares a preferred source; room-to-room groups prefer unused source families
within the same size-cost cohort. Native qualification/backtracking still runs.
"""
from __future__ import annotations

import copy
import hashlib
import math


ROLE_ALIASES = {'nightstand': 'side_table', 'media_console': 'media_console',
                'stove': 'cooktop', 'kitchen_counter': 'kitchen_counter'}
SET_FUNCTIONS = {'dining_seating', 'outdoor_seating', 'bedside_surface',
                 'bedside_lighting'}
DEFAULT_ROLES = ['sofa', 'armchair', 'bed', 'wardrobe', 'side_table', 'lamp',
                 'desk', 'dining_chair', 'dining_table', 'plant', 'rug', 'bookcase']


def _role(entity):
    category = entity.get('category', entity.get('role', ''))
    return ROLE_ALIASES.get(category, category)


def _group(entity):
    function = entity.get('furnishing_function')
    role = _role(entity)
    if not function:
        if entity.get('category') == 'nightstand':
            function = 'bedside_surface'
        elif role == 'side_table' and entity.get('room_id') in ('master', 'guest', 'bedroom_3'):
            function = 'bedside_surface'
        elif role == 'lamp' and entity.get('room_id') in ('master', 'guest', 'bedroom_3'):
            function = 'bedside_lighting'
        elif role == 'dining_chair' and entity.get('room_id') == 'dining':
            function = 'dining_seating'
    if function in SET_FUNCTIONS:
        return (entity.get('room_id', ''), role, function)
    return (entity.get('room_id', ''), role, entity['entity_id'])


def group_asset_preferences(request, catalog, suitability_audit, *, seed, cohort_delta=.20):
    """Return copied request and receipt; all existing candidate domains survive.

    cohort_delta is a soft policy default in suitability cost units, not a
    dimensional/physics tolerance. User-authored preferred lists take priority.
    """
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError('Diversity seed must be an integer')
    if (isinstance(cohort_delta, bool) or not isinstance(cohort_delta, (int, float))
            or not math.isfinite(cohort_delta) or cohort_delta < 0):
        raise ValueError('Invalid suitability cohort delta')
    result = copy.deepcopy(request)
    receipt = dict(schema='rhg.grouped-asset-preferences.v1', enabled=False, seed=seed,
                   suitability_cohort_delta=cohort_delta, groups=[],
                   distinct_assets_guaranteed=False, final_selection='native_solver')
    if request.get('mode', 'pool') == 'locked':
        receipt['reason'] = 'locked_request_preserved'
        return result, receipt
    entities = {e['entity_id']: e for e in result['entities']}
    if len(entities) != len(result['entities']):
        raise ValueError('Duplicate entity ID')
    audit_rows = suitability_audit.get('entities', [])
    if isinstance(audit_rows, dict):
        audit_rows = [dict(v, entity_id=k) for k, v in audit_rows.items()]
    costs, eligible_records = {}, {}
    for row in audit_rows:
        eligible_records[row['entity_id']] = {c['record_id'] for c in row.get('candidates', [])
                                               if c.get('record_id') and c.get('eligible', True)}
        costs[row['entity_id']] = {c['record_id']: float(c['cost'])
                                  for c in row.get('candidates', [])
                                  if c.get('record_id') and isinstance(c.get('cost'), (int, float))
                                  and math.isfinite(c['cost'])}
    groups = {}
    for rule in result.get('furniture', []):
        if rule['entity_id'] not in entities:
            raise ValueError('Unknown furniture entity')
        groups.setdefault(_group(entities[rule['entity_id']]), []).append(rule)
    fixed = {e['entity_id']: e for e in result.get('search_constraints', {}).get('fixed_entities', [])}
    family_uses, source_uses = {}, {}
    draw = lambda group, source: hashlib.sha256(repr((seed, group, source)).encode()).hexdigest()
    for group, rules in sorted(groups.items()):
        allowed = {}
        editable = []
        for rule in rules:
            eid = rule['entity_id']
            records = rule.get('candidate_record_ids', [])
            assets = {rule['asset_id']} if rule.get('asset_id') else set(rule.get('candidate_asset_ids', []))
            domain = [r for r in records if r in catalog and (not assets or catalog[r]['asset_id'] in assets)
                      and (eid not in eligible_records or r in eligible_records[eid])]
            fixed_rule = fixed.get(eid, {})
            pinned_record = rule.get('record_id') or fixed_rule.get('record_id')
            pinned_asset = fixed_rule.get('asset_id')
            if pinned_record:
                domain = [r for r in domain if r == pinned_record]
            if pinned_asset:
                domain = [r for r in domain if catalog[r]['asset_id'] == pinned_asset]
            prefs = rule.get('preferred_candidate_record_ids', [])
            if eid in fixed or rule.get('fixed') or entities[eid].get('fixed'):
                allowed[eid] = domain
            elif ('preferred_candidate_record_ids' in rule
                    and not rule.get('suitability_preference_generated')):
                allowed[eid] = [r for r in prefs if r in domain]
            else:
                allowed[eid] = domain
                editable.append(rule)
        common_sources = None
        for domain in allowed.values():
            sources = {catalog[r]['asset_id'] for r in domain}
            common_sources = sources if common_sources is None else common_sources & sources
        source_scores = {}
        for source in common_sources or ():
            score = 0.
            for rule in rules:
                eid = rule['entity_id']
                score += min(costs.get(eid, {}).get(r, 0.) for r in allowed[eid]
                             if catalog[r]['asset_id'] == source)
            source_scores[source] = score / len(rules)
        first_source = None
        family = None
        repeat_reason = None
        if source_scores:
            best = min(source_scores.values())
            def rank(source):
                candidate = next(catalog[r] for rows in allowed.values() for r in rows
                                 if catalog[r]['asset_id'] == source)
                family = (candidate.get('shape_family') or {}).get('family_id') or source
                return (source_scores[source] > best + cohort_delta,
                        family_uses.get(family, 0), source_uses.get(source, 0),
                        source_scores[source], draw(group, source))
            first_source = min(source_scores, key=rank)
            representative = next(catalog[r] for rows in allowed.values() for r in rows
                                  if catalog[r]['asset_id'] == first_source)
            family = (representative.get('shape_family') or {}).get('family_id') or first_source
            if family_uses.get(family, 0):
                repeat_reason = 'no_distinct_family_in_suitability_cohort'
            family_uses[family] = family_uses.get(family, 0) + 1
            source_uses[first_source] = source_uses.get(first_source, 0) + 1
        for rule in editable:
            eid = rule['entity_id']
            domain = allowed[eid]
            rule['preferred_candidate_record_ids'] = sorted(domain, key=lambda r: (
                catalog[r]['asset_id'] != first_source,
                costs.get(eid, {}).get(r, 0.), draw(group, catalog[r]['asset_id']), r))
            rule['grouped_preference_generated'] = True
        receipt['groups'].append(dict(group=list(group), entity_ids=sorted(allowed),
            preferred_source=first_source, preferred_family=family,
            candidate_source_count=len(source_scores), repeat_reason=repeat_reason,
            shared_source_available=bool(common_sources),
            user_preferences_preserved=len(rules) - len(editable)))
    result.setdefault('asset_diversity', dict(roles=DEFAULT_ROLES[:], seed=seed))
    receipt['enabled'] = bool(result['asset_diversity'].get('roles'))
    receipt['native_policy'] = copy.deepcopy(result['asset_diversity'])
    return result, receipt
