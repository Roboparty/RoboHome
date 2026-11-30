"""Return native layout failures to the same generation's saved candidate lists.

Search budgets are incomplete evidence. Trying another candidate never declares
an asset globally invalid and never authorizes silently removing a furnishing.
Every retry has its own immutable request, runtime, selection and execution.
"""
from __future__ import annotations

import copy
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import math
import layout_failure_memory


LAYOUT_FAILURES = {'search_budget_exhausted', 'infeasible_on_declared_pose_grid'}
# After this many replacement attempts in one room that keeps exhausting its
# search budget, an optional (best-effort) item may be recorded as a layout gap
# before more replacements are tried. Protected items are never omitted.
BUDGET_OMISSION_MIN_ATTEMPTS = 3
EARLY_OMISSION_BASIS = 'repeated_room_layout_failure'


def early_omission_min_attempts():
    """[claude] Opt-in early optional omission threshold; None keeps the old order."""
    raw = os.environ.get('RHG_EARLY_OMISSION_MIN_ATTEMPTS', '').strip()
    if raw in ('', '0'):
        return None
    value = int(raw)
    if not 1 <= value <= 64:
        raise ValueError('invalid_early_omission_min_attempts')
    return value


class ReplacementPoolExhausted(ValueError):
    """No qualified alternative for required furniture, without dropping it."""
    def __init__(self, entity_ids):
        self.entity_ids = sorted(set(entity_ids))
        super().__init__('layout_recovery_candidates_exhausted: '+', '.join(self.entity_ids))


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n')
    temporary.replace(path)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def find_layout_failure(output):
    paths = sorted(Path(output).glob('chain/round_*/attempt_*/generated/*/joint_search_report.json'))
    if not paths:
        return None
    path = paths[-1]
    report = read(path)
    if report.get('passed') is True or report.get('status') not in LAYOUT_FAILURES:
        return None
    attempt = path.parents[2]
    for result_path in (Path(output)/'result.json',Path(output)/'chain/result.json',attempt.parent/'result.json'):
        if not result_path.is_file():
            raise ValueError('layout_recovery_infrastructure_receipt_missing: '+str(result_path))
        terminal=read(result_path)
        if terminal.get('status')!='generation_failed' or terminal.get('inputs_unchanged') is not True:
            raise ValueError('layout_recovery_infrastructure_failure: '+str(result_path))
    commands=[read(attempt.parent/'result.json').get('command',{})]
    receipt_path=attempt/'native_stage_00.receipt.json'
    if not receipt_path.is_file():
        raise ValueError('layout_recovery_infrastructure_receipt_missing: '+str(receipt_path))
    commands.append(read(receipt_path))
    if any(c.get('timed_out') is not False or c.get('cleanup_passed') is not True
           or c.get('cleanup',{}).get('complete') is not True
           or type(c.get('exit_code')) is not int or c['exit_code']<=0 for c in commands):
        raise ValueError('layout_recovery_infrastructure_command_not_cleanly_finished')
    request = attempt/'request.json'
    bound = request.is_file() and report.get('request_sha256') == sha(request)
    eligible = path.parent/'eligible_scene_request.json'
    eligibility = path.parent/'candidate_eligibility_report.json'
    if not bound and eligible.is_file() and eligibility.is_file() and request.is_file():
        evidence = read(eligibility)
        bound = (report.get('request_sha256') == sha(eligible)
                 and evidence.get('passed') is True
                 and evidence.get('input_request_sha256') == sha(request)
                 and Path(evidence.get('input_request', '')).resolve() == request.resolve())
    if not bound:
        raise ValueError('layout_feedback_request_binding_invalid: '+str(path))
    return dict(report=report, path=str(path), sha256=sha(path), attempt=str(attempt))


def _references(value, ids):
    if isinstance(value, str):
        return [value] if value in ids else []
    if isinstance(value, dict):
        return [eid for item in value.values() for eid in _references(item, ids)]
    if isinstance(value, list):
        return [eid for item in value for eid in _references(item, ids)]
    return []


def _functional_fair_priority(priority, related, entities, scope, attempts):
    """Rotate declared functional neighbours, without changing source domains.

    Only explicit top-level same-room front-target links participate. Merely
    sharing a room/category is not evidence of a functional dependency.
    Connected-component traversal is bounded by the finite entity inventory.
    """
    adjacency = {eid: set() for eid in scope}
    for eid in scope:
        target = entities[eid].get('front_target_entity_id')
        if (isinstance(target, str) and target in scope and target != eid
                and entities[target].get('room_id') == entities[eid].get('room_id')):
            adjacency[eid].add(target)
            adjacency[target].add(eid)
    neighbourhood = set(related) & scope
    pending = sorted(neighbourhood)
    for eid in pending:
        for peer in sorted(adjacency[eid] - neighbourhood):
            neighbourhood.add(peer)
            pending.append(peer)
    # An isolated conflict entity alone must not change existing prioritisation.
    if not any(adjacency[eid] for eid in neighbourhood):
        return priority, []
    rank = {eid: i for i, eid in enumerate(priority)}
    focused = sorted(neighbourhood, key=lambda eid: (attempts[eid], rank[eid]))
    return focused + [eid for eid in priority if eid not in neighbourhood], focused


def _starved_empty_domain_priority(priority, related, entities, scope, attempts, failed):
    """Give an untried explicit functional peer one turn after repeated replacements.

    Conflict counts measure search visits, not causal responsibility. An entity
    with no native poses can receive few visits behind other search branches.
    Require current empty-domain evidence and a declared same-room front link;
    do not infer neighbours from proximity, category, or room membership alone.
    """
    observed = set(related) & scope
    if not observed or max(attempts[eid] for eid in observed) < 2:
        return priority, []
    empty = {r.get('entity_id') for r in failed.get('conflict_evidence', [])
             if r.get('reason') == 'no_native_pose_domain' and r.get('count', 0) > 0}
    fair, _ = _functional_fair_priority(priority, related, entities, scope, attempts)
    starved = []
    for eid in fair:
        if eid not in empty or attempts[eid]:
            continue
        peers = {other for other in observed if other != eid and
                 (entities[eid].get('front_target_entity_id') == other or
                  entities[other].get('front_target_entity_id') == eid) and
                 entities[other].get('room_id') == entities[eid].get('room_id')}
        if any(attempts[peer] for peer in peers):
            starved.append(eid)
    return starved + [eid for eid in priority if eid not in starved], starved



CONTEXT_MEMORY_SCHEMA = 'rhg.layout-context-memory.v1'
CONTEXT_DEFAULT_MAX_ATTEMPTS = 32


