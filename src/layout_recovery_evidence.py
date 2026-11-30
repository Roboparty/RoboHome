"""Case-local conflict scope and byte-bound evidence for optional layout gaps."""
from __future__ import annotations

from pathlib import Path

from furnishing_fulfillment import fingerprint, protected_entities

STRUCTURAL = {'static_rug_structure_blocked', 'retained_window', 'opening', 'door_frame_clearance', 'required_home_passage_blocked', 'actual_door_motion_volume',
              'actual_authored_door_swing_keepout', 'native_furniture_outside_room',
              'native_furniture_outside_vertical_room_bounds', 'functional_access_outside_room'}
PARENTS = ('support_entity_id', 'supported_by_entity_id', 'parent_entity_id')


def structural_participants(report, entities):
    failed = [r for r in report.get('rooms', []) if r.get('passed') is False]
    if len(failed) != 1:
        return None
    evidence = failed[0].get('conflict_evidence', [])
    if not evidence or any(r.get('reason') not in STRUCTURAL or len(r.get('entity_ids', [])) != 1 for r in evidence):
        return None
    ids = {eid for row in evidence for eid in row['entity_ids']}
    # A supported child's pose depends on its parent. Unrelated room objects do
    # not change a standalone body's conflict with an immutable window/door.
    while True:
        parents = {entities[eid].get(k) for eid in ids for k in PARENTS}
        new = ids | (parents & entities.keys())
        if new == ids:
            return ids
        ids = new


def _omission_basis_valid(evidence):
    """Replacements exhausted, or a room that kept exhausting its search budget
    after at least BUDGET_OMISSION_MIN_ATTEMPTS replacement attempts."""
    if evidence.get('replacement_exhausted') is True and 'omission_basis' not in evidence:
        return True
    if evidence.get('omission_basis')=='adaptive_optional_layout_budget':
        return (evidence.get('replacement_exhausted') is False
                and evidence.get('native_failure_status')=='search_budget_exhausted'
                and evidence.get('infeasibility_proven') is False)
    from layout_recovery import BUDGET_OMISSION_MIN_ATTEMPTS
    attempts = evidence.get('room_replacement_attempts')
    if (evidence.get('omission_basis') == 'repeated_room_layout_failure'
            and evidence.get('replacement_exhausted') is False and type(attempts) is int and attempts >= 1):
        return True  # [claude] early optional omission; threshold enforced when planned
    return (evidence.get('omission_basis') == 'repeated_search_budget_exhaustion'
            and evidence.get('replacement_exhausted') is False
            and type(attempts) is int and attempts >= BUDGET_OMISSION_MIN_ATTEMPTS)


# Content a saved room needs to keep its conventional function. The roles below
# mirror room_audit_rules.CONTENT (bed / sofa / coffee_table / television /
# dining_table plus the sanitary and cooking kinds) and the categories add the
# anchoring storage that a function cannot exist without (kitchen counter, the
# media console the television stands on). A layout failure must never be
# resolved by deleting one of these; only decoration may become a recorded gap.
CORE_LAYOUT_ROLES = frozenset({'bed', 'wardrobe', 'sofa', 'dining_table', 'toilet', 'sink', 'shower',
                               'refrigerator', 'oven', 'television', 'coffee_table'})
CORE_LAYOUT_CATEGORIES = frozenset({'kitchen_counter', 'media_console'})
# [claude C13] the automatic balcony table only borrows the dining_table role for retrieval;
# a balcony has no required content (room_audit_rules.CONTENT['balcony']).
NON_CORE_FUNCTIONS = frozenset({'outdoor_surface'})


def core_layout_entities(original):
    """Furniture whose absence makes a room non-conventional; a layout failure must never be solved by deleting it."""
    return {e['entity_id'] for e in original['entities']
            if (e.get('role') in CORE_LAYOUT_ROLES or e.get('category') in CORE_LAYOUT_CATEGORIES)
            and e.get('furnishing_function') not in NON_CORE_FUNCTIONS}


def optional_omission(original, selected, report, priority, fixed, allow_budget_exhausted=False, prefer_priority=False, room_fallback=False, adaptive_groups=False):
    allowed = {'infeasible_on_declared_pose_grid'} | ({'search_budget_exhausted'} if allow_budget_exhausted else set())
    if report.get('status') not in allowed:
        return None
    failed = [r for r in report.get('rooms', []) if r.get('passed') is False]
    if len(failed) != 1 or (failed[0].get('budget_exhausted') and not allow_budget_exhausted):
        return None
    evidence = failed[0].get('conflict_evidence', [])
    participants = {eid for r in evidence for eid in r.get('entity_ids', [])}
    entities = {e['entity_id']: e for e in selected['entities']}
    if room_fallback and failed[0].get('budget_phase') == 'candidate_preparation':
        return None   # [claude C13] time went to envelope/preparation; the row carries no room evidence
    if room_fallback and not participants:
        # [claude] no conflict evidence (time-limited search): any optional item of the failed room
        participants = {eid for eid, e in entities.items() if e['room_id'] == failed[0]['room_id']}
    return optional_omission_target(original, selected, priority, fixed, participants,
                                    prefer_priority=prefer_priority, adaptive_groups=adaptive_groups)


def optional_omission_target(original, selected, priority, fixed, participants, *, prefer_priority=False, adaptive_groups=False):
    """Shared optional/dependency protections; failure evidence is checked by each caller."""
    entities = {e['entity_id']: e for e in selected['entities']}
    protected = protected_entities(original) | core_layout_entities(original) | set(fixed)
    choices = []
    for eid in priority:
        if eid not in participants:
            continue
        omitted = {eid}
        if adaptive_groups and entities[eid].get('furnishing_function') in ('work_surface','desk_seating'):
            omitted.update(i for i,e in entities.items() if e['room_id']==entities[eid]['room_id']
                           and e.get('furnishing_function') in ('work_surface','desk_seating'))
        while True:
            children = {i for i,e in entities.items() if any(e.get(k) in omitted for k in PARENTS)}
            if children <= omitted:
                break
            omitted |= children
        if omitted & protected or omitted == entities.keys():
            continue
        def function(e):
            return e['room_id'], e.get('furnishing_function') or e.get('category') or e.get('role') or e['entity_id']
        lost = {function(entities[i]) for i in omitted} - {function(e) for i,e in entities.items() if i not in omitted}
        rank = priority.index(eid) if prefer_priority else 0
        choices.append((len(lost), rank, len(omitted), eid, sorted(omitted)))
    return min(choices)[3:] if choices else None


