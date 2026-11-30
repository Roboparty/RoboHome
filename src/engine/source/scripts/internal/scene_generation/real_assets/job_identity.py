"""Resolve one durable identity for a new job or restore an existing job."""
import json
from pathlib import Path
import secrets
import time

from stage_checkpoint import atomic_json

IDENTITY_KEYS = ('out_root','seed','scene_count','rplan_index','rplan_sampling','rplan_seeds',
                 'cuda_cache_policy','cuda_kernel_cache_root',
                 'native_articulation_policy','native_articulation_catalog','native_articulation_catalog_sha256',
                 'reuse_penalty','material_seed','material_reuse_penalty','wall_material_id','door_family_id','door_design_policy','door_leaf_fallback_policy','door_physics_policy','door_installation_policy',
                 'usage_ledger','asset_selection_policy','annotation_index',
                 'asset_activation_policy','activation_role_budget','activation_preparation_per_role','prepared_asset_pool',
                 'joint_request','attribute_release','supplemental_prepared_pool','prepared_support_surfaces','prepared_floor_body_geometry','structural_finish_policy','generation_mode',
                 'material_catalog_expansion','task_prompt','task_prompt_file','task_binding_policy',
                 'task_selection_response','task_selection_response_sha256','candidate_selection_policy')


def resolve_job(config, *, resume, explicit_keys=()):
    resolved = dict(config)
    if resume:
        if not resolved.get('out_root'):
            raise ValueError('Resume requires the exact original --out-root')
        output = Path(resolved['out_root'])
        path = output/'job_identity.json'
        if path.is_file():
            identity = json.loads(path.read_text())
            original = identity['configuration']
        else:
            path = output/'resolved_configuration.json'
            if path.is_file():
                original = json.loads(path.read_text())
            elif (output/'run_report.json').is_file():
                original = json.loads((output/'run_report.json').read_text())['configuration']
            else:
                raise ValueError('Resume identity is missing from the original output directory')
            policy = original.get('rplan_sampling','legacy_window')
            original = {**config,**original,'rplan_sampling':policy,
                        'door_installation_policy':original.get('door_installation_policy','legacy'),
                        'material_catalog_expansion':original.get('material_catalog_expansion',False),
                        'window_scenery':original.get('window_scenery'),
                        'attribute_release':original.get('attribute_release'),
                        'candidate_selection_policy':original.get('candidate_selection_policy','declared'),
                        'generation_mode':original.get('generation_mode','joint' if original.get('joint_request') else 'legacy'),
                        'prepared_asset_pool':original.get('prepared_asset_pool'),
                        'asset_selection_policy':original.get('asset_selection_policy','legacy_weighted')}
            identity = {'schema':'rhg.generation_job_identity.v1','origin':'historical_run_configuration',
                        'configuration':original,'selection_identity':{key:original.get(key) for key in IDENTITY_KEYS}}
        original = dict(original,asset_selection_policy=original.get('asset_selection_policy','legacy_weighted'),
                        cuda_cache_policy=original.get('cuda_cache_policy','per_job'),
                        cuda_kernel_cache_root=original.get('cuda_kernel_cache_root'),
                        material_catalog_expansion=original.get('material_catalog_expansion',False),
                        task_binding_policy=original.get('task_binding_policy','legacy_coordinates'),
                        window_scenery=original.get('window_scenery'),
                        attribute_release=original.get('attribute_release'),
                        candidate_selection_policy=original.get('candidate_selection_policy','declared'),
                        generation_mode=original.get('generation_mode','joint' if original.get('joint_request') else 'legacy'),
                        prepared_asset_pool=original.get('prepared_asset_pool'),
                        prepared_support_surfaces=original.get('prepared_support_surfaces'),
                        prepared_floor_body_geometry=original.get('prepared_floor_body_geometry'),
                        door_design_policy=original.get('door_design_policy','none'),
                        door_leaf_fallback_policy=original.get('door_leaf_fallback_policy','strict'),
                        door_installation_policy=original.get('door_installation_policy','legacy'),
                        door_physics_policy=original.get('door_physics_policy','disabled'),
                        native_articulation_policy=original.get('native_articulation_policy','disabled'),
                        native_articulation_catalog=original.get('native_articulation_catalog'),
                        native_articulation_catalog_sha256=original.get('native_articulation_catalog_sha256'),
                        asset_activation_policy=original.get('asset_activation_policy','legacy'))
        for key in set(explicit_keys) & set(IDENTITY_KEYS):
            if config.get(key) != original.get(key):
                raise ValueError('Resume cannot change original job '+key)
        resolved.update(original)
        for key in set(explicit_keys)-set(IDENTITY_KEYS):
            resolved[key] = config[key]
        return resolved,identity
    if resolved.get('seed') is None:
        resolved['seed'] = secrets.randbits(63)
    if resolved.get('rplan_index') is not None:
        resolved['rplan_sampling'] = 'indexed_quality'
    else:
        resolved['rplan_sampling'] = 'qualified_random'
    if not resolved.get('out_root'):
        resolved['out_root'] = str(Path(resolved['jobs_root'])/('random_'+str(time.time_ns())+'_seed'+str(resolved['seed'])))
    output = Path(resolved['out_root'])
    if not resolved.get('usage_ledger') and resolved.get('asset_selection_policy') == 'content_diverse_v1':
        resolved['usage_ledger'] = str(Path(resolved['jobs_root'])/'accepted_source_usage.json')
    if output.exists():
        raise ValueError('New job refuses existing output directory; use --resume: '+str(output))
    identity = {'schema':'rhg.generation_job_identity.v1','origin':'new_job','configuration':resolved,
                'selection_identity':{key:resolved.get(key) for key in IDENTITY_KEYS}}
    output.mkdir(parents=True,exist_ok=False)
    atomic_json(output/'job_identity.json',identity)
    atomic_json(output/'resolved_configuration.json',resolved)
    return resolved,identity
