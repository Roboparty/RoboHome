"""Refresh episode coordinates from measured scene anchors without replacing tasks."""
import argparse
import copy
import json
from pathlib import Path

from stage_checkpoint import HashMemo, atomic_json, fingerprint


def synchronize(scene, policy='strict'):
    scene = Path(scene)
    manifest_path = scene/'SceneManifest.v16.json'
    episode_path = scene/'BenchmarkEpisode.v16.json'
    if not episode_path.is_file():
        return {'schema':'rhg.task_binding_geometry_sync.v1','status':'no_episode','passed':True}
    manifest = json.loads(manifest_path.read_text())
    episode = json.loads(episode_path.read_text())
    anchors = {row['anchor_id']:row for row in manifest.get('interaction_anchors',[])}
    entities = {row['entity_id']:row for row in manifest['entities']}
    original = copy.deepcopy(episode.get('bindings',{}))
    if policy == 'strict':
        from task_binding_contract import readback
        contract, updated, failures = readback(scene, manifest, episode)
        report = {'schema':'rhg.task_binding_geometry_sync.v2','passed':not failures,
                  'scope':'task_entity_asset_and_measured_anchor_consistency_not_robot_execution',
                  'scene_manifest_sha256':HashMemo().digest(manifest_path),
                  'task_contract_sha256':HashMemo().digest(scene/'task_entity_contract.json'),
                  'original_bindings':original,'updated_bindings':updated,
                  'task_spec_preserved':True,'failures':failures,'warnings':[],
                  'bindings_sha256':fingerprint(updated if not failures else original),
                  'physical_execution':'not_run'}
        if not failures:
            episode['bindings'] = updated
        # An invalid episode remains available as evidence, with its original
        # binding intact; it must not become an executable accepted episode.
        episode['task_binding_status'] = 'consistent' if not failures else 'unsatisfiable'
        episode['task_binding_ready'] = not failures
        episode['executable'] = False
        episode['execution_readiness'] = 'not_physically_qualified'
        episode['geometry_binding_sync'] = {'schema':report['schema'],'report':'task_binding_sync_report.json',
            'scene_manifest_sha256':report['scene_manifest_sha256'],'bindings_sha256':report['bindings_sha256'],
            'task_execution_status':'not_run','semantic_task_review_status':episode['task_binding_status']}
        atomic_json(episode_path,episode)
        atomic_json(scene/'task_binding_sync_report.json',report)
        return report
    if policy != 'legacy_coordinates':
        raise ValueError('Unknown task binding policy')
    updated,missing = {},[]
    for name,binding in original.items():
        anchor = anchors.get(binding.get('anchor_id'))
        if anchor is None or anchor.get('entity_id') != binding.get('entity_id'):
            missing.append({'binding':name,'anchor_id':binding.get('anchor_id'),'entity_id':binding.get('entity_id')})
            continue
        updated[name] = {**binding,**copy.deepcopy(anchor)}
    if missing:
        atomic_json(scene/'task_binding_sync_report.json',{'schema':'rhg.task_binding_geometry_sync.v1',
            'passed':False,'missing_or_mismatched_anchors':missing,'original_bindings':original})
        raise ValueError('Episode bindings cannot be resolved against measured scene anchors')
    warnings = []
    # This is a pre-existing fallback task contract, not an instruction to invent
    # another pickup object. Preserve its identities and report semantic issues.
    if episode.get('task_spec',{}).get('robot_task') == 'fetch_and_place_cup_from_kitchen_to_dining_table':
        pickup = updated.get('pickup_object',{})
        entity = entities.get(pickup.get('entity_id'),{})
        role = entity.get('binding_semantic_key',entity.get('role'))
        if pickup.get('room_id') != 'kitchen' or role not in {'cup','bowl'}:
            warnings.append({'kind':'preexisting_task_binding_semantic_mismatch','binding':'pickup_object',
                             'entity_id':pickup.get('entity_id'),'room_id':pickup.get('room_id'),
                             'semantic_role':role,'original_task_and_entity_ids_preserved':True,
                             'task_execution_status':'not_run'})
    report = {'schema':'rhg.task_binding_geometry_sync.v1','passed':True,
              'scope':'measured_anchor_coordinates_only_not_task_or_grasp_success',
              'scene_manifest_sha256':HashMemo().digest(manifest_path),
              'original_bindings':original,'updated_bindings':updated,
              'entity_ids_preserved':True,'task_spec_preserved':True,'warnings':warnings,
              'bindings_sha256':fingerprint(updated)}
    episode['bindings'] = updated
    episode['geometry_binding_sync'] = {'schema':report['schema'],'report':'task_binding_sync_report.json',
        'scene_manifest_sha256':report['scene_manifest_sha256'],'bindings_sha256':report['bindings_sha256'],
        'task_execution_status':'not_run','semantic_task_review_status':'pending' if warnings else 'not_evaluated'}
    atomic_json(episode_path,episode)
    atomic_json(scene/'task_binding_sync_report.json',report)
    return report


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scene',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(synchronize(args.scene),ensure_ascii=False,indent=2))