def failure_identity(report):
    """Only qualification conditions identify a search, never timing or counters."""
    def reasons_and_participants(value):
        found=[]
        if isinstance(value,dict):
            for key,item in value.items():
                if key in ('reason','code','entity_id','entity_ids','other_entity_id',
                           'support_entity_id','parent_entity_id'):
                    found.append({key:sorted(item) if isinstance(item,list) else item})
                else:found.extend(reasons_and_participants(item))
        elif isinstance(value,list):
            for item in value:found.extend(reasons_and_participants(item))
        return sorted({fingerprint(item):item for item in found}.values(),key=fingerprint)
    rooms=[dict(room_id=row['room_id'],passed=row.get('passed'),
        budget_exhausted=row.get('budget_exhausted'),
        conflicts=sorted({fingerprint(dict(reason=item.get('reason'),entity_ids=sorted(item.get('entity_ids',[])))):
            dict(reason=item.get('reason'),entity_ids=sorted(item.get('entity_ids',[])))
            for item in row.get('conflict_evidence',[])}.values(),key=fingerprint),
        last_conflict=reasons_and_participants(row.get('last_conflict',{})))
        for row in report.get('rooms',[]) if row.get('passed') is False]
    return dict(status=report.get('status'),rooms=sorted(rooms,key=lambda row:row['room_id']))


def exhaustion_key(original, selected, pool, report, eid, runtime=None, excluded=None):
    entities = {e['entity_id']: e for e in selected['entities']}
    structural = structural_participants(report, entities)
    scope = structural if structural is not None else {i for i,e in entities.items() if e['room_id'] == entities[eid]['room_id']}
    rules = [r for r in selected['furniture'] if r['entity_id'] in scope]
    needs = [r for r in pool['report']['needs'] if r['entity_id'] in scope]
    runtime = runtime or {}
    # Qualification dependencies are stable paths plus content identities where
    # present. Attempt/output paths are intentionally not cache identities.
    runtime_inputs = {k:v for k,v in runtime.items() if any(term in k for term in
        ('index','release','source','mapping','policy','sha256','seed'))
        or k in ('prepared_asset_pool','supplemental_prepared_pool')}
    def identity(value):
        if isinstance(value,dict):return {k:identity(v) for k,v in value.items()
            if k!='path' or not value.get('sha256')}
        if isinstance(value,list):return [identity(v) for v in value]
        return value
    return fingerprint(dict(target_entity_id=eid, original=original, selected=rules,
        excluded={i:(excluded or {}).get(i,[]) for i in sorted(scope)},
        failure_scope=structural if structural is None else sorted(structural),
        failure=failure_identity(report), entities=[entities[i] for i in sorted(scope)],
        pool_inputs={k:v for k,v in pool.items() if k not in ('report','stats','query_stats')},
        needs=needs, runtime=identity(runtime_inputs), floor_plan=report.get('floor_plan_sha256'),
        policies=report.get('effective_policies'), structural_geometry=identity({k:v for k,v in
            report.get('structural_constraint_evidence',{}).items() if k not in ('shell_input_path','shell_input_sha256')}),
        constraints=selected.get('search_constraints'), relations=selected.get('relations')))


def recovery_context(root_case, previous_case, report):
    from layout_recovery import read
    root_case,previous_case=Path(root_case),Path(previous_case)
    return dict(original=read(root_case/'source_request.json'),
        selected=read(previous_case/'request.json'), pool=read(previous_case/'candidate_pool.json'),
        excluded=read(previous_case/'dynamic_selection.json').get('excluded_by_need',{}),
        runtime=read(previous_case/'runtime.json') if (previous_case/'runtime.json').is_file() else {},
        report=report)


def context_key(context, eid):
    return exhaustion_key(context['original'],context['selected'],context['pool'],
        context['report'],eid,context['runtime'],context['excluded'])


def infrastructure_failure(value):
    """Infrastructure diagnostics cannot establish source unavailability."""
    if isinstance(value,dict):
        return (value.get('error_scope')=='infrastructure' or value.get('timed_out') is True
            or value.get('status')=='timed_out'
            or any(infrastructure_failure(v) for v in value.values()))
    if isinstance(value,list):return any(infrastructure_failure(v) for v in value)
    return False


def checked_read(reference, root_case, cache=None):
    """Hash and parse each bound file once per audit invocation."""
    from layout_recovery import read, sha
    path=Path(reference['path']).resolve()
    if Path(root_case).resolve() not in path.parents:
        raise ValueError('replacement_exhaustion_input_outside_case')
    key=(str(path),reference['sha256'])
    if cache is not None and key in cache:return cache[key]
    if sha(path)!=reference['sha256']:
        raise ValueError('replacement_exhaustion_input_changed')
    value=read(path)
    if cache is not None:cache[key]=value
    return value


def file_reference(path):
    from layout_recovery import sha
    path=Path(path).resolve()
    return dict(path=str(path),sha256=sha(path))


