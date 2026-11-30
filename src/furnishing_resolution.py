"""Deterministic, inspectable goal -> qualified supply -> omission record.

No candidate is relabelled, prepared, or claimed selected by this recorder.
The actual saved asset choice belongs to the native selection audit.
"""
from __future__ import annotations
import copy
from furnishing_fulfillment import fingerprint

def resolution_ledger(original, qualified, fulfillment):
    entities={e['entity_id']:e for e in original['entities']}
    rules={r['entity_id']:r for r in qualified.get('furniture',[])}
    omissions=fulfillment.get('omissions',{})
    kept=set(fulfillment.get('admitted_entity_ids',[]))
    if set(entities) != kept|set(omissions) or kept&set(omissions):
        raise ValueError('resolution inventory not partitioned')
    if fulfillment.get('desired_request_sha256') != fingerprint(original):
        raise ValueError('resolution original request changed')
    rows=[]
    for eid,e in sorted(entities.items()):
        candidates=list(rules.get(eid,{}).get('candidate_record_ids') or [])
        rows.append(dict(entity_id=eid, requested=dict(room_id=e.get('room_id'),role=e.get('role'),
            category=e.get('category'),function=e.get('furnishing_function')),
            original_entity_sha256=fingerprint(e),
            qualified_candidate_record_ids=candidates,
            candidate_scope='already_qualified_domain_not_saved_asset_selection',
            compatible_substitution=dict(status='available_within_qualified_domain' if len(candidates)>1 else 'no_additional_qualified_option',
                policy='same_requirement_and_existing_qualification_only', new_preparation_attempts=0),
            simplification=dict(status='not_attempted',reason='no_independent_verified_simplification_contract'),
            outcome='omitted_with_reason' if eid in omissions else 'admitted_pending_layout',
            omission=copy.deepcopy(omissions.get(eid)),
            saved_selected_asset=None))
    return dict(schema='rhg.furnishing-resolution.v1',original_request_sha256=fingerprint(original),
        decision_order=['original_requirement','existing_qualified_compatible_supply','verified_simplification_if_available','reasoned_optional_omission'],
        stop_reason=fulfillment.get('stop_reason'),additional_preparation_budget=0,
        geometry_or_installation_checks_relaxed=False, original_requirements_preserved=True,entities=rows)
