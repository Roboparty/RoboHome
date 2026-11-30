"""Declared, non-secret runtime settings for terminal, task and debug entrypoints."""
from __future__ import annotations

import json
import os
import math
from pathlib import Path
import sys

PATH_KEYS = {'attribute_index_cache_root','structural_material_cache_root','cuda_kernel_cache_root','prepared_floor_body_geometry','native_articulation_catalog','door_physics_worker_config','prepared_support_surfaces','python', 'blender', 'library_root', 'annotation_snapshot', 'annotation_index', 'cache_root',
             'out_root', 'jobs_root', 'usage_ledger', 'rplan_seeds', 'source_candidates', 'source_orientation_overrides', 'baseline_root','annotation_delivery_receipt','texture_decoder','prepared_asset_pool','joint_request','attribute_release','supplemental_prepared_pool','window_scenery','task_prompt_file','task_selection_response','mdl_sdk_root','mdl_sdk_python','mdl_bake_cache'}
DEFAULTS = {
    'generation_mode': 'joint',
    'asset_bundle': None,
    'python': sys.executable, 'blender': os.environ.get('RHG_BLENDER'),
    'library_root': None,
    'annotation_index': None,
    'annotation_snapshot': None,
    'annotation_sha256': None,
    'annotation_delivery_receipt': None,
    'annotation_delivery_receipt_sha256': None,
    'cache_root': None,
    'structural_material_cache_root': None,
    'attribute_index_cache_root': None,
    'layout_surface_role_precheck': True,
    'out_root': None, 'jobs_root': None,
    'rplan_seeds': os.environ.get('RHG_RPLAN_SEEDS', 'configs/floorplans/demo_floorplans.json'),
    'source_candidates': None,
    'source_orientation_overrides': os.environ.get('RHG_FIXED_ORIENTATION_OVERRIDES'),
    'usage_ledger': None,
    'asset_selection_policy':'content_diverse_v1', 'baseline_root': None, 'seed': None, 'scene_count': 1,
    'asset_activation_policy': 'unified_v1', 'activation_role_budget': 48,
    'activation_preparation_per_role': 2,
    'prepared_asset_pool': None,
    'prepared_support_surfaces':None,
    'prepared_floor_body_geometry':None,
    'supplemental_prepared_pool':None,
    'joint_request': None, 'attribute_release': None,
    'candidate_selection_policy': 'eligible_role_pool',
    'task_prompt': None, 'task_prompt_file': None,
    'task_selection_response':None,'task_selection_response_sha256':None,
    'task_binding_policy': 'strict',
    'task_entity_policy': 'complete_required',
    'render_quality': 'publication',
    'window_scenery':'configs/window_scenery/default.json',
    'render_device':'GPU',
    'gpu_backend':None,
    'cuda_cache_policy':'reuse',
    'cuda_kernel_cache_root':'~/.cache/robohomegen/cuda_kernels',
    'structural_finish_policy':'auto',
    'material_catalog_expansion':True,
    'texture_decoder': '.tools/basisu',
    'rplan_index': None, 'rplan_sampling': 'qualified_random', 'reuse_penalty': 0.75, 'material_seed': None,
    'material_reuse_penalty': 0.75, 'wall_material_id': None,
    'door_family_id': None, 'render_profile': 'overview',
    'door_design_policy':'follow_home_v1',
    'door_leaf_fallback_policy':'strict',
    'door_physics_policy':'required',
    'door_installation_policy':'qualified_floorplans_v1',
    'door_physics_worker_config':None,
    'native_articulation_policy':'reuse_native',
    'native_articulation_catalog':None,
    'native_articulation_catalog_sha256':None,
    'render_deadline_s': 60, 'stage_timeout_s': 900, 'candidate_attempts': 8,
    'width': 960, 'height': 640, 'samples': 16, 'gpu': '0', 'threads': 16,
    'mdl_search_paths': [],
    'mdl_backend':'official_sdk','mdl_sdk_root':None,'mdl_sdk_python':None,'mdl_bake_cache':None,'mdl_bake_resolution':1024,
}


def material_catalog_cache_path(config):
    """Only material products may leave the case-local cache directory."""
    shared = config.get('structural_material_cache_root')
    return Path(shared) if shared else Path(config['cache_root']) / 'structural_materials'


def production_door_width(environ):
    message = 'RHG_DOOR_WIDTH_M must be 1.0 m in production'
    try:
        width = float(environ.get('RHG_DOOR_WIDTH_M', '1.0'))
    except (TypeError, ValueError):
        raise ValueError(message) from None
    if not math.isfinite(width) or width != 1.0:
        raise ValueError(message)
    return width