def immutable_input(root_case, source=None, *, value=None):
    """Deduplicate immutable input snapshots by byte hash across all receipts."""
    from layout_recovery import sha
    import hashlib
    import json
    import shutil
    directory=Path(root_case)/'layout_recovery_evidence'/'inputs'
    directory.mkdir(parents=True,exist_ok=True)
    payload=None if source is not None else json.dumps(value,sort_keys=True,allow_nan=False).encode()
    digest=sha(source) if source is not None else hashlib.sha256(payload).hexdigest()
    path=directory/(digest+'.json')
    if not path.exists():
        with path.open('xb') as destination:
            if source is None:destination.write(payload)
            else:
                with Path(source).open('rb') as origin:shutil.copyfileobj(origin,destination)
    if sha(path)!=digest:raise ValueError('replacement_exhaustion_snapshot_changed')
    return dict(path=str(path.resolve()),sha256=digest)


def context_inputs(root_case, previous_case, report, *, freeze=False, report_path=None):
    """References only: never serialize requests, pool metadata or prior ledgers."""
    root_case,previous_case=Path(root_case),Path(previous_case)
    paths=dict(original=root_case/'source_request.json',selected=previous_case/'request.json',
        pool=previous_case/'candidate_pool.json',selection=previous_case/'dynamic_selection.json')
    if (previous_case/'runtime.json').is_file():paths['runtime']=previous_case/'runtime.json'
    refs={name:(immutable_input(root_case,path) if freeze else file_reference(path))
          for name,path in paths.items()}
    if freeze:refs['report']=immutable_input(root_case,value=report)
    else:refs['report']=file_reference(report_path)
    return refs


def load_context(root_case, inputs, cache=None):
    values={name:checked_read(reference,root_case,cache) for name,reference in inputs.items()}
    return dict(original=values['original'],selected=values['selected'],pool=values['pool'],
        excluded=values['selection'].get('excluded_by_need',{}),runtime=values.get('runtime',{}),
        report=values['report'])


def valid_failed_selection(selection, eid, expected):
    status=selection.get('status')
    if status=='layout_recovery_candidates_exhausted':
        scoped=eid in selection.get('layout_unresolved_entities',[])
    elif status=='support_pair_candidates_exhausted':
        # [claude C13] every remaining replacement is measured-incompatible with a retained support partner
        scoped=any(eid in (p[0],p[2]) for p in selection.get('support_blocked_pairs',[]))
    else:
        scoped=False
    return (scoped
        and selection.get('passed') is False and not selection.get('errors')
        and not infrastructure_failure(selection)
        and selection.get('layout_cache_closure',{}).get('passed') is not False
        and all(set(values)<=set(selection.get('excluded_by_need',{}).get(target,[]))
                for target,values in expected.items()))


def record_exhaustion(root_case, previous_case, destination, context, plan, entity_ids):
    """Write one compact receipt after caught, qualified pool exhaustion."""
    from layout_recovery import read, sha
    import json
    root_case,destination=Path(root_case).resolve(),Path(destination).resolve()
    selection_path=destination/'dynamic_selection.json'
    selection=read(selection_path)
    eid=plan['changed_entity_id']
    if not valid_failed_selection(selection,eid,plan['excluded_by_need']):
        raise ValueError('replacement_exhaustion_requires_failed_selection_evidence')
    inputs=context_inputs(root_case,previous_case,context['report'],freeze=True)
    receipt=dict(schema='rhg.replacement-exhaustion.v2',root_case=str(root_case),
        entity_id=eid,key=context_key(context,eid),context_inputs=inputs,
        context_inputs_sha256=fingerprint(inputs),
        attempt_exclusions_sha256=fingerprint(plan['excluded_by_need']),
        unresolved_entities=entity_ids,selection_path=str(selection_path),selection_sha256=sha(selection_path))
    path=destination/'replacement_exhaustion_receipt.json'
    with path.open('x') as stream:json.dump(receipt,stream,indent=2,sort_keys=True)
    return dict(entity_id=eid,key=receipt['key'],receipt_path=str(path),receipt_sha256=sha(path))


def validate_exhaustion(root_case, reference, context, eid, cache=None):
    from layout_recovery import sha
    root_case=Path(root_case).resolve()
    path=Path(reference['receipt_path']).resolve()
    if root_case not in path.parents or sha(path)!=reference['receipt_sha256']:
        raise ValueError('replacement_exhaustion_receipt_changed')
    receipt=checked_read(dict(path=str(path),sha256=reference['receipt_sha256']),root_case,cache)
    selection_path=Path(receipt['selection_path']).resolve()
    if selection_path.parent!=path.parent or sha(selection_path)!=receipt['selection_sha256']:
        raise ValueError('replacement_exhaustion_selection_changed')
    inputs=receipt['context_inputs']
    if fingerprint(inputs)!=receipt['context_inputs_sha256']:
        raise ValueError('replacement_exhaustion_inputs_changed')
    previous=load_context(root_case,inputs,cache)
    if (receipt['root_case']!=str(root_case) or receipt['entity_id']!=eid
        or reference['entity_id']!=eid or reference['key']!=context_key(context,eid)
        or receipt['key']!=context_key(context,eid)
        or context_key(previous,eid)!=receipt['key']):
        raise ValueError('replacement_exhaustion_context_changed')
    rules={r['entity_id']:r for r in previous['selected']['furniture']}
    expected=dict(previous['excluded'])
    expected[eid]=sorted(set(expected.get(eid,[]))|set(rules[eid]['candidate_asset_ids']))
    selection=checked_read(dict(path=str(selection_path),sha256=receipt['selection_sha256']),root_case,cache)
    if (receipt['attempt_exclusions_sha256']!=fingerprint(expected)
        or eid not in receipt['unresolved_entities'] or not valid_failed_selection(selection,eid,expected)):
        raise ValueError('replacement_exhaustion_not_qualified')
    return receipt


def compact_history(history):
    counts={}
    for row in history:
        plan=row.get('recovery_plan',{})
        room,eid=plan.get('failed_room_id'),plan.get('changed_entity_id')
        if room is not None and eid is not None:
            counts.setdefault(room,{})[eid]=counts.get(room,{}).get(eid,0)+1
    return counts


