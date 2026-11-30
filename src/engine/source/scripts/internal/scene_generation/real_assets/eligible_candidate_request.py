"""Filter hard requirements before ranking, retaining compatible pool backups."""
import copy
import json
from pathlib import Path

from stage_checkpoint import HashMemo, atomic_json, fingerprint
from functional_front_policy import requires_qualified_front
from joint_layout import annotation_blocker_reason
from semantic_eligibility import candidate_suitability, source_semantic_evidence


def select_domain(entity, rule, request, candidates, entities, surfaces, reader=None, qualifier=None):
    from bind_fixed_layout import (semantic_key, semantic_match, prepared_candidate,
                                   _counter_requires_verified_component, _verified_counter_component)
    from real_dimension_layout import dimension_reason
    from layout_surface_feedback import attach
    from source_support import support_mode

    role = semantic_key(entity)
    declared = set(rule['candidate_asset_ids'])
    parent = any((e.get('supported_by_entity_id') or e.get('support_entity_id')) == entity['entity_id']
                 and support_mode(e) == 'surface' for e in entities)
    admitted, rejected = [], []
    for key, original in sorted(candidates.items()):
        # Explicit variant/source pins remain hard constraints, even in pool mode.
        if rule.get('record_id') and key != rule['record_id']:
            continue
        if rule.get('candidate_record_ids') and key not in rule['candidate_record_ids']:
            continue
        if not semantic_match(role, original):
            if original['asset_id'] in declared:
                rejected.append({'record_id':key,'asset_id':original['asset_id'],'reason':'semantic_mismatch'})
            continue
        c = attach(original, surfaces)
        reason = None
        if rule.get('source_sha256') and c['asset_sha256'] != rule['source_sha256']:
            reason = 'source_hash_mismatch'
        elif not prepared_candidate(c):
            reason = 'source_preparation_required'
        elif any(value!='placement_direction_unresolved' for value in c.get('annotation_replacement_blockers',[])):
            reason = annotation_blocker_reason(c,request=request,entity=entity)
        elif c.get('runtime_material_fidelity_unverified'):
            reason = 'material_fidelity_unverified'
        elif c.get('canonical_front_axis') not in ('+X','-X','+Y','-Y'):
            reason = 'functional_front_unknown'
        elif parent and request.get('support_region_policy') != 'legacy_vertex' and not c.get('_surface_feedback'):
            reason = 'actual_parent_support_region_unknown'
        elif _counter_requires_verified_component(entity, entities) and not _verified_counter_component(c):
            reason = 'sink_counter_pair_requires_verified_component'
        if not reason:
            source_evidence = source_semantic_evidence(reader, c)
            reason = candidate_suitability(entity, c, request, source_evidence)
            if not reason and source_evidence:
                c = dict(c, source_semantic_evidence=source_evidence)
        evidence=None
        if not reason and reader:
            evidence, reason = reader.consume(c, request, entity, verify_files=False)
            axis = ((evidence or {}).get('functional_front_resolution') or {}).get('effective_axis')
            if axis:
                c = dict(c, canonical_front_axis=axis)
        elif not reason and requires_qualified_front(request,entity):
            reason = 'functional_front_attribute_evidence_required'
        if not reason:
            reason = annotation_blocker_reason(c,evidence,reader,request=request,entity=entity)
        if not reason:
            reason = dimension_reason(role, c)
        if not reason and qualifier is not None and request.get('collision_admission_policy') != 'disabled':
            verdict = qualifier.qualify(c)
            c = dict(c, collision_qualification=verdict)
            if verdict.get('eligible') is not True:
                reason = 'collision_representation_unqualified:' + verdict['reason']
            elif verdict.get('representation') not in {'source_meshes', 'source_frame_nodes'}:
                reason = 'qualified_native_colliders_not_delivered_by_this_importer'
        if reason:
            rejection = {'record_id':key,'asset_id':c['asset_id'],'reason':reason}
            if c.get('collision_qualification') is not None:
                rejection['collision_qualification'] = c['collision_qualification']
            rejected.append(rejection)
        else:
            admitted.append((key, c))
    preferred = set(rule.get('preferred_candidate_record_ids', []))
    admitted.sort(key=lambda row:(row[0] not in preferred, row[1]['asset_id'] not in declared,
                                 row[1]['asset_id'], row[0]))
    return admitted, rejected


