"""Keep automatic furnishing goals distinct from an executable inventory.

An unavailable automatic goal is a recorded gap, never a reason to erase an
explicit pin, task, support dependency or authored relation. This module does
not certify source qualification, geometric fit or globally maximal packing.
"""
from __future__ import annotations

import copy
import hashlib
import json


EXHAUSTED = {'no_untried_qualified_metadata_candidates'}
_SUPPORT = ('supported_by_entity_id', 'support_entity_id', 'parent_entity_id')
_PINS = ('asset_id', 'record_id', 'source_sha256', 'asset_sha256', 'runtime_sha256',
         'canonical_transform', 'candidate_asset_ids', 'candidate_record_ids')


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
        ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def set_automatic_front_target(entity, target):
    """Add a soft generated facing target without replacing an authored one."""
    req=entity.setdefault('requirements',{})
    old=entity.get('front_target_entity_id')
    if old and req.get('automatic_front_target_entity_id')!=old:
        return
    entity['front_target_entity_id']=target
    req['automatic_front_target_entity_id']=target


def _refs(value, ids):
    if isinstance(value, str):
        return {value} & ids
    if isinstance(value, dict):
        return set().union(*(_refs(v, ids) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(_refs(v, ids) for v in value)) if value else set()
    return set()


def protected_entities(original):
    rows = {e['entity_id']:e for e in original['entities']}; ids=set(rows)
    protected={eid for eid,e in rows.items()
        if e.get('requirements',{}).get('best_effort_furnishing') is not True
        or any(e.get('requirements',{}).get(k) for k in
               ('appearance','suitability','required','must_include'))}
    protected.update(r['entity_id'] for r in original.get('furniture',[])
        if any(r.get(k) for k in _PINS))
    for key in ('tasks','required_entity_ids','reservations','task_contract_v16',
                'benchmark_episode_v16'):
        protected.update(_refs(original.get(key),ids))
    automatic=original.get('automatic_furnishing_relations',[])
    for relation in original.get('relations',[]):
        if relation not in automatic:
            protected.update(_refs(relation,ids))
    # Quantity goals and parser defaults are automatic inventory declarations.
    constraints={k:v for k,v in original.get('constraints',{}).items()
                 if k not in ('furnishing','input_room_connections','furnishing_fulfillment')}
    protected.update(_refs(constraints,ids))
    for zone in original.get('furnishing_zones',[]):
        if zone.get('required_seats') is not None:
            protected.update(_refs(zone.get('entity_ids'),ids))
    while True:
        before=set(protected)
        for eid in before:
            protected.update(rows[eid].get(k) for k in _SUPPORT
                             if rows[eid].get(k) in ids)
            target=rows[eid].get('front_target_entity_id')
            if (target in ids and rows[eid].get('requirements',{}).get(
                    'automatic_front_target_entity_id')!=target): protected.add(target)
        if before==protected:return protected


def effective_scene_spec(spec, request, ledger):
    result=copy.deepcopy(spec)
    kept={e['entity_id'] for e in request['entities']}
    result['entities']=[e for e in result.get('entities',[]) if e['entity_id'] in kept]
    for entity in result['entities']:
        if entity.get('front_target_entity_id') and entity['front_target_entity_id'] not in kept:
            entity.pop('front_target_entity_id')
    result.setdefault('constraints',{}).setdefault('furnishing',{})['fulfillment']=copy.deepcopy(ledger)
    return result


def function_coverage(original, present, *, stage):
    """Count room functions separately from asset instances and missing quantities."""
    program=original.get('constraints',{}).get('furnishing',{}).get('quantity_program',{})
    groups={};claimed=set();unclassified=[]
    for row in program.get('requirements',[]):
        # Older declarations may contain entity IDs without function labels.
        # Derive those groups from the original entities below.
        if not row.get('room_id') or not row.get('function'):continue
        key=(row['room_id'],row['function']);ids=set(row.get('entity_ids',[]))
        groups[key]=dict(ids=ids,target=row.get('target_count',row.get('required_count',1)))
        claimed|=ids
    for entity in original['entities']:
        eid=entity['entity_id']
        if eid in claimed:continue
        function=entity.get('furnishing_function') or entity.get('category') or entity.get('role')
        if not entity.get('room_id') or not function:
            unclassified.append(eid)
            continue
        key=(entity['room_id'],function)
        groups.setdefault(key,dict(ids=set(),target=1))['ids'].add(eid)
    rows=[dict(room_id=room,function=function,present_count=len(value['ids']&set(present)),
               target_count=value['target'],covered=bool(value['ids']&set(present)))
          for (room,function),value in sorted(groups.items())]
    unsupported=copy.deepcopy(program.get('coverage_gaps',[]))
    return dict(stage=stage,desired_function_count=len(rows)+len(unsupported),
                covered_function_count=sum(row['covered'] for row in rows),
                missing_function_count=sum(not row['covered'] for row in rows)+len(unsupported),
                functions=rows,unsupported_functions=unsupported,unclassified_entity_ids=sorted(unclassified),
                all_quantities_fulfilled=all(r['present_count']>=r['target_count'] for r in rows) and not unsupported and not unclassified)


def budget_gap_enabled(original):
    return original.get('constraints',{}).get('furnishing',{}).get('quantity_program',{}).get('residential_profile',{}).get('name')=='balanced_visual_v1'


def validate_budget_evidence(original, evidence):
    if not budget_gap_enabled(original) or not isinstance(evidence,dict):
        raise ValueError('Budget gap policy not enabled')
    maximum=evidence.get('declared_max_rounds')
    if (evidence.get('policy')!='balanced_optional_budget_v1'
        or evidence.get('original_request_sha256')!=fingerprint(original)
        or type(maximum) is not int or maximum<1
        or evidence.get('completed_rounds')!=maximum
        or evidence.get('status')!='retrieval_round_budget_reached'
        or fingerprint(evidence.get('qualified_request'))!=evidence.get('qualified_request_sha256')):
        raise ValueError('Invalid budget gap evidence')


def project_available_furnishing(request, spec, *, original=None, stop_reason=None, layout_omissions=None, budget_evidence=None):
    original=request if original is None else original
    layout_omissions=copy.deepcopy(layout_omissions or {})
    if layout_omissions:
        from layout_recovery_evidence import validate_layout_omissions
        validate_layout_omissions(original,layout_omissions)
    budget=stop_reason=='retrieval_round_budget_reached'
    if budget:
        validate_budget_evidence(original,budget_evidence)
        if fingerprint(request)!=budget_evidence['qualified_request_sha256']:
            raise ValueError('Qualified budget inventory changed')
    result=copy.deepcopy(request)
    entities={e['entity_id']:e for e in result['entities']}
    if set(entities)!={e['entity_id'] for e in original['entities']}:
        raise ValueError('Qualified furnishing inventory changed before fulfillment')
    ids=set(entities); protected=protected_entities(original)
    if budget:
        from layout_recovery_evidence import core_layout_entities
        protected |= core_layout_entities(original)
    rules={r['entity_id']:r for r in result['furniture']}
    omitted={eid:dict(reason='automatic_optional_unresolved_at_budget' if budget else 'no_qualified_source_after_candidate_exhaustion')
             for eid in ids if not rules.get(eid,{}).get('candidate_record_ids')}
    omitted.update({eid:dict(reason='optional_layout_unresolved',evidence=evidence)
                    for eid,evidence in layout_omissions.items()})
    # Deferred requirements recorded in the qualified goal (e.g. a kitchen sink
    # whose counter has no verified pairing component) keep their specific
    # reason; every recomputation of this ledger reproduces it from the goal.
    deferred=request.get('deferred_requirement_evidence') or {}
    if not isinstance(deferred,dict):
        raise ValueError('Invalid deferred requirement evidence')
    for eid,evidence in deferred.items():
        if (eid in omitted and omitted[eid].get('reason')=='no_qualified_source_after_candidate_exhaustion'
                and isinstance(evidence,dict) and evidence.get('reason')):
            omitted[eid]=copy.deepcopy(evidence)
    result.pop('deferred_requirement_evidence',None)
    for eid, entity in entities.items():
        intent = entity.get('attachment_intent') or {}
        unbound = intent.get('status') in {'parent_missing', 'parent_ambiguous', 'wall_anchor_required'}
        native_bound = (entity.get('furnishing_installation') or {}).get('status') == 'source_mount_type_bound_pending_native_geometry'
        if unbound and not native_bound:
            omitted[eid] = dict(reason='attachment_' + intent['status'],
                                layout_kind=intent.get('layout_kind'))
    while True:
        before=set(omitted)
        adaptive_config=original.get('search',{}).get('residential_soft_layout') or {}
        if adaptive_config.get('enabled',True) and adaptive_config.get('adaptive_relations'):
            for eid,entity in entities.items():
                if (entity.get('furnishing_function')=='work_surface' and eid not in protected
                        and not any(e.get('room_id')==entity.get('room_id') and e.get('furnishing_function')=='desk_seating' for e in entities.values())):
                    omitted.setdefault(eid,dict(reason='optional_workstation_partner_unavailable',entity_ids=[]))
                if entity.get('furnishing_function')!='desk_seating':continue
                parent=entity.get('front_target_entity_id')
                if parent not in entities:
                    if eid not in protected and not any(e.get('room_id')==entity.get('room_id') and e.get('furnishing_function')=='work_surface' for e in entities.values()):
                        omitted.setdefault(eid,dict(reason='optional_workstation_partner_unavailable',entity_ids=[]))
                    continue
                if entities[parent].get('furnishing_function')!='work_surface':continue
                if eid in omitted or parent in omitted:
                    for member,partner in ((eid,parent),(parent,eid)):
                        if member not in omitted and member not in protected:
                            omitted[member]=dict(reason='optional_workstation_partner_unavailable',entity_ids=[partner])
        for eid,entity in entities.items():
            missing=[entity[k] for k in _SUPPORT if entity.get(k) in omitted]
            if missing and eid not in omitted:
                omitted[eid]=dict(reason='support_parent_unavailable',entity_ids=sorted(set(missing)))
        if before==set(omitted):break
    unmet=protected & omitted.keys()
    if unmet:
        raise ValueError('Explicit furnishing requirement unavailable: '+', '.join(sorted(unmet)))
    kept=ids-omitted.keys()
    if not kept:raise ValueError('No qualified furnishing remains')
    relaxed=[]
    for eid in sorted(kept):
        e=entities[eid]
        for key in ('front_target_entity_id','face_target_slot_id'):
            if e.get(key) in omitted:
                relaxed.append(dict(entity_id=eid,field=key,target=e.pop(key)))
    result['entities']=[e for e in result['entities'] if e['entity_id'] in kept]
    result['furniture']=[r for r in result['furniture'] if r['entity_id'] in kept]
    result['relations']=[r for r in result.get('relations',[]) if not _refs(r,set(omitted))]
    if 'automatic_furnishing_relations' in result:
        result['automatic_furnishing_relations']=[r for r in result['automatic_furnishing_relations']
                                                 if not _refs(r,set(omitted))]
    for zone in result.get('furnishing_zones',[]):
        zone['entity_ids']=[eid for eid in zone.get('entity_ids',[]) if eid in kept]
    if 'furnishing_zones' in result:
        result['furnishing_zones']=[z for z in result['furnishing_zones'] if z['entity_ids']]
    if 'furnishing_layout' in result:
        layout=result['furnishing_layout']
        for key in ('anchored_entity_ids','unhandled_entity_ids'):
            if key in layout:layout[key]=[eid for eid in layout[key] if eid in kept]
        for key in ('conflicts','installation_blockers'):
            if key in layout:layout[key]=[row for row in layout[key] if row.get('entity_id') in kept]
    ledger=dict(schema='rhg.furnishing-fulfillment.v1',
        policy='pursue_all_automatic_targets_then_record_unavailable_items',
        stop_reason=stop_reason, desired_request_sha256=fingerprint(original),
        desired_entity_count=len(original['entities']), desired_entity_ids=sorted(ids),
        admitted_entity_count=len(kept), admitted_entity_ids=sorted(kept),
        protected_entity_ids=sorted(protected), omissions={eid:omitted[eid] for eid in sorted(omitted)},
        relaxed_automatic_references=relaxed,
        source_admission_qualified_by='dynamic_selection_not_this_projection',
        layout_qualified=False, maximal_packing_proven=False,
        automatic_gaps_trigger_retrieval_retry=False)
    if budget:
        ledger['budget_evidence']=copy.deepcopy(budget_evidence)
        ledger['candidate_exhaustion_proven']=False
    if layout_omissions:ledger['layout_omissions']=layout_omissions
    ledger['function_coverage']=function_coverage(original,kept,stage='source_admitted_not_layout_qualified')
    from furnishing_resolution import resolution_ledger
    ledger['resolution']=resolution_ledger(original,request,ledger)
    result.setdefault('constraints',{}).setdefault('furnishing',{})['fulfillment']=copy.deepcopy(ledger)
    return result,effective_scene_spec(spec,result,ledger),ledger


def finalize_exhausted_furnishing(request, spec, status, *, original=None):
    if status not in EXHAUSTED:return request,spec,None
    return project_available_furnishing(request,spec,original=original,stop_reason=status)


def _same_execution_after_ranking(expected, actual):
    """Permit generated preferences/reports, preserving source and authored inputs."""
    normalized=copy.deepcopy(actual)
    for key in ('furnishing_suitability','asset_diversity'):
        if key=='asset_diversity' and key in expected:
            continue  # Existing diversity policy is authored input.
        if key in expected:normalized[key]=copy.deepcopy(expected[key])
        else:normalized.pop(key,None)
    rules=normalized.get('furniture',[])
    if len(rules)!=len(expected.get('furniture',[])):return False
    for before,after in zip(expected['furniture'],rules):
        generated=any(after.get(k) is True for k in
            ('suitability_preference_generated','grouped_preference_generated'))
        authored=('preferred_candidate_record_ids' in before and not any(before.get(k) is True for k in
            ('suitability_preference_generated','grouped_preference_generated')))
        if generated and not authored:
            preferences=after.get('preferred_candidate_record_ids',[])
            if (not isinstance(preferences,list) or len(preferences)!=len(set(preferences))
                    or not set(preferences)<=set(before.get('candidate_record_ids',[]))):return False
            for key in ('preferred_candidate_record_ids','suitability_preference_generated','grouped_preference_generated'):
                if key in before:after[key]=copy.deepcopy(before[key])
                else:after.pop(key,None)
    return normalized==expected


def audit_saved_coverage(original, request, actual, ledger):
    """Compare saved inventory with both frozen execution and original goals."""
    desired={e['entity_id'] for e in original['entities']}
    admitted={e['entity_id'] for e in request['entities']}
    placed=set(actual)
    issues=[]
    if ledger.get('desired_request_sha256')!=fingerprint(original):
        issues.append('desired_request_fingerprint_changed')
    if set(ledger.get('desired_entity_ids',[]))!=desired:
        issues.append('desired_inventory_changed')
    if set(ledger.get('admitted_entity_ids',[]))!=admitted or placed!=admitted:
        issues.append('executable_or_saved_inventory_changed')
    if desired-admitted != set(ledger.get('omissions',{})):
        issues.append('unaccounted_missing_entities')
    layout_omissions=ledger.get('layout_omissions',{})
    if layout_omissions:
        from layout_recovery_evidence import validate_layout_omissions
        try:validate_layout_omissions(original,layout_omissions)
        except ValueError:issues.append('layout_omission_evidence_invalid')
        if set(layout_omissions)-(desired-admitted):issues.append('layout_omission_inventory_changed')
    budget_valid=False
    if ledger.get('stop_reason')=='retrieval_round_budget_reached':
        try:
            evidence=ledger.get('budget_evidence')
            validate_budget_evidence(original,evidence)
            expected,_,expected_ledger=project_available_furnishing(evidence['qualified_request'],{},original=original,
                stop_reason='retrieval_round_budget_reached',budget_evidence=evidence,layout_omissions=layout_omissions)
            if expected_ledger!=ledger or not _same_execution_after_ranking(expected,request):
                raise ValueError('Budget projection changed')
            budget_valid=True
        except (ValueError,KeyError,TypeError):issues.append('budget_gap_evidence_invalid')
    if desired-admitted and not budget_valid and ledger.get('stop_reason') not in EXHAUSTED|({'layout_recovery_optional_gap'} if layout_omissions else set()):
        issues.append('candidate_exhaustion_not_established')
    if protected_entities(original)-placed:
        issues.append('explicit_requirements_unmet')
    return dict(passed=not issues, issues=issues, desired_count=len(desired),
        admitted_count=len(admitted), saved_count=len(placed), unfilled_count=len(desired-placed),
        unfilled=copy.deepcopy(ledger.get('omissions',{})),
        automatic_gaps_trigger_retrieval_retry=False,
        function_coverage=function_coverage(original,placed,stage='saved_inventory_geometry_audited_separately'),
        all_targets_fulfilled=placed==desired, maximal_packing_proven=False)
