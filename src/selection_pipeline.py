"""Compose discovery evidence, native-size preferences, and furniture sets."""
from __future__ import annotations

import copy
from pathlib import Path


def _audit_persisted_pool(request, catalog, session, *, index_path, seed):
    """Check only original ranked-domain membership; never rediscover or scope."""
    from style_candidate_pools import CandidatePoolSession, _snapshot
    from asset_retrieval_audit import _entity_role

    if (not isinstance(session, CandidatePoolSession) or not session._binding
            or len(session._binding) != 2 or not all(session._binding)
            or session.report is None or session.report.get('status') != 'ok'):
        raise ValueError('candidate_pool_persisted_binding_required')
    if session.seed != seed:
        raise ValueError('candidate_pool_seed_changed')
    if str(Path(index_path).resolve()) != session.index:
        raise ValueError('candidate_pool_snapshot_changed')
    try:
        if _snapshot(session.index, session.appearance_index) != session.snapshot:
            raise ValueError('candidate_pool_snapshot_changed')
    except OSError as exc:
        raise ValueError('candidate_pool_snapshot_changed') from exc
    domains = {row['entity_id']: row for row in session.report.get('needs', [])}
    definitions = {entity['entity_id']: entity for entity in request.get('entities', [])}
    rows = []
    for rule in request.get('furniture', []):
        eid = rule['entity_id']
        initial = session.initial.get(eid)
        domain = domains.get(eid)
        entity = definitions.get(eid)
        if initial is None or domain is None or entity is None:
            raise ValueError('candidate_pool_original_entity_missing: ' + eid)
        if (_entity_role(entity) != initial.get('role')
                or domain.get('role') != initial.get('role')
                or entity.get('room_id') != initial.get('room_id')
                or (initial.get('functional_role') is not None and
                    (entity.get('furnishing_function') or entity.get('procedural_kind')) != initial['functional_role'])):
            raise ValueError('candidate_pool_original_entity_scope_changed: ' + eid)
        allowed = {hit['asset_id'] for hit in domain.get('ranked_assets', [])}
        assets = set(rule.get('candidate_asset_ids', []))
        if rule.get('asset_id'):
            assets.add(rule['asset_id'])
        if initial.get('asset_id') and not assets <= {initial['asset_id']}:
            raise ValueError('candidate_pool_original_asset_pin_changed: ' + eid)
        refs = list(rule.get('candidate_record_ids', []))
        if rule.get('record_id') and rule['record_id'] not in refs:
            refs.append(rule['record_id'])
        original_pin=initial.get('asset_id')
        if not original_pin and len(initial.get('candidate_asset_ids',[]))==1:
            original_pin=initial['candidate_asset_ids'][0]
        certified_pins=[]
        if assets-allowed:
            if not original_pin or assets!={original_pin} or not refs:
                raise ValueError('outside_persisted_candidate_pool: ' + eid)
            from native_kitchen_contract import certificate
            for ref in refs:
                candidate=catalog.get(ref,{})
                if candidate.get('asset_id')!=original_pin or not certificate(candidate):
                    raise ValueError('outside_persisted_candidate_pool: ' + eid + '/' + ref)
                certified_pins.append(ref)
        selected = []
        for ref in refs:
            candidate = catalog.get(ref)
            if candidate is None:
                raise ValueError('candidate_pool_record_missing_from_catalog: ' + eid + '/' + ref)
            if candidate.get('pool_candidate_key', ref) != ref:
                raise ValueError('candidate_pool_record_identity_mismatch: ' + eid + '/' + ref)
            asset = candidate.get('asset_id')
            if asset not in assets:
                raise ValueError('candidate_pool_record_asset_domain_mismatch: ' + eid + '/' + ref)
            if asset not in allowed and ref not in certified_pins:
                raise ValueError('outside_persisted_candidate_pool: ' + eid + '/' + ref)
            selected.append(dict(record_id=ref, asset_id=asset))
        if any(ref not in refs for ref in rule.get('preferred_candidate_record_ids', [])):
            raise ValueError('candidate_pool_preference_outside_record_domain: ' + eid)
        rows.append(dict(certified_original_pin_record_ids=certified_pins,entity_id=eid, role=initial['role'], room_id=initial.get('room_id'),
            domain_style_ids=copy.deepcopy(initial.get('domain_style_ids', [])),
            persisted_ranked_asset_count=len(allowed), candidate_asset_ids=sorted(assets),
            candidate_record_ids=refs, selected=selected,
            preferred_candidate_record_ids=copy.deepcopy(rule.get('preferred_candidate_record_ids', []))))
    return dict(schema='rhg.persisted_candidate_pool_membership_audit.v1', status='passed', errors=[],
        scope='persisted same-case ranked pool membership, native qualification elsewhere',
        case_id=session._binding[0], request_fingerprint=session._binding[1], seed=session.seed,
        database=dict(path=session.index, appearance_index=session.appearance_index),
        database_snapshot=[list(row) for row in session.snapshot], entities=rows,
        raw_hits_are_admitted=False, native_qualification_checked=False, full_index_audit_repeated=False)


def optimize_selection(request, spec, catalog, *, index_path, seed, candidate_pool=None):
    from asset_retrieval_audit import audit_retrieval
    from furnishing_suitability import rank_furnishing
    from grouped_asset_preferences import group_asset_preferences

    before = copy.deepcopy(request)
    retrieval = (audit_retrieval(index_path, catalog, request) if candidate_pool is None else
                 _audit_persisted_pool(request, catalog, candidate_pool, index_path=index_path, seed=seed))
    ranked, suitability = rank_furnishing(request, spec, catalog)
    result, diversity = group_asset_preferences(ranked, catalog, suitability, seed=seed)
    old_rules = {r['entity_id']: r for r in before['furniture']}
    new_rules = {r['entity_id']: r for r in result['furniture']}
    if set(old_rules) != set(new_rules) or result['entities'] != before['entities']:
        raise ValueError('Selection policy changed the entity inventory')
    for eid, original in old_rules.items():
        for key in ('asset_id', 'record_id', 'source_sha256',
                    'candidate_asset_ids', 'candidate_record_ids'):
            if new_rules[eid].get(key) != original.get(key):
                raise ValueError('Selection policy changed a pin/domain: ' + eid + '/' + key)
        if (original.get('preferred_candidate_record_ids')
                and not original.get('suitability_preference_generated', False)
                and not original.get('grouped_preference_generated', False)
                and new_rules[eid]['preferred_candidate_record_ids'] != original['preferred_candidate_record_ids']):
            raise ValueError('Selection policy changed a caller preference: ' + eid)
    for key in ('tasks', 'relations', 'constraints', 'reservations', 'search',
                'collision_admission_policy', 'support_policy', 'floor_plan_sha256'):
        if result.get(key) != before.get(key):
            raise ValueError('Selection policy changed protected input: ' + key)
    if candidate_pool is not None:
        retrieval = _audit_persisted_pool(result, catalog, candidate_pool, index_path=index_path, seed=seed)
    return result, dict(retrieval=retrieval, suitability=suitability, diversity=diversity)
