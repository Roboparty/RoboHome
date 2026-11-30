"""Full-index selection before cache reuse; progress-driven native activation and retries.

Prepared databases are evidence caches. They never define the discovery universe.
Only the final native engine can certify a layout or saved-scene geometry.
"""
from __future__ import annotations
import copy
import os
import hashlib
import inspect
import json
import math
import re
import time
from pathlib import Path
import layout_failure_memory


def _cooktop_first(ranked):
    """Stable cooktop/range ordering in known-dimension slots only."""
    slots = []
    known = []
    for index, hit in enumerate(ranked):
        dims = hit.get('dimensions_m', hit.get('dimensions'))
        if (not isinstance(dims, (list, tuple)) or len(dims) != 3
                or any(type(d) not in (int, float) or not math.isfinite(d) or d <= 0 for d in dims)):
            continue
        slots.append(index)
        known.append((dims[2] > .30, hit))
    known.sort(key=lambda row: row[0])
    ordered = list(ranked)
    for index, (_, hit) in zip(slots, known):
        ordered[index] = hit
    return ordered


def attach_activation_release_pointers(catalog,release_pointers):
    """Return catalog with source_attribute_release attached to activated candidates lacking it.

    Only attaches when the candidate's own source_release_record_id equals the id activation resolved from that
    release; every hash/frame/semantics check in installation_contracts still runs on the pinned release."""
    if not release_pointers:return catalog
    out=dict(catalog)
    for ref,candidate in catalog.items():
        if not isinstance(candidate,dict) or candidate.get('source_attribute_release'):continue
        known=release_pointers.get(candidate.get('pool_candidate_key') or ref)
        if known and candidate.get('source_release_record_id')==known[0]:
            out[ref]=dict(candidate,source_attribute_release=copy.deepcopy(known[1]))
    return out

def _placeholder_dimension_rejection(entity, candidate):
    from procedural_placeholder_contract import dimension_mismatch_reason
    return dimension_mismatch_reason(entity, candidate)


def _defer_unpaired_kitchen_sinks(request, catalog):
    """Apply the native sink/counter pairing rule before layout.

    Native layout admits a kitchen counter that supports a sink only if the
    counter is a verified counter component. When none of the counter's
    admitted candidates is one, the sink (an auxiliary item) is recorded as
    unmet instead of failing the whole native layout. Mutates `request`;
    returns {sink_entity_id: omission_evidence}.
    """
    try:
        from bind_fixed_layout import _counter_requires_verified_component, _verified_counter_component
    except ImportError:
        return {}
    rules={r['entity_id']:r for r in request.get('furniture',[])}
    deferred={}
    for entity in request.get('entities',[]):
        eid=entity['entity_id']
        if not _counter_requires_verified_component(entity,request['entities']):continue
        refs=rules.get(eid,{}).get('candidate_record_ids',[])
        if not refs or any(ref in catalog and _verified_counter_component(catalog[ref]) for ref in refs):continue
        for child in request['entities']:
            if ((child.get('supported_by_entity_id') or child.get('support_entity_id'))!=eid
                    or child.get('role')!='sink'):continue
            rule=rules.get(child['entity_id'])
            if rule and rule.get('candidate_record_ids'):
                rule.update(candidate_record_ids=[],candidate_asset_ids=[])
                deferred[child['entity_id']]=dict(reason='sink_counter_pair_requires_verified_component',
                    counter_entity_id=eid,counter_candidate_record_ids=list(refs),
                    resolution='pin a verified counter component (e.g. a native kitchen pair) via --asset-plan')
    return deferred


_NO_SUPPORT_PLANE=re.compile(r'No substantial support plane for (\S+)')


def _support_plane_gap_assets(closure):
    """Assets the cabinet layout-evidence producer rejected because the source has no usable top plane.

    The producer stops with the asset id in its own log (the closure error only names that log). The source is unusable as a
    supporting cabinet, which is a candidate-level fact: other candidates may still serve, so the selection advances.
    """
    found=set()
    for error in closure.get('errors') or []:
        for path in re.findall(r'(/\S+producer\.log)',str(error)):
            try:text=Path(path).read_text(errors='replace')
            except OSError:continue
            found.update(_NO_SUPPORT_PLANE.findall(text))
    return found


_PARENT_EVIDENCE=frozenset({'surface','obstacles','surface_attach','support_plane'})
_FLOOR_EVIDENCE=frozenset({'floor_body','floor_attach'})


def _evidence_gap_applies(entity_id,missing,inventory):
    """Whether a source's missing native layout evidence is required for this entity.

    The native closure asks parent-surface evidence (surface, obstacles, support
    plane) only of entities that support children, and floor-body evidence only
    of entities that are not carried by a parent. Unknown evidence kinds keep
    the conservative rule: every entity using the record is affected.
    """
    kinds=set(missing or [])
    if not kinds or kinds-(_PARENT_EVIDENCE|_FLOOR_EVIDENCE):
        return True
    entities=[e for e in inventory.get('entities') or [] if isinstance(e,dict)]
    parents={e.get('supported_by_entity_id') or e.get('support_entity_id') for e in entities}
    parents.discard(None)
    own=next((e for e in entities if e.get('entity_id')==entity_id),{})
    carried=bool(own.get('supported_by_entity_id') or own.get('support_entity_id'))
    if kinds&_PARENT_EVIDENCE and entity_id in parents:
        return True
    if kinds&_FLOOR_EVIDENCE and not carried:
        return True
    return False


def _evidence_gap_scope(inventory,catalog,gaps,plane_gap_assets):
    """(entity, record) pairs a layout-evidence gap excludes.

    A source used by one entity is excluded for it, as before. When several
    entities share the source, only those that need the missing evidence lose
    it, unless none of them can be identified as needing it (then all do).
    """
    holders={}
    for rule in inventory.get('furniture') or []:
        for ref in rule.get('candidate_record_ids',[]):
            if ref in gaps or (ref in catalog and catalog[ref]['asset_id'] in plane_gap_assets):
                key=ref if ref in gaps else catalog[ref]['asset_id']
                holders.setdefault(key,[]).append((rule['entity_id'],ref))
    scoped=set()
    for key,pairs in holders.items():
        if len({eid for eid,_ in pairs})<2:
            scoped.update(pairs);continue
        relevant=[(eid,ref) for eid,ref in pairs
                  if _evidence_gap_applies(eid,gaps.get(ref,['support_plane']),inventory)]
        scoped.update(relevant or pairs)
    return scoped


_SOURCE_DEPENDENT_BINDINGS=frozenset({'bookcase','cooktop','lamp'})


def _binding_category_reason(entity,hit):
    """Reject a source whose catalogue category the final room audit would not accept for this slot.

    Mirrors engine/room_program.binding_allowed_categories (one contract for retrieval and audit).
    Slots whose accepted categories depend on the bound source (qualified bookcase shelves,
    lamp-family labels, floor-range cooktops) and slots without a binding kind are not judged here.
    """
    try:
        from room_program import binding_allowed_categories
    except ImportError:
        return None
    contract=binding_allowed_categories(entity)
    if contract is None or contract[0] in _SOURCE_DEPENDENT_BINDINGS:
        return None
    category=None
    raw=hit.get('raw_record_json')
    if isinstance(raw,str):
        try:category=json.loads(raw).get('category')
        except ValueError:return None
    elif isinstance(hit.get('source_admission_metadata'),dict):
        category=hit['source_admission_metadata'].get('category')
    if not isinstance(category,str) or not category.strip():
        return None
    normalized='_'.join(category.lower().split())
    if normalized in contract[1]:
        return None
    return 'binding_category_not_accepted_by_room_audit:'+normalized+'->'+contract[0]


def _layout_evidence_gaps(closure):
    """Record keys whose native layout evidence is missing, from closure errors.

    Only 'native_consumer_closure_incomplete' (JSON map of record -> missing
    fields) and single-record attach failures qualify; returns {} otherwise.
    """
    gaps={}
    for error in closure.get('errors') or []:
        text=error.get('error','') if isinstance(error,dict) else str(error)
        for marker in ('native_consumer_closure_incomplete: ',):
            if marker in text:
                try:value=json.loads(text.split(marker,1)[1])
                except ValueError:return {}
                if not isinstance(value,dict):return {}
                for key,fields in value.items():
                    gaps.setdefault(str(key),[]).extend(fields if isinstance(fields,list) else [fields])
                break
        else:
            match=re.search(r'native_(surface|floor)_attach_failed: ([0-9a-f]{16,})',text)
            if not match:return {}
            gaps.setdefault(match.group(2),[]).append(match.group(1)+'_attach')
    return gaps


def _style_preference_relaxed(need_report):
    """Scene style is a preference, not a hard filter.

    A source that is not a style_match may be used only when this function's
    ranked pool contains no style_match candidate at all (for example toilets,
    sinks or wardrobes without style labels). Whenever any style_match
    candidate exists, the strict style gate still applies.
    """
    report=need_report or {}
    pool=report.get('ranked_assets') or report.get('hits') or []
    return bool(pool) and not any(h.get('style_status')=='style_match' for h in pool)