def compile_request(config, source, scene):
    """Create a traceable effective request; never edit the caller's request."""
    from bind_fixed_layout import semantic_key
    from joint_layout import load_request
    from task_asset_selection import prepared_catalog
    from layout_surface_feedback import load
    from style_attribute_consumer import load_attribute_releases
    from asset_collision_qualification import CollisionQualifier
    source, scene = Path(source), Path(scene)
    request = load_request(config['joint_request'])
    if request['mode'] != 'pool':
        return Path(config['joint_request'])
    # This selector runs in the launcher, before its explicit child environment
    # is installed. Consume the same pinned support index as the joint solver.
    support_index = config.get('prepared_support_surfaces')
    if support_index:
        prepared = json.loads(Path(support_index).read_text())
        if prepared.get('schema') != 'rhg.prepared_support_surfaces.v1':
            raise ValueError('Unsupported prepared support surface index')
        refs = request.setdefault('support_surface_feedback',[])
        for ref in prepared['sources']:
            if ref not in refs:
                refs.append(ref)
    manifest = json.loads((source/'composition_manifest.runtime.json').read_text())
    floor_index=config.get('prepared_floor_body_geometry')
    if floor_index:
        request.setdefault('floor_body_geometry_index',{'path':floor_index,'sha256':HashMemo().digest(floor_index)})
    entities = request.get('entities') or manifest['entities']
    if 'asset_diversity' not in request and config.get('asset_selection_policy')=='content_diverse_v1':
        # The ordinary joint path must honor the scene seed too. Previously its
        # alphabetical preferred-record list made new seeds reuse the same set.
        request['asset_diversity']={'roles':sorted({semantic_key(e) for e in entities}),
            'seed':int(config['seed']),'source':'content_diverse_v1_scene_seed'}
    by_id = {e['entity_id']:e for e in entities}
    if {r['entity_id'] for r in request['furniture']} != set(by_id):
        raise ValueError('Candidate eligibility requires the original entity scope')
    candidates, pools = prepared_catalog(config)
    surfaces = load(request)
    reader = load_attribute_releases(config['attribute_release']) if config.get('attribute_release') else None
    collision_policy = request.get('collision_admission_policy', 'disabled')
    qualifier = (CollisionQualifier(Path(config['cache_root']) / 'collision_qualification')
                 if collision_policy == 'source_solid_v1' else None)
    output = copy.deepcopy(request)
    output.pop('_sha256', None)
    output['collision_admission_policy'] = collision_policy
    rows, empty = [], []
    ordered_rules = sorted(output['furniture'],
        key=lambda row: semantic_key(by_id[row['entity_id']]) != 'bed')
    for rule in ordered_rules:
        old = copy.deepcopy(rule)
        admitted, rejected = select_domain(by_id[rule['entity_id']],rule,request,candidates,entities,surfaces,reader,qualifier)
        rule['candidate_asset_ids'] = list(dict.fromkeys(c['asset_id'] for _,c in admitted))
        rule['candidate_record_ids'] = [key for key,_ in admitted]
        # Keep eligible declared choices first; backups enter normal joint search.
        original_keys = {key for key,c in admitted if c['asset_id'] in old['candidate_asset_ids']}
        explicit_preference = [key for key in old.get('preferred_candidate_record_ids',[]) if key in original_keys]
        if semantic_key(by_id[rule['entity_id']]) in request.get('asset_diversity',{}).get('roles',[]):
            # Automatic lexicographic preference would cancel seeded diversity.
            # Explicit caller preferences retain authority over random ordering.
            rule['preferred_candidate_record_ids'] = explicit_preference
        else:
            rule['preferred_candidate_record_ids'] = explicit_preference + sorted(original_keys-set(explicit_preference))
        rule['eligible_declared_record_ids'] = sorted(original_keys)
        rows.append({'entity_id':rule['entity_id'],'original_asset_ids':old['candidate_asset_ids'],
            'eligible_asset_ids':rule['candidate_asset_ids'],'eligible_record_ids':rule['candidate_record_ids'],
            'compatible_backup_count':sum(c['asset_id'] not in old['candidate_asset_ids'] for _,c in admitted),
            'collision_qualification':[dict(c['collision_qualification'], record_id=key)
                for key,c in admitted if qualifier is not None],
            'rejections':rejected})
        if not admitted:
            empty.append(rule['entity_id'])
            break
    memo = HashMemo()
    evidence = {'schema':'rhg.eligible_candidate_request.v1','passed':not empty,
        'input_request':config['joint_request'],'input_request_sha256':memo.digest(config['joint_request']),
        'prepared_pools':pools,'attribute_release':config.get('attribute_release'),
        'prepared_support_index_sha256':memo.digest(support_index) if support_index else None,
        'entity_count':len(entities),'entity_ids_preserved':True,'task_and_relations_preserved':True,
        'hard_constraint_policy':'same_role_dimension_and_source_constraints_as_joint_solver_before_ranking',
        'candidate_limit':None,'source_formats_restricted':False,'empty_roles_after_full_prepared_pool':empty,
        'collision_admission_policy':('byte_bound_source_solid_qualification_before_layout' if qualifier is not None else 'disabled'),
        'collision_qualification_implementation_sha256':(memo.digest(Path(__file__).with_name('asset_collision_qualification.py')) if qualifier is not None else None),
        'all_entity_domains_evaluated':len(rows)==len(entities),
        'unchecked_entity_ids':[rule['entity_id'] for rule in ordered_rules[len(rows):]],
        'asset_diversity':output.get('asset_diversity'),
        'entities':rows}
    path = scene/'eligible_scene_request.json'
    evidence['effective_request_sha256'] = fingerprint(output)
    atomic_json(scene/'candidate_eligibility_report.json', evidence)
    if empty:
        raise ValueError('No eligible candidate after full prepared-pool search: '+', '.join(empty))
    if path.exists() and json.loads(path.read_text()) != output:
        raise ValueError('Frozen candidate eligibility changed; start a new run')
    atomic_json(path, output)
    print(json.dumps({'event':'eligible_candidate_request','entities':len(rows),
        'compatible_backups':sum(r['compatible_backup_count'] for r in rows),'report':str(scene/'candidate_eligibility_report.json')}),flush=True)
    return path
