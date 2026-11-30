"""Compile task identities before layout and check the same identities after reopening.

This is a semantic/geometry contract, never a robot execution certificate.
"""
import copy
import json
from pathlib import Path

from stage_checkpoint import atomic_json, fingerprint


FETCH_CUP = 'fetch_and_place_cup_from_kitchen_to_dining_table'


def requirements(task, request=None):
    request = request or {}
    if task.get('task_kind') == 'scene_generation':
        return {}, []
    if task.get('robot_task') == FETCH_CUP:
        # The original natural language requires a cup. A bowl or a plate is
        # not a substitute, even when the legacy slot was named "cup".
        return {
            'pickup_object': {'room_id': 'kitchen', 'semantic_role': 'cup',
                              'anchor_kind': 'grasp', 'support_role': 'kitchen_counter'},
            'placement_target': {'room_id': 'dining', 'semantic_role': 'dining_table',
                                 'anchor_kind': 'place_on_top'},
        }, []
    bindings = request.get('task_bindings') or task.get('task_bindings')
    if bindings and task.get('task_kind') == 'robot_task':
        if set(bindings) != {'pickup_object', 'placement_target'}:
            return {}, ['unsupported_robot_bindings']
        for name, value in bindings.items():
            if not all(value.get(k) for k in ('entity_id', 'room_id', 'semantic_role')):
                return {}, ['incomplete_robot_binding:' + name]
        return copy.deepcopy(bindings), []
    return {}, ['robot_task_semantics_not_compiled']


def entity_errors(entity, requirement, entities, *, bound):
    from bind_fixed_layout import semantic_key, semantic_match
    errors = []
    role = entity.get('binding_semantic_key') or semantic_key(entity)
    if entity.get('room_id') != requirement['room_id']:
        errors.append('wrong_room')
    if role != requirement['semantic_role']:
        errors.append('wrong_semantic_role')
    if bound and not semantic_match(requirement['semantic_role'], entity):
        errors.append('selected_asset_semantic_mismatch')
    parent_id = entity.get('supported_by_entity_id') or entity.get('support_entity_id')
    if requirement.get('support_entity_id') and parent_id != requirement['support_entity_id']:
        errors.append('wrong_support_entity')
    if requirement.get('support_role'):
        parent = entities.get(parent_id)
        if not parent or (parent.get('binding_semantic_key') or semantic_key(parent)) != requirement['support_role']:
            errors.append('wrong_support_role')
        elif parent.get('room_id') != entity.get('room_id'):
            errors.append('support_in_another_room')
    return errors


def compile_contract(manifest, episode, request=None):
    task = episode.get('task_spec', {})
    required, failures = requirements(task, request)
    if task.get('robot_task') == FETCH_CUP:
        for name,binding in (request or {}).get('task_bindings',{}).items():
            if name not in required or any(binding.get(k)!=required[name][k] for k in ('room_id','semantic_role')):
                failures.append({'reason':'declared_binding_conflicts_with_original_task','binding':name})
            else:
                required[name].update({k:binding[k] for k in ('entity_id','support_entity_id') if k in binding})
    entities = {e['entity_id']: e for e in manifest['entities']}
    resolved = {}
    for name, rule in required.items():
        prior = episode.get('bindings', {}).get(name) or {}
        exact = rule.get('entity_id')
        eligible = [e for e in entities.values() if not entity_errors(e, rule, entities, bound=False)
                    and (not exact or e['entity_id'] == exact)]
        # Retain an already correct identity. Never choose a different room,
        # category or an arbitrary first item as a fallback.
        chosen = next((e for e in eligible if e['entity_id'] == prior.get('entity_id')), None)
        if chosen is None and len(eligible) == 1:
            chosen = eligible[0]
        if chosen is None:
            failures.append({'binding': name, 'reason': 'missing_required_entity' if not eligible else 'ambiguous_required_entity',
                             'requirement': rule, 'eligible_entity_ids': [e['entity_id'] for e in eligible]})
        else:
            resolved[name] = dict(rule, entity_id=chosen['entity_id'],
                anchor_kind=rule.get('anchor_kind', 'grasp' if name == 'pickup_object' else 'place_on_top'))
    return {'schema': 'rhg.task_entity_contract.v1', 'passed': not failures,
            'task_kind': task.get('task_kind', 'robot_task'), 'task_spec': copy.deepcopy(task),
            'task_spec_sha256': fingerprint(task), 'original_bindings': copy.deepcopy(episode.get('bindings', {})),
            'bindings': resolved, 'failures': failures,
            'entity_ids': sorted(entities), 'physical_execution': 'not_run'}


def freeze_contract(scene, source, manifest, request=None):
    scene, source = Path(scene), Path(source)
    episode_path = source / 'BenchmarkEpisode.v16.json'
    if not episode_path.is_file():
        raise ValueError('Task contract requires an explicit episode, including scene_generation')
    episode = json.loads(episode_path.read_text())
    contract = compile_contract(manifest, episode, request)
    destination = scene / 'task_entity_contract.json'
    if destination.is_file() and json.loads(destination.read_text()) != contract:
        raise ValueError('Frozen task/entity contract changed; start a new run')
    atomic_json(destination, contract)
    atomic_json(scene / 'original_task_episode.json', episode)
    return contract


def readback(scene, manifest, episode):
    scene = Path(scene)
    contract = json.loads((scene / 'task_entity_contract.json').read_text())
    entities = {e['entity_id']: e for e in manifest['entities']}
    failures = copy.deepcopy(contract['failures'])
    if fingerprint(episode.get('task_spec', {})) != contract['task_spec_sha256']:
        failures.append('task_spec_changed_after_compilation')
    if sorted(entities) != contract['entity_ids']:
        failures.append('entity_scope_changed_after_compilation')
    bindings = {}
    for name, rule in contract['bindings'].items():
        entity = entities.get(rule['entity_id'])
        problems = entity_errors(entity, rule, entities, bound=True) if entity else ['entity_missing']
        matches = [a for a in manifest.get('interaction_anchors', [])
                   if a.get('entity_id') == rule['entity_id'] and a.get('kind') == rule['anchor_kind']]
        if len(matches) != 1:
            problems.append('missing_or_ambiguous_measured_anchor')
        elif matches[0].get('room_id') != rule['room_id']:
            problems.append('anchor_room_mismatch')
        if problems:
            failures.append({'binding': name, 'entity_id': rule['entity_id'], 'errors': problems})
        else:
            bindings[name] = copy.deepcopy(matches[0])
    return contract, bindings, failures