def _save_retrieval(round_dir,discovery,baseline):
    """Round 1 keeps the full retrieval. Later rounds change a few ranked rows, so they record only what was removed or
    added relative to that baseline (nothing reads the per-round retrieval files back)."""
    rows={n['entity_id']:[h['asset_id'] for h in n.get('ranked_assets',[])] for n in discovery.get('needs',[])}
    if baseline is None:
        _save(round_dir/'retrieval.json',discovery,compact=True)
        return dict(path=str(round_dir/'retrieval.json'),rows=rows) if discovery.get('status')=='ok' else None
    removed={e:sorted(set(ids)-set(rows.get(e,[]))) for e,ids in baseline['rows'].items()}
    added={e:sorted(set(ids)-set(baseline['rows'].get(e,[]))) for e,ids in rows.items()}
    _save(round_dir/'retrieval.json',dict(schema='rhg.retrieval_delta.v1',status=discovery.get('status'),
        errors=discovery.get('errors'),baseline_retrieval=baseline['path'],
        ranked_assets_removed_by_need={e:v for e,v in removed.items() if v},
        ranked_assets_added_by_need={e:v for e,v in added.items() if v}),compact=True)
    return baseline


def _save(path, value, *, compact=False):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=None if compact else 2,
                              allow_nan=False)+'\n')


def retrieval_needs(request, spec):
    from style_combination import build_style_plan, needs_for_entity, appearance_targets
    from furnishing_suitability import (_policy, _entities, _room, _zone,
        _requirements, _room_dimensions)
    from asset_retrieval_audit import _entity_role
    from style_policy import policy as request_style_policy, soft_need
    selected_style_policy=request_style_policy(request)
    policy=_policy(spec,request);needs=[]
    rules={r['entity_id']:r for r in request.get('furniture',[])}
    definitions=_entities(spec,request)
    plan=build_style_plan(spec,request)
    global_targets=appearance_targets(spec.get('style'))
    global_targets.update(appearance_targets(request.get('style')))
    sofa_requirements={}
    for entity in definitions:
        if entity.get('category')=='sofa':
            room=_room(entity,spec);zone=_zone(entity,room,request,policy)
            sofa_requirements[entity['room_id']]=_requirements(entity,room,zone,policy)
    for entity in definitions:
        room=_room(entity,spec);zone=_zone(entity,room,request,policy)
        req=_requirements(entity,room,zone,policy)
        if entity.get('category')=='coffee_table' and req.get('reference_pending'):
            # Discovery uses the declared sofa range, never an undersized cached sofa.
            sofa=sofa_requirements.get(entity['room_id'],{})
            req.pop('reference_pending',None)
            for bound,ratio in [('min',policy['coffee_table_min_sofa_ratio']),
                                ('target',policy['coffee_table_target_sofa_ratio']),
                                ('max',policy['coffee_table_max_sofa_ratio'])]:
                if sofa.get(bound+'_width_m'):
                    req[bound+'_width_m']=sofa[bound+'_width_m']*ratio
        need=dict(entity_id=entity['entity_id'],role=_entity_role(entity),
            room_id=entity['room_id'],room_dimensions_m=_room_dimensions(room),
            style=({'tags':copy.deepcopy(global_targets['style_tags'])}
                   if global_targets.get('style_tags') else {}),
            functional_role=entity.get('furnishing_function') or entity.get('procedural_kind'))
        need['size_preferences']={k:v for k,v in req.items() if k in {
            'min_width_m','target_width_m','max_width_m','min_height_m','max_height_m'}}
        if entity.get('category')=='wardrobe' and policy.get('adaptive_wardrobe_preference'):
            need['adaptive_wardrobe_preference']=True
        if entity.get('category')=='desk' and policy.get('residential_desk_preference'):
            need['residential_desk_preference']=True
            need['size_preferences'].update({k:req[k] for k in (
                'min_depth_m','target_depth_m','min_height_m','max_height_m','target_height_m') if k in req})
        if req.get('target_width_m'):need['target_width_m']=req['target_width_m']
        need.update({k:v for k,v in req.get('hard_requirements',{}).items() if k in {
            'min_width_m','target_width_m','max_width_m','min_height_m','max_height_m'}})
        need.update(needs_for_entity(plan,entity))
        # Structured entity style is an explicit exception to the global plan.
        # The new adapter does not pass parser bookkeeping through legacy token
        # matching, or let a global design intent veto a local requirement.
        local_style=entity.get('style')
        independent_style=bool(need['explicit_appearance'].get('style_tags'))
        if local_style:
            for dimension,targets in appearance_targets(local_style).items():
                if targets:
                    need['explicit_appearance'].setdefault(dimension,targets)
                    need['style_preferences'][dimension]=copy.deepcopy(need['explicit_appearance'][dimension])
            if isinstance(local_style,dict) and local_style.get('compatible_labels'):
                # Compatible labels denote alternatives, not a hybrid style
                # requiring every label to occur on the same model.
                if not independent_style:
                    need['explicit_style_match']='any'
        if need['explicit_appearance'].get('style_tags'):
            need['style']={'tags':copy.deepcopy(need['explicit_appearance']['style_tags'])}
        elif isinstance(need.get('style'),dict) and need['style'].get('style_tags'):
            need['style']={'tags':copy.deepcopy(need['style']['style_tags'])}
        rule=rules.get(entity['entity_id'],{})
        if rule.get('asset_id'):need['asset_id']=rule['asset_id']
        if rule.get('candidate_asset_ids'):
            need['candidate_asset_ids']=copy.deepcopy(rule['candidate_asset_ids'])
        # Explicit multi-asset/record pins remain in original_request for native
        # admission; they never become the full-index discovery universe.
        if selected_style_policy=='soft':
            need['style_policy']='soft';need=soft_need(need)
        from children_room_policy import apply_children_style_need
        need=apply_children_style_need(need,entity,room,request)
        needs.append(need)
    return needs


def _default_qualifier(runtime, *, session=None):
    from style_attribute_consumer import load_attribute_releases
    from semantic_eligibility import source_semantic_evidence, candidate_suitability
    from joint_layout import annotation_blocker_reason
    reader=(session.attribute_reader(runtime,load_attribute_releases) if session is not None
            else load_attribute_releases(runtime['attribute_release']))
    parameters=inspect.signature(annotation_blocker_reason).parameters
    contextual=('request' in parameters or any(p.kind==p.VAR_KEYWORD for p in parameters.values()))
    def qualify(candidate,request,entity):
        source=source_semantic_evidence(reader,candidate,verify_files=False)
        reason=candidate_suitability(entity,candidate,request,source)
        if reason:return reason
        evidence,reason=reader.consume(candidate,request,entity,verify_files=False)
        if reason:return reason
        return annotation_blocker_reason(candidate,evidence,reader,
            **(dict(request=request,entity=entity) if contextual else {}))
    return qualify


def _registered_component(candidate):
    if not candidate.get('native_kitchen_pair'):return None
    from native_kitchen_contract import certificate
    proof=certificate(candidate)  # Verifies recipe, original parts, runtime bytes and transform.
    if proof:
        return dict(certificate=candidate['native_kitchen_pair'],
            source_manifest_path=proof['source_manifest_path'],
            source_manifest_sha256=proof['source_manifest_sha256'],
            source_recipe_path=proof['recipe_path'],
            source_recipe_sha256=proof['source_recipe_sha256'],
            discovery_basis='authenticated_derived_component_recipe_not_raw_sqlite_asset',
            raw_sqlite_match=False)


def _selected_binding_rejection(hit,pin,catalog,binding,eid,bound_refs=()):
    """Advance only from exact prepared identities explicitly rejected by bind.

    Absence from the bound domain alone is not evidence. A missing or stale
    prepared variant must still be prepared from the current full-index source.
    """
    observation=hit.get('appearance_observation') or {}
    source=pin.get('source_sha256') or pin.get('asset_sha256') or observation.get('source_sha256')
    target=pin.get('runtime_sha256') or observation.get('runtime_sha256')
    if any(not isinstance(value,str) or re.fullmatch(r'[0-9a-fA-F]{64}',value) is None
           for value in (source,target)):
        return None
    if pin.get('source_sha256') and pin.get('asset_sha256') and pin['source_sha256']!=pin['asset_sha256']:
        return None
    if (observation.get('source_sha256') and source!=observation['source_sha256'] or
            observation.get('runtime_sha256') and target!=observation['runtime_sha256']):
        return None
    refs=[]
    pinned_refs={pin['record_id']} if pin.get('record_id') else set(pin.get('candidate_record_ids',[]))
    for ref,candidate in catalog.items():
        if (candidate.get('asset_id')!=hit['asset_id'] or
                candidate.get('asset_sha256')!=source or candidate.get('runtime_sha256')!=target or
                pinned_refs and ref not in pinned_refs or
                pin.get('canonical_transform') and candidate.get('canonical_transform')!=pin['canonical_transform']):
            continue
        refs.append(ref)
    if not refs:return None
    if set(refs)&set(bound_refs):return None
    audit=next((r for r in binding.get('entities',[]) if r['entity_id']==eid),{})
    reasons=audit.get('record_rejections',{})
    hard={'native_semantic_mismatch','native_functional_dimensions_outside_role_range',
          'g1_conservative_lateral_grip_limit','g1_nominal_support_height_range',
          'counter_supported_cooktop_native_height_exceeds_0_25m','cooking_appliance_dimensions_unsupported',
          'task_requires_single_object_source_is_compound',
          'task_single_object_source_metadata_unknown',
          'utility_storage_source_is_media_console',
          'utility_storage_source_function_unqualified',
          'utility_storage_source_function_unknown',
          'utility_storage_source_identity_unqualified'}
    if all(reasons.get(ref) in hard for ref in refs):
        return dict(reason='selected_prepared_variant_native_binding_rejected',
            record_rejections={ref:reasons[ref] for ref in refs},
            source_sha256=source,runtime_sha256=target)
    return None


