"""Deterministically complete supported task requirements before asset selection.

Only the task compiler owns entity creation. Preserve the source scene/request,
and let the existing native-size joint solver choose poses and validate support.
"""
import copy
import json
import shutil
from pathlib import Path

from stage_checkpoint import HashMemo, atomic_json, fingerprint
from task_binding_contract import FETCH_CUP, compile_contract


def complete(config, source, scene):
    source, scene = Path(source), Path(scene)
    if (config.get('task_entity_policy', 'complete_required') == 'validate_only'
            or config.get('task_binding_policy', 'strict') != 'strict'
            or not config.get('joint_request')):
        return source
    request = json.loads(Path(config['joint_request']).read_text())
    if request.get('task_kind') == 'scene_generation':
        return source
    manifest = json.loads((source/'composition_manifest.runtime.json').read_text())
    episode = json.loads((source/'BenchmarkEpisode.v16.json').read_text())
    if episode.get('task_spec', {}).get('robot_task') != FETCH_CUP:
        return source
    contract = compile_contract(manifest, episode, request)
    missing = [f for f in contract['failures'] if isinstance(f, dict)
               and f.get('binding') == 'pickup_object'
               and f.get('reason') == 'missing_required_entity']
    if not missing:
        return source
    rule = missing[0]['requirement']
    if request.get('mode') != 'pool':
        raise ValueError('Missing task cup in locked request: declare its entity and asset explicitly')
    from bind_fixed_layout import semantic_key, semantic_match, prepared_candidate
    parents = [e for e in manifest['entities'] if e['room_id'] == rule['room_id']
               and semantic_key(e) == rule['support_role']
               and (not rule.get('support_entity_id') or e['entity_id'] == rule['support_entity_id'])]
    if len(parents) != 1:
        raise ValueError('Task cup requires one unambiguous kitchen counter or explicit support_entity_id')
    parent = parents[0]
    entity_id = rule.get('entity_id') or 'kitchen__cup__task_pickup'
    if entity_id in {e['entity_id'] for e in manifest['entities']}:
        raise ValueError('Required cup identity already exists with conflicting semantics/support')
    if {e['entity_id'] for e in request['furniture']} != {e['entity_id'] for e in manifest['entities']}:
        raise ValueError('Input furniture scope must match the original entity denominator before completion')
    from task_asset_selection import prepared_catalog
    candidates, pools = prepared_catalog(config)
    eligible = sorted({c['asset_id'] for c in candidates.values()
                       if prepared_candidate(c) and semantic_match('cup', c)})
    if not eligible:
        raise ValueError('No prepared real cup asset available for the required kitchen entity')
    entity = {'entity_id': entity_id, 'room_id': rule['room_id'], 'role': 'cup',
              'layout_slot_id': 'task_pickup_cup', 'asset_pool_key': 'cup',
              'asset_id': 'request:unbound', 'supported_by_entity_id': parent['entity_id'],
              'support_relation': 'on_top', 'layout_relation': 'on_top',
              'layout_authority': 'deterministic_task_requirement',
              'center_xy_m': copy.deepcopy(parent['center_xy_m']), 'yaw_deg': 0.,
              'base_z_m': 0., 'dimensions_m': [1., 1., 1.],
              'procedural_algorithm_only_slot_dimensions': True}
    # Placeholder dimensions/pose are replaced by measured assets and joint search.
    derived = copy.deepcopy(manifest)
    derived['entities'].append(entity)
    completed = copy.deepcopy(request)
    completed['furniture'].append({'entity_id': entity_id, 'candidate_asset_ids': eligible})
    anchor = {'anchor_id': entity_id+'::grasp', 'entity_id': entity_id, 'kind': 'grasp',
              'room_id': rule['room_id'], 'position_xyz_m': [*entity['center_xy_m'], 0.],
              'yaw_deg': 0., 'geometry_source': 'pending_actual_imported_mesh',
              'physical_grasp_verified': False}
    sm = json.loads((source/'SceneManifest.v16.json').read_text())
    sm.update(entities=copy.deepcopy(derived['entities']), entity_count=len(derived['entities']))
    # Declare the anchor now; normal Blender assembly replaces its coordinates
    # with the imported mesh readback before the strict binding check.
    sm.setdefault('interaction_anchors', []).append(anchor)
    receipt = {'schema': 'rhg.task_entity_completion.v1', 'source_scene': str(source),
               'source_manifest_sha256': fingerprint(manifest),
               'source_request_sha256': fingerprint(request),
               'task_spec_sha256': fingerprint(episode['task_spec']),
               'source_entity_count': len(manifest['entities']),
               'effective_entity_count': len(derived['entities']),
               'added_entities': [entity], 'added_anchors': [anchor], 'original_entities_preserved': True,
               'original_request_fields_preserved': True, 'model_owned_entity_creation': False,
               'pool_identities': pools, 'physical_execution': 'not_run',
               'effective_manifest_sha256': fingerprint(derived),
               'effective_scene_manifest_sha256': fingerprint(sm),
               'effective_request_sha256': fingerprint(completed)}
    destination = scene/'task_completed_input'
    receipt_path = scene/'task_entity_completion.json'
    if destination.exists():
        if (not receipt_path.is_file() or json.loads(receipt_path.read_text()) != receipt
                or fingerprint(json.loads((destination/'composition_manifest.runtime.json').read_text())) != receipt['effective_manifest_sha256']
                or fingerprint(json.loads((destination/'SceneManifest.v16.json').read_text())) != receipt['effective_scene_manifest_sha256']
                or fingerprint(json.loads((scene/'task_completed_request.json').read_text())) != receipt['effective_request_sha256']):
            raise ValueError('Frozen task completion changed; start a new run')
    else:
        destination.mkdir()
        for path in source.iterdir():
            if path.is_file() and path.suffix in ('.json', '.blend'):
                # These are writable job inputs, not archival copies. Copying
                # source/NAS permission metadata can leave the new file mode 000.
                # Preserve bytes while letting the job directory own its modes.
                shutil.copyfile(path, destination/path.name)
        atomic_json(scene/'task_completion_original_manifest.json', manifest)
        atomic_json(scene/'task_completion_original_request.json', request)
        atomic_json(destination/'composition_manifest.runtime.json', derived)
        atomic_json(destination/'SceneManifest.v16.json', sm)
        atomic_json(scene/'task_completed_request.json', completed)
        atomic_json(receipt_path, receipt)
    config['joint_request'] = str(scene/'task_completed_request.json')
    return destination


def validate_source(baseline, scene, blend, report):
    """Validate the old shell against its original denominator, then the addition.

    A task-derived manifest has more entities, but never more objects in the
    source shell. Do not rewrite the shell's original 52-entity report to 53.
    """
    baseline, scene = Path(baseline), Path(scene)
    receipt = json.loads((scene/'task_entity_completion.json').read_text())
    original = json.loads((scene/'task_completion_original_manifest.json').read_text())
    derived = json.loads((baseline/'composition_manifest.runtime.json').read_text())
    expected = copy.deepcopy(original)
    expected['entities'].extend(receipt['added_entities'])
    source = Path(receipt['source_scene'])
    memo = HashMemo()
    if (fingerprint(original) != receipt['source_manifest_sha256'] or derived != expected
            or fingerprint(derived) != receipt['effective_manifest_sha256']
            or original != json.loads((source/'composition_manifest.runtime.json').read_text())
            or report != json.loads((source/'blender_report.json').read_text())
            or memo.digest(blend) != memo.digest(source/Path(blend).name)
            or json.loads((baseline/'BenchmarkEpisode.v16.json').read_text()) != json.loads((source/'BenchmarkEpisode.v16.json').read_text())):
        raise ValueError('Task completion changed the original source shell or task')
    return original