def proven_omission(root_case, context, references, history_counts=None, cache=None, early_min_attempts=0, policy=None):
    from layout_recovery import plan_recovery
    unavailable=[]
    for eid,reference in references.items():
        validate_exhaustion(root_case,reference,context,eid,cache)
        unavailable.append(eid)
    domains={r['entity_id']:[a['asset_id'] for a in r['ranked_assets']]
             for r in context['pool']['report']['needs']}
    plan=plan_recovery(context['original'],context['selected'],context['report'],domains,
        context['excluded'],history_counts=history_counts,unavailable_replacements=unavailable,
        early_min_attempts=early_min_attempts,policy=policy)
    if plan['status']!='retry_with_recorded_layout_gap':
        raise ValueError('replacement_exhaustion_incomplete')
    return plan


def omission_evidence(root_case, previous_case, feedback, plan, *, history=()):
    from layout_recovery import find_layout_failure, read
    import json
    root_case=Path(root_case).resolve()
    case = Path(previous_case).resolve()
    path = Path(feedback['path']).resolve()
    if case not in path.parents or root_case not in [case, *case.parents]:
        raise ValueError('layout_omission_evidence_outside_case')
    verified = find_layout_failure(path.parents[5])
    if not verified or verified['path'] != str(path) or verified['sha256'] != feedback['sha256']:
        raise ValueError('layout_omission_evidence_changed')
    context=recovery_context(root_case,previous_case,verified['report'])
    memory_path=root_case/'layout_recovery_exhaustion.json'
    memory=read(memory_path) if memory_path.is_file() else {'case':str(root_case),'failures':{}}
    if memory.get('case')!=str(root_case):
        raise ValueError('replacement_exhaustion_belongs_to_another_case')
    references={}
    refs=list(memory['failures'].values())
    recorded=None if any('entity_id' not in r for r in refs) else {r['entity_id'] for r in refs}
    for eid in {e['entity_id'] for e in context['selected']['entities']}:
        if recorded is not None and eid not in recorded:continue   # [claude C13] key embeds eid; skip 13 MB fingerprint
        reference=memory['failures'].get(context_key(context,eid))
        if reference is not None:references[eid]=reference
    history_counts=compact_history(history)
    replay=proven_omission(root_case,context,references,history_counts,cache={},
        early_min_attempts=plan.get('early_omission_min_attempts',0),policy=plan.get('layout_recovery_policy'))
    if any(replay[k]!=plan[k] for k in ('changed_entity_id','layout_omitted_entity_ids')):
        raise ValueError('replacement_exhaustion_omission_mismatch')
    inputs=context_inputs(root_case,previous_case,verified['report'],report_path=path)
    proof=dict(schema='rhg.layout-omission-proof.v2',context_inputs=inputs,
        context_inputs_sha256=fingerprint(inputs),
        exhaustion_receipts=references,history_counts=history_counts,root_case=str(root_case),
        root_entity_id=plan['changed_entity_id'],omitted_entity_ids=plan['layout_omitted_entity_ids'],
        original_request_sha256=fingerprint(context['original']),
        source_request_path=str(case/'source_request.json'),report_path=str(path),report_sha256=verified['sha256'],
        infeasibility_proven=False,
        replacement_exhausted=plan.get('omission_basis') not in ('repeated_search_budget_exhaustion','repeated_room_layout_failure','adaptive_optional_layout_budget'),
        **{k:plan[k] for k in ('omission_basis','room_replacement_attempts','early_omission_min_attempts','layout_recovery_policy','native_failure_status') if k in plan})
    directory=root_case/'layout_recovery_evidence'/'omission_proofs'
    directory.mkdir(parents=True,exist_ok=True)
    proof_path=directory/(fingerprint(proof)+'.json')
    if not proof_path.exists():
        with proof_path.open('x') as stream:json.dump(proof,stream,indent=2,sort_keys=True)
    if fingerprint(read(proof_path))!=fingerprint(proof):
        raise ValueError('layout_omission_evidence_proof_changed')
    reference=file_reference(proof_path)
    return dict(reason='optional_function_unresolved_on_current_pose_grid',
        root_entity_id=proof['root_entity_id'],omitted_entity_ids=proof['omitted_entity_ids'],
        proof_path=reference['path'],proof_sha256=reference['sha256'])


ASSEMBLY_PROOF_SCHEMA = 'rhg.layout-omission-proof.assembly.v1'


def assembly_omission_evidence(root_case, previous_case, feedback, plan):
    """Byte-bound proof that omitting a rug follows from a recorded floor-cover reconciliation failure."""
    from layout_recovery import ASSEMBLY_OMISSION_BASIS, find_assembly_failure, read
    import json
    root_case = Path(root_case).resolve()
    case = Path(previous_case).resolve()
    record_path = Path(feedback['path']).resolve()
    if case not in record_path.parents or root_case not in [case, *case.parents]:
        raise ValueError('assembly_omission_evidence_outside_case')
    verified = find_assembly_failure(record_path.parents[5])
    if not verified or verified['path'] != str(record_path) or verified['sha256'] != feedback['sha256']:
        raise ValueError('assembly_omission_evidence_changed')
    proof = dict(schema=ASSEMBLY_PROOF_SCHEMA, root_case=str(root_case), omission_basis=ASSEMBLY_OMISSION_BASIS,
        failure_record=file_reference(record_path), composition_manifest=file_reference(verified['manifest_path']),
        joint_search_report=file_reference(verified['report_path']), request=file_reference(verified['request_path']),
        source_request_path=str(case/'source_request.json'),
        original_request_sha256=fingerprint(read(root_case/'source_request.json')),
        root_entity_id=plan['changed_entity_id'], omitted_entity_ids=plan['layout_omitted_entity_ids'],
        failed_support_entity_id=plan['failed_support_entity_id'], infeasibility_proven=False)
    directory = root_case/'layout_recovery_evidence'/'omission_proofs'
    directory.mkdir(parents=True, exist_ok=True)
    proof_path = directory/(fingerprint(proof)+'.json')
    if not proof_path.exists():
        with proof_path.open('x') as stream:json.dump(proof, stream, indent=2, sort_keys=True)
    if fingerprint(read(proof_path)) != fingerprint(proof):
        raise ValueError('assembly_omission_evidence_proof_changed')
    reference = file_reference(proof_path)
    return dict(reason='floor_cover_assembly_failure', root_entity_id=proof['root_entity_id'],
        omitted_entity_ids=proof['omitted_entity_ids'], proof_path=reference['path'], proof_sha256=reference['sha256'])