def prepare_dynamic_domains(runtime, request, spec, case, *, seed,
        batch_size=4,max_rounds=None,max_new_assets=None,retrieve=None,bind=None,
        load_catalog=None,activate=None,qualify=None,component_evidence=None,
        collision_check=None,layout_cache_check=None,source_precheck=None,session=None,
        recovery=None,installation_bind=None):
    """Return runtime/request/report; report.passed means ready for native layout.

    Original user requirements/pins are copied once and rebound after each batch.
    Failure and budget states are explicit; no fallback to unsuitable cached data.
    Dependency injection is for focused controller tests, not admission overrides
    in the public CLI.
    """
    if type(batch_size) is not int or batch_size<1:
        raise ValueError('Batch size must be a positive integer')
    for name,value in (('max_rounds',max_rounds),('max_new_assets',max_new_assets)):
        if value is not None and (type(value) is not int or value<1):
            raise ValueError(name+' must be a positive integer or None')
    from selection_session_cache import SelectionSession
    session=SelectionSession() if session is None else session
    from style_policy import policy as request_style_policy
    selected_style_policy=request_style_policy(request)
    original=copy.deepcopy(request);current=copy.deepcopy(runtime);case=Path(case)
    failure_memory_key = layout_failure_memory.floor_plan_key(original) if layout_failure_memory.enabled() else None
    import activation_rejection_cache as negative_cache
    negative_cache.configure(current)
    collision_policy=original.get('collision_admission_policy','disabled')
    if collision_policy not in ('disabled','source_solid_v1'):
        raise ValueError('Unsupported collision_admission_policy')
    solid_admission=collision_policy=='source_solid_v1'
    if not solid_admission:
        collision_check=None
    from furnishing_fulfillment import fingerprint
    request_fingerprint=fingerprint([original,spec])
    recovery=copy.deepcopy(recovery or {})
    if recovery and recovery.get('request_fingerprint')!=request_fingerprint:
        raise ValueError('recovery_request_fingerprint_changed')
    layout_omissions=recovery.get('layout_omissions',{})
    if layout_omissions:
        from layout_recovery_evidence import validate_layout_omissions
        validate_layout_omissions(original,layout_omissions)
    original_rules={r['entity_id']:r for r in original.get('furniture',[])}
    retained=recovery.get('retained_records',{})
    for eid,selection in retained.items():
        pin=original_rules[eid]
        if (pin.get('asset_id') and pin['asset_id']!=selection['asset_id'] or
            pin.get('candidate_asset_ids') and selection['asset_id'] not in pin['candidate_asset_ids'] or
            pin.get('record_id') and selection['record_ids']!=[pin['record_id']] or
            pin.get('candidate_record_ids') and not set(selection['record_ids'])<=set(pin['candidate_record_ids'])):
            raise ValueError('recovery_conflicts_with_original_pin: '+eid)
    case_id=recovery.get('case_id') or str(case.resolve())
    from style_combination import build_style_plan
    style_plan=build_style_plan(spec,original)
    _save(case/'style_combination_plan.json',style_plan)
    started=time.monotonic()
    def progress(stage, **fields):
        event=dict(stage=stage,elapsed_s=round(time.monotonic()-started,3),**fields)
        _save(case/'selection_progress.json',event)
        print(json.dumps(event,ensure_ascii=False),flush=True)
    needs=retrieval_needs(original,spec)
    report=dict(schema='rhg.dynamic_selection.v1',passed=False,
        status='pending',candidate_universe='full_sqlite',
        prepared_catalog_role='processing_reuse_after_cache_independent_selection',
        style_plan=style_plan,appearance_qualified=False,
        selection_policy='full_index_first_ranked_asset_before_prepared_cache',
        original_requirements_preserved=True,needs=needs,rounds=[],
        budgets=dict(batch_size=batch_size,max_rounds=max_rounds,max_new_assets=max_new_assets),
        native_layout_passed=False,saved_geometry_passed=False,
        collision_admission_policy=collision_policy)
    _save(case/'source_request.json',original)
    pool_session=None
    if retrieve is None:
        from style_candidate_pools import choose_style_scope,scope_needs,resolve_index
        try:
            index=resolve_index(current);current['retrieval_index']=str(index.resolve())
            scope=choose_style_scope(index,original,spec,seed=seed)
            needs=scope_needs(needs,scope,index)
        except (OSError,ValueError,KeyError) as exc:
            report.update(status='style_pool_configuration_failed',errors=[type(exc).__name__+': '+str(exc)])
            _save(case/'dynamic_selection.json',report)
            return current,copy.deepcopy(original),report
        report.update(style_scope=scope,needs=needs,candidate_universe=('full_role_pools' if selected_style_policy=='soft' else 'selected_style_function_pools'),
            selection_policy=('full_role_pool_style_preferences' if selected_style_policy=='soft' else 'style_first_function_pool_ranked_before_prepared_cache'))
        style_plan['style_scope']=scope
        style_plan['name']='_'.join(scope['style_ids'])
        for target in style_plan['roles'].values():target['style_tags']=scope['style_ids']
        _save(case/'selected_style.json',scope)
        _save(case/'style_combination_plan.json',style_plan)
    if original.get('style'):
        # Legacy native global style has no per-entity override protocol. The
        # public adapter style plan supports exceptions; do not pretend a legacy
        # global hard constraint was overridden when the native solver would
        # still apply it. Preserve the input and stop before expensive work.
        from style_combination import appearance_targets
        from appearance_matching import labels
        global_style=appearance_targets(original['style'])
        if report.get('style_scope',{}).get('mode')=='explicit':
            global_style['style_tags']=report['style_scope']['style_ids']
        conflicts=[]
        for need in needs:
            explicit=need.get('explicit_appearance',{})
            if (selected_style_policy=='hard' and explicit.get('style_tags') and global_style.get('style_tags') and not labels(explicit['style_tags'])&labels(global_style.get('style_tags')) or
                    any(explicit.get(dimension) and original['style'].get(native_key)
                        for dimension,native_key in [('colors','palette_hex'),('materials','materials'),('shapes','shape_terms')])):
                conflicts.append(need['entity_id'])
        if conflicts:
            report.update(status='unsupported_legacy_native_global_style_exception',
                errors=['Native request.style has no entity override protocol; use scene_spec.style for the adapter combination plan and per-entity requirements.appearance for exceptions.'],
                conflicting_entities=conflicts)
            _save(case/'dynamic_selection.json',report)
            return current,copy.deepcopy(original),report
    if retrieve is None:
        from dynamic_retrieval import retrieve_candidates
        from style_candidate_pools import CandidatePoolSession
        pool_session=(CandidatePoolSession.restore(recovery['pool_path'],retrieve_candidates,
            case_id=case_id,request_fingerprint=request_fingerprint,seed=seed,
            index=current['retrieval_index'],appearance_index=current.get('appearance_index'))
            if recovery.get('pool_path') else CandidatePoolSession(retrieve_candidates))
        retrieve=pool_session
    if installation_bind is None:
        from installation_contracts import bind_installation_contracts
        installation_bind=bind_installation_contracts
    if bind is None:
        from prepare_task_runtime import bind_domains
        binder_parameters=inspect.signature(bind_domains).parameters
        bind_loader=lambda rt,req:bind_domains(rt,req,**(dict(session=session) if 'session' in binder_parameters else {}))
        bind=lambda rt,req:session.bind(rt,req,bind_loader)
    if load_catalog is None:
        from task_asset_selection import prepared_catalog
        load_catalog=lambda rt:session.prepared_catalog(rt,prepared_catalog)[0]
    if activate is None:
        try:
            from native_asset_activation import activate_candidates
            activate=activate_candidates
        except ImportError:pass
    if solid_admission and collision_check is None and qualify is None:
        from native_collision_filter import filter_source_solids
        collision_check=lambda rt,cat,refs,out:filter_source_solids(rt,cat,refs,out,session=session)
    if layout_cache_check is None and qualify is None:
        from native_layout_cache_extension import ensure_layout_caches
        layout_cache_check=ensure_layout_caches
    excluded=set();attempted=set();attempted_assets=set();release_pointers={};activated_count=0;result=copy.deepcopy(original)
    failed_attempts={};prepared_records={}
    negative_stats=dict(hits=0,writes=0)
    support_blocked=set();admitted_components={}
    from furnishing_support_precheck import SupportPairMemo
    support_pair_memo=SupportPairMemo()
    excluded_by_need={n['entity_id']:set(recovery.get('excluded_by_need',{}).get(n['entity_id'],[])) for n in needs}
    passed_support_probes=set()
    def check_support_inventory(inventory, *, partial_probe=False):
        from support_selection_progress import measured_pair_blocks
        lost=(set() if partial_probe else set(recovery.get('required_entity_ids',[]))-{e['entity_id'] for e in inventory['entities']})
        if lost:
            report.update(layout_unresolved_entities=sorted(lost),
                explanation='Layout exclusions do not prove source unavailability or justify removing furnishings')
        signature=tuple(sorted((r['entity_id'],tuple(r.get('candidate_record_ids',[]))) for r in inventory['furniture']))
        if partial_probe and signature in passed_support_probes:return 'ready'
        authenticated={(r['entity_id'],r['asset_id']) for r in row['registered_components']}
        for rule in inventory['furniture']:
            refs=[ref for ref in rule.get('candidate_record_ids',[])
                if (rule['entity_id'],catalog[ref]['asset_id']) in authenticated]
            if refs:admitted_components[rule['entity_id']]=refs
        if layout_cache_check is not None:
            progress('native_layout_evidence_closure',round=round_number)
            try:updates,closure=layout_cache_check(current,inventory,round_dir/('support_probe_layout_caches' if partial_probe else 'layout_caches'))
            except Exception as exc:
                updates={};closure=dict(passed=False,errors=[type(exc).__name__+': '+str(exc)])
            report['layout_cache_closure']=closure
            if closure.get('passed') is not True:
                # A source whose native layout evidence cannot be produced (e.g. a
                # counter-family cabinet outside the surface producer's roles) is a
                # candidate-level rejection: advance to another source. Any other
                # closure failure still stops selection.
                gaps=_layout_evidence_gaps(closure)
                plane_gap_assets=_support_plane_gap_assets(closure)
                advanced=False
                scoped=_evidence_gap_scope(inventory,catalog,gaps,plane_gap_assets)
                for rule in inventory['furniture']:
                    eid=rule['entity_id']
                    for ref in rule.get('candidate_record_ids',[]):
                        missing=gaps.get(ref,['support_plane'])
                        # A record can serve several entities (one cabinet as a counter and as bathroom storage).
                        # Parent-surface evidence is only required from the entity that supports children.
                        if (eid,ref) not in scoped:continue
                        if ((ref in gaps or (ref in catalog and catalog[ref]['asset_id'] in plane_gap_assets))
                                and ref in catalog and catalog[ref]['asset_id'] not in excluded_by_need[eid]):
                            excluded_by_need[eid].add(catalog[ref]['asset_id'])
                            row.setdefault('layout_evidence_rejections',[]).append(dict(entity_id=eid,
                                asset_id=catalog[ref]['asset_id'],record_id=ref,missing=missing,
                                reason='native_layout_evidence_unavailable_for_source'))
                            advanced=True
                if advanced:
                    progress('advance_after_layout_evidence_gap',round=round_number)
                    return 'retry'
                report.update(status='native_layout_cache_failed',errors=closure.get('errors',[]))
                return 'failed'
            current.update(updates)
        blocked,pair_report=measured_pair_blocks(current,inventory,catalog,pair_memo=support_pair_memo)
        row['support_pair_precheck']=pair_report
        _save(round_dir/'support_pair_precheck.json',pair_report)
        if blocked:
            fresh=set(blocked)-support_blocked
            support_blocked.update(blocked)
            if not fresh:
                report.update(status='support_pair_candidates_exhausted',
                    support_blocked_pairs=[list(p) for p in sorted(support_blocked)])   # [claude C13]
                return 'failed'
            progress('advance_after_measured_support_pair_rejection',round=round_number,pairs=len(fresh))
            return 'retry'
        measured_pairs=pair_report.get('pairs',[])
        if (partial_probe and pair_report.get('status')!='unknown' and measured_pairs
                and all(p.get('status') in {'feasible','incompatible'} for p in measured_pairs)):
            passed_support_probes.add(signature)
        return 'ready'
    round_number=0
    catalog={}
    bedroom_diversity=None
    retrieval_baseline=None
    while True:
        if max_rounds is not None and round_number>=max_rounds:
            report['status']='retrieval_round_budget_reached';break
        round_number+=1
        _save(case/'runtime.json',current)
        excluded_at_start={eid:set(values) for eid,values in excluded_by_need.items()}
        round_dir=case/'dynamic_selection'/f'round_{round_number:02d}'
        round_dir.mkdir(parents=True,exist_ok=False)
        progress('style_function_pool' if pool_session else 'full_sqlite_retrieval',round=round_number)
        round_needs=copy.deepcopy(needs)
        for need in round_needs:
            need['exclude_asset_ids']=sorted(excluded_by_need[need['entity_id']])
        discovery=retrieve(Path(current.get('retrieval_index') or current['annotation_index']),round_needs,seed=seed,
            batch_size=batch_size,exclude_asset_ids=sorted(excluded),
            **({'appearance_index':current['appearance_index']} if current.get('appearance_index') else {}))
        retrieval_baseline=_save_retrieval(round_dir,discovery,retrieval_baseline)
        row=dict(round=round_number,retrieval_status=discovery.get('status'),
            qualification_rejections=[],registered_components=[],unresolved=[],activation=None)
        report['rounds'].append(row)
        if discovery.get('status')!='ok' or discovery.get('errors'):
            report.update(status='full_index_retrieval_failed',errors=discovery.get('errors',[]));break
        by_need={n['entity_id']:n for n in discovery['needs']}
        if set(by_need)!={e['entity_id'] for e in original['entities']}:
            report.update(status='incomplete_full_index_coverage');break
        # Import and inspect prepared caches only after full-index retrieval.
        progress('native_cache_and_attribute_qualification',round=round_number)
        try:
            # Recovery narrows only this native bind call. Original intent,
            # retrieval needs and the persisted pool fingerprint stay intact.
            bind_request=copy.deepcopy(original)
            for rule in bind_request['furniture']:
                if rule['entity_id'] in retained:
                    rule['candidate_record_ids']=copy.deepcopy(retained[rule['entity_id']]['record_ids'])
            _save(round_dir/'native_bind_request.json',bind_request)
            result,binding=bind(current,bind_request)
            native_refs={r['entity_id']:list(r.get('candidate_record_ids',[])) for r in result['furniture']}
            _save(round_dir/'native_cache_binding.json',binding)
            catalog=load_catalog(current)
            if qualify is None:
                qualifier=_default_qualifier(current,session=session)
                if source_precheck is None or getattr(source_precheck,'_controller_session_managed',False):
                    from source_admission_precheck import build_precheck
                    precheck_parameters=inspect.signature(build_precheck).parameters
                    source_precheck=build_precheck(current,**(dict(session=session) if 'session' in precheck_parameters else {}))
                    source_precheck._controller_session_managed=True
            else:qualifier=qualify
        except Exception as exc:
            report.update(status='native_cache_or_configuration_failed',errors=[type(exc).__name__+': '+str(exc)])
            break
        entities={e['entity_id']:e for e in result['entities']}
        needed={n['entity_id']:n for n in needs}
        observed_by_need={eid:set() for eid in entities}
        source_precheck_error=None
        # Pair search and normal selection share this round's metadata result.
        # None remains deferred; no precheck result certifies native geometry.
        source_precheck_results={}
        def check_source_metadata(eid,hit):
            key=(eid,hit['asset_id'])
            if key not in source_precheck_results:
                reason=_binding_category_reason(entities[eid],hit)
                if reason is None:
                    reason=source_precheck(hit,original,entities[eid]) if source_precheck else None
                audit=(dict(asset_id=hit['asset_id'],entity_id=eid,status='rejected',reason=reason,
                            scope='room_audit_binding_category_contract') if reason and reason.startswith('binding_category_')
                       else copy.deepcopy(getattr(source_precheck,'last_result',None)))
                source_precheck_results[key]=(reason,audit)
                if reason:
                    row.setdefault('source_metadata_rejections',[]).append(dict(
                        entity_id=eid,asset_id=hit['asset_id'],reason=reason,
                        scope='published_source_metadata_only_not_geometry_certification'))
                    excluded_by_need[eid].add(hit['asset_id'])
            reason,audit=source_precheck_results[key]
            if audit:
                row.setdefault('source_metadata_prechecks',{})[eid]=copy.deepcopy(audit)
            return reason
        cooktop_entity = recovery.get('changed_entity_id')
        cooktop_first = (os.environ.get('RHG_COMPACT_KITCHEN') == '1'
                         and recovery.get('status') == 'retry_same_style_function_pool'
                         and recovery.get('stove_cooktop_first') is True
                         and cooktop_entity in by_need
                         and (entities[cooktop_entity].get('role') == 'stove'
                              or entities[cooktop_entity].get('category') == 'stove'))
        if cooktop_first:
            # Pair assignment also commits to source order. Copy its view so
            # the generation's saved retrieval evidence remains unchanged.
            stove = dict(by_need[cooktop_entity])
            for key in ('ranked_assets', 'hits'):
                if key in stove:
                    stove[key] = _cooktop_first(stove[key])
            by_need[cooktop_entity] = stove
        from bedroom_asset_diversity import BedroomAssetDiversity, bedroom_role, METADATA_SCAN_LIMIT
        bedroom_diversity=BedroomAssetDiversity(original,catalog,by_need,retained,
            enabled=os.environ.get('RHG_ASSET_DIVERSITY','1')!='0',
            excluded_by_need=excluded_by_need,blocked=support_blocked)
        from support_selection_progress import ranked_assignment
        try:
            support_assignment=ranked_assignment(by_need,original_rules,retained,catalog,excluded,excluded_by_need,
                support_blocked,admitted_components,candidate_check=check_source_metadata if source_precheck else None,
                candidate_order=bedroom_diversity.order,candidate_window=bedroom_diversity.metadata_window)
        except Exception as exc:
            report.update(status='source_metadata_precheck_failed',errors=[type(exc).__name__+': '+str(exc)])
            break
        if support_assignment is None:
            report.update(status='support_pair_candidates_exhausted',support_blocked_pairs=[list(p) for p in sorted(support_blocked)])
            break
        for rule in result['furniture']:
            eid=rule['entity_id'];retrieved=by_need[eid]
            if eid in layout_omissions:
                rule.update(candidate_record_ids=[],candidate_asset_ids=[])
                row.setdefault('selected_asset_ids',{})[eid]=None
                continue
            ranked=retrieved.get('ranked_assets',retrieved.get('hits',[]))
            full={r['asset_id']:r for r in ranked}
            if eid in support_assignment:
                preferred=support_assignment[eid]
                ranked=[hit for hit in ranked if hit['asset_id']==preferred]
            # Commit to the first full-index choice BEFORE inspecting the cache.
            # A physically suitable cached runner-up must not leapfrog an
            # unprepared choice. On rejection the next round advances the rank.
            source_pin=original_rules.get(eid,{})
            allowed=({source_pin['asset_id']} if source_pin.get('asset_id') else
                     set(source_pin['candidate_asset_ids']) if source_pin.get('candidate_asset_ids') else None)
            pinned_refs=({source_pin['record_id']} if source_pin.get('record_id') else
                         set(source_pin.get('candidate_record_ids',[])))
            if pinned_refs:
                record_assets={catalog[r]['asset_id'] for r in pinned_refs if r in catalog}
                allowed=record_assets if allowed is None else allowed&record_assets
            if bedroom_role(entities[eid]):
                ranked=[hit for hit in ranked if hit['asset_id'] not in excluded|excluded_by_need[eid]
                        and (allowed is None or hit['asset_id'] in allowed)]
                # Scan a finite metadata-only prefix before spending preparation.
                try:
                    eligible,unchecked=bedroom_diversity.metadata_window(eid,ranked,check_source_metadata,
                        dict(support_assignment,**row.get('selected_asset_ids',{})))
                    ranked=bedroom_diversity.order(eid,eligible,
                        dict(support_assignment,**row.get('selected_asset_ids',{})))+unchecked
                except Exception as exc:
                    source_precheck_error=type(exc).__name__+': '+str(exc)
                    break
            elif os.environ.get('RHG_ASSET_DIVERSITY','1')!='0' and eid not in support_assignment and eid not in retained:
                from asset_diversity_order import diversify_ranked
                role=entities[eid].get('role')
                ranked=diversify_ranked(ranked,{aid for other,aid in row.get('selected_asset_ids',{}).items()
                    if aid and other!=eid and entities.get(other,{}).get('role')==role},role)
            # A measured, context-bound bedside witness may reorder this same
            # allowed list. Pins, exclusions and every qualification below remain authoritative.
            from bedside_recovery import prioritize_sources
            ranked = prioritize_sources(ranked, recovery.get('bedside_source_priority', {}).get(eid, []))
            if layout_failure_memory.enabled() and failure_memory_key:
                failed = layout_failure_memory.failed_assets(current, failure_memory_key, entities[eid].get('room_id'), eid)
                ranked, deferred = layout_failure_memory.deprioritize(ranked, failed)
                if deferred:
                    row.setdefault('failure_memory_deprioritized', {})[eid] = deferred
            if cooktop_first and eid == cooktop_entity:
                ranked = _cooktop_first(ranked)
            first=None
            for ranked_hit in ranked:
                aid=ranked_hit['asset_id']
                if eid in retained and aid!=retained[eid]['asset_id']:continue
                if aid in excluded|excluded_by_need[eid] or (allowed is not None and aid not in allowed):
                    continue
                # Source taxonomy can disprove a functional choice before
                # preparation. Unknown subtype still requires the native gates.
                metadata = ranked_hit.get('source_admission_metadata')
                if (ranked_hit.get('source_admission_projection') == 'native_annotation_entry_v1'
                        and isinstance(metadata, dict)):
                    from furnishing_suitability import lamp_function_rejection, lamp_subtype, required_lamp_subtype
                    reason = lamp_function_rejection(entities[eid], metadata)
                    if reason:
                        row.setdefault('source_function_rejections', []).append(dict(
                            entity_id=eid, asset_id=aid, reason=reason,
                            expected_subtype=required_lamp_subtype(entities[eid]),
                            source_subtype=lamp_subtype(metadata),
                            scope='explicit_source_taxonomy_not_dimensions_or_prose'))
                        excluded_by_need[eid].add(aid)
                        continue
                placeholder_reason = _placeholder_dimension_rejection(entities[eid], ranked_hit)
                if placeholder_reason:
                    row.setdefault('placeholder_dimension_rejections',[]).append(dict(
                        entity_id=eid,asset_id=aid,reason=placeholder_reason))
                    excluded_by_need[eid].add(aid)
                    continue
                prepared_pin=source_pin
                prepared_ref=prepared_records.get((eid,aid))
                if prepared_ref in catalog:
                    prepared=catalog[prepared_ref]
                    prepared_pin=dict(source_pin)
                    for key,value in (('source_sha256',prepared.get('asset_sha256')),
                                      ('runtime_sha256',prepared.get('runtime_sha256')),
                                      ('record_id',prepared_ref)):
                        if value and not prepared_pin.get(key):prepared_pin[key]=value
                binding_rejection=_selected_binding_rejection(ranked_hit,prepared_pin,catalog,binding,eid,
                    rule.get('candidate_record_ids',[]))
                if binding_rejection:
                    row.setdefault('binding_rejections',[]).append(dict(
                        entity_id=eid,asset_id=aid,**binding_rejection))
                    excluded_by_need[eid].add(aid)
                    continue
                try:
                    reason=check_source_metadata(eid,ranked_hit)
                except Exception as exc:
                    source_precheck_error=type(exc).__name__+': '+str(exc)
                    break
                if reason:
                    continue
                first=aid
                break
            if source_precheck_error:break
            row.setdefault('selected_asset_ids',{})[eid]=first
            row.setdefault('selected_appearance',{})[eid]={k:copy.deepcopy(full.get(first,{}).get(k)) for k in (
                'combination_status','explicit_appearance_status','appearance_features','appearance_observation')}
            accepted=[]
            for ref in rule.get('candidate_record_ids',[]):
                if eid in retained and ref not in retained[eid]['record_ids']:continue
                candidate=catalog[ref];aid=candidate['asset_id'];metadata=full.get(aid)
                if aid in excluded or aid in excluded_by_need[eid]:continue
                placeholder_reason = _placeholder_dimension_rejection(entities[eid], candidate)
                if placeholder_reason:
                    row.setdefault('placeholder_dimension_rejections',[]).append(dict(
                        entity_id=eid,asset_id=aid,record_id=ref,reason=placeholder_reason))
                    continue
                if eid in support_assignment and aid!=support_assignment[eid]:continue
                if metadata and aid!=first:continue
                if not metadata:
                    try:proof=(component_evidence or _registered_component)(candidate)
                    except (ValueError,OSError,KeyError) as exc:
                        row['qualification_rejections'].append(dict(entity_id=eid,asset_id=aid,reason='component_recipe:'+str(exc)));continue
                    if not proof:continue
                    # Derived recipes are a separate, explicitly requested
                    # source domain. Their mere presence in a cache cannot
                    # replace a full-index choice for a different source.
                    if first is not None or allowed is None or aid not in allowed:
                        continue
                    row['registered_components'].append(dict(entity_id=eid,asset_id=aid,evidence=proof))
                    metadata=dict(style_status='registered_component_style_requires_native_consumer')
                if selected_style_policy=='hard' and needed[eid].get('style') and metadata.get('style_status')!='style_match':
                    if not _style_preference_relaxed(by_need.get(eid)):
                        row['qualification_rejections'].append(dict(entity_id=eid,asset_id=aid,reason='requested_style_not_qualified'));continue
                    relaxation=dict(entity_id=eid,asset_id=aid,style_status=metadata.get('style_status'),
                        stage='cache_qualification',reason='no_style_match_candidate_for_function')
                    if relaxation not in row.setdefault('style_relaxations',[]):
                        row['style_relaxations'].append(relaxation)
                if (needed[eid].get('explicit_appearance') and
                        metadata.get('explicit_appearance_status')!='match'):
                    row['qualification_rejections'].append(dict(entity_id=eid,asset_id=aid,reason='explicit_appearance_metadata_not_matched'));continue
                observation=metadata.get('appearance_observation')
                if observation and (observation.get('source_sha256')!=candidate.get('asset_sha256') or
                        observation.get('runtime_sha256')!=candidate.get('runtime_sha256')):
                    row.setdefault('preparation_misses',[]).append(dict(entity_id=eid,asset_id=aid,
                        reason='appearance_observation_source_variant_not_prepared'));continue
                observed_by_need[eid].add(aid)
                try:reason=qualifier(candidate,original,entities[eid])
                except (ValueError,OSError,KeyError) as exc:
                    reason='candidate_qualification_exception:'+type(exc).__name__+': '+str(exc)
                if reason:
                    row['qualification_rejections'].append(dict(entity_id=eid,asset_id=aid,reason=reason));continue
                accepted.append(ref)
            rule['candidate_record_ids']=accepted
            rule['candidate_asset_ids']=sorted({catalog[ref]['asset_id'] for ref in accepted})
        if source_precheck_error:
            report.update(status='source_metadata_precheck_failed',errors=[source_precheck_error]);break
        unchecked=set()
        if collision_check is not None:
            # Qualify sources before dependent dimensions: coffee-table sizing
            # must reference an admissible sofa, never a rejected source.
            refs=sorted({ref for rule in result['furniture'] for ref in rule['candidate_record_ids']})
            progress('native_source_collision_qualification',round=round_number,source_count=len(refs))
            try:collision=collision_check(current,catalog,refs,round_dir/'collision')
            except Exception as exc:
                collision=dict(status='failed',records={},errors=[type(exc).__name__+': '+str(exc)])
            row['collision_qualification']=collision
            if collision.get('status')!='completed':
                report.update(status='native_collision_qualification_failed',errors=collision.get('errors',[]));break
            qualified={ref for ref,verdict in collision.get('records',{}).items() if verdict.get('eligible') is True}
            unchecked={ref for ref,verdict in collision.get('records',{}).items() if verdict.get('status')=='unchecked'}
            for rule in result['furniture']:
                rule['candidate_record_ids']=[ref for ref in rule['candidate_record_ids'] if ref in qualified]
                rule['candidate_asset_ids']=sorted({catalog[ref]['asset_id'] for ref in rule['candidate_record_ids']})
        from furnishing_suitability import rank_furnishing
        result,suitability=rank_furnishing(result,spec,catalog)
        # Native measured dimensions are authoritative after source admission.
        suitable={r['entity_id']:{c['record_id'] for c in r['candidates']
                     if c['eligible'] and c.get('hard_size_eligible')} for r in suitability['entities']}
        for rule in result['furniture']:
            eid=rule['entity_id'];refs=[r for r in rule['candidate_record_ids'] if r in suitable[eid]]
            pending_assets={catalog[ref]['asset_id'] for ref in unchecked if catalog[ref]['asset_id'] in observed_by_need[eid]}
            rule['candidate_record_ids']=refs
            rule['candidate_asset_ids']=sorted({catalog[r]['asset_id'] for r in refs})
            if not suitability['per_entity'][eid]['requirements'].get('hard_reference_pending'):
                excluded_by_need[eid].update(observed_by_need[eid]-set(rule['candidate_asset_ids'])-pending_assets)
            if 'preferred_candidate_record_ids' in rule:
                rule['preferred_candidate_record_ids']=[r for r in rule['preferred_candidate_record_ids'] if r in refs]
            if not refs:row['unresolved'].append(eid)
            if not refs and pending_assets:row.setdefault('collision_budget_pending',[]).append(eid)
        # Freshly activated candidates carry source_release_record_id but not the release pointer; bind the pointer
        # activation verified (same record id) so installation evidence is read from the pinned release, not skipped.
        catalog=attach_activation_release_pointers(catalog,release_pointers)
        result,installation=installation_bind(result,catalog)
        row['installation_contracts']=installation
        if installation.get('configuration_errors'):
            report.update(status='installation_configuration_failed',errors=installation['configuration_errors']);break
        for rejected in installation.get('candidate_rejections',[]):
            excluded_by_need[rejected['entity_id']].add(rejected['asset_id'])
        row['unresolved']=[r['entity_id'] for r in result['furniture'] if not r.get('candidate_record_ids')]
        _save(round_dir/'suitability.json',suitability)
        _save(round_dir/'request.json',result)
        # Persist compact decisions before preparation so an external timeout
        # does not erase the explanation for empty candidate domains.
        _save(round_dir/'selection_audit.json', dict(
            schema='rhg.selection_round_audit.v1', round=round_number,
            native_candidate_record_ids=native_refs,
            selected_asset_ids=copy.deepcopy(row.get('selected_asset_ids', {})),
            excluded_asset_ids=sorted(excluded),
            excluded_by_need_at_start={k: sorted(v) for k, v in excluded_at_start.items() if v},
            excluded_by_need_after_checks={k: sorted(v) for k, v in excluded_by_need.items() if v},
            retained_selection=copy.deepcopy(retained),
            support_assignment=copy.deepcopy(support_assignment),
            source_prechecks=[dict(entity_id=k[0], asset_id=k[1], reason=v)
                              for k, v in source_precheck_results.items()],
            qualification_rejections=copy.deepcopy(row['qualification_rejections']),
            placeholder_dimension_rejections=copy.deepcopy(row.get('placeholder_dimension_rejections', [])),
            binding_rejections=copy.deepcopy(row.get('binding_rejections', [])),
            installation_candidate_rejections=copy.deepcopy(installation.get('candidate_rejections', [])),
            installation_pending_dependencies=copy.deepcopy(installation.get('pending_dependencies', [])),
            final_candidate_record_ids={rule['entity_id']: list(rule.get('candidate_record_ids', []))
                                        for rule in result['furniture']},
            unresolved=list(row['unresolved'])))

        retained_failed=[eid for eid in row['unresolved'] if eid in retained
            and eid not in installation.get('pending_entity_ids',[])
            and not suitability['per_entity'][eid]['requirements'].get('hard_reference_pending')]
        if retained_failed:
            binding_entities={e['entity_id']:e for e in binding.get('entities',[])}
            final_rules={r['entity_id']:r for r in result['furniture']}
            diagnostics=dict(schema='rhg.retained_selection_diagnostics.v1',entities={})
            for eid in retained_failed:
                native=binding_entities.get(eid,{})
                diagnostics['entities'][eid]=dict(
                    retained_selection=copy.deepcopy(retained[eid]),
                    native_candidate_record_ids=native_refs.get(eid,[]),
                    final_candidate_record_ids=final_rules[eid].get('candidate_record_ids',[]),
                    records={ref:dict(
                        catalog_present=ref in catalog,
                        catalog_identity={key:catalog.get(ref,{}).get(key) for key in
                            ('asset_id','asset_sha256','runtime_sha256')},
                        native_binding_rejections=native.get('record_rejections',{}).get(ref,[]),
                        collision_qualification=row.get('collision_qualification',{}).get('records',{}).get(ref))
                        for ref in retained[eid]['record_ids']},
                    suitability=copy.deepcopy(suitability['per_entity'].get(eid)),
                    qualification_rejections=[r for r in row['qualification_rejections'] if r['entity_id']==eid],
                    installation_rejections=[r for r in installation.get('candidate_rejections',[]) if r['entity_id']==eid])
            _save(round_dir/'retained_selection_diagnostics.json',diagnostics)
            report.update(status='retained_selection_no_longer_qualified',
                errors=retained_failed);break
        progress('cache_qualification_finished',round=round_number,unresolved=row['unresolved'])
        if not row['unresolved']:
            support_action=check_support_inventory(result)
            if support_action=='failed':break
            if support_action=='retry':continue
            report.update(passed=True,status='ready_for_native_layout');break
        # Optional installation failures must not postpone measured pair retries
        # until the final projection has consumed every selection round.
        rules_by_id={r['entity_id']:r for r in result['furniture']}
        pending_dependencies=set(installation.get('pending_entity_ids',[]))
        def support_chain(eid,visiting=()):
            rule=rules_by_id.get(eid)
            if (eid in visiting or eid in pending_dependencies or not rule
                    or not rule.get('candidate_record_ids')):return None
            parent=entities[eid].get('supported_by_entity_id') or entities[eid].get('support_entity_id')
            if not parent:return {eid}
            ancestors=support_chain(parent,visiting+(eid,))
            return ancestors|{eid} if ancestors is not None else None
        probe_ids=set()
        for entity in result['entities']:
            if not (entity.get('supported_by_entity_id') or entity.get('support_entity_id')):continue
            chain=support_chain(entity['entity_id'])
            if chain:probe_ids.update(chain)
        if probe_ids:
            probe=dict(result,entities=[e for e in result['entities'] if e['entity_id'] in probe_ids],
                furniture=[r for r in result['furniture'] if r['entity_id'] in probe_ids])
            support_action=check_support_inventory(probe,partial_probe=True)
            if support_action=='failed':break
            if support_action=='retry':continue
        if row.get('collision_budget_pending'):
            report['status']='native_source_collision_budget_reached';break
        if activate is None:
            report['status']='native_preparation_required';break
        available=None if max_new_assets is None else max_new_assets-len(attempted)
        if available is not None and available<=0:
            report['status']='new_asset_budget_reached';break
        # Prechecks may advance beyond the bounded raw-hit window. Hydrate the
        # exact selected source from the full index; a cached runner-up must not
        # replace it merely because its raw record is already available.
        hydration=[]
        for need in round_needs:
            eid=need['entity_id'];selected=row['selected_asset_ids'].get(eid)
            if eid in installation.get('pending_entity_ids',[]):continue
            if selected in excluded|excluded_by_need[eid]:continue
            if (suitability['per_entity'][eid]['requirements'].get('hard_reference_pending') and
                    any(entities[other].get('category')=='sofa' for other in row['unresolved'])):
                continue
            if eid in row['unresolved'] and selected and not any(
                    h['asset_id']==selected for h in by_need[eid].get('hits',[])):
                hydration.append(dict(need,asset_id=selected))
        if hydration:
            progress('hydrate_selected_full_index_sources',round=round_number,count=len(hydration))
            try:
                hydrated=retrieve(Path(current.get('retrieval_index') or current['annotation_index']),hydration,seed=seed,batch_size=1,
                    exclude_asset_ids=[],**({'appearance_index':current['appearance_index']}
                        if current.get('appearance_index') else {}))
            except Exception as exc:
                hydrated=dict(status='failed',needs=[],errors=[type(exc).__name__+': '+str(exc)])
            _save(round_dir/'selected_source_hydration.json',hydrated)
            valid=hydrated.get('status')=='ok' and not hydrated.get('errors')
            targets={n['entity_id']:n['asset_id'] for n in hydration}
            supplied={n['entity_id']:n for n in hydrated.get('needs',[])}
            valid=valid and set(supplied)==set(targets)
            for eid,aid in targets.items():
                hits=supplied.get(eid,{}).get('hits',[])
                compact=next(h for h in by_need[eid].get('ranked_assets',[]) if h['asset_id']==aid)
                if (len(hits)!=1 or hits[0].get('asset_id')!=aid or
                        compact.get('raw_record_sha256')!=hits[0].get('raw_record_sha256') or
                        compact.get('appearance_observation',{}).get('record_sha256')!=
                        hits[0].get('appearance_observation',{}).get('record_sha256')):
                    valid=False
                if valid:by_need[eid]['hits']=hits
            if not valid:
                report.update(status='selected_source_hydration_failed',errors=hydrated.get('errors',[]));break
        pending=[];seen=set()
        for eid in row['unresolved']:
            if eid in installation.get('pending_entity_ids',[]):continue
            # A coffee-table assessment needs the actual qualified sofa. Do not
            # spend a preparation slot merely because that reference is pending.
            if (suitability['per_entity'][eid]['requirements'].get('hard_reference_pending')
                    and any(entities[other].get('category')=='sofa' for other in row['unresolved'])):
                continue
            for hit in by_need[eid].get('hits',[]):
                aid=hit['asset_id']
                if aid!=row['selected_asset_ids'].get(eid):continue
                pin=original_rules.get(eid,{})
                explicit_assets={pin['asset_id']} if pin.get('asset_id') else set(pin.get('candidate_asset_ids',[]))
                if explicit_assets and aid not in explicit_assets:continue
                pinned_refs=set(pin.get('candidate_record_ids',[]))
                if pin.get('record_id'):pinned_refs.add(pin['record_id'])
                if pinned_refs and not any(ref in catalog and catalog[ref]['asset_id']==aid for ref in pinned_refs):continue
                pins={k:copy.deepcopy(pin[k]) for k in
                    ('asset_id','record_id','source_sha256','asset_sha256','runtime_sha256','canonical_transform') if k in pin}
                observation=hit.get('appearance_observation')
                if observation and observation.get('status')=='inferred_metadata_not_certified':
                    expected={'asset_sha256':observation.get('source_sha256'),
                              'runtime_sha256':observation.get('runtime_sha256')}
                    if (any(pins.get(k) and pins[k]!=v for k,v in expected.items()) or
                            pins.get('source_sha256') and pins['source_sha256']!=expected['asset_sha256']):
                        row.setdefault('qualification_rejections',[]).append(dict(entity_id=eid,asset_id=aid,
                            reason='appearance_observation_conflicts_with_user_source_pin'))
                        continue
                    pins.update(expected)
                source_key=hashlib.sha256(json.dumps([aid,needed[eid]['role'],pins,
                    hit.get('activation_requirements') or {}],sort_keys=True).encode()).hexdigest()
                failure=failed_attempts.get(source_key)
                if failure and failure['shared']:
                    row.setdefault('shared_preparation_rejections',[]).append(dict(
                        entity_id=eid,asset_id=aid,preparation_attempt_key=source_key,
                        originating_entity_id=failure['entity_id'],originating_round=failure['round'],
                        error=failure['error'],error_type=failure.get('error_type'),
                        scope='same_source_preparation_context_only'))
                    excluded_by_need[eid].add(aid)
                    continue
                # Unknown/context-dependent preparation errors belong to their
                # submitting entity. Permit another entity's bounded attempt.
                attempt_key=(hashlib.sha256(json.dumps([source_key,eid]).encode()).hexdigest()
                             if failure else source_key)
                if attempt_key in attempted and aid not in excluded|excluded_by_need[eid]:
                    row.setdefault('preparation_stalls',[]).append(dict(entity_id=eid,asset_id=aid,
                        preparation_attempt_key=attempt_key,
                        reason='attempted_source_not_bound_without_identity_backed_rejection'))
                    continue
                if attempt_key in seen or aid in excluded or aid in excluded_by_need[eid]:continue
                if selected_style_policy=='hard' and needed[eid].get('style') and hit.get('style_status')!='style_match':
                    if not _style_preference_relaxed(by_need.get(eid)):continue
                    relaxation=dict(entity_id=eid,asset_id=aid,style_status=hit.get('style_status'),
                        stage='native_preparation',reason='no_style_match_candidate_for_function')
                    if relaxation not in row.setdefault('style_relaxations',[]):
                        row['style_relaxations'].append(relaxation)
                if (needed[eid].get('explicit_appearance') and
                        hit.get('explicit_appearance_status')!='match'):continue
                entry=dict(hit,entity_id=eid,role=needed[eid]['role'])
                entry['explicit_source_pins']=pins
                entry['activation_entity']=copy.deepcopy(entities[eid])
                entry['preparation_attempt_key']=attempt_key
                entry['source_preparation_key']=source_key
                pending.append(entry);seen.add(attempt_key)
                # One source per unmet function first; next rounds supply alternatives.
                break
        if pending:
            import activation_rejection_cache as negative_cache
            if negative_cache.enabled(current):
                # Persistent asset-intrinsic rejections from earlier runs. A source
                # already present in a prepared pool is reused by activation before
                # the installation check, so it is never skipped here.
                negative_signature=negative_cache.code_signature(current)
                catalog_assets={c.get('asset_id') for c in catalog.values() if isinstance(c,dict)}
                pending_after_negative=[]
                for entry in pending:
                    prior=(None if entry['asset_id'] in catalog_assets else
                           negative_cache.lookup(current,entry,negative_signature))
                    if prior is None:
                        pending_after_negative.append(entry);continue
                    eid=entry['entity_id'];aid=entry['asset_id']
                    row.setdefault('qualification_rejections',[]).append(dict(
                        entity_id=eid,asset_id=aid,reason=negative_cache.REASON,
                        original_error=prior['error'],original_error_type=prior.get('error_type'),
                        cache_key=prior['key'],cache_record=prior['cache_record_path'],
                        cache_origin=copy.deepcopy(prior.get('origin')),
                        metadata_basis=copy.deepcopy(prior['metadata_basis']),
                        preparation_avoided=True,scope=prior['scope']))
                    negative_stats['hits']+=1
                    excluded_by_need[eid].add(aid)
                pending=pending_after_negative
        if solid_admission and pending and current.get('artifact_cache_root'):
            from source_qualification_cache import precheck_candidates
            negatives=precheck_candidates(current,pending,round_dir/'source_qualification_precheck')
            pending_after_precheck=[]
            for index,entry in enumerate(pending):
                verdict=negatives.get(index)
                if verdict is None:
                    pending_after_precheck.append(entry);continue
                eid=entry['entity_id'];aid=entry['asset_id']
                row.setdefault('qualification_rejections',[]).append(dict(
                    entity_id=eid,asset_id=aid,reason='prior_measured_source_geometry_negative',
                    collision_qualification=verdict,preparation_avoided=True,
                    scope='exact_source_representation_and_native_policy_only'))
                excluded_by_need[eid].add(aid)
            pending=pending_after_precheck
        # The native compiler emits [] for an unbound pool domain, and the
        # preparer accepts at most eight sources by default. The total source
        # budget must not be confused with that per-call limit.
        activation_batch=int(current.get('activation_max_candidates',8))
        if not 1<=activation_batch<=64:
            report.update(status='invalid_native_preparation_batch_limit');break
        pending=pending[:activation_batch if available is None else min(available,activation_batch)]
        if not pending:
            if any(excluded_by_need[eid]-excluded_at_start[eid] for eid in row['unresolved']):
                progress('advance_after_native_candidate_rejection',round=round_number)
                continue
            if row.get('preparation_stalls'):
                report['status']='native_prepared_source_not_bindable';break
            context_blocked=[dependency for dependency in installation.get('pending_dependencies', [])
                             if dependency.get('status')=='pending_parent_layout_context']
            # Opt-in (RHG_INSTALLATION_CONTEXT_BLOCK=1). By default an unmet parent placement declaration stays a recorded gap, so the
            # remaining furniture is still laid out; stopping here failed every seed whose bathroom mirror lacked a sink wall anchor.
            if context_blocked and os.environ.get('RHG_INSTALLATION_CONTEXT_BLOCK')=='1':
                # All useful preparation is exhausted for this request; another
                # source cannot supply the missing parent placement declaration.
                # Preserve the prepared source and report a context block rather
                # than projecting this unresolved requirement into a recorded gap.
                report.update(status='installation_context_blocked',
                              installation_context_blocked=copy.deepcopy(context_blocked))
                break
            from furnishing_fulfillment import project_available_furnishing
            try:
                inventory,_,_=project_available_furnishing(result,spec,original=original,
                    stop_reason='layout_recovery_optional_gap' if layout_omissions else 'no_untried_qualified_metadata_candidates',
                    layout_omissions=layout_omissions)
            except ValueError as exc:
                report['unfilled_requirement_error']=str(exc)
            else:
                support_action=check_support_inventory(inventory)
                if support_action=='failed':break
                if support_action=='retry':continue
            report['status']='no_untried_qualified_metadata_candidates';break
        attempted.update(r['preparation_attempt_key'] for r in pending)
        attempted_assets.update(r['asset_id'] for r in pending)
        progress('native_asset_preparation',round=round_number,assets=[r['asset_id'] for r in pending])
        activation_runtime=copy.deepcopy(current)
        activation_runtime['activation_attribute_request']=copy.deepcopy(original)
        try:activation=activate(activation_runtime,pending,round_dir/'preparation')
        except Exception as exc:
            activation=dict(status='failed',assets=[],errors=[type(exc).__name__+': '+str(exc)])
        _save(round_dir/'activation.json',activation);row['activation']=activation
        for asset in activation.get('assets',[]):
            if asset.get('candidate_key') and asset.get('source_release') and asset.get('source_release_record_id'):
                release_pointers[asset['candidate_key']]=(asset['source_release_record_id'],copy.deepcopy(asset['source_release']))
        if activation.get('status') in {'failed','timed_out'} and activation.get('errors'):
            # A worker/configuration/sealing failure says nothing about the
            # sources. Stop with its evidence rather than poisoning the asset
            # exclusions and silently spending more retrieval rounds.
            report.update(status='native_preparation_failed',errors=activation['errors']);break
        for hit in pending:
            matching=[a for a in activation.get('assets',[]) if a['asset_id']==hit['asset_id']
                      and (not a.get('entity_id') or a['entity_id']==hit['entity_id'])]
            a=matching[0] if len(matching)==1 else {}
            if (a.get('status') in {'activated','cache_hit','qualified'} or
                    a.get('activation_status') in {'prepared','reused'}):
                activated_count+=1
                prepared_records[(hit['entity_id'],hit['asset_id'])]=a.get('candidate_key')
            else:
                excluded_by_need[hit['entity_id']].add(hit['asset_id'])
                error=a.get('error') or a.get('reason') or ''
                # Only explicit source preparation failures are reusable.
                # Attribute, collision, measured-size and unknown exceptions
                # never establish rejection of another entity's choice.
                shared=(a.get('activation_status',a.get('status'))=='failed'
                    and a.get('error_scope')!='infrastructure' and isinstance(error,str)
                    and error.startswith(('native_source_preparation_failed:',
                        'native_finalize_rejected_or_quarantined_source',
                        'source_release_not_prepared',
                        'source_release_identity_missing_or_mismatched:')))
                failed_attempts[hit['source_preparation_key']]=dict(shared=shared,
                    entity_id=hit['entity_id'],round=round_number,error=copy.deepcopy(error),
                    error_type=a.get('error_type'))
                import activation_rejection_cache as negative_cache
                if negative_cache.record(activation_runtime,hit,a,dict(case=str(case),round=round_number,
                        entity_id=hit['entity_id'],activation_report=str(round_dir/'activation.json'))):
                    negative_stats['writes']+=1
        current.update(activation.get('runtime_updates',{}))
        if activation.get('supplemental_prepared_pool'):
            current['supplemental_prepared_pool']=activation['supplemental_prepared_pool']
    from furnishing_fulfillment import budget_gap_enabled
    budget_projection=(report['status']=='retrieval_round_budget_reached' and budget_gap_enabled(original))
    if budget_projection or report['status'] in {'ready_for_native_layout','no_untried_qualified_metadata_candidates'}:
        from furnishing_fulfillment import project_available_furnishing
        deferred_sinks=_defer_unpaired_kitchen_sinks(result,catalog)
        if deferred_sinks:
            report['deferred_kitchen_sinks']=copy.deepcopy(deferred_sinks)
            result['deferred_requirement_evidence']=dict(result.get('deferred_requirement_evidence') or {},
                                                         **copy.deepcopy(deferred_sinks))
        _save(case/'qualified_goal_request.json',result)
        try:
            projected,_,ledger=project_available_furnishing(result,spec,original=original,
                stop_reason='layout_recovery_optional_gap' if layout_omissions else report['status'],
                layout_omissions=layout_omissions,
                budget_evidence=dict(policy='balanced_optional_budget_v1',original_request_sha256=fingerprint(original),
                    declared_max_rounds=max_rounds,completed_rounds=round_number,status=report['status'],
                    qualified_request_sha256=fingerprint(result),qualified_request=copy.deepcopy(result)) if budget_projection else None)
        except ValueError as exc:
            report['unfilled_requirement_error']=str(exc)
        else:
            if budget_projection:
                action=check_support_inventory(projected)
                if action=='ready':report.update(passed=True,status='ready_with_budget_gaps')
                elif action=='retry':report.update(passed=False,status='retrieval_round_budget_reached')
            if report['status']=='no_untried_qualified_metadata_candidates':
                report.update(passed=True,status='ready_for_native_layout_with_recorded_gaps')
            lost=set(recovery.get('required_entity_ids',[]))-{e['entity_id'] for e in projected['entities']}
            if lost:
                report.update(passed=False,layout_unresolved_entities=sorted(lost),
                    explanation='Layout exclusions do not prove source unavailability or justify removing furnishings')
                # Cache failures are infrastructure evidence, never proof that a
                # replacement pool is exhausted. Preserve both diagnostics.
                if report['status']!='native_layout_cache_failed':
                    report['status']='layout_recovery_candidates_exhausted'
            if report['passed']:
                result=projected
                report['fulfillment']=ledger
                _save(case/'furnishing_fulfillment.json',ledger)
    _save(case/'runtime.json',current)
    report['session_cache']=copy.deepcopy(session.stats)
    if pool_session:
        report['candidate_pool_queries']=copy.deepcopy(pool_session.stats)
        if pool_session.report is not None:
            pool_session.save(case/'candidate_pool.json',case_id=case_id,request_fingerprint=request_fingerprint)
            report['candidate_pool_path']=str((case/'candidate_pool.json').resolve())
    report['request_fingerprint']=request_fingerprint
    report['case_id']=case_id
    report.update(attempted_asset_ids=sorted(attempted_assets),attempted_source_keys=sorted(attempted),
        excluded_asset_ids=sorted(excluded),excluded_by_need={k:sorted(v) for k,v in excluded_by_need.items() if v},activated_asset_count=activated_count)
    if bedroom_diversity is not None:
        report['bedroom_asset_diversity']=bedroom_diversity.receipt(result,
            report['rounds'][-1].get('selected_asset_ids',{}),excluded_by_need)
        _save(case/'bedroom_asset_diversity.json',report['bedroom_asset_diversity'])
    report['selected_appearance']=copy.deepcopy(report['rounds'][-1].get('selected_appearance',{})) if report['rounds'] else {}
    report['metadata_combination_match']=bool(report['passed'] and report['selected_appearance'] and all(
        value.get('combination_status')=='metadata_match' for value in report['selected_appearance'].values()))
    if report['status']=='pending':report['status']='retrieval_round_budget_reached'
    if negative_stats['hits'] or negative_stats['writes']:
        report['persistent_activation_rejection_cache']=dict(negative_stats)
    _save(case/'dynamic_selection.json',report)
    progress('selection_finished',status=report['status'],passed=report['passed'])
    return current,result,report