def load_configuration(path, root, overrides=None):
    root = Path(root).resolve()
    supplied = json.loads(Path(path).read_text()) if path else {}
    if not isinstance(supplied, dict):
        raise ValueError('Runtime configuration must be a JSON object')
    supplied.update(overrides or {})
    if 'attribute_index_cache_root' not in supplied and os.environ.get('RHG_ATTRIBUTE_INDEX_CACHE'):
        supplied['attribute_index_cache_root'] = os.environ['RHG_ATTRIBUTE_INDEX_CACHE']
    unknown = set(supplied) - set(DEFAULTS)
    if unknown:
        raise ValueError('Unknown runtime configuration keys: ' + ', '.join(sorted(unknown)))
    from asset_bundle_runtime import adapt_configuration
    value = adapt_configuration(supplied, DEFAULTS, root)
    if supplied.get('door_physics_policy')=='disabled' and 'native_articulation_policy' not in supplied:
        value['native_articulation_policy']='disabled'
    value=validate_configuration(value,root)
    if value['native_articulation_policy']=='reuse_native':
        from native_scene_contract import catalog_path, sha
        catalog=catalog_path(value['library_root'],value.get('native_articulation_catalog'))
        if catalog:
            digest=sha(catalog)
            if value.get('native_articulation_catalog_sha256') not in (None,digest):
                raise ValueError('Frozen native articulation catalog changed')
            value.update(native_articulation_catalog=str(catalog),native_articulation_catalog_sha256=digest)
    return value