def _validate_assembly_proof(original, evidence, reference, omissions):
    """Independent re-derivation: the recorded failure really implies omitting this rug, nothing more."""
    from layout_recovery import ASSEMBLY_OMISSION_BASIS, assembly_omission_target, read, sha
    root_case = Path(evidence['root_case']).resolve()
    if evidence.get('omission_basis') != ASSEMBLY_OMISSION_BASIS or evidence.get('infeasibility_proven') is not False:
        raise ValueError('assembly proof basis')
    if any(reference[k] != evidence[k] for k in ('root_entity_id', 'omitted_entity_ids')):
        raise ValueError('omission proof reference mismatch')
    if evidence['original_request_sha256'] != fingerprint(original):
        raise ValueError('different original input')
    files = {}
    for name in ('failure_record', 'composition_manifest', 'joint_search_report', 'request'):
        path = Path(evidence[name]['path']).resolve()
        if root_case not in path.parents or sha(path) != evidence[name]['sha256']:
            raise ValueError('assembly evidence file changed or outside case: '+name)
        files[name] = path
    source = Path(evidence['source_request_path']).resolve()
    if (root_case not in [source.parent, *source.parent.parents]
            or source.parent not in files['failure_record'].parents
            or fingerprint(read(source)) != fingerprint(original)):
        raise ValueError('different original input')
    selected = read(files['request'])
    record = read(files['failure_record'])
    if record.get('schema') != 'rhg.floor-cover-reconciliation-failure.v1':
        raise ValueError('not a floor-cover reconciliation failure record')
    target = assembly_omission_target(original, selected, read(files['composition_manifest']), record)
    if target is None or target != (evidence['root_entity_id'], evidence['omitted_entity_ids']):
        raise ValueError('assembly failure does not imply this omission')
    if evidence['failed_support_entity_id'] != record['entity_id']:
        raise ValueError('assembly proof names a different failed entity')
    claimed = set(evidence['omitted_entity_ids'])
    if not claimed <= omissions.keys() or any(omissions[eid] != reference for eid in claimed):
        raise ValueError('inconsistent omission evidence')


def validate_layout_omissions(original, omissions):
    if not omissions:return
    from layout_recovery import find_layout_failure, read, sha
    protected = protected_entities(original) | core_layout_entities(original)
    entities = {e['entity_id']:e for e in original['entities']}
    if set(omissions) - entities.keys() or set(omissions) & protected:
        raise ValueError('layout_omission_evidence_removes_protected_or_unknown_entity')
    if any(eid not in evidence.get('omitted_entity_ids',[]) for eid,evidence in omissions.items()):
        raise ValueError('layout_omission_evidence_does_not_cover_entity')
    cache={}
    for reference in {fingerprint(v):v for v in omissions.values()}.values():
        try:
            proof_path=Path(reference['proof_path']).resolve()
            if sha(proof_path)!=reference['proof_sha256']:
                raise ValueError('omission proof changed')
            evidence=read(proof_path)
            if evidence.get('schema') == FLOOR_COVER_COLLISION_SCHEMA:
                if Path(evidence['root_case']).resolve() not in proof_path.parents:
                    raise ValueError('omission proof outside generation case')
                _validate_floor_cover_collision_proof(original, evidence, reference, omissions)
                continue
            if evidence.get('schema')==COLLISION_OMISSION_SCHEMA:
                if Path(evidence['root_case']).resolve() not in proof_path.parents:
                    raise ValueError('omission proof outside generation case')
                _validate_support_collision_proof(original,evidence,reference,omissions)
                continue
            if evidence.get('schema')==ASSEMBLY_PROOF_SCHEMA:
                root_case=Path(evidence['root_case']).resolve()
                if root_case not in proof_path.parents:
                    raise ValueError('omission proof outside generation case')
                _validate_assembly_proof(original,evidence,reference,omissions)
                continue
            root_case=Path(evidence['root_case']).resolve()
            if root_case not in proof_path.parents:
                raise ValueError('omission proof outside generation case')
            if any(reference[k]!=evidence[k] for k in ('root_entity_id','omitted_entity_ids')):
                raise ValueError('omission proof reference mismatch')
            path=Path(evidence['report_path']).resolve()
            source=Path(evidence['source_request_path']).resolve()
            if (root_case not in [source.parent,*source.parent.parents]
                or source.parent not in path.parents or fingerprint(read(source))!=fingerprint(original)):
                raise ValueError('different original input')
            feedback=find_layout_failure(path.parents[5])
            if (not feedback or Path(feedback['path']).resolve()!=path
                or feedback['sha256']!=evidence['report_sha256']
                or evidence['original_request_sha256']!=fingerprint(original)
                or evidence.get('infeasibility_proven') is not False
                or not _omission_basis_valid(evidence)):
                raise ValueError('unbound layout failure')
            inputs=evidence['context_inputs']
            if fingerprint(inputs)!=evidence['context_inputs_sha256']:
                raise ValueError('exhaustion inputs changed')
            expected=dict(original=root_case/'source_request.json',selected=source.parent/'request.json',
                pool=source.parent/'candidate_pool.json',selection=source.parent/'dynamic_selection.json',report=path)
            if (source.parent/'runtime.json').is_file():expected['runtime']=source.parent/'runtime.json'
            if set(inputs)!=set(expected) or any(Path(inputs[k]['path']).resolve()!=v for k,v in expected.items()):
                raise ValueError('exhaustion inputs unbound')
            context=load_context(root_case,inputs,cache)
            if context['original']!=original or context['report']!=feedback['report']:
                raise ValueError('exhaustion context changed')
            replay=proven_omission(root_case,context,evidence['exhaustion_receipts'],evidence['history_counts'],cache,
                early_min_attempts=evidence.get('early_omission_min_attempts',0),
                policy=evidence.get('layout_recovery_policy'))
            if (evidence.get('omission_basis')=='adaptive_optional_layout_budget'
                    and replay.get('omission_basis')!='adaptive_optional_layout_budget'):
                raise ValueError('adaptive omission replay basis changed')
            if (replay['changed_entity_id']!=evidence['root_entity_id']
                or replay['layout_omitted_entity_ids']!=evidence['omitted_entity_ids']):
                raise ValueError('exhaustion omission changed')
            claimed=set(evidence['omitted_entity_ids'])
            if not claimed<=omissions.keys() or any(omissions[eid]!=reference for eid in claimed):
                raise ValueError('inconsistent omission evidence')
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise ValueError('layout_omission_evidence_invalid: '+str(exc)) from exc