def _layout_context_key(original, selected, domains, eid):
    """A failed choice applies only with identical retained room members/rules."""
    entities = {e['entity_id']: e for e in selected['entities']}
    room = entities[eid]['room_id']
    room_ids = {i for i, e in entities.items() if e['room_id'] == room}
    context = dict(original=original, changed_entity_id=eid,
        entities=sorted((entities[i] for i in room_ids), key=lambda e:e['entity_id']),
        retained=sorted((r for r in selected['furniture']
                         if r['entity_id'] in room_ids and r['entity_id'] != eid),
                        key=lambda r:r['entity_id']),
        domains={i:list(domains.get(i, ())) for i in sorted(room_ids)})
    return hashlib.sha256(json.dumps(context, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _contextual_layout_exclusions(original, selected, domains, excluded, history, members):
    """Release only exclusions introduced by this policy; keep source failures.

    Active entries name exclusions currently owned by layout recovery. Once an
    entry is released, a source qualification failure re-adding that asset is
    unowned and therefore remains a hard exclusion on later calls.
    """
    previous = next((r.get('recovery_plan', {}) for r in reversed(history)
                     if r.get('recovery_plan')), {})
    state = copy.deepcopy(previous.get('layout_context_state',
        dict(schema=CONTEXT_MEMORY_SCHEMA, failures=[], active=[])))
    if state.get('schema') != CONTEXT_MEMORY_SCHEMA:
        raise ValueError('invalid_layout_context_memory_schema')
    for field in ('failures', 'active'):
        if not isinstance(state.get(field), list):
            raise ValueError('invalid_layout_context_memory_entries')
        for row in state[field]:
            if (not isinstance(row, dict) or set(row) != {'entity_id','asset_id','context'}
                    or not all(isinstance(v,str) and v for v in row.values())
                    or len(row['context']) != 64):
                raise ValueError('invalid_layout_context_memory_entry')
    effective = {eid:set(values) for eid,values in excluded.items()}
    active_before = {(r['entity_id'],r['asset_id']) for r in state['active']}
    hard = {(eid,aid) for eid,values in effective.items() for aid in values
            if (eid,aid) not in active_before}
    contexts = {eid:_layout_context_key(original,selected,domains,eid) for eid in members}
    active, released = [], []
    for row in state['active']:
        eid,aid = row['entity_id'],row['asset_id']
        if aid not in effective.get(eid,set()):
            continue
        if eid in contexts and row['context'] != contexts[eid]:
            effective[eid].discard(aid)
            released.append(dict(row, reason='retained_room_context_changed'))
        else:
            active.append(row)
    # Never revisit a failed replacement in the same retained context. This is
    # separate from the existing controller's full-combination duplicate guard.
    for row in state['failures']:
        eid,aid = row['entity_id'],row['asset_id']
        if (contexts.get(eid) == row['context'] and (eid,aid) not in hard):
            effective.setdefault(eid,set()).add(aid)
            if row not in active:active.append(copy.deepcopy(row))
    state['active'] = active
    return {eid:sorted(values) for eid,values in effective.items() if values}, state, contexts, released


def _remember_layout_exclusion(state, eid, assets, context):
    for aid in sorted(assets):
        row = dict(entity_id=eid,asset_id=aid,context=context)
        if row not in state['failures']:state['failures'].append(copy.deepcopy(row))
        state['active'] = [r for r in state['active']
                           if (r['entity_id'],r['asset_id']) != (eid,aid)]
        state['active'].append(row)


def _independent_empty_table_domain(selected, report, failed):
    """Recognize only a singleton ordinary table that never yielded a pose.

    Native table placement precedes its child chairs. With no support/layout
    parent and no special layout kind, its domain uses its own source and fixed
    room/zone/structural constraints. Child-chair rotation cannot change it.
    This changes retry priority only; it is not a global source rejection.
    """
    if (report.get('status') != 'infeasible_on_declared_pose_grid'
            or type(failed.get('nodes')) is not int or failed['nodes'] != 0
            or type(failed.get('backtracks')) is not int or failed['backtracks'] != 0
            or failed.get('budget_exhausted') is not False):
        return None
    rejections = failed.get('rejections', {})
    if (set(rejections) != {'no_native_pose_domain'}
            or type(rejections['no_native_pose_domain']) is not int
            or rejections['no_native_pose_domain'] <= 0):
        return None
    conflict = failed.get('last_conflict', {})
    eid = conflict.get('entity_id')
    if conflict.get('reason') != 'no_native_pose_domain' or conflict.get('support_parent'):
        return None
    current = next((e for e in selected.get('entities', []) if e['entity_id'] == eid), None)
    native = next((e for e in report.get('original_entities', []) if e['entity_id'] == eid), None)
    for entity in (current, native):
        if (not entity or entity.get('role') != 'dining_table'
                or entity.get('room_id') != failed['room_id']
                or entity.get('category', 'dining_table') != 'dining_table'
                or entity.get('procedural_kind', 'dining_table') != 'dining_table'
                or any(entity.get(k) for k in ('supported_by_entity_id', 'support_entity_id',
                    '_layout_parent_id', '_layout_kind', '_layout_targets', 'front_target_entity_id',
                    'layout_relation', 'layout_kind'))):
            return None
    rule = next((r for r in selected.get('furniture', []) if r['entity_id'] == eid), {})
    if (rule.get('candidate_asset_ids') != [conflict.get('asset_id')]
            or len(rule.get('candidate_record_ids', [])) != 1
            or report.get('domain_sizes', {}).get(eid) != 1):
        return None
    evidence = failed.get('conflict_evidence', [])
    if not evidence or any(row.get('reason') != 'no_native_pose_domain'
            or row.get('entity_id') != eid or row.get('entity_ids') != [eid]
            for row in evidence):
        return None
    return eid


def _dining_group_failure(original, selected, report, failed):
    """Conservative current-report evidence for one explicit chair/table group."""
    if (report.get('status') != 'infeasible_on_declared_pose_grid'
            or failed.get('budget_exhausted') is not False):
        return None
    entities = {e['entity_id']: e for e in selected['entities']}
    authored = {e['entity_id']: e for e in original['entities']}
    room = failed['room_id']
    if room != 'dining':  # native canonical dining room; other rooms keep prior policy
        return None
    rejections = failed.get('rejections')
    if (not isinstance(rejections, dict) or not rejections
            or any(type(count) is not int or count < 0
                   or (count > 0 and reason not in {'furniture_collision', 'chair_symmetry'})
                   for reason, count in rejections.items())
            or rejections.get('furniture_collision', 0) <= 0):
        return None
    evidence = failed.get('conflict_evidence', [])
    if not evidence or any(r.get('reason') not in {'furniture_collision', 'chair_symmetry'} for r in evidence):
        return None
    collisions = [r for r in evidence if r.get('reason') == 'furniture_collision']
    if not collisions:
        return None
    participants = set()
    for row in evidence:
        ids = row.get('entity_ids', [])
        if (not isinstance(ids, list) or len(ids) != 2 or len(set(ids)) != 2
                or type(row.get('count')) is not int or row['count'] <= 0):
            return None
        participants.update(ids)
    peers = [entities.get(eid, {}) for eid in participants]
    if any(e.get('room_id') != room or e.get('role') != 'dining_chair' for e in peers):
        return None
    targets = {e.get('front_target_entity_id') for e in peers}
    if len(targets) != 1 or None in targets:
        return None
    target = next(iter(targets))
    table = entities.get(target, {})
    if table.get('room_id') != room or table.get('role') != 'dining_table':
        return None
    chairs = sorted(eid for eid,e in entities.items() if e.get('room_id') == room
                    and e.get('role') == 'dining_chair' and e.get('front_target_entity_id') == target)
    original_chairs = sorted(eid for eid,e in authored.items() if e.get('room_id') == room
                    and e.get('role') == 'dining_chair' and e.get('front_target_entity_id') == target)
    if (chairs != original_chairs or len(chairs) < 2 or target not in authored
            or authored[target].get('room_id') != room or authored[target].get('role') != 'dining_table'):
        return None
    pin = next((r for r in original['furniture'] if r['entity_id'] == target), {})
    if (not pin or any(pin.get(k) for k in ('asset_id','record_id','source_sha256','asset_sha256',
            'runtime_sha256','canonical_transform','candidate_record_ids'))
            or len(pin.get('candidate_asset_ids', [])) == 1):
        return None
    for request in (original, selected):
        if any(r.get('entity_id') == target for r in (request.get('search_constraints') or {}).get('fixed_entities', [])):
            return None
    rule = next((r for r in selected['furniture'] if r['entity_id'] == target), {})
    if len(rule.get('candidate_asset_ids', [])) != 1 or len(rule.get('candidate_record_ids', [])) != 1:
        return None
    identity = dict(room_id=room, table_id=target, chair_ids=chairs,
                    original_entities=[authored[eid] for eid in [target]+chairs], original_rule=pin,
                    table_assets=rule['candidate_asset_ids'], table_records=rule['candidate_record_ids'])
    key = hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    return dict(schema='rhg.dining-group-collision.v1', context_sha256=key,
                room_id=room, table_id=target, chair_ids=chairs,
                reason='only_explicit_group_chair_pair_collisions')


def _dining_group_fair_ready(evidence, history, attempts):
    """Require a complete replacement round backed by consecutive group evidence."""
    if evidence is None or attempts[evidence['table_id']]:
        return False
    changed, count = set(), 0
    for index, row in enumerate(reversed(history)):
        plan = row.get('recovery_plan')
        if not plan and index == 0:  # current failed attempt, before its decision
            continue
        if (not plan or plan.get('status') != 'retry_same_style_function_pool'
                or plan.get('dining_group_failure') != evidence):
            break
        eid = plan.get('changed_entity_id')
        prepared = row.get('preparation_attempts') or []
        if (eid not in evidence['chair_ids'] or not prepared
                or prepared[-1].get('status') != 'prepared'
                or prepared[-1].get('changed_entity_id') != eid):
            break
        changed.add(eid)
        count += 1
    return count >= 2 and set(evidence['chair_ids']) <= changed


def plan_recovery(*args, policy=None, **kwargs):
    """[claude C13] Resolve the policy once (explicit value from a proof wins over env) and record it in
    omission plans, so every replay of an omission uses the live decision's policy."""
    policy = os.environ.get('RHG_LAYOUT_RECOVERY_POLICY', 'conflict_weighted') if policy is None else policy
    plan = _plan_recovery(*args, policy=policy, **kwargs)
    if plan.get('status') == 'retry_with_recorded_layout_gap':
        plan['layout_recovery_policy'] = policy
    return plan


def _plan_recovery(original, selected, report, domains, excluded, *, history=(), unavailable_replacements=(), history_counts=None, bedside_priority=None, early_min_attempts=None, policy=None, skip_omission_ids=(), compact_selected=None, compact_room_types=None):
    from layout_recovery_evidence import structural_participants, optional_omission as _optional_omission
    skip_omission_ids = frozenset(skip_omission_ids)
    def optional_omission(*args, **kwargs):
        # [claude C13] an omission whose proof was rejected in this choice loop is not offered again
        found = _optional_omission(*args, **kwargs)
        return None if found and set(found[1]) & skip_omission_ids else found
    policy = os.environ.get('RHG_LAYOUT_RECOVERY_POLICY', 'conflict_weighted') if policy is None else policy
    if policy not in {'conflict_weighted', 'functional_fair_v1', 'functional_context_v2', 'functional_context_v3', 'stable_group_v1'}:
        raise ValueError('unsupported_layout_recovery_policy:' + policy)
    base = dict(infeasibility_proven=False, inventory_reduction_allowed=False,
                candidate_exclusions_scope='this_case_and_current_layout_search_branch')
    if report.get('passed') is True or report.get('status') not in LAYOUT_FAILURES:
        return dict(base, status='not_a_candidate_layout_failure')
    entities = {e['entity_id']: e for e in selected['entities']}
    rules = {r['entity_id']: r for r in selected['furniture']}
    original_rules = {r['entity_id']: r for r in original['furniture']}
    failed = [r for r in report.get('rooms', []) if r.get('passed') is False]
    if len(failed) != 1:
        return dict(base, status='ambiguous_failed_room')
    room = failed[0]['room_id']
    compact_source = compact_selected or selected
    compact_enabled = os.environ.get('RHG_COMPACT_KITCHEN') == '1'
    if compact_enabled and compact_selected is None:
        # Omission proofs replay from the saved selection and request-bound
        # report; the report retains the actual native level if selection lags.
        effective_search = report.get('effective_policies', {}).get('search', {})
        if 'compact_kitchen' in effective_search:
            compact_source = dict(selected, search=dict(selected.get('search', {}),
                compact_kitchen=copy.deepcopy(effective_search['compact_kitchen'])))
    compact_failure = (compact_enabled
                       and _is_kitchen_failure(original, compact_source, failed[0], compact_room_types))
    if compact_failure:
        # Keep the current kitchen assets through all three relaxation levels,
        # before replacements or optional omissions can change the inventory.
        compact_plan = _compact_kitchen_retry_plan(original, compact_source, failed[0], excluded,
            dict(base, status='layout_candidates_exhausted', failed_room_id=room,
                 native_failure_status=report['status']), compact_room_types)
        if compact_plan['status'] == 'retry_with_compact_kitchen':
            return compact_plan
    affected = {eid for eid, e in entities.items() if e['room_id'] == room}
    related = list(dict.fromkeys(_references(failed[0].get('last_conflict', {}), affected)))
    attempts = Counter(row.get('recovery_plan', {}).get('changed_entity_id') for row in history
                       if row.get('recovery_plan', {}).get('failed_room_id') == room)
    attempts.update((history_counts or {}).get(room,{}))
    # A collision/relation involves a combination. Repeatedly replacing only
    # its first entity can exhaust a large pool while the other participant
    # remains unsuitable for this layout. Rotate measured conflict participants
    # before considering unrelated furniture; preserve initial priority on ties.
    related.sort(key=lambda eid: attempts[eid])
    counts=Counter()
    observed=[]
    for evidence in failed[0].get('conflict_evidence',[]):
        ids=evidence.get('entity_ids')
        count=evidence.get('count')
        if (not isinstance(ids,list) or not ids or any(not isinstance(eid,str) or eid not in affected for eid in ids)
                or type(count) is not int or count<=0):
            raise ValueError('invalid_room_conflict_evidence')
        for eid in dict.fromkeys(ids):
            counts[eid]+=count
            if eid not in observed:observed.append(eid)
    if observed:
        # Last-conflict describes only the final backtracking branch. Use all
        # observed blockers, balancing repeated choices within each support pair.
        observed.sort(key=lambda eid: -counts[eid]/(1+attempts[eid]))
        related=observed+[eid for eid in related if eid not in counts]
        base.update(conflict_priority_basis='search_wide_conflict_counts',conflict_counts=dict(counts))
    structural = structural_participants(report, entities)
    scope = affected if structural is None else structural & affected
    priority = [eid for eid in related if eid in scope] + sorted(scope-set(related), key=lambda eid: (attempts[eid], eid))
    base['conflict_scope'] = 'structural_participants_and_support_parents' if structural is not None else 'failed_room'
    # Keep the existing optional-omission decision unchanged; this switch only
    # changes which admissible candidate replacement is attempted first.
    omission_priority = priority
    neighbourhood = []
    group_fair = False
    if policy == 'stable_group_v1':
        group = _dining_group_failure(original, selected, report, failed[0])
        if group is not None:
            base['dining_group_failure'] = group
            group_fair = _dining_group_fair_ready(group, history, attempts)
            if group_fair:
                base['stable_group_retry_reason'] = 'repeated_chair_collisions_after_each_chair_replaced'
    if policy in {'functional_fair_v1', 'functional_context_v2', 'functional_context_v3'} or group_fair:
        base['recovery_priority_policy'] = policy
        if structural is None:
            priority, neighbourhood = _functional_fair_priority(
                priority, related, entities, scope, attempts)
            if neighbourhood:
                base.update(functional_neighbourhood=neighbourhood,
                            functional_attempt_counts={eid: attempts[eid] for eid in neighbourhood},
                            replacement_priority=list(priority))
    if policy == 'stable_group_v1' and not group_fair and structural is None:
        priority, starved = _starved_empty_domain_priority(
            priority, related, entities, scope, attempts, failed[0])
        if starved:
            base.update(functional_starvation_retry='untried_linked_empty_pose_domain_after_repeated_replacements',
                        functional_starvation_candidates=starved, replacement_priority=list(priority))
    if policy == 'stable_group_v1' and structural is None and bedside_priority:
        parent = bedside_priority.get('parent_entity_id')
        child = bedside_priority.get('child_entity_id')
        if (parent in scope and child in scope and entities[child].get('front_target_entity_id') == parent
                and bedside_priority.get('preferred_asset_ids')):
            priority = [parent] + [eid for eid in priority if eid != parent]
    if policy == 'functional_context_v3':
        empty_actor = _independent_empty_table_domain(selected, report, failed[0])
        if empty_actor is not None:
            priority = [empty_actor]
            base.update(replacement_priority=list(priority),
                        independent_empty_domain_entity_id=empty_actor,
                        empty_domain_scope='current_single_record_and_fixed_layout_context_only',
                        empty_domain_retry_reason='child_chair_changes_cannot_change_ordinary_table_pose_domain')
    if compact_failure:
        empty = {eid for evidence in failed[0].get('conflict_evidence', [])
                 if evidence.get('reason') == 'no_native_pose_domain' and evidence.get('count', 0) > 0
                 for eid in ([evidence['entity_id']] if evidence.get('entity_id')
                             else evidence['entity_ids'])}
        empty_priority = [eid for eid in priority if eid in empty]
        if empty_priority:
            priority = empty_priority + [eid for eid in priority if eid not in empty]
            base['empty_domain_priority'] = empty_priority
            if 'replacement_priority' in base:
                base['replacement_priority'] = list(priority)
    context_state, contexts = None, {}
    if policy in {'functional_context_v2', 'functional_context_v3'}:
        raw_limit = os.environ.get('RHG_LAYOUT_CONTEXT_MAX_ATTEMPTS', str(CONTEXT_DEFAULT_MAX_ATTEMPTS))
        try:context_limit = int(raw_limit)
        except (TypeError,ValueError):raise ValueError('invalid_layout_context_attempt_budget')
        if not 1 <= context_limit <= 256:raise ValueError('invalid_layout_context_attempt_budget')
        excluded,context_state,contexts,released = _contextual_layout_exclusions(
            original,selected,domains,excluded,history,neighbourhood)
        base.update(layout_context_state=context_state,
                    context_released_exclusions=released,
                    candidate_exclusions_scope='source_exclusions_plus_recorded_layout_context',
                    layout_context_max_attempts=context_limit)
        if sum(attempts.values()) >= context_limit:
            return dict(base,status='contextual_layout_attempt_budget_exhausted',
                        failed_room_id=room,native_failure_status=report['status'])
    fixed = {}
    passed_rooms = {r['room_id'] for r in report['rooms'] if r.get('passed') is True}
    for rid, rows in report.get('completed_room_assignments', {}).items():
        if rid not in passed_rooms:
            raise ValueError('completed_room_not_passed')
        for eid, row in rows.items():
            pose = copy.deepcopy(row['pose'])
            if (eid not in entities or entities[eid]['room_id'] != rid
                    or pose.get('entity_id') != eid or pose.get('room_id') != rid
                    or row['asset_id'] not in rules[eid]['candidate_asset_ids']
                    or row.get('record_id') not in rules[eid]['candidate_record_ids']):
                raise ValueError('completed_room_selection_mismatch')
            pose.update({k: copy.deepcopy(v) for k, v in row.items() if k != 'pose'})
            fixed[eid] = pose
    fixed.update({r['entity_id']: copy.deepcopy(r) for r in
                  original.get('search_constraints', {}).get('fixed_entities', [])})
    room_attempts = sum(n for eid, n in attempts.items() if eid is not None)
    budget_failure = (report.get('status') == 'search_budget_exhausted'
                      or bool(failed[0].get('budget_exhausted')))
    adaptive = original.get('search', {}).get('residential_soft_layout') or {}
    if (adaptive.get('enabled',True) and adaptive.get('adaptive_relations')
            and report.get('status')=='search_budget_exhausted'
            and failed[0].get('budget_phase')!='candidate_preparation' and observed):
        def function_of(entity):
            return entity.get('furnishing_function') or {'nightstand':'bedside_surface',
                'bookcase':'reading_storage','desk':'work_surface','desk_chair':'desk_seating'}.get(entity.get('category') or entity.get('role'))
        def tier(eid):
            function=function_of(entities[eid])
            if function in ('work_surface','desk_seating'):return 0
            if function=='reading_storage':return 1
            if function=='bedside_surface':return 3
            return 2
        # Only actual room conflict participants are candidates. A source group
        # is omitted atomically; original explicit/fixed/core protection applies.
        for level in range(4):
            candidates=[eid for eid in omission_priority if eid in counts and tier(eid)==level]
            if level==3:
                tables=[e for e in entities.values() if e['room_id']==room and function_of(e)=='bedside_surface']
                if len(tables)<2:continue
            omission=optional_omission(original,selected,report,candidates,fixed,
                allow_budget_exhausted=True,prefer_priority=True,adaptive_groups=True)
            if omission:
                changed,omitted=omission
                return dict(base,status='retry_with_recorded_layout_gap',failed_room_id=room,
                    changed_entity_id=changed,layout_omitted_entity_ids=omitted,
                    fixed_entities=[value for eid,value in fixed.items() if eid not in omitted],
                    omission_basis='adaptive_optional_layout_budget',room_replacement_attempts=room_attempts,
                    native_failure_status=report['status'],
                    budget_interpretation='no_solution_found_within_declared_budget')
    # [claude] explicit value (from a proof) wins over env so replays are environment-independent
    early_min = early_omission_min_attempts() if early_min_attempts is None else (early_min_attempts or None)
    if (policy not in {'functional_context_v2', 'functional_context_v3'} and early_min is not None
            and room_attempts >= early_min):
        # [claude] Repeated failures in one room: drop the most-conflicting optional
        # participant instead of trying every replacement first. Core roles are
        # protected inside optional_omission; poses of passed rooms stay fixed.
        omission = optional_omission(original, selected, report, omission_priority, fixed,
                                     allow_budget_exhausted=True, prefer_priority=True, room_fallback=True)
        if omission:
            changed, omitted = omission
            return dict(base, status='retry_with_recorded_layout_gap', failed_room_id=room,
                        changed_entity_id=changed, layout_omitted_entity_ids=omitted,
                        fixed_entities=[value for eid,value in fixed.items() if eid not in omitted],
                        omission_basis=EARLY_OMISSION_BASIS, early_omission_min_attempts=early_min,
                        room_replacement_attempts=room_attempts,
                        native_failure_status=report['status'])
    if policy not in {'functional_context_v2', 'functional_context_v3'} and budget_failure and room_attempts >= BUDGET_OMISSION_MIN_ATTEMPTS:
        omission = optional_omission(original, selected, report, omission_priority, fixed,
                                     allow_budget_exhausted=True)
        if omission:
            changed, omitted = omission
            return dict(base, status='retry_with_recorded_layout_gap', failed_room_id=room,
                        changed_entity_id=changed, layout_omitted_entity_ids=omitted,
                        fixed_entities=[value for eid,value in fixed.items() if eid not in omitted],
                        omission_basis='repeated_search_budget_exhaustion',
                        room_replacement_attempts=room_attempts,
                        native_failure_status=report['status'])
    blocked = []
    for eid in priority:
        if eid in unavailable_replacements:
            continue
        pin = original_rules[eid]
        if eid in fixed or any(pin.get(k) for k in
                ('asset_id', 'record_id', 'source_sha256', 'asset_sha256', 'runtime_sha256', 'canonical_transform')):
            blocked.append(eid)
            continue
        current = set(rules[eid]['candidate_asset_ids'])
        remaining = set(domains.get(eid, []))-set(excluded.get(eid, []))-current
        if pin.get('candidate_asset_ids'):
            remaining &= set(pin['candidate_asset_ids'])
        # Record-list pins may identify only one source; their mapping is
        # rechecked by native binding. Never expand the authored record list.
        if not remaining:
            continue
        rejected = copy.deepcopy(excluded)
        rejected[eid] = sorted(set(rejected.get(eid, [])) | current)
        retained = {}
        for other, rule in rules.items():
            if other == eid:
                continue
            assets = rule.get('candidate_asset_ids', [])
            if len(assets) != 1:
                return dict(base, status='ambiguous_retained_selection')
            retained[other] = dict(asset_id=assets[0], record_ids=copy.deepcopy(rule['candidate_record_ids']))
            if other in fixed:
                retained[other]['record_ids'] = [fixed[other]['record_id']]
        if context_state is not None and eid in contexts:
            _remember_layout_exclusion(context_state,eid,current,contexts[eid])
        if (bedside_priority and policy == 'stable_group_v1' and structural is None
                and eid == bedside_priority.get('parent_entity_id')):
            preferred = [aid for aid in bedside_priority.get('preferred_asset_ids', []) if aid in remaining]
            if preferred:
                base.update(bedside_source_priority={eid: preferred},
                            bedside_recovery_evidence=copy.deepcopy(bedside_priority.get('evidence', {})))
        if compact_failure and (entities[eid].get('role') == 'stove' or entities[eid].get('category') == 'stove'):
            config = compact_source.get('search', {}).get('compact_kitchen', {})
            if config.get('level', 0) >= 1 and room in config.get('room_ids', []):
                base['stove_cooktop_first'] = True
        return dict(base, status='retry_same_style_function_pool', failed_room_id=room,
                    changed_entity_id=eid, excluded_by_need=rejected,
                    retained_records=retained, fixed_entities=list(fixed.values()),
                    # Preserve this trial's inventory while alternatives are
                    # tried. Optional reduction is a separate evidenced action.
                    required_entity_ids=sorted(entities),
                    native_failure_status=report['status'])
    # Replacement attempts come first (the budget-based early omission above stays off under the context policies), but once they
    # are exhausted an optional item may still be dropped; core furniture is protected inside optional_omission.
    omission = optional_omission(original, selected, report, omission_priority, fixed)
    if omission:
        changed, omitted = omission
        return dict(base, status='retry_with_recorded_layout_gap', failed_room_id=room,
                    changed_entity_id=changed, layout_omitted_entity_ids=omitted,
                    fixed_entities=[value for eid,value in fixed.items() if eid not in omitted],
                    native_failure_status=report['status'])
    exhausted = dict(base, status='layout_candidates_exhausted', failed_room_id=room,
                     original_pin_blocked_entities=blocked, native_failure_status=report['status'])
    return _compact_kitchen_retry_plan(original, compact_source, failed[0],
                                      excluded, exhausted, compact_room_types)


def _is_kitchen_failure(original, selected, failed, room_types=None):
    """Use the native room name or the existing declared room-type evidence."""
    room = failed['room_id']
    rooms = [r for source in (original, selected)
             for r in source.get('floor_plan', {}).get('rooms', []) if r.get('room_id') == room]
    return (room == 'kitchen' or failed.get('room_type') == 'kitchen'
            or (room_types or {}).get(room) == 'kitchen'
            or any(r.get('room_type') == 'kitchen' for r in rooms))


def _compact_kitchen_retry_plan(original, selected, failed, excluded, exhausted, room_types=None):
    """Advance a kitchen's compact level, preserving its current assets."""
    if os.environ.get('RHG_COMPACT_KITCHEN') != '1':
        return exhausted
    if not _is_kitchen_failure(original, selected, failed, room_types):
        return exhausted
    room = failed['room_id']
    current = selected.get('search', {}).get('compact_kitchen', {})
    if not isinstance(current, dict):
        raise ValueError('invalid_compact_kitchen_configuration')
    level = current.get('level', 0)
    scope = current.get('room_ids', [])
    if (type(level) is not int or not 0 <= level <= 3 or not isinstance(scope, list)
            or any(not isinstance(rid, str) or not rid for rid in scope)):
        raise ValueError('invalid_compact_kitchen_configuration')
    if level == 3:
        return exhausted
    config = dict(level=level+1, room_ids=list(dict.fromkeys(scope + [room])))
    released = copy.deepcopy(excluded)
    affected = {e['entity_id'] for e in selected['entities'] if e['room_id'] == room}
    for rule in selected['furniture']:
        eid = rule['entity_id']
        if eid in affected and eid in released:
            current_assets = set(rule.get('candidate_asset_ids', []))
            if rule.get('asset_id'):
                current_assets.add(rule['asset_id'])
            released[eid] = [asset for asset in released[eid] if asset not in current_assets]
    return dict(exhausted, status='retry_with_compact_kitchen', compact_kitchen_level=level+1,
                room_ids=[room], compact_kitchen=config, excluded_by_need=released)


def copy_placeholder_evidence(root_case, next_case, request):
    from audit_furnished_case import _verified_placeholder_preview
    root_case,next_case=Path(root_case).resolve(),Path(next_case).resolve()
    proof = _verified_placeholder_preview(root_case, request)
    if proof is None:
        return
    receipt = copy.deepcopy(proof['receipt'])
    for key, source in proof['paths'].items():
        destination = next_case/'procedural_preview'/(key+source.suffix)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        if sha(destination) != sha(source):
            raise ValueError('retry_placeholder_evidence_changed')
        receipt[key] = str(destination)
    receipt['copied_from_receipt'] = dict(path=str(root_case/'procedural_preview_receipt.json'),
                                         sha256=sha(root_case/'procedural_preview_receipt.json'))
    save(next_case/'procedural_preview_receipt.json', receipt)
    _verified_placeholder_preview(next_case, request)


def prepare_retry(root_case, previous_case, next_case, plan, feedback, engine):
    sys.path[:0] = [str(engine),str(engine/'source'),
                   str(engine/'source/scripts/internal/scene_generation/real_assets')]
    from real_test.run_three_houses import case_environment,environment_scope
    from task_scene_pipeline import configure_material_runtime
    # The native child environment does not propagate back into this controller.
    # Re-enter exactly the prior case's declared mappings and paired SDK settings
    # for qualification/preparation, then restore the caller even on failure.
    environment = case_environment(previous_case, native=True)
    if layout_failure_memory.enabled():
        environment['RHG_LAYOUT_FAILURE_MEMORY'] = '1'
    with environment_scope(environment):
        runtime_path=previous_case/'runtime.json'
        if runtime_path.is_file():
            configure_material_runtime(read(runtime_path))
        return _prepare_retry(root_case,previous_case,next_case,plan,feedback,engine)


def project_optional_layout(root_case, previous_case, next_case, plan, spec):
    """Project previously qualified sources; no discovery or asset preparation."""
    from furnishing_fulfillment import project_available_furnishing
    original=read(root_case/'source_request.json')
    previous=read(previous_case/'dynamic_selection.json')
    ledger=read(previous_case/'furnishing_fulfillment.json')
    goal=read(previous_case/'qualified_goal_request.json')
    if previous.get('passed') is not True or previous.get('fulfillment')!=ledger:
        raise ValueError('layout_projection_requires_completed_source_selection')
    _,_,verified=project_available_furnishing(goal,spec,original=original,
        stop_reason=ledger.get('stop_reason'),layout_omissions=ledger.get('layout_omissions'),
        budget_evidence=ledger.get('budget_evidence'))
    if verified!=ledger:raise ValueError('layout_projection_qualification_ledger_changed')
    request,_,fulfillment=project_available_furnishing(goal,spec,original=original,
        stop_reason=ledger['stop_reason'] if ledger.get('budget_evidence') else 'layout_recovery_optional_gap',
        layout_omissions=plan['layout_omissions'],budget_evidence=ledger.get('budget_evidence'))
    selection=copy.deepcopy(previous)
    selection.update(passed=True,status='ready_for_native_layout_with_recorded_layout_gaps',
        fulfillment=fulfillment,rounds=[],activated_asset_count=0,
        reused_qualified_request=str(previous_case/'qualified_goal_request.json'),
        recovery_action='project_optional_layout_without_retrieval')
    save(next_case/'source_request.json',original)
    save(next_case/'qualified_goal_request.json',goal)
    save(next_case/'dynamic_selection.json',selection)
    save(next_case/'furnishing_fulfillment.json',fulfillment)
    shutil.copy2(previous_case/'candidate_pool.json',next_case/'candidate_pool.json')
    return request,selection


def _reuse_compact_kitchen_selection(root_case, previous_case, next_case, plan, feedback):
    """Keep the failed native request intact except its recorded compact level."""
    failed_path = Path(feedback['attempt'])/'request.json'
    request = read(failed_path)
    request.setdefault('search', {})['compact_kitchen'] = copy.deepcopy(plan['compact_kitchen'])
    selection = read(previous_case/'dynamic_selection.json')
    selection.update(excluded_by_need=copy.deepcopy(plan['excluded_by_need']),
                     recovery_action='retry_with_compact_kitchen',
                     reused_qualified_request=str(previous_case/'qualified_goal_request.json'))
    for name in ('source_request.json', 'qualified_goal_request.json',
                 'furnishing_fulfillment.json', 'candidate_pool.json'):
        shutil.copy2(previous_case/name, next_case/name)
    save(next_case/'dynamic_selection.json', selection)
    return request, selection


def _prepare_retry(root_case, previous_case, next_case, plan, feedback, engine):
    from dynamic_selection import prepare_dynamic_domains
    from furnishing_fulfillment import effective_scene_spec
    from furnishing_adapter import declare_shell_relations
    from selection_pipeline import optimize_selection
    from task_asset_selection import prepared_catalog
    from requested_shell import project

    next_case.mkdir(parents=True, exist_ok=False)
    original = read(root_case/'source_request.json')
    spec = read(root_case/'desired_scene_spec.json')
    runtime = read(previous_case/'runtime.json')
    previous = read(previous_case/'dynamic_selection.json')
    runtime['generation_case_root'] = str(root_case)
    warm = Path(feedback['attempt'])/'cache/structural_materials'
    if warm.is_dir():
        runtime['same_case_material_cache'] = str(warm)
    from shell_geometry_reuse import REUSE_DIR_NAME
    shell_warm = Path(feedback['attempt']) / 'cache' / REUSE_DIR_NAME
    if shell_warm.is_dir():
        runtime['same_case_shell_geometry_cache'] = str(shell_warm)
    recovery = dict(plan, pool_path=str(previous_case/'candidate_pool.json'),
                    case_id=previous['case_id'], request_fingerprint=previous['request_fingerprint'])
    prior_ledger=read(previous_case/'furnishing_fulfillment.json')
    recovery.setdefault('layout_omissions',prior_ledger.get('layout_omissions',{}))
    save(next_case/'recovery_input.json', dict(recovery=recovery, feedback=feedback))
    for name in ('runtime-prep.json', 'robot_task_intent.json', 'deferred_requirements.json',
                 'input_provenance.json', 'desired_scene_spec.json'):
        shutil.copy2(root_case/name, next_case/name)
    compact_retry = plan['status'] == 'retry_with_compact_kitchen'
    if compact_retry:
        request,selection=_reuse_compact_kitchen_selection(root_case,previous_case,next_case,plan,feedback)
    elif plan['status']=='retry_with_recorded_layout_gap':
        request,selection=project_optional_layout(root_case,previous_case,next_case,plan,spec)
    else:
        runtime, request, selection = prepare_dynamic_domains(runtime, original, spec, next_case,
            seed=runtime['seed'], recovery=recovery)
    save(next_case/'candidate_domains.json', selection)
    if not selection['passed']:
        if (selection['status']=='layout_recovery_candidates_exhausted'
                and not selection.get('errors')
                and selection.get('layout_cache_closure',{}).get('passed') is not False):
            raise ReplacementPoolExhausted(selection['layout_unresolved_entities'])
        if (selection['status']=='support_pair_candidates_exhausted' and not selection.get('errors')
                and plan.get('status')=='retry_same_style_function_pool' and plan.get('changed_entity_id')):
            # Every replacement of the changed item is blocked against the retained support partner: the item has no
            # replacement under this partner, so recovery tries the other participant of the pair next.
            raise ReplacementPoolExhausted([plan['changed_entity_id']])
        raise ValueError('layout_recovery_selection_unfinished: '+selection['status'])
    if compact_retry:
        spec = read(previous_case/'approved_scene_spec.json')
    else:
        spec = effective_scene_spec(spec, request, selection['fulfillment'])
        catalog, _ = prepared_catalog(runtime)
        from style_candidate_pools import CandidatePoolSession
        from dynamic_retrieval import retrieve_candidates
        pool=CandidatePoolSession.restore(next_case/'candidate_pool.json',retrieve_candidates,
            case_id=selection['case_id'],request_fingerprint=selection['request_fingerprint'],
            seed=runtime['seed'],index=runtime['retrieval_index'],appearance_index=runtime.get('appearance_index'))
        request, audits = optimize_selection(request, spec, catalog,
            index_path=Path(runtime.get('retrieval_index') or runtime['annotation_index']), seed=runtime['seed'],
            candidate_pool=pool)
        for name, audit in audits.items():
            save(next_case/('asset_'+name+'_audit.json'), audit)
        if audits['retrieval'].get('errors'):
            raise ValueError('layout_recovery_selection_audit_failed')
        if plan['fixed_entities']:
            constraints = request.setdefault('search_constraints', {'schema': 'rhg.search-constraints.v1'})
            constraints['fixed_entities'] = copy.deepcopy(plan['fixed_entities'])
        # Ordinary retries must retain any compact level reached earlier.
        prior_request = previous_case/'request.json'
        prior_search = read(prior_request).get('search', {}) if prior_request.is_file() else {}
        if os.environ.get('RHG_COMPACT_KITCHEN') == '1' and feedback.get('attempt'):
            failed_request = Path(feedback['attempt'])/'request.json'
            if failed_request.is_file():
                failed_search = read(failed_request).get('search', {})
                if 'compact_kitchen' in failed_search:
                    prior_search = failed_search
        if 'compact_kitchen' in prior_search:
            request.setdefault('search', {})['compact_kitchen'] = copy.deepcopy(prior_search['compact_kitchen'])
    save(next_case/'request.json', request)
    save(next_case/'approved_scene_spec.json', spec)
    copy_placeholder_evidence(root_case,next_case,request)
    scene = root_case/'layout/fullhome_asset_v16_000'
    declared = next_case/'declared_layout'/scene.name
    runtime = declare_shell_relations(scene, declared, request, runtime)
    projected = project(declared, next_case/'projected_layout'/scene.name, next_case/'request.json')
    runtime['joint_request'] = str(next_case/'request.json')
    save(next_case/'runtime.json', runtime)
    config = read(root_case/'chain_config.json')
    config.update(manifest=str(projected/'composition_manifest.runtime.json'), request=str(next_case/'request.json'))
    config['generation']['runtime_template'] = str(next_case/'runtime.json')
    argv = config['generation']['command']
    argv[argv.index('--isolation')+1] = str(next_case)
    save(next_case/'chain_config.json', config)
    from recovery_search_budget import copy_to_retry
    copy_to_retry(root_case, next_case)
    return next_case/'execution'


OMISSION_REPLAY_ERRORS = ('layout_omission_evidence_invalid', 'replacement_exhaustion_incomplete',
    'replacement_exhaustion_omission_mismatch', 'layout_omission_evidence_changed',
    'layout_omission_evidence_outside_case')   # [claude C13]


def _record_layout_failure(runtime, original, selected, plan, previous_case, feedback):
    """Remember the failed trial's asset before preparing any replacement."""
    if (not layout_failure_memory.enabled()
            or plan.get('status') != 'retry_same_style_function_pool'
            or plan.get('native_failure_status') not in LAYOUT_FAILURES
            or not plan.get('failed_room_id') or not plan.get('changed_entity_id')):
        return
    try:
        key = layout_failure_memory.floor_plan_key(original)
        if key is None:
            return
        # Native feedback binds this exact attempt request. Injected callers
        # without a native attempt use the previous case's selected request.
        failed = read(Path(feedback['attempt'])/'request.json') if feedback.get('attempt') else selected
        rule = next((r for r in failed.get('furniture', []) if r.get('entity_id') == plan['changed_entity_id']), {})
        assets = rule.get('candidate_asset_ids') or []
        if not isinstance(assets, list) or len(assets) > 1:
            return
        asset = assets[0] if len(assets) == 1 else rule.get('asset_id')
        if isinstance(asset, str) and asset:
            layout_failure_memory.record(runtime, key, plan['failed_room_id'], plan['changed_entity_id'],
                                         asset, plan['native_failure_status'], str(previous_case))
    except Exception:
        # Optional hints must not turn missing request/cache data into a new
        # recovery failure or guess an asset from a different trial.
        return


def prepare_recovery_choice(root_case, previous_case, feedback, engine, *, attempt_number,
                            history=(), output_parent=None, retry_preparer=None,
                            unavailable_replacements=()):
    """Try another conflict participant if one has no qualified replacement.

    A failed preparation remains separate evidence. Its candidate exclusions do
    not poison the previous valid selection, which is used for every alternative.
    Configuration, source integrity and other failures still stop the controller.
    """
    root_case,previous_case=Path(root_case).resolve(),Path(previous_case).resolve()
    output_parent=Path(output_parent or root_case/'layout_recovery').resolve()
    if root_case not in output_parent.parents:
        raise ValueError('Recovery choices must remain inside the generation case')
    selected=read(previous_case/'request.json')
    selection=read(previous_case/'dynamic_selection.json')
    pool=read(previous_case/'candidate_pool.json')
    domains={r['entity_id']:[a['asset_id'] for a in r['ranked_assets']] for r in pool['report']['needs']}
    original=read(root_case/'source_request.json')
    unavailable=set(unavailable_replacements)
    from layout_recovery_evidence import (exhaustion_key, omission_evidence,
        record_exhaustion, validate_exhaustion)
    memory_path=root_case/'layout_recovery_exhaustion.json'
    memory=read(memory_path) if memory_path.is_file() else dict(case=str(root_case),failures={})
    if memory.get('case')!=str(root_case):raise ValueError('recovery_exhaustion_belongs_to_another_case')
    runtime=read(previous_case/'runtime.json') if (previous_case/'runtime.json').is_file() else {}
    context=dict(original=original,selected=selected,pool=pool,
        excluded=selection.get('excluded_by_need',{}),runtime=runtime,report=feedback['report'])
    # [claude C13] a key fingerprints ~13 MB of fixed poses; only entities with a receipt can match one
    def key_for(eid):
        return exhaustion_key(original,selected,pool,feedback['report'],eid,runtime,selection.get('excluded_by_need',{}))
    refs=list(memory['failures'].values())
    recorded=None if any('entity_id' not in r for r in refs) else {r['entity_id'] for r in refs}
    keys={eid:key_for(eid) for eid in domains if eid in {e['entity_id'] for e in selected['entities']}
          and (recorded is None or eid in recorded)}
    for eid,key in keys.items():
        if key in memory['failures']:
            validate_exhaustion(root_case,memory['failures'][key],context,eid)
            unavailable.add(eid)
    from bedside_recovery import recommend_bedside_sources
    bedside_priority = recommend_bedside_sources(root_case, previous_case, feedback,
        original, selected, domains, selection.get('excluded_by_need', {}), runtime, engine)
    compact_selected = None
    compact_room_types = {}
    if os.environ.get('RHG_COMPACT_KITCHEN') == '1':
        if feedback.get('attempt'):
            compact_selected = read(Path(feedback['attempt'])/'request.json')
        # Native requests/reports need not repeat the room types from the spec.
        spec_path = root_case/'desired_scene_spec.json'
        if spec_path.is_file():
            compact_room_types = {r['room_id']: r.get('room_type')
                                  for r in read(spec_path).get('rooms', [])}
    attempts=[];rejected_omissions=set()
    while True:
        plan=plan_recovery(original,selected,feedback['report'],domains,
            selection.get('excluded_by_need',{}),history=history,unavailable_replacements=unavailable,
            bedside_priority=bedside_priority,skip_omission_ids=rejected_omissions,
            compact_selected=compact_selected,compact_room_types=compact_room_types)
        _record_layout_failure(runtime, original, selected, plan, previous_case, feedback)
        if plan['status'] not in {'retry_same_style_function_pool','retry_with_recorded_layout_gap','retry_with_compact_kitchen'}:
            return dict(status=plan['status'],plan=plan,preparation_attempts=attempts,
                        unavailable_replacements=sorted(unavailable))
        name='attempt_%03d' % attempt_number
        if attempts:name+='_choice_%03d' % (len(attempts)+1)
        destination=output_parent/name
        row=dict(case=str(destination))
        if plan.get('changed_entity_id'):
            row['changed_entity_id']=plan['changed_entity_id']
        if plan['status']=='retry_with_compact_kitchen':
            row['compact_kitchen']=copy.deepcopy(plan['compact_kitchen'])
        attempts.append(row)
        try:
            if plan['status']=='retry_with_recorded_layout_gap':
                prior=read(previous_case/'furnishing_fulfillment.json') if (previous_case/'furnishing_fulfillment.json').is_file() else {}
                evidence=omission_evidence(root_case,previous_case,feedback,plan,history=history)
                plan['layout_omissions']=dict(prior.get('layout_omissions',{}),
                    **{eid:evidence for eid in plan['layout_omitted_entity_ids']})
            output=(retry_preparer or prepare_retry)(root_case,previous_case,destination,plan,feedback,engine)
        except ReplacementPoolExhausted as error:
            if plan['changed_entity_id'] not in error.entity_ids:
                raise ValueError('Exhaustion does not identify the attempted replacement') from error
            row.update(status='replacement_pool_exhausted',unresolved_entities=error.entity_ids)
            unavailable.add(plan['changed_entity_id'])
            ch=plan['changed_entity_id']
            memory['failures'][keys.get(ch) or key_for(ch)]=record_exhaustion(
                root_case,previous_case,destination,context,plan,error.entity_ids)
            save(memory_path,memory)
            save(output_parent/('attempt_%03d_choices.json' % attempt_number),attempts)
            continue
        except ValueError as error:
            # [claude C13] a rejected omission proof must not end the generation: offer a replacement instead
            if (plan['status']!='retry_with_recorded_layout_gap' or isinstance(error,ReplacementPoolExhausted)
                    or not str(error).startswith(OMISSION_REPLAY_ERRORS)):
                raise
            row.update(status='omission_rejected_fallback',error=str(error))
            rejected_omissions|=set(plan['layout_omitted_entity_ids'])
            save(output_parent/('attempt_%03d_choices.json' % attempt_number),attempts)
            continue
        row['status']='prepared'
        save(output_parent/('attempt_%03d_choices.json' % attempt_number),attempts)
        return dict(status='prepared',plan=plan,preparation_attempts=attempts,
                    case=str(destination),output=str(output),unavailable_replacements=sorted(unavailable))


ASSEMBLY_FAILURE_FILE = 'floor_cover_reconciliation_failure.json'
ASSEMBLY_OMISSION_BASIS = 'floor_cover_assembly_failure'
FLOOR_COVER_ROLES = ('rug', 'carpet')


def _cleanly_failed_attempt(output, attempt):
    """The terminal results and both native commands of this attempt show a clean, input-preserving failure."""
    for result_path in (Path(output)/'result.json', Path(output)/'chain/result.json', attempt.parent/'result.json'):
        if not result_path.is_file():
            raise ValueError('layout_recovery_infrastructure_receipt_missing: '+str(result_path))
        terminal = read(result_path)
        if terminal.get('status') != 'generation_failed' or terminal.get('inputs_unchanged') is not True:
            raise ValueError('layout_recovery_infrastructure_failure: '+str(result_path))
    commands = [read(attempt.parent/'result.json').get('command', {})]
    receipt_path = attempt/'native_stage_00.receipt.json'
    if not receipt_path.is_file():
        raise ValueError('layout_recovery_infrastructure_receipt_missing: '+str(receipt_path))
    commands.append(read(receipt_path))
    if any(c.get('timed_out') is not False or c.get('cleanup_passed') is not True
           or c.get('cleanup', {}).get('complete') is not True
           or type(c.get('exit_code')) is not int or c['exit_code'] <= 0 for c in commands):
        raise ValueError('layout_recovery_infrastructure_command_not_cleanly_finished')


def find_assembly_failure(output):
    """Newest floor-cover reconciliation failure of a cleanly failed attempt, or None."""
    paths = sorted(Path(output).glob('chain/round_*/attempt_*/generated/*/'+ASSEMBLY_FAILURE_FILE))
    if not paths:
        return None
    path = paths[-1]
    record = read(path)
    if record.get('schema') != 'rhg.floor-cover-reconciliation-failure.v1':
        return None
    attempt = path.parents[2]
    _cleanly_failed_attempt(output, attempt)
    scene = path.parent
    joint = scene/'joint_search_report.json'
    manifest = scene/'composition_manifest.runtime.json'
    request = attempt/'request.json'
    for required in (joint, manifest, request):
        if not required.is_file():
            raise ValueError('assembly_recovery_evidence_missing: '+str(required))
    report = read(joint)
    if report.get('status') != 'feasible' or report.get('request_sha256') != sha(request):
        raise ValueError('assembly_recovery_layout_report_not_bound_to_request')
    return dict(kind='floor_cover_assembly_failure', record=record, path=str(path), sha256=sha(path),
                attempt=str(attempt), report=report, report_path=str(joint), report_sha256=sha(joint),
                manifest_path=str(manifest), manifest_sha256=sha(manifest),
                request_path=str(request), request_sha256=sha(request))


def assembly_omission_target(original, selected, manifest, record):
    """(rug entity id, omitted entity ids) if omitting the rug is allowed and sufficient, else None."""
    from furnishing_fulfillment import protected_entities
    from layout_recovery_evidence import PARENTS, core_layout_entities
    child, parent = record.get('entity_id'), record.get('parent_entity_id')
    entities = {e['entity_id']: e for e in selected['entities']}
    built = {e['entity_id']: e for e in manifest.get('entities', [])}
    if child not in built or parent not in built or parent not in entities:
        return None
    relation = built[child].get('derived_support_relation') or {}
    if (relation.get('source') != 'actual_floor_cover_mesh_and_furniture_bottom_contacts'
            or relation.get('added_support_parent_entity_id') != parent
            or built[parent].get('role') not in FLOOR_COVER_ROLES):
        return None
    omitted = {parent}
    while True:
        dependants = {i for i, e in entities.items() if any(e.get(k) in omitted for k in PARENTS)}
        if dependants <= omitted:
            break
        omitted |= dependants
    # Same protected set as validate_layout_omissions, so a planned rug gap that
    # would take core furniture with it is refused here instead of on replay.
    protected = protected_entities(original) | core_layout_entities(original)
    if omitted & protected or omitted == entities.keys() or child in omitted:
        return None
    return parent, sorted(omitted)


def plan_assembly_recovery(original, selected, feedback, manifest):
    """Plan that omits the optional rug and keeps every other room's accepted poses, or None."""
    base = dict(infeasibility_proven=False, inventory_reduction_allowed=False,
                candidate_exclusions_scope='this_case_and_current_layout_search_branch')
    target = assembly_omission_target(original, selected, manifest, feedback['record'])
    if target is None:
        return None
    rug, omitted = target
    entities = {e['entity_id']: e for e in selected['entities']}
    rules = {r['entity_id']: r for r in selected['furniture']}
    room = entities[rug]['room_id']
    report = feedback['report']
    fixed = {}
    for rid, rows in report.get('completed_room_assignments', {}).items():
        if rid == room:
            continue
        for eid, row in rows.items():
            pose = copy.deepcopy(row['pose'])
            if (eid not in entities or entities[eid]['room_id'] != rid
                    or pose.get('entity_id') != eid or pose.get('room_id') != rid
                    or row['asset_id'] not in rules[eid]['candidate_asset_ids']
                    or row.get('record_id') not in rules[eid]['candidate_record_ids']):
                raise ValueError('completed_room_selection_mismatch')
            pose.update({k: copy.deepcopy(v) for k, v in row.items() if k != 'pose'})
            fixed[eid] = pose
    fixed.update({r['entity_id']: copy.deepcopy(r) for r in
                  original.get('search_constraints', {}).get('fixed_entities', [])})
    return dict(base, status='retry_with_recorded_layout_gap', failed_room_id=room, changed_entity_id=rug,
                layout_omitted_entity_ids=omitted,
                fixed_entities=[v for eid, v in fixed.items() if eid not in omitted],
                omission_basis=ASSEMBLY_OMISSION_BASIS, native_failure_status='assembly_failed',
                failed_support_entity_id=feedback['record']['entity_id'])


def prepare_assembly_recovery_choice(root_case, previous_case, feedback, engine, *, attempt_number,
                                     output_parent=None, retry_preparer=None):
    """Prepare the retry that omits the rug; status 'not_recoverable' keeps the old terminal behaviour."""
    from layout_recovery_evidence import assembly_omission_evidence
    root_case, previous_case = Path(root_case).resolve(), Path(previous_case).resolve()
    output_parent = Path(output_parent or root_case/'layout_recovery').resolve()
    if root_case not in output_parent.parents:
        raise ValueError('Recovery choices must remain inside the generation case')
    selected = read(previous_case/'request.json')
    original = read(root_case/'source_request.json')
    manifest = read(feedback['manifest_path'])
    plan = plan_assembly_recovery(original, selected, feedback, manifest)
    if plan is None:
        return dict(status='assembly_failure_not_recoverable', plan=None, preparation_attempts=[],
                    unavailable_replacements=[])
    prior = (read(previous_case/'furnishing_fulfillment.json')
             if (previous_case/'furnishing_fulfillment.json').is_file() else {})
    evidence = assembly_omission_evidence(root_case, previous_case, feedback, plan)
    plan['layout_omissions'] = dict(prior.get('layout_omissions', {}),
                                    **{eid: evidence for eid in plan['layout_omitted_entity_ids']})
    destination = output_parent/('attempt_%03d' % attempt_number)
    row = dict(case=str(destination), changed_entity_id=plan['changed_entity_id'])
    output = (retry_preparer or prepare_retry)(root_case, previous_case, destination, plan, feedback, engine)
    row['status'] = 'prepared'
    save(output_parent/('attempt_%03d_choices.json' % attempt_number), [row])
    return dict(status='prepared', plan=plan, preparation_attempts=[row], case=str(destination),
                output=str(output), unavailable_replacements=[])


from support_contact_recovery import SUPPORT_CONTACT_BASIS, find_support_contact_failure, verify_support_contact_feedback

COLLISION_BASIS = 'saved_geometry_support_collision'
COLLISION_RECOVERY_MAX_ATTEMPTS = 6


def _cleanly_finished_geometry_failure(output, attempt):
    """The terminal results show an input-preserving geometry failure of a command that finished cleanly."""
    for result_path in (Path(output)/'result.json', Path(output)/'chain/result.json', attempt.parent/'result.json'):
        if not result_path.is_file():
            raise ValueError('layout_recovery_infrastructure_receipt_missing: '+str(result_path))
        terminal = read(result_path)
        if terminal.get('inputs_unchanged') is not True or terminal.get('geometry_passed') is not False:
            raise ValueError('layout_recovery_infrastructure_failure: '+str(result_path))
    command = read(attempt.parent/'result.json').get('command', {})
    if (command.get('timed_out') is not False or command.get('cleanup_passed') is not True
            or command.get('cleanup', {}).get('complete') is not True):
        raise ValueError('layout_recovery_infrastructure_command_not_cleanly_finished')


def find_collision_failure(output):
    """Newest saved-geometry audit whose only findings are pairwise collisions, bound to a feasible layout, or None."""
    paths = sorted(Path(output).glob('chain/round_*/attempt_*/geometry/solid_audit.json'))
    if not paths:
        return None
    path = paths[-1]
    audit = read(path)
    if audit.get('geometry_passed') is not False or audit.get('complete') is not True:
        return None
    pairs = []
    for diagnostic in audit.get('diagnostics') or []:
        ids = diagnostic.get('entity_ids')
        if (diagnostic.get('code') != 'collision' or not isinstance(ids, list) or len(ids) != 2
                or len(set(ids)) != 2 or any(not isinstance(i, str) for i in ids)):
            return None
        pairs.append(sorted(ids))
    if not pairs:
        return None
    attempt = path.parents[1]
    _cleanly_finished_geometry_failure(output, attempt)
    joints = sorted(attempt.glob('generated/*/joint_search_report.json'))
    request = attempt/'request.json'
    if len(joints) != 1 or not request.is_file():
        raise ValueError('collision_recovery_evidence_missing: '+str(attempt))
    report = read(joints[0])
    if (report.get('status') != 'feasible' or report.get('passed') is not True
            or report.get('request_sha256') != sha(request)):
        raise ValueError('collision_recovery_layout_report_not_bound_to_request')
    return dict(kind=COLLISION_BASIS, pairs=sorted(pairs), path=str(path), sha256=sha(path),
                attempt=str(attempt), report=report, report_path=str(joints[0]), report_sha256=sha(joints[0]),
                request_path=str(request), request_sha256=sha(request))


FLOOR_COVER_COLLISION_BASIS = 'saved_geometry_optional_floor_cover_collision'


def _floor_cover_collision_plan(original, selected, feedback, *, history=(), layout_omissions=None):
    """One optional cover gap per case, derived only from non-support collision pairs."""
    from engine.floor_cover_contacts import is_floor_cover
    from layout_recovery_evidence import PARENTS, optional_omission_target
    if feedback.get('kind', COLLISION_BASIS) != COLLISION_BASIS:
        return None
    recorded = selected.get('constraints', {}).get('furnishing', {}).get('fulfillment', {}).get('layout_omissions', {})
    if (any(row.get('recovery_plan', {}).get('omission_basis') == FLOOR_COVER_COLLISION_BASIS for row in history)
            or any(ref.get('reason') == FLOOR_COVER_COLLISION_BASIS
                   for ledger in (recorded, layout_omissions or {}) for ref in ledger.values())):
        return None
    entities = {e['entity_id']: e for e in selected['entities']}
    source = {e['entity_id']: e for e in original['entities']}
    rules = {r['entity_id']: r for r in selected['furniture']}
    covers = set()
    for pair in feedback.get('pairs', []):
        if len(pair) != 2 or any(eid not in entities or eid not in source for eid in pair):
            return None
        a, b = pair
        if (entities[a]['room_id'] != entities[b]['room_id']
                or any(entities[a].get(k) == b or entities[b].get(k) == a
                       or source[a].get(k) == b or source[b].get(k) == a for k in PARENTS)):
            return None
        found = [eid for eid in pair if is_floor_cover(entities[eid]) and is_floor_cover(source[eid])]
        if len(found) != 1:
            return None
        covers.add(found[0])
    if len(covers) != 1:
        return None
    cover = next(iter(covers))
    authored_fixed = {row['entity_id']: row for row in
                      original.get('search_constraints', {}).get('fixed_entities', [])}
    target = optional_omission_target(original, selected, [cover], authored_fixed, covers)
    if target is None:
        return None
    changed, omitted = target
    if sum(is_floor_cover(entities[eid]) for eid in omitted) != 1:
        return None
    fixed = {}
    completed = set()
    for rid, rows in feedback['report'].get('completed_room_assignments', {}).items():
        for eid, row in rows.items():
            pose = copy.deepcopy(row['pose'])
            if (eid not in entities or entities[eid]['room_id'] != rid
                    or pose.get('entity_id') != eid or pose.get('room_id') != rid
                    or row['asset_id'] not in rules[eid]['candidate_asset_ids']
                    or row['record_id'] not in rules[eid]['candidate_record_ids']):
                raise ValueError('completed_room_selection_mismatch')
            completed.add(eid)
            if eid in omitted:
                continue
            pose.update({k: copy.deepcopy(v) for k, v in row.items() if k != 'pose'})
            fixed[eid] = pose
    if completed != entities.keys():
        raise ValueError('floor_cover_collision_completed_placements_missing')
    fixed.update(copy.deepcopy(authored_fixed))
    return dict(status='retry_with_recorded_layout_gap', changed_entity_id=changed,
        failed_room_id=entities[cover]['room_id'], layout_omitted_entity_ids=omitted,
        fixed_entities=list(fixed.values()), omission_basis=FLOOR_COVER_COLLISION_BASIS,
        native_failure_status=COLLISION_BASIS, collision_pairs=copy.deepcopy(feedback['pairs']),
        infeasibility_proven=False, replacement_exhausted=False, inventory_reduction_allowed=False,
        candidate_exclusions_scope='this_case_and_current_layout_search_branch')


def plan_collision_recovery(original, selected, feedback, domains, excluded, *, unavailable=(), history=(),
                            layout_omissions=None, floor_cover_omission_used=False):
    """Try the child first; diversify the support after distinct children fail there."""
    from layout_recovery_evidence import PARENTS
    basis = feedback.get('kind', COLLISION_BASIS)
    if basis not in (COLLISION_BASIS, SUPPORT_CONTACT_BASIS):
        raise ValueError('unsupported_saved_pair_failure')
    if os.environ.get('RHG_FLOOR_COVER_COLLISION_OMISSION') == '1' and not floor_cover_omission_used:
        omission = _floor_cover_collision_plan(original, selected, feedback,
            history=history, layout_omissions=layout_omissions)
        if omission is not None:
            return omission
    contact = basis == SUPPORT_CONTACT_BASIS
    context_key = 'support_contact_contexts' if contact else 'collision_contexts'
    repeat_key = 'repeated_support_contact_supports' if contact else 'repeated_collision_supports'
    prefix = 'support_contact' if contact else 'collision'
    base = dict(infeasibility_proven=False, inventory_reduction_allowed=False,
                candidate_exclusions_scope='this_case_and_current_layout_search_branch')
    entities = {e['entity_id']: e for e in selected['entities']}
    rules = {r['entity_id']: r for r in selected['furniture']}
    original_rules = {r['entity_id']: r for r in original['furniture']}
    children, supports = [], []
    for pair in feedback['pairs']:
        if any(eid not in entities for eid in pair):
            return dict(base, status=prefix+'_entities_unknown')
        a, b = pair
        if any(entities[a].get(k) == b for k in PARENTS):
            child, support = a, b
        elif any(entities[b].get(k) == a for k in PARENTS):
            child, support = b, a
        else:
            return dict(base, status=prefix+'_not_a_support_pair')
        children.append(child)
        supports.append(support)
    # A repeated collision is specific to this child/support selection. It is
    # not proof that either asset is globally invalid or that furniture may be
    # omitted. Keep enough context to change search order without weakening audit.
    contexts, repeated_supports = [], []
    for child, support in zip(children, supports):
        context = dict(child_entity_id=child, support_entity_id=support,
            child_asset_ids=sorted(rules[child].get('candidate_asset_ids', [])),
            child_record_ids=sorted(rules[child].get('candidate_record_ids', [])),
            support_asset_ids=sorted(rules[support].get('candidate_asset_ids', [])),
            support_record_ids=sorted(rules[support].get('candidate_record_ids', [])))
        contexts.append(context)
        if len(context['child_asset_ids']) != 1 or len(context['support_asset_ids']) != 1:
            continue
        failed_children = {tuple(context['child_asset_ids'])}
        for attempt in history:
            plan = attempt.get('recovery_plan', {})
            if plan.get('native_failure_status') != basis:
                continue
            for previous in plan.get(context_key, []):
                if all(previous.get(key) == context[key] for key in
                       ('child_entity_id', 'support_entity_id', 'support_asset_ids', 'support_record_ids')):
                    assets = previous.get('child_asset_ids', [])
                    if len(assets) == 1:
                        failed_children.add(tuple(assets))
        if len(failed_children) >= 2:
            repeated_supports.append(support)
    base.update({context_key: contexts, repeat_key: list(dict.fromkeys(repeated_supports))})
    members = list(dict.fromkeys(repeated_supports + children + supports))
    rooms = {entities[eid]['room_id'] for eid in members}
    if len(rooms) != 1:
        return dict(base, status='ambiguous_failed_room')
    room = rooms.pop()
    report = feedback['report']
    fixed = {}
    for rid, rows in report.get('completed_room_assignments', {}).items():
        if rid == room:
            continue
        for eid, row in rows.items():
            pose = copy.deepcopy(row['pose'])
            if (eid not in entities or entities[eid]['room_id'] != rid
                    or pose.get('entity_id') != eid or pose.get('room_id') != rid
                    or row['asset_id'] not in rules[eid]['candidate_asset_ids']
                    or row.get('record_id') not in rules[eid]['candidate_record_ids']):
                raise ValueError('completed_room_selection_mismatch')
            pose.update({k: copy.deepcopy(v) for k, v in row.items() if k != 'pose'})
            fixed[eid] = pose
    authored_fixed = {r['entity_id'] for r in original.get('search_constraints', {}).get('fixed_entities', [])}
    fixed.update({r['entity_id']: copy.deepcopy(r) for r in
                  original.get('search_constraints', {}).get('fixed_entities', [])})
    blocked = []
    for eid in members:
        if eid in unavailable:
            continue
        pin = original_rules[eid]
        if eid in authored_fixed or any(pin.get(k) for k in
                ('asset_id', 'record_id', 'source_sha256', 'asset_sha256', 'runtime_sha256', 'canonical_transform')):
            blocked.append(eid)
            continue
        current = set(rules[eid]['candidate_asset_ids'])
        remaining = set(domains.get(eid, [])) - set(excluded.get(eid, [])) - current
        if pin.get('candidate_asset_ids'):
            remaining &= set(pin['candidate_asset_ids'])
        if not remaining:
            continue
        rejected = copy.deepcopy(excluded)
        rejected[eid] = sorted(set(rejected.get(eid, [])) | current)
        retained = {}
        for other, rule in rules.items():
            if other == eid:
                continue
            assets = rule.get('candidate_asset_ids', [])
            if len(assets) != 1:
                return dict(base, status='ambiguous_retained_selection')
            retained[other] = dict(asset_id=assets[0], record_ids=copy.deepcopy(rule['candidate_record_ids']))
            if other in fixed:
                retained[other]['record_ids'] = [fixed[other]['record_id']]
        return dict(base, status='retry_same_style_function_pool', failed_room_id=room,
                    changed_entity_id=eid, excluded_by_need=rejected, retained_records=retained,
                    fixed_entities=list(fixed.values()), required_entity_ids=sorted(entities),
                    native_failure_status=basis,
                    **{('support_contact_pairs' if contact else 'collision_pairs'): [list(p) for p in feedback['pairs']]})
    return dict(base, status=prefix+'_candidates_exhausted', failed_room_id=room,
                original_pin_blocked_entities=blocked, native_failure_status=basis)


def prepare_collision_recovery_choice(root_case, previous_case, feedback, engine, *, attempt_number,
                                      output_parent=None, retry_preparer=None, history=(), remaining_attempts=None):
    """Replace a colliding item, trying its support when it has no qualified replacement."""
    root_case, previous_case = Path(root_case).resolve(), Path(previous_case).resolve()
    output_parent = Path(output_parent or root_case/'layout_recovery').resolve()
    if root_case not in output_parent.parents:
        raise ValueError('Recovery choices must remain inside the generation case')
    selected = read(previous_case/'request.json')
    selection = read(previous_case/'dynamic_selection.json')
    pool = read(previous_case/'candidate_pool.json')
    domains = {r['entity_id']: [a['asset_id'] for a in r['ranked_assets']] for r in pool['report']['needs']}
    original = read(root_case/'source_request.json')
    prior_omissions = {}
    floor_cover_omission_used = False
    if (os.environ.get('RHG_FLOOR_COVER_COLLISION_OMISSION') == '1'
            and feedback.get('kind', COLLISION_BASIS) == COLLISION_BASIS):
        prior_path = previous_case/'furnishing_fulfillment.json'
        prior_omissions = read(prior_path).get('layout_omissions', {}) if prior_path.is_file() else {}
        # A restarted controller may have empty history and the original inventory.
        # Immutable proofs consume the same-case attempt even if preparation failed.
        from layout_recovery_evidence import FLOOR_COVER_COLLISION_SCHEMA
        for proof_path in (root_case/'layout_recovery_evidence/omission_proofs').glob('*.json'):
            proof = read(proof_path)
            if proof.get('schema') == FLOOR_COVER_COLLISION_SCHEMA and proof.get('root_case') == str(root_case):
                floor_cover_omission_used = True
                break
    optional_plan = None
    if feedback.get('kind') == SUPPORT_CONTACT_BASIS:
        verify_support_contact_feedback(feedback, selected)
    if (feedback.get('kind', COLLISION_BASIS) == COLLISION_BASIS
            and os.environ.get('RHG_SUPPORT_COLLISION_OMISSION_POLICY') == 'decorative_lamp_v1'):
        from layout_recovery_evidence import support_collision_omission_plan, support_collision_omission_evidence
        try:
            optional_plan = support_collision_omission_plan(root_case,previous_case,feedback,history,remaining_attempts)
            if optional_plan is not None:
                evidence = support_collision_omission_evidence(root_case,previous_case,feedback,optional_plan,history,remaining_attempts)
                prior = read(previous_case/'furnishing_fulfillment.json')
                optional_plan['layout_omissions'] = dict(prior.get('layout_omissions',{}),
                    **{eid:evidence for eid in optional_plan['layout_omitted_entity_ids']})
        except (OSError, ValueError, KeyError, TypeError):
            optional_plan = None   # [claude C13] no lamp gap; the ordinary replacement below still runs
    unavailable, attempts = set(), []
    while True:
        plan = optional_plan or plan_collision_recovery(original, selected, feedback, domains,
                                       selection.get('excluded_by_need', {}), unavailable=unavailable, history=history,
                                       layout_omissions=prior_omissions,
                                       floor_cover_omission_used=floor_cover_omission_used)
        if plan.get('omission_basis') == FLOOR_COVER_COLLISION_BASIS:
            from layout_recovery_evidence import floor_cover_collision_omission_evidence
            evidence = floor_cover_collision_omission_evidence(root_case, previous_case, feedback, plan)
            plan['layout_omissions'] = dict(prior_omissions,
                **{eid: evidence for eid in plan['layout_omitted_entity_ids']})
        if plan['status'] not in ('retry_same_style_function_pool','retry_with_recorded_layout_gap'):
            return dict(status=plan['status'], plan=plan, preparation_attempts=attempts,
                        unavailable_replacements=sorted(unavailable))
        name = 'attempt_%03d' % attempt_number
        if attempts:
            name += '_choice_%03d' % (len(attempts)+1)
        destination = output_parent/name
        row = dict(case=str(destination), changed_entity_id=plan['changed_entity_id'])
        attempts.append(row)
        try:
            output = (retry_preparer or prepare_retry)(root_case, previous_case, destination, plan, feedback, engine)
        except ReplacementPoolExhausted as error:
            if optional_plan is not None or plan.get('omission_basis') == FLOOR_COVER_COLLISION_BASIS:
                raise
            if plan['changed_entity_id'] not in error.entity_ids:
                raise ValueError('Exhaustion does not identify the attempted replacement') from error
            row.update(status='replacement_pool_exhausted', unresolved_entities=error.entity_ids)
            unavailable.add(plan['changed_entity_id'])
            save(output_parent/('attempt_%03d_choices.json' % attempt_number), attempts)
            continue
        row['status'] = 'prepared'
        save(output_parent/('attempt_%03d_choices.json' % attempt_number), attempts)
        return dict(status='prepared', plan=plan, preparation_attempts=attempts, case=str(destination),
                    output=str(output), unavailable_replacements=sorted(unavailable))


def recovery_limits(runtime):
    # Cooperative controller limits; native stages retain their process timeouts.
    configured = runtime.get('layout_recovery_budget', {})
    if not isinstance(configured, dict):
        raise ValueError('layout_recovery_budget_must_be_object')
    if set(configured) - {'max_attempts', 'max_elapsed_s', 'search_policy'}:
        raise ValueError('unknown_layout_recovery_budget_field')
    attempts = configured.get('max_attempts', 12)
    elapsed = configured.get('max_elapsed_s', 3600)
    if type(attempts) is not int or not 1 <= attempts <= 64:
        raise ValueError('invalid_layout_recovery_max_attempts')
    if (type(elapsed) not in (int, float) or not math.isfinite(elapsed)
            or not 1 <= elapsed <= 21600):
        raise ValueError('invalid_layout_recovery_max_elapsed_s')
    policy = configured.get('search_policy')
    if policy not in (None, 'per_solve', 'shared_recovery_budget_v1'):
        raise ValueError('invalid_layout_recovery_search_policy')
    result = dict(max_attempts=attempts, max_elapsed_s=elapsed,
                  scope='whole recovery controller including preparation; checked between native attempts',
                  in_flight_timeout='native stage and outer supervised process limits remain authoritative')
    if policy is not None:
        result['search_policy'] = policy
    return result


def execute_with_recovery(case, output, engine, *, run_attempt=None, retry_preparer=None, audit=None):
    if audit is None:
        from audit_furnished_case import audit_case
        audit = audit_case
    root_case = Path(case).resolve()
    current_case, current_output = root_case, Path(output).resolve()
    if root_case not in current_output.parents or current_output.exists():
        raise ValueError('Execution requires a new output inside this case')
    retry_preparer = retry_preparer or prepare_retry
    def run_native(active_case, destination):
        from real_test.run_three_houses import case_environment
        return subprocess.run([sys.executable, '-B', str(engine/'wholehouse_pipeline.py'),
            '--config', str(active_case/'chain_config.json'), '--output', str(destination),
            '--execute'], env=case_environment(active_case)).returncode
    run_attempt = run_attempt or run_native
    ledger = dict(schema='rhg.layout-recovery-execution.v1', passed=False,
                  case=str(root_case), attempts=[], selection_states_shared_with_other_cases=False)
    limits = recovery_limits(read(root_case/'runtime.json') if (root_case/'runtime.json').is_file() else {})
    started = time.monotonic()
    ledger['budget'] = limits
    seen = set()
    while True:
        ledger['elapsed_s'] = round(time.monotonic()-started, 3)
        if len(ledger['attempts']) >= limits['max_attempts']:
            ledger['status'] = 'recovery_attempt_budget_exhausted'
            break
        if ledger['elapsed_s'] >= limits['max_elapsed_s']:
            ledger['status'] = 'recovery_time_budget_exhausted'
            break
        selected = read(current_case/'request.json')
        compact_config = selected.get('search', {}).get('compact_kitchen')
        signature = json.dumps(selected['furniture'], sort_keys=True)
        if isinstance(compact_config, dict) and compact_config.get('level', 0) in (1, 2, 3):
            signature = json.dumps(dict(furniture=selected['furniture'], compact_kitchen=compact_config), sort_keys=True)
        if signature in seen:
            ledger['status'] = 'repeated_candidate_combination_blocked'
            break
        seen.add(signature)
        returncode = run_attempt(current_case, current_output)
        row = dict(case=str(current_case), output=str(current_output), exit_code=returncode)
        if compact_config is not None:
            row['compact_kitchen'] = copy.deepcopy(compact_config)
        ledger['attempts'].append(row)
        ledger.update(final_case=str(current_case), final_output=str(current_output))
        save(root_case/'layout_recovery_execution.json', ledger)
        if returncode == 0:
            audit(current_case, current_output)
            ledger.update(passed=True, status='native_chain_passed')
            save(root_case/'layout_recovery_execution.json', ledger)
            return 0
        ledger['elapsed_s'] = round(time.monotonic()-started, 3)
        if len(ledger['attempts']) >= limits['max_attempts']:
            ledger['status'] = 'recovery_attempt_budget_exhausted'
            break
        if ledger['elapsed_s'] >= limits['max_elapsed_s']:
            ledger['status'] = 'recovery_time_budget_exhausted'
            break
        try:
            feedback = find_layout_failure(current_output)
        except (ValueError,OSError,KeyError) as error:
            ledger.update(status='unsafe_or_unbound_recovery_feedback',error=str(error))
            break
        if not feedback:
            try:
                feedback = find_assembly_failure(current_output)
            except (ValueError,OSError,KeyError) as error:
                ledger.update(status='unsafe_or_unbound_recovery_feedback',error=str(error))
                break
        if not feedback:
            try:
                feedback = find_collision_failure(current_output)
            except (ValueError,OSError,KeyError) as error:
                ledger.update(status='unsafe_or_unbound_recovery_feedback',error=str(error))
                break
        if not feedback:
            try:
                feedback = find_support_contact_failure(current_output)
            except (ValueError,OSError,KeyError) as error:
                ledger.update(status='unsafe_or_unbound_recovery_feedback',error=str(error))
                break
        if not feedback:
            ledger['status'] = 'failure_outside_candidate_layout_recovery'
            break
        giveup = int(os.environ.get('RHG_RECOVERY_SAME_ROOM_GIVEUP', '0') or 0)
        report = feedback.get('report') if isinstance(feedback.get('report'), dict) else {}
        failed_rooms = sorted(r.get('room_id') for r in report.get('rooms', []) if not r.get('passed') and r.get('room_id'))
        row['failed_rooms'] = failed_rooms
        if giveup > 0 and failed_rooms and len(ledger['attempts']) >= giveup and all(
                a.get('failed_rooms') == failed_rooms for a in ledger['attempts'][-giveup:]):
            # The same rooms failed every one of the last N attempts: further candidate swaps rarely rescue such
            # floor plans, and each extra attempt costs minutes of a production slot.
            ledger['status'] = 'recovery_same_room_giveup'
            save(root_case/'layout_recovery_execution.json', ledger)
            break
        if feedback.get('kind') in (COLLISION_BASIS, SUPPORT_CONTACT_BASIS) and sum(
                1 for a in ledger['attempts'][:-1]
                if a.get('recovery_plan', {}).get('native_failure_status') in (COLLISION_BASIS, SUPPORT_CONTACT_BASIS)
        ) >= COLLISION_RECOVERY_MAX_ATTEMPTS:
            ledger['status'] = ('support_contact_recovery_attempts_exhausted'
                if feedback.get('kind') == SUPPORT_CONTACT_BASIS else 'collision_recovery_attempts_exhausted')
            break
        try:
            if feedback.get('kind') in (COLLISION_BASIS, SUPPORT_CONTACT_BASIS):
                choice=prepare_collision_recovery_choice(root_case,current_case,feedback,engine,
                    attempt_number=len(ledger['attempts'])+1,retry_preparer=retry_preparer,history=ledger['attempts'],
                    remaining_attempts=limits['max_attempts']-len(ledger['attempts']))
            elif feedback.get('kind') == 'floor_cover_assembly_failure':
                choice=prepare_assembly_recovery_choice(root_case,current_case,feedback,engine,
                    attempt_number=len(ledger['attempts'])+1,retry_preparer=retry_preparer)
            else:
                choice=prepare_recovery_choice(root_case,current_case,feedback,engine,
                    attempt_number=len(ledger['attempts'])+1,history=ledger['attempts'],retry_preparer=retry_preparer)
        except Exception as error:
            ledger.update(status='recovery_preparation_failed', error_type=type(error).__name__, error=str(error))
            break
        row.update(recovery_plan=choice['plan'],preparation_attempts=choice['preparation_attempts'])
        if choice['status']!='prepared':
            ledger['status']=choice['status']
            break
        current_case,current_output=Path(choice['case']),Path(choice['output'])
        save(root_case/'layout_recovery_execution.json', ledger)
    save(root_case/'layout_recovery_execution.json', ledger)
    return 1