def validate_configuration(value,root):
    value = dict(value)
    root = Path(root).resolve()
    if value.get('attribute_release') == 'auto':
        from default_attribute_release import resolve
        value['attribute_release'] = resolve(root) if value.get('generation_mode') == 'joint' else None
    if value.get('generation_mode') not in {'joint','legacy'}:
        raise ValueError('generation_mode must be joint or legacy')
    if value.get('candidate_selection_policy','declared') not in {'declared','eligible_role_pool'}:
        raise ValueError('Invalid candidate_selection_policy')
    if value.get('task_binding_policy','strict') not in {'strict','legacy_coordinates'}:
        raise ValueError('Invalid task_binding_policy')
    if value.get('task_entity_policy','complete_required') not in {'complete_required','validate_only'}:
        raise ValueError('Invalid task_entity_policy')
    if value.get('task_prompt') and value.get('task_prompt_file'):
        raise ValueError('Choose task_prompt or task_prompt_file')
    if bool(value.get('task_selection_response')) != bool(value.get('task_selection_response_sha256')):
        raise ValueError('Frozen GPT response path and SHA256 must be configured together')
    if value.get('task_selection_response') and not (value.get('task_prompt') or value.get('task_prompt_file')):
        raise ValueError('Frozen GPT asset selection requires its original task prompt')
    if value.get('task_prompt') is not None and (not isinstance(value['task_prompt'],str) or not value['task_prompt'].strip()):
        raise ValueError('task_prompt must be nonempty text')
    if value.get('asset_bundle') not in (None, 'auto'):
        raise ValueError('asset_bundle must be auto or null')
    if not value.get('usage_ledger'):
        value['usage_ledger'] = DEFAULTS['usage_ledger']
    if bool(value.get('annotation_delivery_receipt')) != bool(value.get('annotation_delivery_receipt_sha256')):
        raise ValueError('annotation delivery receipt path and SHA256 must be configured together')
    receipt_sha = value.get('annotation_delivery_receipt_sha256')
    if receipt_sha is not None and (not isinstance(receipt_sha,str) or len(receipt_sha) != 64 or any(char not in '0123456789abcdef' for char in receipt_sha)):
        raise ValueError('annotation delivery receipt SHA256 must be a lowercase hex digest')
    if type(value.get('layout_surface_role_precheck',True)) is not bool:
        raise ValueError('layout_surface_role_precheck must be boolean')
    attribute_cache = value.get('attribute_index_cache_root')
    if attribute_cache is not None and (not isinstance(attribute_cache,str) or not attribute_cache.strip()):
        raise ValueError('attribute_index_cache_root must be a nonempty path string or null')
    for key in PATH_KEYS:
        if value.get(key):
            path_value = Path(value[key]).expanduser()
            combined = path_value if path_value.is_absolute() else root / path_value
            # Python identifies its venv from the invoked executable path.
            value[key] = os.path.abspath(combined) if key in {'python','mdl_sdk_python'} else str(combined.resolve())
    if not isinstance(value['mdl_search_paths'],list) or any(not isinstance(path,str) or not path for path in value['mdl_search_paths']):
        raise ValueError('mdl_search_paths must be a list of nonempty paths')
    value['mdl_search_paths'] = [str((Path(path).expanduser() if Path(path).expanduser().is_absolute() else root/Path(path).expanduser()).resolve()) for path in value['mdl_search_paths']]
    if value['render_profile'] not in {'overview', 'diagnostic', 'presentation', 'none'}:
        raise ValueError('Invalid render profile')
    if value['door_installation_policy'] not in {'legacy','qualified_floorplans_v1'}:
        raise ValueError('Unknown door installation policy')
    if value['door_leaf_fallback_policy'] not in {'strict','open_internal_v1'}:
        raise ValueError('Unknown door leaf fallback policy')
    if value['door_design_policy'] not in {'none','follow_home_v1'}:
        raise ValueError('Invalid door design policy')
    if value['door_physics_policy'] not in {'required','disabled'}:
        raise ValueError('Invalid door physics policy')
    if value['native_articulation_policy'] not in {'reuse_native','disabled'}:
        raise ValueError('Invalid native articulation policy')
    if value['native_articulation_policy']=='reuse_native' and value['door_physics_policy']!='required':
        raise ValueError('Native scene reuse requires the saved house physics stage')
    if value['render_quality'] not in {'preview', 'publication'}:
        raise ValueError('render_quality must be preview or publication')
    if value['render_device'] not in {'GPU','CPU'}:raise ValueError('Invalid render device')
    if value['gpu_backend'] not in {None,'CUDA','OPTIX'}:raise ValueError('Invalid GPU backend')
    if value.get('cuda_cache_policy','per_job') not in {'reuse','per_job'}:
        raise ValueError('Invalid CUDA cache policy')
    if type(value['material_catalog_expansion']) is not bool:
        raise ValueError('material_catalog_expansion must be boolean')
    if value['mdl_backend'] not in {'official_sdk','legacy'}:raise ValueError('Invalid MDL backend')
    if not isinstance(value['mdl_bake_resolution'],int) or value['mdl_bake_resolution']<64 or value['mdl_bake_resolution']>8192:
        raise ValueError('mdl_bake_resolution must be between 64 and 8192')
    if value['structural_finish_policy'] not in {'auto','legacy','pbr_floor_v1'}:
        raise ValueError('Invalid structural finish policy')
    if value.get('joint_request') and not value.get('prepared_asset_pool'):
        raise ValueError('Joint layout requires an immutable prepared asset pool')
    if value['asset_selection_policy'] not in {'content_diverse_v1','legacy_weighted'}:
        raise ValueError('Invalid asset selection policy')
    if value['asset_activation_policy'] not in {'legacy', 'unified_v1'}:
        raise ValueError('Invalid asset activation policy')
    if value.get('prepared_asset_pool') and value['asset_activation_policy']!='unified_v1':
        raise ValueError('Prepared asset pools require unified_v1')
    for key in ('activation_role_budget', 'activation_preparation_per_role'):
        if type(value[key]) is not int or value[key] < 1:
            raise ValueError(key + ' must be a positive integer')
    for key in ('scene_count', 'width', 'height', 'samples', 'threads', 'candidate_attempts'):
        if type(value[key]) is not int or value[key] < 1:
            raise ValueError(key + ' must be a positive integer')
    for key in ('render_deadline_s', 'stage_timeout_s'):
        if not isinstance(value[key], (int, float)) or not math.isfinite(value[key]) or value[key] <= 0:
            raise ValueError(key + ' must be positive')
    for key in ('reuse_penalty','material_reuse_penalty'):
        if not isinstance(value[key], (int, float)) or not math.isfinite(value[key]) or value[key] < 0:
            raise ValueError(key + ' must be nonnegative')
    if value['material_seed'] is not None and (type(value['material_seed']) is not int or value['material_seed'] < 0):
        raise ValueError('material_seed must be a nonnegative integer or null')
    for key in ('wall_material_id','door_family_id'):
        if value[key] is not None and (not isinstance(value[key],str) or not value[key].strip()):
            raise ValueError(key+' must be a nonempty exact material/family ID or null')
    for key in ('seed','rplan_index'):
        if value[key] is not None and (type(value[key]) is not int or value[key] < 0):
            raise ValueError(key+' must be a nonnegative integer or null')
    if value['rplan_sampling'] not in {'qualified_random','indexed_quality','legacy_window'}:
        raise ValueError('Invalid floor-plan sampling policy')
    return value


def validate_generation_request(config):
    """Do not silently fall back while the request-building adapter is external."""
    if config['generation_mode']=='joint':
        if not config.get('joint_request'):
            raise ValueError('The default joint generation pipeline requires --joint-request <request.json>. '
                             'Supply entity/candidate requirements and measured support evidence. '
                             'A task prompt selects assets within this request; it does not replace the request or pipeline. '
                             'Use --generation-mode legacy explicitly for the historical pipeline.')
        if not config.get('prepared_asset_pool'):
            raise ValueError('Joint generation requires a prepared_asset_pool')
    elif config.get('joint_request') or config.get('task_prompt') or config.get('task_prompt_file'):
        raise ValueError('A joint_request cannot run in legacy mode; select --generation-mode joint')