COLLISION_OMISSION_SCHEMA = 'rhg.layout-omission-proof.support-collision.v1'
COLLISION_OMISSION_BASIS = 'repeated_saved_support_collision_near_attempt_limit'


def _decorative_lamp_target(original, selected, pair, *, respect_selected_fixed=True):
    """Only an optional supported lamp, including its unprotected dependants."""
    entities = {e['entity_id']: e for e in selected['entities']}
    source = {e['entity_id']: e for e in original['entities']}
    if len(pair) != 2 or any(e not in entities or e not in source for e in pair):
        return None
    children = [i for i in pair if entities[i].get('role') == source[i].get('role') == 'lamp'
                and any(entities[i].get(k) == next(j for j in pair if j != i) for k in PARENTS)]
    if len(children) != 1:
        return None
    child = children[0]; support = next(i for i in pair if i != child)
    if (not any(source[child].get(k) == support for k in PARENTS)
            or entities[child]['room_id'] != entities[support]['room_id']):
        return None
    omitted = {child}
    while True:
        dependants = {i for i,e in entities.items() if any(e.get(k) in omitted for k in PARENTS)}
        if dependants <= omitted: break
        omitted |= dependants
    fixed = {p['entity_id'] for request in ((original, selected) if respect_selected_fixed else (original,))
             for p in request.get('search_constraints', {}).get('fixed_entities', [])}
    protected = protected_entities(original) | core_layout_entities(original) | fixed
    if (omitted & protected or support in omitted or omitted == entities.keys()
            or any(entities[i]['room_id'] != entities[child]['room_id'] for i in omitted)):
        return None
    return child, support, sorted(omitted)


def _saved_collision_sample(root_case, case, output, original, *, target_resolver=None):
    """Read actual saved solids and completed command receipts, never plan labels."""
    from layout_recovery import read, sha, find_collision_failure
    root_case, case, output = map(lambda p: Path(p).resolve(), (root_case, case, output))
    if root_case not in [case, *case.parents] or case not in output.parents:
        raise ValueError('support_collision_evidence_outside_case')
    feedback = find_collision_failure(output)
    if not feedback or (target_resolver is None and len(feedback['pairs']) != 1): return None
    selected = read(case/'request.json')
    if read(case/'source_request.json') != original: raise ValueError('support_collision_original_changed')
    native = read(feedback['request_path'])
    # Native binding may add fixed placements; all authored furniture/relations remain identical.
    if ({k:v for k,v in selected.items() if k != 'search_constraints'} !=
            {k:v for k,v in native.items() if k != 'search_constraints'}):
        raise ValueError('support_collision_native_selection_changed')
    target = (target_resolver(original, selected, feedback) if target_resolver is not None else
              _decorative_lamp_target(original, selected, feedback['pairs'][0], respect_selected_fixed=False))
    if target is None: return None
    child, support, omitted = target
    rules = {r['entity_id']: r for r in selected['furniture']}
    context = dict(child=child, support=support)
    for eid, prefix in ((child,'child'), (support,'support')):
        for key in ('candidate_asset_ids','candidate_record_ids'):
            values = rules[eid].get(key, [])
            if target_resolver is not None:
                # Floor-cover gaps bind the actually placed record, even when
                # source qualification kept several records in this asset's domain.
                entity = next(e for e in selected['entities'] if e['entity_id'] == eid)
                placed = feedback['report']['completed_room_assignments'][entity['room_id']][eid]
                chosen = placed['asset_id' if key == 'candidate_asset_ids' else 'record_id']
                if chosen not in values:
                    raise ValueError('floor_cover_collision_completed_selection_changed')
                values = [chosen]
            elif len(values) != 1:
                return None
            context[prefix+'_'+key] = values
    a = Path(feedback['attempt']); audit_path = Path(feedback['path'])
    result_path = a/'geometry/result.json'; receipt_path = a/'geometry/solid_audit_receipt.json'
    result, receipt, audit = read(result_path), read(receipt_path), read(audit_path)
    if (result.get('complete') is not True or result.get('geometry_passed') is not False
            or any(v.get('full_geometry_complete') is not True or v.get('full_geometry_passed') is not False for v in (result,audit))
            or read(a.parent/'result.json').get('command',{}).get('exit_code') != 0
            or result.get('inputs_unchanged') is not True or result.get('diagnostics') != audit.get('diagnostics')
            or receipt.get('exit_code') != 0 or receipt.get('timed_out') is not False
            or receipt.get('cleanup_passed') is not True or receipt.get('cleanup',{}).get('complete') is not True
            or receipt.get('worker_identity_verified') is not True
            or not receipt.get('worker_identity')
            or receipt['worker_identity'] != receipt.get('expected_worker_identity')
            or receipt['worker_identity'] != audit.get('worker_identity')
            or receipt['worker_identity'] != result.get('worker_identity')):
        raise ValueError('support_collision_solid_evidence_incomplete')
    inputs = result.get('input_sha256', {})
    scene = Path(result.get('provenance',{}).get('scene_path','')).resolve()
    mesh = Path(audit.get('provenance',{}).get('mesh_path','')).resolve()
    manifest = Path(feedback['report_path']).parent/'composition_manifest.runtime.json'
    if (a not in scene.parents or a not in mesh.parents
            or any(str(p) not in inputs for p in (scene,mesh,manifest,audit_path))
            or result.get('scene_sha256') != inputs.get(str(scene))
            or result.get('manifest_sha256') != inputs.get(str(manifest))
            or audit.get('provenance',{}).get('scene_sha256') != result.get('scene_sha256')
            or audit.get('provenance',{}).get('mesh_sha256') != inputs.get(str(mesh))
            or inputs.get(str(audit_path)) != sha(audit_path)):
        raise ValueError('support_collision_saved_scene_unbound')
    for path, digest in inputs.items():
        if sha(path) != digest: raise ValueError('support_collision_saved_input_changed')
    paths = [case/'source_request.json', case/'request.json', Path(feedback['request_path']),
        Path(feedback['report_path']), audit_path, result_path, receipt_path,
        output/'result.json', output/'chain/result.json', a.parent/'result.json']
    return dict(case=str(case), output=str(output), context=context,
                files=[file_reference(p) for p in paths]), feedback, selected, target


def _collision_budget(root_case, history, remaining_attempts):
    from layout_recovery import read, recovery_limits
    root_case = Path(root_case)
    runtime_path = root_case/'runtime.json'
    limits = recovery_limits(read(runtime_path) if runtime_path.is_file() else {})
    rows = [{k:r[k] for k in ('case','output','exit_code')} for r in history]
    actual = read(root_case/'layout_recovery_execution.json')
    actual_rows = [{k:r[k] for k in ('case','output','exit_code')} for r in actual['attempts']]
    if (actual.get('case') != str(root_case.resolve()) or actual.get('budget',{}).get('max_attempts') != limits['max_attempts']
            or rows != actual_rows[:len(rows)]
            or remaining_attempts != limits['max_attempts']-len(rows)
            or remaining_attempts < 1):
        raise ValueError('support_collision_attempt_budget_unbound')
    return dict(max_attempts=limits['max_attempts'], remaining_attempts=remaining_attempts, attempts=rows,
                runtime=file_reference(runtime_path) if runtime_path.is_file() else None)


def support_collision_omission_plan(root_case, previous_case, feedback, history, remaining_attempts):
    """A bounded best-effort gap, not a proof that every lamp is impossible."""
    from layout_recovery import read, COLLISION_BASIS
    import copy
    if type(remaining_attempts) is not int or remaining_attempts < 1: return None  # [claude] no longer budget-end only
    original = read(Path(root_case)/'source_request.json')
    selected = read(Path(previous_case)/'request.json')
    if len(feedback.get('pairs',[])) != 1 or _decorative_lamp_target(original,selected,feedback['pairs'][0]) is None:
        return None
    budget = _collision_budget(root_case, history, remaining_attempts)
    current_output = Path(feedback['path']).parents[4]
    current = _saved_collision_sample(root_case, previous_case, current_output, original)
    if current is None: return None
    sample, verified, selected, target = current
    if verified['sha256'] != feedback['sha256']: raise ValueError('support_collision_current_changed')
    if not budget['attempts'] or budget['attempts'][-1] != dict(case=str(Path(previous_case).resolve()),output=str(current_output),exit_code=1):
        raise ValueError('support_collision_current_not_executed')
    matching = [sample]
    context = sample['context']
    for row in reversed(budget['attempts'][:-1]):
        if row['exit_code'] != 1: continue
        try: prior = _saved_collision_sample(root_case,row['case'],row['output'],original)
        except (OSError, ValueError, KeyError, TypeError): continue
        if prior is None: continue
        previous = prior[0]['context']
        if (all(previous[k] == context[k] for k in ('child','support','support_candidate_asset_ids','support_candidate_record_ids'))
                and previous['child_candidate_asset_ids'] != context['child_candidate_asset_ids']):
            matching.append(prior[0]); break
    if len(matching) < 2: return None
    child, support, omitted = target
    rules = {r['entity_id']:r for r in selected['furniture']}
    entities = {e['entity_id']:e for e in selected['entities']}
    fixed = []
    for rid, rows in verified['report'].get('completed_room_assignments',{}).items():
        for eid, row in rows.items():
            if eid in omitted: continue
            if (eid not in entities or entities[eid]['room_id'] != rid
                    or row['asset_id'] not in rules[eid]['candidate_asset_ids']
                    or row['record_id'] not in rules[eid]['candidate_record_ids']
                    or row['pose'].get('entity_id') != eid or row['pose'].get('room_id') != rid):
                raise ValueError('support_collision_completed_selection_changed')
            pose = copy.deepcopy(row['pose']); pose.update({k:copy.deepcopy(v) for k,v in row.items() if k != 'pose'})
            fixed.append(pose)
    if {r['entity_id'] for r in fixed} != entities.keys()-set(omitted):
        raise ValueError('support_collision_completed_placements_missing')
    return dict(status='retry_with_recorded_layout_gap',failed_room_id=entities[child]['room_id'],
        changed_entity_id=child,layout_omitted_entity_ids=omitted,fixed_entities=fixed,
        omission_basis=COLLISION_OMISSION_BASIS,native_failure_status=COLLISION_BASIS,
        failed_support_entity_id=support,infeasibility_proven=False,replacement_exhausted=False,
        inventory_reduction_allowed=False,collision_samples=matching,collision_budget=budget)


def support_collision_omission_evidence(root_case, previous_case, feedback, plan, history, remaining_attempts):
    from layout_recovery import read
    import json
    replay = support_collision_omission_plan(root_case,previous_case,feedback,history,remaining_attempts)
    if replay != plan: raise ValueError('support_collision_plan_changed')
    proof = dict(schema=COLLISION_OMISSION_SCHEMA,root_case=str(Path(root_case).resolve()),
        original=file_reference(Path(root_case)/'source_request.json'),plan=plan)
    directory = Path(root_case)/'layout_recovery_evidence/omission_proofs'; directory.mkdir(parents=True,exist_ok=True)
    path = directory/(fingerprint(proof)+'.json')
    if not path.exists():
        with path.open('x') as stream: json.dump(proof,stream,sort_keys=True,indent=2)
    if read(path) != proof: raise ValueError('support_collision_proof_changed')
    return dict(reason=COLLISION_OMISSION_BASIS,root_entity_id=plan['changed_entity_id'],
        omitted_entity_ids=plan['layout_omitted_entity_ids'],proof_path=str(path.resolve()),proof_sha256=file_reference(path)['sha256'])


def _validate_support_collision_proof(original, proof, reference, omissions):
    from layout_recovery import read, find_collision_failure, sha
    root = Path(proof['root_case']).resolve(); plan = proof['plan']
    if Path(proof['original']['path']).resolve() != root/'source_request.json' or checked_read(proof['original'],root) != original:
        raise ValueError('support_collision_original_changed')
    budget = plan['collision_budget']; current = plan['collision_samples'][0]
    for sample in plan['collision_samples']:
        for ref in sample['files']: checked_read(ref,root)
    if budget['runtime'] is not None and sha(budget['runtime']['path']) != budget['runtime']['sha256']:
        raise ValueError('support_collision_budget_changed')
    feedback = find_collision_failure(current['output'])
    replay = support_collision_omission_plan(root,current['case'],feedback,budget['attempts'],budget['remaining_attempts'])
    if replay != plan or reference['root_entity_id'] != plan['changed_entity_id'] or reference['omitted_entity_ids'] != plan['layout_omitted_entity_ids']:
        raise ValueError('support_collision_omission_changed')
    if any(omissions.get(eid) != reference for eid in plan['layout_omitted_entity_ids']):
        raise ValueError('support_collision_omission_inconsistent')


FLOOR_COVER_COLLISION_SCHEMA = 'rhg.layout-omission-proof.floor-cover-collision.v1'


def _floor_cover_collision_proof_plan(root_case, case, output):
    from layout_recovery import _floor_cover_collision_plan, read
    root_case, case = Path(root_case).resolve(), Path(case).resolve()
    original = read(root_case/'source_request.json')
    def target(original, selected, feedback):
        plan = _floor_cover_collision_plan(original, selected, feedback)
        if plan is None:
            return None
        cover = plan['changed_entity_id']
        other = next(eid for eid in feedback['pairs'][0] if eid != cover)
        return cover, other, plan['layout_omitted_entity_ids']
    sample = _saved_collision_sample(root_case, case, output, original, target_resolver=target)
    if sample is None:
        raise ValueError('floor_cover_collision_omission_not_supported')
    saved, feedback, selected, _ = sample
    ledger_path = case/'furnishing_fulfillment.json'
    prior = read(ledger_path)
    plan = _floor_cover_collision_plan(original, selected, feedback,
        layout_omissions=prior.get('layout_omissions', {}))
    if plan is None:
        raise ValueError('floor_cover_collision_omission_already_used')
    saved['files'].append(file_reference(ledger_path))
    return saved, feedback, plan


def floor_cover_collision_omission_evidence(root_case, previous_case, feedback, plan):
    """Bind a gap to actual failed saved geometry, without inventing a grid failure."""
    from layout_recovery import FLOOR_COVER_COLLISION_BASIS, read
    import json
    root_case, previous_case = Path(root_case).resolve(), Path(previous_case).resolve()
    output = Path(feedback['path']).resolve().parents[4]
    saved, verified, replay = _floor_cover_collision_proof_plan(root_case, previous_case, output)
    if (verified['path'] != feedback['path'] or verified['sha256'] != feedback['sha256']
            or replay != plan):
        raise ValueError('floor_cover_collision_omission_changed')
    proof = dict(schema=FLOOR_COVER_COLLISION_SCHEMA, root_case=str(root_case),
        original=file_reference(root_case/'source_request.json'), sample=saved, plan=plan)
    directory = root_case/'layout_recovery_evidence/omission_proofs'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory/(fingerprint(proof)+'.json')
    if not path.exists():
        with path.open('x') as stream:
            json.dump(proof, stream, sort_keys=True, indent=2)
    if read(path) != proof:
        raise ValueError('floor_cover_collision_proof_changed')
    return dict(reason=FLOOR_COVER_COLLISION_BASIS, root_entity_id=plan['changed_entity_id'],
        omitted_entity_ids=plan['layout_omitted_entity_ids'], proof_path=str(path), proof_sha256=file_reference(path)['sha256'])


def _validate_floor_cover_collision_proof(original, proof, reference, omissions):
    from layout_recovery import FLOOR_COVER_COLLISION_BASIS
    root = Path(proof['root_case']).resolve()
    if (Path(proof['original']['path']).resolve() != root/'source_request.json'
            or checked_read(proof['original'], root) != original):
        raise ValueError('floor_cover_collision_original_changed')
    sample = proof['sample']
    for ref in sample['files']:
        checked_read(ref, root)
    saved, _, replay = _floor_cover_collision_proof_plan(root, sample['case'], sample['output'])
    if (saved != sample or replay != proof['plan']
            or reference.get('reason') != FLOOR_COVER_COLLISION_BASIS
            or reference['root_entity_id'] != replay['changed_entity_id']
            or reference['omitted_entity_ids'] != replay['layout_omitted_entity_ids']
            or any(omissions.get(eid) != reference for eid in replay['layout_omitted_entity_ids'])):
        raise ValueError('floor_cover_collision_omission_changed')
