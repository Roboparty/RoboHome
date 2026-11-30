"""Independent real-source generation with durable per-stage recovery."""
from __future__ import annotations

import tempfile

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[6]))
import rhg_paths

import argparse
import ast
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
import signal

import shell_geometry_reuse

from runtime_configuration import load_configuration, validate_configuration, production_door_width, DEFAULTS
from presentation_windows import overview_views_valid,overview_output_paths
from stage_checkpoint import (StageStore, HashMemo, atomic_json, fingerprint,
                              SUBPROCESS_TIMEOUT_DEFAULTS, subprocess_timeout)
from source_probe_contract import implementation_signature
from support_contact_cache import (evidence_identity as support_evidence_identity,
                                   selected_contacts_measured as _selected_contacts_measured, implementation_signature as support_signature)
from run_fixed_layout_preview import selected_sources_measured as _selected_sources_measured, source_measurement_decision as _source_measurement_decision, check_saved_blend_evidence, verify_render_image
from style_attribute_consumer import geometry_evidence_entity

CODE = Path(__file__).resolve().parent
REPO = CODE.parents[3]
HELPERS = CODE.parent
RENDERER = REPO / 'scripts/internal/render/rhg_render_cinematic_v0_2_v10_49_asset_library_hdr_pbr.py'


def read_frozen_shell_geometry(config, blender_version, baseline, scene, baseline_identity,
                               memo, run_stage, stages, row, env):
    """Read the frozen shell, or materialize a readback from this case's prior attempt."""
    started = time.monotonic()
    shell_geometry = scene / 'shell_geometry_input.json'
    code = memo.hashes([CODE/'probe_shell_geometry.py',
        CODE/'door_kinematics.py', CODE/'door_leaf_fallback.py', CODE/'door_design.py', CODE/'door_motion_envelope.py',
        CODE/'door_joint_pose.py', CODE/'doorway_projection.py',
        CODE/'verify_door_sweep.py', HELPERS/'shell_opening_geometry.py'])
    policies = dict(door_design_policy=config.get('door_design_policy', 'none'),
                    door_leaf_fallback_policy=config.get('door_leaf_fallback_policy', 'strict'))
    cache = None
    receipt = None
    if config.get('cache_root'):
        cache = Path(config['cache_root']) / shell_geometry_reuse.REUSE_DIR_NAME
        key = shell_geometry_reuse.reuse_key(baseline, memo, code_identity=code,
            policies=policies, blender={'binary': config['blender'], 'version': blender_version})
        receipt = shell_geometry_reuse.materialize(cache, key, baseline, memo, shell_geometry)
    if receipt is not None:
        shell_readback = dict(name='read_frozen_shell_geometry', status='reused_same_case',
            passed=True, elapsed_s=time.monotonic() - started, reuse=receipt)
    else:
        shell_readback = run_stage('read_frozen_shell_geometry',
            [config['blender'], '--background', '--threads', str(config['threads']),
             '--python-exit-code', '1', '--python', str(CODE/'probe_shell_geometry.py'),
             '--', '--source-scene', str(baseline), '--out', str(shell_geometry)],
            scene, dict(baseline=baseline_identity, code=code, **policies), [shell_geometry], stages)
    row['stages'].append(shell_readback)
    if not shell_readback['passed']:
        raise RuntimeError('frozen_shell_geometry_readback_failed')
    if receipt is None and cache is not None:
        shell_geometry_reuse.store(cache, key, shell_geometry)
    env['RHG_WINDOW_GEOMETRY'] = str(shell_geometry)
    return shell_geometry


@contextmanager
def inline_stage(name, scene, timeout_s):
    started = time.monotonic()
    record = {'event': 'stage_start', 'stage': name, 'scene': scene.name,
              'started_at': time.time(), 'timeout_s': timeout_s}
    print(json.dumps(record), flush=True)
    atomic_json(scene / (name + '_timing.json'), record)
    def expired(signum, frame):
        raise TimeoutError(name + ': inline_stage_timeout')
    previous_handler = signal.signal(signal.SIGALRM, expired)
    previous_timer = signal.setitimer(signal.ITIMER_REAL, timeout_s)
    try:
        yield
    except BaseException as error:
        record.update(event='stage_failed', passed=False, error=str(error),
                      error_type=type(error).__name__)
        raise
    else:
        record.update(event='stage_done', passed=True)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        if previous_timer[0]:
            signal.setitimer(signal.ITIMER_REAL, max(.001, previous_timer[0] - (time.monotonic() - started)), previous_timer[1])
        record.update(finished_at=time.time(), elapsed_s=round(time.monotonic() - started, 3))
        atomic_json(scene / (name + '_timing.json'), record)
        print(json.dumps(record), flush=True)


def _evidence_views(entity):
    """Frames in which current source evidence may have been measured.

    Pool evidence is recorded in the prior declared axis; a source prepared during
    this run may already be measured in the axis the entity actually uses. Both views
    keep the same bytes, transform, scale and dependencies, which are still checked.
    """
    view=geometry_evidence_entity(entity)
    return [view] if view is entity else [view,entity]


def selected_sources_measured(entities,*args,**kwargs):
    return bool(entities) and all(any(_selected_sources_measured([view],*args,**kwargs) for view in _evidence_views(e))
                                  for e in entities)


def selected_contacts_measured(entities,*args,**kwargs):
    return all(any(_selected_contacts_measured([view],*args,**kwargs) for view in _evidence_views(e)) for e in entities)


def source_measurement_decision(entity,*args,**kwargs):
    decisions=[_source_measurement_decision(view,*args,**kwargs) for view in _evidence_views(entity)]
    return next((decision for decision in decisions if decision['passed']),decisions[0])


def read_json(path):
    return json.loads(Path(path).read_text())


def archive_failures(scene, attempt_id, names=('failure_report.json', 'binding_failure.json')):
    records = []
    for name in names:
        source = scene/name
        if not source.is_file():
            continue
        archived_at = time.time_ns()
        directory = scene/'failure_history'/str(archived_at)
        directory.mkdir(parents=True)
        destination = directory/name
        record = {'original_path':str(source.resolve()), 'archived_path':str(destination.resolve()),
                  'sha256':HashMemo().digest(source), 'source_mtime_ns':source.stat().st_mtime_ns,
                  'archived_at_unix_ns':archived_at, 'superseded_by_attempt_id':attempt_id,
                  'receipt_path':str((directory/'archive_receipt.json').resolve())}
        shutil.move(source, destination)
        atomic_json(directory/'archive_receipt.json', record)
        records.append(record)
    return records


def probe_configured_blender(config):
    from source_probe_contract import parse_blender_version
    result = subprocess.run([config['blender'], '--version'], cwd=REPO,
                            env=child_environment(config, Path(config['out_root'])),
                            capture_output=True, text=True,
                            timeout=subprocess_timeout('RHG_BLENDER_VERSION_TIMEOUT_S'), check=True)
    return parse_blender_version(result.stdout)


def assembly_code_signature(adapter_path, renderer_path):
    """Hash assembly code and renderer setup dependencies, excluding view-only code."""
    reconciliation = HashMemo().digest(Path(adapter_path).with_name('support_reconciliation.py'))
    adapter = ast.parse(Path(adapter_path).read_text())
    adapter.body = [node for node in adapter.body if not isinstance(node,ast.FunctionDef) or node.name not in {'segment_intersects_bounds','structural_occluder_name','hide_structural_occluders','configure_gpu'}]
    run = next(node for node in adapter.body if isinstance(node,ast.FunctionDef) and node.name == 'run')
    camera_start = next((index for index,node in enumerate(run.body) if isinstance(node,ast.Assign) and any(isinstance(target,ast.Tuple) and [getattr(value,'id',None) for value in target.elts] == ['cameras','diagnostics'] for target in node.targets)),None)
    if camera_start is not None:
        camera_end = next(index for index in range(camera_start+1,len(run.body)) if isinstance(run.body[index],ast.For) and isinstance(run.body[index].iter,ast.Call) and ast.unparse(run.body[index].iter.func) == 'material_signatures.items')
        run.body = run.body[:camera_start+1]+run.body[camera_end:]
    else:
        # Unknown adapter structure keeps the conservative full source identity.
        return fingerprint({'adapter':Path(adapter_path).read_text(),'renderer':Path(renderer_path).read_text(),
                            'support_reconciliation':reconciliation})
    renderer = ast.parse(Path(renderer_path).read_text())
    functions = {node.name:node for node in renderer.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))}
    reachable = set()
    pending = ['build_cinematic_render_config','configure_blender_scene','apply_asset_library_surface_materials_v10_49']
    while pending:
        name = pending.pop()
        if name in reachable or name not in functions:
            continue
        reachable.add(name)
        pending.extend(node.id for node in ast.walk(functions[name]) if isinstance(node,ast.Name) and node.id in functions)
    renderer.body = [node for node in renderer.body if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) or node.name in reachable]
    return fingerprint({'adapter':ast.dump(adapter),'renderer_setup':ast.dump(renderer),
                        'support_reconciliation':reconciliation})


def child_environment(config, output):
    door_width = production_door_width(os.environ)
    # Declare generation-affecting settings instead of inheriting RHG or API state.
    env = {key: os.environ[key] for key in ('HOME', 'USER', 'LANG', 'LC_ALL', 'PATH') if key in os.environ}
    env.update({key: os.environ[key] for key in rhg_paths.ENVIRONMENT_KEYS if key in os.environ})
    env.update({name: str(subprocess_timeout(name)) for name in SUBPROCESS_TIMEOUT_DEFAULTS
                if name in os.environ})
    # Performance-only opt-in; preserve an explicitly empty (disabled) value too.
    if 'RHG_DIGEST_CACHE' in os.environ:
        env['RHG_DIGEST_CACHE'] = os.environ['RHG_DIGEST_CACHE']
    env.update({'PATH': env.get('PATH', '/usr/local/bin:/usr/bin:/bin'), 'PYTHONNOUSERSITE': '1',
                'OMP_NUM_THREADS': str(config['threads']), 'OPENBLAS_NUM_THREADS': str(config['threads']),
                'CUDA_VISIBLE_DEVICES': str(config['gpu']), 'RHG_ASSET_LIBRARY_ROOT': config['library_root'],
                'RHG_DOOR_DESIGN_POLICY':config.get('door_design_policy','none'),
                'RHG_DOOR_LEAF_FALLBACK_POLICY':config.get('door_leaf_fallback_policy','strict'),
                'RHG_MDL_SEARCH_PATH':os.pathsep.join(config['mdl_search_paths']),
                'RHG_LIBRARY_ROOT': config['library_root'], 'RHG_VISUAL_ASSET_ROOT': config['library_root'],
                'RHG_ASSET_INDEX': str(Path(config['library_root']) / 'registry/asset_index.sqlite3'),
                'RHG_CANDIDATE_CACHE_DIR': str(Path(config['cache_root']) / 'candidate_pools'),
                'RHG_BASE_SCRIPT': str(HELPERS / 'base/rhg_fullhome_test_generate_v2.py'),
                'RHG_BASE_BLENDER_SCRIPT': str(HELPERS / 'base/rhg_fullhome_test_blender_v2.py'),
                'RHG_RPLAN_SEEDS': config['rplan_seeds'], 'RHG_TEST_SEED': str(config['seed']),
                'RHG_RPLAN_SAMPLING_POLICY':config.get('rplan_sampling','legacy_window'),
                'RHG_DOOR_INSTALLATION_POLICY':config.get('door_installation_policy','legacy'),
                'RHG_ASSET_SELECTION_POLICY':config.get('asset_selection_policy','legacy_weighted'),
                'RHG_ASSET_ACTIVATION_POLICY':config.get('asset_activation_policy','legacy'),
                'RHG_TASK_BINDING_POLICY':config.get('task_binding_policy','strict'),
                'RHG_ACTIVATION_ROLE_BUDGET':str(config.get('activation_role_budget',48)),
                'RHG_ACTIVATION_PREPARATION_PER_ROLE':str(config.get('activation_preparation_per_role',2)),
                'RHG_PREPARED_ASSET_POOL':str(config.get('prepared_asset_pool') or ''),
                'RHG_TEXTURE_DECODER':str(config.get('texture_decoder') or ''),
                'RHG_TEXTURE_DERIVATIVE_ROOT':str(Path(config['cache_root'])/'texture_derivatives'),
                'RHG_RUNTIME_ROOT': str(Path(config['cache_root']) / 'layout_runtime'),
                'RHG_TMP_ROOT': str(output / '_tmp'), 'RHG_OUT_ROOT': str(output / '_layout'),
                'RHG_ENABLE_VLM_REVIEW': '0', 'RHG_REQUIRE_VLM_REVIEW': '0',
                'RHG_USE_ASTRA_TASK_PLAN': '0', 'RHG_USE_ASTRA_LAYOUT_BRIEF': '0',
                'RHG_ASTRA_CACHE': '0', 'RHG_PRESERVE_ASSET_MATERIALS': '1',
                'RHG_REAL_ASSET_CERTIFICATE_SCALE': '0', 'RHG_RENDER_IMPORT_FAILURE_FALLBACK': '0',
                'RHG_DOOR_WIDTH_M':str(door_width),
                'PYTHONDONTWRITEBYTECODE':'1'})
    if config.get('source_orientation_overrides'):
        env['RHG_FIXED_ORIENTATION_OVERRIDES'] = config['source_orientation_overrides']
    native_site=REPO.parent/'inputs/native_site'
    if native_site.is_dir():
        env['PYTHONPATH']=os.pathsep.join((str(REPO),str(native_site)))
    if config.get('annotation_index'):
        env['RHG_ANNOTATION_INDEX']=config['annotation_index']
    if config.get('joint_request'):
        env['RHG_JOINT_REQUEST']=config['joint_request']
        env['RHG_COLLISION_ADMISSION_POLICY']='disabled'
    # The outer native wrapper carries this path from chain_config.json, while
    # runtime.json may not repeat it. Preserve the mapping across the child
    # environment rebuild so joint layout uses the same collision contract as
    # candidate admission.
    mapping_path = config.get('collision_frame_mappings') or os.environ.get('RHG_COLLISION_FRAME_MAPPINGS')
    if mapping_path:
        env['RHG_COLLISION_FRAME_MAPPINGS']=str(mapping_path)
    if config.get('attribute_release'):
        env['RHG_ATTRIBUTE_RELEASE']=config['attribute_release']
    if config.get('attribute_index_cache_root'):
        env['RHG_ATTRIBUTE_INDEX_CACHE']=str(config['attribute_index_cache_root'])
    if config.get('supplemental_prepared_pool'):
        env['RHG_SUPPLEMENTAL_PREPARED_POOL']=config['supplemental_prepared_pool']
    if config.get('prepared_support_surfaces'):
        env['RHG_PREPARED_SUPPORT_SURFACES']=config['prepared_support_surfaces']
    if config.get('prepared_floor_body_geometry'):
        env['RHG_PREPARED_FLOOR_BODY_GEOMETRY']=config['prepared_floor_body_geometry']
    env['RHG_MDL_BACKEND']=config.get('mdl_backend','official_sdk')
    env['RHG_MATERIAL_PHASE']='scene_load_only'
    env['RHG_MDL_BAKE_RESOLUTION']=str(config.get('mdl_bake_resolution',1024))
    env['RHG_MDL_BAKE_CACHE']=str(config.get('mdl_bake_cache') or Path(config['cache_root'])/'mdl_bake')
    if config.get('mdl_sdk_root'):env['RHG_MDL_SDK_ROOT']=str(config['mdl_sdk_root'])
    if config.get('mdl_sdk_python'):env['RHG_MDL_SDK_PYTHON']=str(config['mdl_sdk_python'])
    finish=config.get('structural_finish_policy','legacy')
    env['RHG_STRUCTURAL_FINISH_POLICY']=('pbr_floor_v1' if config.get('joint_request') else 'legacy') if finish=='auto' else finish
    runtime_tmp=output/'runtime_tmp';runtime_tmp.mkdir(parents=True,exist_ok=True)
    from cuda_kernel_cache import cache_directory
    cuda_cache=cache_directory(config,output)
    env.update(TMPDIR=str(runtime_tmp),CUDA_CACHE_PATH=str(cuda_cache))
    return env


def preflight(config):
    checks = []
    def check(name, passed, **evidence):
        checks.append({'name': name, 'passed': bool(passed), **evidence})
    for key in ('python', 'blender', 'annotation_snapshot', 'rplan_seeds', 'source_candidates'):
        path = Path(config[key])
        check(key, path.is_file() and os.access(path, os.R_OK), path=str(path))
    library = Path(config['library_root'])
    if config.get('annotation_index'):
        try:
            from annotation_retrieval import AnnotationIndex
            count=AnnotationIndex(config['annotation_index']).count()
            check('generated_annotation_index',count>0,indexed_count=count,path=config['annotation_index'])
        except (OSError,sqlite3.Error) as error:
            check('generated_annotation_index',False,reason=str(error))
    for relative in ('registry/asset_index.sqlite3', 'registry/manifest.json'):
        check(relative, (library / relative).is_file(), path=str(library / relative))
    try:
        with sqlite3.connect((library / 'registry/asset_index.sqlite3').resolve().as_uri() + '?mode=ro', uri=True) as connection:
            count = connection.execute('SELECT count(*) FROM assets').fetchone()[0]
        check('readonly_asset_index', count > 0, indexed_count=count)
    except (OSError, sqlite3.Error) as error:
        check('readonly_asset_index', False, reason=str(error))
    env = child_environment(config, Path(config['out_root'] or config['jobs_root']))
    for name, command in (
        ('python_environment', [config['python'], '-c', 'import sys,json,PIL; print(json.dumps({"interpreter":sys.executable,"version":sys.version,"pillow":PIL.__version__})); sys.exit(0 if PIL.__version__ == "12.3.0" else 1)']),
        ('blender_version', [config['blender'], '--version']),
        ('gpu', ['nvidia-smi', '--query-gpu=index,name,memory.total,memory.used', '--format=csv,noheader']),
    ):
        try:
            result = subprocess.run(command, cwd=REPO, env=env, capture_output=True, text=True,
                                    timeout=subprocess_timeout('RHG_PREFLIGHT_TIMEOUT_S'))
            check(name, result.returncode == 0, argv=command, exit_code=result.returncode,
                  stdout=result.stdout if name != 'blender_version' else result.stdout.splitlines()[0], stderr=result.stderr)
        except (OSError, subprocess.TimeoutExpired) as error:
            check(name, False, reason=str(error))
    for key in ('cache_root', 'out_root', 'jobs_root', 'usage_ledger'):
        path = Path(config[key] or config['jobs_root'])
        parent = path.parent if key == 'usage_ledger' else path
        while not parent.exists() and parent.parent != parent:
            parent = parent.parent
        try:
            free = shutil.disk_usage(parent).free
            check(key + '_writable', parent.is_dir() and os.access(parent, os.W_OK) and free > 0,
                  path=str(path), filesystem_parent=str(parent), disk_free_bytes=free,
                  reason='filesystem_full' if free == 0 else None)
        except OSError as error:
            check(key + '_writable', False, path=str(path), filesystem_parent=str(parent), reason=str(error))
    return {'schema': 'rhg.independent_preflight.v1', 'cwd': str(REPO), 'interpreter': sys.executable,
            'configuration': config, 'checks': checks, 'passed': all(row['passed'] for row in checks),
            'vscode_ui_execution': 'pending', 'usd_physics_isaac': 'not_run'}


@contextmanager
def render_device_slot(config):
    """Queue before GPU allocation; serialize this user's renders per device."""
    import fcntl
    started = time.monotonic()
    devices = sorted(set(str(config['gpu']).split(',')))
    root = Path(tempfile.gettempdir())/('rhg-render-locks-'+str(os.getuid()))
    root.mkdir(mode=0o700,exist_ok=True)
    handles = [open(root/(fingerprint(device)[:24]+'.lock'),'a') for device in devices]
    announced = False
    try:
        while True:
            acquired = []
            try:
                for handle in handles:
                    fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    acquired.append(handle)
                check = subprocess.run(['nvidia-smi','-i',','.join(devices),
                    '--query-gpu=memory.used','--format=csv,noheader,nounits'],capture_output=True,text=True,
                    timeout=subprocess_timeout('RHG_GPU_QUERY_TIMEOUT_S'))
                if check.returncode:
                    raise RuntimeError('GPU availability query failed before rendering: '+check.stderr[-500:])
                values = [int(value.strip()) for value in check.stdout.splitlines() if value.strip()]
                if len(values) == len(devices) and all(value < 256 for value in values):
                    break
            except BlockingIOError:
                pass
            for handle in acquired:
                fcntl.flock(handle,fcntl.LOCK_UN)
            if not announced:
                print(json.dumps({'event':'gpu_resource_queue','devices':devices,
                                  'reason':'configured_gpu_is_in_use','render_deadline_not_started':True}),flush=True)
                announced = True
            time.sleep(5)
        yield round(time.monotonic()-started,3)
    finally:
        for handle in handles:
            fcntl.flock(handle,fcntl.LOCK_UN)
            handle.close()


def run_command(name, argv, scene, config, env, render=False):
    if not render:
        return _run_command_now(name,argv,scene,config,env,render=False)
    if config.get('render_device')=='CPU':
        return _run_command_now(name,argv,scene,config,dict(env,CUDA_VISIBLE_DEVICES=''),render=True)
    with render_device_slot(config) as queued_s:
        result = _run_command_now(name,argv,scene,config,env,render=True)
        result['gpu_queue_wait_s'] = queued_s
        return result


def _process_group_absent(pid):
    """No new process may reuse a crashed stage's mutable output yet."""
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return True
    except (PermissionError, OSError):
        return False
    return False


def _assembly_tree_hashes(scene):
    scene = Path(scene)
    paths = list(scene.rglob('*'))
    if scene.is_symlink() or any(p.is_symlink() for p in paths):
        raise ValueError('assembly_retry_symlink_not_supported')
    memo = HashMemo()
    return {str(p.relative_to(scene)): memo.digest(p) for p in paths if p.is_file()}


def run_assembly_with_crash_retry(name, argv, scene, config, env, inputs):
    """Retry one SIGSEGV in a fresh process and restored, identical scene.

    The two executions share one stage deadline. Their process outputs and
    logs remain independent; geometry/input failures never trigger this retry.
    """
    scene = Path(scene)
    root = Path(config['out_root']).resolve()
    if (scene != scene.resolve() or scene.parent != root or not scene.is_dir()
            or scene == root or name != 'assemble'):
        raise ValueError('assembly_retry_scene_outside_output_root')
    archive_root = root/'_assembly_attempts'/scene.name
    if archive_root.resolve() != archive_root or not archive_root.is_relative_to(root):
        raise ValueError('assembly_retry_archive_outside_output_root')
    archive = archive_root/str(time.time_ns())
    archive.mkdir(parents=True, exist_ok=False)
    before = archive/'before_assemble'
    receipt_path = archive/'receipt.json'
    started = time.monotonic()
    budget = float(config['stage_timeout_s'])
    receipt = dict(schema='rhg.assembly-crash-retry.v1', scene=str(scene),
                   max_extra_attempts=1, shared_budget_s=budget, inputs_fingerprint=fingerprint(inputs),
                   attempts=[], status='snapshotting', before_assemble=str(before))
    def publish(status):
        receipt.update(status=status, elapsed_s=round(time.monotonic()-started, 3))
        atomic_json(receipt_path, receipt)
    def finish(record, status):
        publish(status)
        return dict(record, elapsed_s=receipt['elapsed_s'],
                    assembly_retry_receipt=str(receipt_path),
                    assembly_retry_receipt_sha256=HashMemo().digest(receipt_path))
    publish('snapshotting')
    try:
        expected = _assembly_tree_hashes(scene)
        shutil.copytree(scene, before)  # Physical copies: assembly mutates JSON in place.
        if _assembly_tree_hashes(before) != expected or _assembly_tree_hashes(scene) != expected:
            raise ValueError('assembly_retry_snapshot_changed')
        receipt['before_file_sha256'] = expected
        for index in range(2):
            remaining = budget-(time.monotonic()-started)
            if remaining <= 0:
                return finish(dict(name=name, passed=False, exit_code=None,
                                   timeout_reason='shared_assembly_budget_exhausted'),
                              'shared_budget_exhausted')
            attempt_tmp = archive/('tmp_%02d'%(index+1))
            attempt_tmp.mkdir(exist_ok=False)
            attempt_env = dict(env, TMPDIR=str(attempt_tmp), TMP=str(attempt_tmp), TEMP=str(attempt_tmp))
            publish('running_attempt_%02d'%(index+1))
            record = run_command(name, argv, scene,
                                 dict(config, stage_timeout_s=remaining), attempt_env)
            if time.monotonic()-started > budget:
                record.update(passed=False, timeout_reason='shared_assembly_budget_exhausted')
            receipt['attempts'].append(dict(record, attempt=index+1, tmpdir=str(attempt_tmp)))
            publish('attempt_%02d_complete'%(index+1))
            if record.get('passed') is True:
                return finish(record, 'stage_command_passed')
            if index or record.get('exit_code') != -signal.SIGSEGV or record.get('timeout_reason') is not None:
                return finish(record, 'stage_failed_without_further_retry')
            # Python/geometry errors may be written before a native shutdown
            # crash. Such an explicit failure takes precedence over SIGSEGV.
            audit = scene/'real_asset_import_audit.json'
            if audit.exists() and read_json(audit).get('passed') is False:
                return finish(record, 'explicit_assembly_failure_not_retried')
            progress = scene/'import_progress.json'
            if progress.exists() and read_json(progress).get('result') == 'failed':
                return finish(record, 'explicit_assembly_failure_not_retried')
            if (not record.get('process_group_quiescent')
                    or not _process_group_absent(record['process_id'])):
                return finish(record, 'process_group_not_quiescent_not_retried')
            if budget-(time.monotonic()-started) <= 0:
                return finish(record, 'shared_budget_exhausted')
            failed = archive/'failed_attempt_01'
            if failed.exists() or scene.resolve() != scene or scene.parent != root:
                raise ValueError('assembly_retry_archive_collision_or_path_changed')
            # Preserve all half-written files before restoring the exact
            # canonical paths referenced by the input and output contracts.
            scene.rename(failed)
            receipt['attempts'][0].update(archived_scene=str(failed),
                original_log=record.get('log'), log=str(failed/'logs/assemble.log'))
            publish('restoring_before_assemble')
            shutil.copytree(before, scene)
            if _assembly_tree_hashes(scene) != expected:
                raise ValueError('assembly_retry_restore_changed')
            publish('restored_before_assemble')
    except BaseException as error:
        receipt.update(error_type=type(error).__name__, error=str(error))
        publish('cancelled' if isinstance(error, (KeyboardInterrupt, SystemExit)) else 'retry_setup_failed')
        raise


def _run_command_now(name, argv, scene, config, env, render=False):
    logs = scene / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / (name + '.log')
    started = time.monotonic()
    progress_path = scene / 'render_progress.json'
    if render:
        for path in (progress_path,scene/'render_audit.json',scene/'camera_manifest.json'):
            if path.exists():
                path.unlink()
    deadline_started = None
    progress_value = {}
    timed_out = None
    render_completed = None
    termination_raced = False
    print(json.dumps({'event': 'stage_start', 'stage': name, 'scene': scene.name}), flush=True)
    with log.open('w') as handle:
        process = subprocess.Popen(argv, cwd=REPO, env=env, stdout=handle, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        while process.poll() is None:
            elapsed = time.monotonic() - started
            if render and progress_path.exists():
                try:
                    progress_value = read_json(progress_path)
                    if deadline_started is None and progress_value.get('stage') in {'loaded', 'rendering', 'rendered', 'complete'}:
                        deadline_started = progress_value.get('loaded_monotonic',time.monotonic())
                    if progress_value.get('stage') in {'loaded','rendering'}:
                        render_completed = None
                    elif progress_value.get('stage') == 'complete' or (progress_value.get('stage') == 'rendered' and progress_value.get('final_view')):
                        render_completed = progress_value.get('render_completed_monotonic')
                except (OSError, ValueError):
                    pass
            if elapsed > config['stage_timeout_s']:
                timed_out = 'subprocess_stage_timeout'
            elif deadline_started is not None and (render_completed if render_completed is not None else time.monotonic()) - deadline_started > config['render_deadline_s']:
                timed_out = 'overview_render_deadline_after_scene_load'
            if timed_out:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    termination_raced = True
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        termination_raced = True
                    process.wait()
                break
            time.sleep(.2)
    record = {'name': name, 'argv': argv, 'cwd': str(REPO), 'exit_code': process.returncode,
              'passed': process.returncode == 0 and timed_out is None,
              'elapsed_s': round(time.monotonic() - started, 3), 'log': str(log), 'timeout_reason': timed_out,
              'process_id': process.pid,
              'process_group_quiescent': _process_group_absent(process.pid) if process.returncode == -signal.SIGSEGV else None}
    if record['elapsed_s'] > config['stage_timeout_s']:
        record.update(passed=False,timeout_reason='subprocess_stage_timeout')
    if render:
        try:
            progress_value = read_json(progress_path)
            deadline_started = progress_value.get('loaded_monotonic',deadline_started)
            if progress_value.get('stage') in {'loaded','rendering'}:
                render_completed = None
            elif progress_value.get('stage') == 'complete' or progress_value.get('final_view'):
                render_completed = progress_value.get('render_completed_monotonic',render_completed)
        except (OSError,ValueError):
            pass
        loaded = deadline_started if deadline_started is not None else time.monotonic()
        record['startup_load_s'] = round(loaded-started,3)
        record['post_load_s'] = round(time.monotonic()-loaded,3)
        record['render_budget_s'] = round(render_completed-loaded,3) if render_completed is not None else None
        if (termination_raced and timed_out == 'overview_render_deadline_after_scene_load'
                and process.returncode == 0 and record['elapsed_s'] <= config['stage_timeout_s']
                and progress_value.get('stage') == 'complete' and render_completed is not None
                and deadline_started is not None and 0 <= render_completed-deadline_started <= config['render_deadline_s']):
            timed_out = None
            record.update(passed=True,timeout_reason=None)
        if render_completed is not None and deadline_started is not None and render_completed-deadline_started > config['render_deadline_s']:
            record.update(passed=False,timeout_reason='overview_render_deadline_after_scene_load')
        if record['passed']:
            try:
                audit = read_json(scene/'render_audit.json')
                views = read_json(scene/'camera_manifest.json')['views']
                valid = (progress_value.get('stage') == 'complete' and render_completed is not None
                         and deadline_started is not None and 0 <= render_completed-deadline_started <= config['render_deadline_s']
                         and audit.get('passed') is True and audit.get('profile') == config['render_profile'] and bool(views)
                         and (config['render_profile'] != 'overview' or overview_views_valid(views,audit.get('presentation_window_scenery')))
                         and all(HashMemo().digest(view['path']) == view['sha256']
                                 and verify_render_image(view['path'],(config['width'],config['height']))['passed'] for view in views))
            except (OSError,ValueError,KeyError,TypeError):
                valid = False
            if not valid:
                record.update(passed=False,failure_reason='render_completion_evidence_invalid')
        if not record['passed']:
            atomic_json(scene / 'render_audit.json', {'passed': False, 'visual_review_status': 'visual_review_pending',
                        'semantic_review_status': 'pending', 'profile': config['render_profile'],
                        'reason': timed_out or record.get('failure_reason') or 'render_subprocess_failed', 'stage': record})
    print(json.dumps({'event': 'stage_done', **record}), flush=True)
    return record


def complete_visual_acceptance(scene, config, generation, render_stage=None, *, check_visual=True):
    result = dict(generation, failures=list(generation['failures']), image_checks={}, view_count=0)
    requested = config['render_profile'] != 'none'
    result.update(render_requested=requested, image_status='pending' if requested else 'skipped',
                  visual_review_status='visual_review_pending' if requested else 'skipped')
    if requested and check_visual:
        image_failures = []
        try:
            rendered = read_json(scene/'render_audit.json')
            views = read_json(scene/'camera_manifest.json').get('views', [])
            result['view_count'] = len(views)
            if config['render_profile'] == 'overview' and not overview_views_valid(views,rendered.get('presentation_window_scenery')):
                image_failures.append('overview_fixed_top_or_oblique_view_missing')
            if config['render_profile'] == 'diagnostic':
                from run_fixed_layout_preview import ROOM_IDS
                if not ROOM_IDS.issubset({view.get('room_id') for view in views}):
                    image_failures.append('diagnostic_room_views_incomplete')
                if not {'diagnostic_top', 'diagnostic_oblique'}.issubset({view.get('name') for view in views}):
                    image_failures.append('diagnostic_whole_home_views_incomplete')
            if config['render_profile'] == 'presentation':
                required={e['room_id'] for e in read_json(scene/'composition_manifest.runtime.json')['entities']}
                if not required.issubset({v.get('room_id') for v in views if v.get('projection')=='PERSP'}):
                    image_failures.append('furnished_room_human_views_incomplete')
                if not {'diagnostic_top','diagnostic_oblique'}.issubset({v.get('name') for v in views}):
                    image_failures.append('presentation_whole_home_views_incomplete')
                if any(not room['all_corners_in_frame'] for v in views if v.get('name')=='diagnostic_top' for room in v.get('room_frame_coverage',{}).values()):
                    image_failures.append('presentation_top_omits_room_floor_corners')
                fully_framed={v.get('room_id') for v in views if v.get('entity_frame_coverage')
                    and all(e['all_corners_in_frame'] for e in v['entity_frame_coverage'].values())}
                if not required.issubset(fully_framed):
                    image_failures.append('presentation_furniture_group_not_fully_framed')
                result['image_checks']['furniture_framing_policy']={
                    'required':'one complete furniture-group view per furnished room plus whole-home overview',
                    'natural_eye_level_views':'retain measured cropping; no forced fisheye framing',
                    'fully_framed_rooms':sorted(fully_framed)}
            for view in views:
                path = view.get('path', '')
                result['image_checks'][path] = verify_render_image(path, (config['width'], config['height']))
                if not result['image_checks'][path]['passed']:
                    image_failures.append('corrupt_or_blank_final_image')
            if not rendered.get('passed') or not views:
                image_failures.append('render_evidence_incomplete')
        except (OSError, ValueError, KeyError, TypeError) as error:
            image_failures.append('render_evidence_unavailable: '+str(error))
        if render_stage is not None and not render_stage['passed']:
            image_failures.append('render_stage_failed')
        ready = not image_failures
        result.update(image_status='passed' if ready else 'failed',
                      visual_review_status='evidence_ready' if ready else 'visual_review_pending')
        result['failures'].extend(image_failures)
    result['scene_pipeline_passed'] = result['generation_passed'] and result['image_status'] in ('skipped', 'passed')
    sync_path = scene/'task_binding_sync_report.json'
    if config.get('task_binding_policy','strict' if (scene/'task_entity_contract.json').is_file() else 'legacy_coordinates') == 'strict':
        sync = read_json(sync_path) if sync_path.is_file() else {}
        result['task_binding_passed'] = sync.get('schema') == 'rhg.task_binding_geometry_sync.v2' and sync.get('passed') is True
        if not result['task_binding_passed']:
            result['failures'].append('task_binding_not_consistent')
    else:
        result['task_binding_evaluation'] = 'legacy_coordinates_only_not_semantic_acceptance'
    result['passed'] = result['scene_pipeline_passed'] and result.get('task_binding_passed',True)
    return result


def acceptance(scene, config, *, check_visual=True):
    failures = []
    try:
        manifest = read_json(scene / 'composition_manifest.runtime.json')
        audit = read_json(scene / 'real_asset_import_audit.json')
        entities = manifest['entities']
        if config.get('native_articulation_policy')=='reuse_native':
            from native_scene_contract import validate as validate_native
            if not validate_native(scene)['passed']:failures.append('native_scene_physics_missing_failed_or_stale')
        if config.get('door_physics_policy')=='required':
            from door_gate_contract import validate as validate_doors
            if not validate_doors(scene)['passed']:
                failures.append('door_physics_missing_failed_or_stale')
        from bind_fixed_layout import validate_bound_semantics, validate_bound_functional_dimensions
        semantic = validate_bound_semantics(entities)
        atomic_json(scene/'semantic_binding_audit.json', semantic)
        if not semantic['passed']:
            failures.append('final_asset_semantic_category_gate_failed')
        functional = validate_bound_functional_dimensions(entities)
        atomic_json(scene/'functional_dimension_audit.json', functional)
        if not functional['passed']:
            failures.append('final_functional_dimension_gate_failed')
        binding_state = manifest.get('fixed_layout_real_asset_binding',{})
        if binding_state.get('binding_phase') != 'final' or binding_state.get('final_binding_passed') is not True:
            failures.append('final_prepared_binding_required')
        if not entities or any(entity.get('procedural_kind') or not entity.get('canonical_path') for entity in entities):
            failures.append('real_source_coverage_incomplete')
        if not audit.get('passed') or audit.get('imported_count') != len(entities):
            failures.append('assembly_geometry_material_gate_failed')
        if audit.get('failed_count') != 0 or audit.get('import_fallback_count') != 0 or not audit.get('materials_preserved'):
            failures.append('source_import_fallback_or_material_failure')
        if binding_state.get('selection_policy') == 'content_diverse_v1':
            if not audit.get('opening_geometry',{}).get('passed') or not read_json(scene/'saved_blend_verification.json').get('opening_geometry',{}).get('passed'):
                failures.append('actual_opening_geometry_gate_failed')
            if not audit.get('bed_head_window_geometry',{}).get('actual_bed_geometry_checked'):
                failures.append('actual_bed_head_window_geometry_gate_failed')
        if not check_saved_blend_evidence(scene).get('passed'):
            failures.append('saved_scene_or_packed_resource_verification_failed')
        material_path = scene/'structural_material_manifest.json'
        selected = read_json(material_path)
        material_reference = manifest.get('structural_material_manifest',{})
        applied_counts = selected.get('application',{}).get('role_surface_counts',{})
        from structural_material_application import floor_assignment_failures
        if (not selected.get('application',{}).get('passed') or not selected.get('assignments')
                or floor_assignment_failures(selected)
                or material_reference.get('sha256') != HashMemo().digest(material_path)
                or any(applied_counts.get(role,0) == 0 for role in ('interior_wall','door_leaf'))
                or selected['roles']['door_leaf']['family_id'] != selected['roles']['door_frame']['family_id']):
            failures.append('structural_material_assignment_gate_failed')
        technical_passed = not any(reason in failures for reason in (
            'final_prepared_binding_required',
            'real_source_coverage_incomplete', 'assembly_geometry_material_gate_failed',
            'source_import_fallback_or_material_failure', 'saved_scene_or_packed_resource_verification_failed',
            'actual_opening_geometry_gate_failed','actual_bed_head_window_geometry_gate_failed',
            'structural_material_assignment_gate_failed'))
        structure_passed = technical_passed and semantic['passed'] and functional['passed']
        generation = {'generation_passed': structure_passed, 'structural_passed': structure_passed, 'technical_passed':technical_passed,
                'semantic_category_passed':semantic['passed'], 'semantic_category_failed_count':semantic['failed_count'],
                'functional_dimension_passed':functional['passed'], 'functional_dimension_failed_count':functional['failed_count'],
                'semantic_review_status': 'pending', 'entity_count': len(entities),
                'structural_material_status':selected.get('application',{}),
                'failures': failures, 'usd_physics_isaac': 'not_run'}
    except (OSError, ValueError, KeyError, TypeError) as error:
        generation = {'generation_passed': False, 'structural_passed': False, 'failures': [str(error)],
                      'semantic_review_status': 'pending', 'usd_physics_isaac': 'not_run'}
    return complete_visual_acceptance(scene, config, generation, check_visual=check_visual)


def frozen_material_selection(scene, inputs, stages, choose):
    replay = scene/'material_selection_replay.json'
    material = scene/'structural_material_manifest.json'
    identity = fingerprint(inputs)
    prior = stages.records.get('select_structural_materials',{})
    if replay.is_file():
        payload = read_json(replay)
        if payload.get('input_fingerprint') == identity:
            expected = prior.get('outputs',{}).get(str(replay.resolve()))
            if prior.get('input_fingerprint') == identity and expected and stages.memo.digest(replay) != expected:
                raise RuntimeError('frozen_material_selection_replay_corrupt')
            return payload['selection']
    if prior.get('input_fingerprint') == identity:
        # Upgrade existing receipts only from their verified applied manifest.
        expected = prior.get('outputs',{}).get(str(material.resolve()))
        if not expected or not material.is_file() or stages.memo.digest(material) != expected:
            raise RuntimeError('frozen_material_selection_replay_missing')
        selected = read_json(material)
    else:
        selected = choose()
    atomic_json(replay,{'input_fingerprint':identity,'selection':selected})
    return selected


def execute(config, *, resume=False, stop_after=None):
    from annotation_overlay import prepare_snapshot
    from structural_material_selection import prepare_material_catalog, select_structural_materials
    from usage_ledger import commit, read_counts
    from source_probe_contract import configure_preparation_context
    blender_version = probe_configured_blender(config)
    configure_preparation_context(config['mdl_search_paths'], blender_version,material_runtime=config)
    output = Path(config['out_root'])
    output.mkdir(parents=True, exist_ok=True)
    memo = HashMemo()
    env = child_environment(config, output)
    env['RHG_PREPARATION_BLENDER_VERSION'] = blender_version
    attempt_id = str(time.time_ns())
    report = {'schema': 'rhg.stable_real_asset_run.v1', 'argv': sys.argv, 'cwd': str(REPO),
              'interpreter': sys.executable, 'configuration': config, 'resume': resume,
              'scenes': [], 'stages': [], 'passed': False, 'generation_passed': False,
              'visual_review_status': 'skipped' if config['render_profile'] == 'none' else 'visual_review_pending',
              'semantic_review_status': 'pending', 'vscode_ui_execution': 'pending',
              'usd_physics_isaac': 'not_run', 'attempt_id':attempt_id,
              'preparation_runtime':{'binary':config['blender'], 'version':blender_version}}
    from cuda_kernel_cache import cache_evidence
    report['cuda_kernel_cache'] = cache_evidence(config, env['CUDA_CACHE_PATH'])
    identity_path = output/'job_identity.json'
    if identity_path.is_file():
        report['job_identity'] = read_json(identity_path)['selection_identity']
    started = time.monotonic()
    report_path = output / 'run_report.json'
    if report_path.is_file():
        history = output / 'run_history'
        history.mkdir(exist_ok=True)
        shutil.copy2(report_path,history / (str(time.time_ns()) + '.json'))
    report['status'] = 'running'
    atomic_json(report_path, report)
    atomic_json(output / 'resolved_configuration.json', config)
    store = StageStore(output / 'stage_checkpoints.json', resume, memo)
    def run_stage(name, command, scene, inputs, outputs, stage_store=store, render=False, allowed_codes=(0,)):
        if stage_store.reusable(name, inputs):
            record = {'name': name, 'status': 'reused', 'passed': True, 'elapsed_s': 0,
                      'outputs': stage_store.records[name]['outputs']}
        else:
            if name in stage_store.records:
                stage_store.records.pop(name)
                atomic_json(stage_store.path, stage_store.records)
            record = (run_assembly_with_crash_retry(name, command, scene, config, env, inputs)
                      if name == 'assemble' and not render else
                      run_command(name, command, scene, config, env, render))
            if record['passed'] and record['exit_code'] in allowed_codes and not record['timeout_reason'] and all(Path(p).is_file() for p in outputs):
                stage_store.complete(name, inputs, outputs, record)
            else:
                record['passed'] = False
        return record
    try:
        preparation_started = time.monotonic()
        if config.get('asset_activation_policy') == 'unified_v1':
            from unified_asset_catalog import freeze_bundle
            report['asset_library_contract'] = freeze_bundle(config, output, resume=resume)
        if config.get('prepared_asset_pool'):
            from prepared_asset_pool import annotation_reference
            lookup,overlay_report=annotation_reference(config['prepared_asset_pool'],config,memo)
        else:
            lookup, overlay_report = prepare_snapshot(config['annotation_snapshot'], Path(config['cache_root']) / 'annotations', config['annotation_sha256'],
                delivery_receipt=config.get('annotation_delivery_receipt'),expected_delivery_sha256=config.get('annotation_delivery_receipt_sha256'))
        report['annotation_preparation'] = {**overlay_report, 'elapsed_s': round(time.monotonic() - preparation_started, 3)}
        atomic_json(output / 'annotation_preparation.json', report['annotation_preparation'])
        index = Path(config['library_root']) / 'registry/asset_index.sqlite3'
        library_identity = memo.hashes([index, Path(config['library_root']) / 'registry/manifest.json'])
        report['library_identity'] = library_identity
        with inline_stage('material_catalog_preparation', output, max(7200, config['stage_timeout_s'])):
            from runtime_configuration import material_catalog_cache_path
            catalog, material_preparation = prepare_material_catalog(config['library_root'],material_catalog_cache_path(config),expanded=config['material_catalog_expansion'])
        report['material_preparation'] = material_preparation
        atomic_json(output/'material_preparation.json',material_preparation)
        expected_materials = os.environ.get('RHG_EXPECTED_MATERIAL_POOLS')
        if expected_materials:
            with inline_stage('material_pool_identity', output, config['stage_timeout_s']):
                expected = read_json(expected_materials)['eligible_material_ids']
                actual = material_preparation['eligible_material_ids']
                matched = ({role:sorted(ids) for role,ids in actual.items()}
                           == {role:sorted(ids) for role,ids in expected.items()})
                atomic_json(output/'material_pool_identity.json',dict(passed=matched,
                    expected_source=str(expected_materials),expected_sha256=memo.digest(expected_materials),
                    expected=expected,actual=actual,thresholds_changed=False))
                if not matched:
                    raise ValueError('Material pool differs from the frozen generation condition')
        code_identity = memo.hashes([*CODE.glob('*.py'), *HELPERS.glob('*.py'), *(HELPERS / 'base').glob('*.py')])
        report['code_identity'] = code_identity
        scene_ids = ['fullhome_asset_v16_' + f'{index:03d}' for index in range(config['scene_count'])]
        baseline_root = Path(config['baseline_root']) if config['baseline_root'] else output / '_layout'
        layout_inputs = {'seed': config['seed'], 'count': config['scene_count'], 'rplan_index': config['rplan_index'],
                         'baseline_mode': 'precomputed' if config['baseline_root'] else 'layout_shell_v1',
                         'library': library_identity, 'seeds': memo.digest(config['rplan_seeds']),
                         'layout_code': memo.hashes([*HELPERS.glob('*.py'), *(HELPERS / 'base').glob('*.py')])}
        if config.get('rplan_sampling','legacy_window') != 'legacy_window':
            layout_inputs['rplan_sampling'] = config['rplan_sampling']
        if config.get('door_installation_policy','legacy') != 'legacy':
            layout_inputs['floorplan_exclusions'] = memo.digest(CODE/'floorplan_exclusions.py')
        layout_outputs = [baseline_root / scene_id / name for scene_id in scene_ids
                          for name in ('composition_manifest.runtime.json', 'SceneManifest.v16.json', 'blender_report.json', scene_id + '.blend')]
        if not config['baseline_root']:
            layout_command = [config['python'], str(HELPERS / 'run_rhg_v16_21p_procedural_pure_scene_generation.py'),
                              '--out-root', str(baseline_root), '--scene-count', str(config['scene_count']),
                              '--blender', config['blender'], '--skip-render',
                              '--layout-shell',
                              '--diagnostic-view-set', 'none', '--no-astra-cache', '--env-file', str(REPO / 'configs/no_external_api.env')]
            if config['rplan_index'] is not None:
                layout_command += ['--rplan-index',str(config['rplan_index'])]
            stage = run_stage('layout', layout_command, output, layout_inputs, layout_outputs)
            report['stages'].append(stage)
            if not stage['passed']:
                raise RuntimeError('layout stage failed; see ' + str(output / 'logs/layout.log'))
        elif not all(path.is_file() for path in layout_outputs):
            raise ValueError('Declared precomputed layout is incomplete')
        report['floor_plan_selection'] = [{'scene_id':scene_id,
                                          'selection':read_json(baseline_root/scene_id/'composition_manifest.runtime.json').get('floor_plan',{}).get('rplan_topology_filter_v16_12')}
                                         for scene_id in scene_ids]
        probe = Path(config['cache_root']) / 'source_geometry_probe.json'
        probe.parent.mkdir(parents=True, exist_ok=True)
        importer_identity = implementation_signature(CODE, HELPERS)
        contact_probe = Path(config['cache_root'])/'source_support_probe.json'
        support_code = memo.hashes([CODE/name for name in ('source_support.py','support_contact_cache.py','probe_support_contacts.py')])
        support_context = {'blender_version':blender_version,'mdl_search_paths':config['mdl_search_paths'],
                           'importer_signature':importer_identity,'support_signature':support_signature(CODE,importer_identity)}
        def contact_records():
            return read_json(contact_probe) if contact_probe.is_file() else {'records':[]}
        ledger = config.get('usage_ledger') or DEFAULTS['usage_ledger']
        report['usage_ledger'] = ledger
        base_config = config
        for index_number, scene_id in enumerate(scene_ids):
            config = dict(base_config)
            scene_started = time.monotonic()
            scene, baseline = output / scene_id, baseline_root / scene_id
            scene.mkdir(parents=True, exist_ok=True)
            if config.get('prepared_asset_pool'):
                probe=scene/'prepared_pool_evidence/source_geometry_probe.json'
                probe.parent.mkdir(parents=True,exist_ok=True)
                contact_probe=probe.with_name('source_support_probe.json')
            historical_failures = archive_failures(scene, attempt_id)
            stages = StageStore(scene / 'stage_checkpoints.json', resume, memo)
            row = {'scene_id': scene_id, 'seed': config['seed'] + index_number, 'stages': [], 'passed': False,
                   'generation_passed': False, 'usage_committed': False,
                   'attempt_id':attempt_id, 'historical_failures':historical_failures}
            report['scenes'].append(row)
            render_started = False
            try:
                if config.get('door_installation_policy','legacy') != 'legacy':
                    from floorplan_exclusions import exclusion
                    rejected = exclusion(read_json(baseline/'composition_manifest.runtime.json')['floor_plan'])
                    if rejected:
                        atomic_json(scene/'floorplan_rejection.json', dict(rejected, passed=False, source_preserved=True))
                        raise ValueError('floorplan_excluded: ' + rejected['source_id'] + ': ' + rejected['reason'])
                from task_entity_completion import complete as complete_task_entities
                with inline_stage('task_entity_completion', scene, config['stage_timeout_s']):
                    baseline = complete_task_entities(config, baseline, scene)
                if config.get('task_prompt') or config.get('task_prompt_file'):
                    from task_asset_selection import compile_request
                    with inline_stage('task_asset_selection', scene, config['stage_timeout_s']):
                        config['joint_request'] = str(compile_request(config, baseline, scene, resume=resume))
                if config.get('joint_request'):
                    from requested_shell import project
                    with inline_stage('request_projection', scene, config['stage_timeout_s']):
                        baseline=project(baseline,output/'_requested_shell'/scene_id,config['joint_request'])
                    if config.get('candidate_selection_policy') == 'eligible_role_pool':
                        from eligible_candidate_request import compile_request as eligible_request
                        with inline_stage('candidate_eligibility', scene, config['stage_timeout_s']):
                            config['joint_request'] = str(eligible_request(config,baseline,scene))
                        row['candidate_eligibility']=read_json(scene/'candidate_eligibility_report.json') if (scene/'candidate_eligibility_report.json').exists() else {'mode':'locked_request_unchanged'}
                    env['RHG_JOINT_REQUEST'] = config['joint_request']
                if config.get('task_binding_policy','strict') == 'strict':
                    from task_binding_contract import freeze_contract
                    request = read_json(config['joint_request']) if config.get('joint_request') else None
                    row['task_compilation'] = freeze_contract(scene,baseline,
                        read_json(baseline/'composition_manifest.runtime.json'),request)
                baseline_identity = memo.hashes([baseline / 'composition_manifest.runtime.json', baseline / 'SceneManifest.v16.json',
                                                baseline / (scene_id + '.blend'), baseline / 'blender_report.json'])
                if config.get('joint_request'):
                    shell_geometry = read_frozen_shell_geometry(config, blender_version, baseline, scene,
                        baseline_identity, memo, run_stage, stages, row, env)
                bind_inputs = {'baseline': baseline_identity, 'seed': row['seed'], 'reuse_penalty': config['reuse_penalty'],
                               'library': library_identity, 'annotation': overlay_report['lookup_sha256'],
                               'binding_code': memo.hashes([CODE / 'bind_fixed_layout.py', CODE / 'asset_selection.py', CODE / 'annotation_overlay.py']),
                               'support_code':support_code,'support_context':support_context,
                               'importer': importer_identity, 'explicit_sources': memo.digest(config['source_candidates']),
                               'mdl_search_paths':config['mdl_search_paths'],
                               'blender':{'binary':config['blender'], 'version':blender_version},
                               'orientation': memo.digest(config['source_orientation_overrides'])
                                   if config.get('source_orientation_overrides') else None}
                if config.get('joint_request'):
                    bind_inputs['joint']={'request':memo.digest(config['joint_request']),
                        'attributes':memo.digest(config['attribute_release']) if config.get('attribute_release') else None,
                        'code':memo.hashes([CODE/'joint_layout.py',CODE/'static_rug_domain.py',CODE/'required_passage.py',CODE.parents[5]/'passability.py',CODE/'functional_search_order.py',CODE/'envelope_layout.py',CODE/'layout_rules.py',CODE/'layout_rules.yaml',CODE/'wall_mount_layout.py',CODE/'functional_layout.py',CODE/'layout_surface_feedback.py',CODE/'style_attribute_consumer.py',CODE/'source_attribute_consumer.py',CODE/'metric_layout_freeze.py',CODE/'support_regions.py',CODE/'floor_cover_layout.py',CODE/'floor_body_geometry.py',CODE/'source_mesh_contacts.py',CODE/'probe_floor_body_geometry.py',CODE/'probe_support_obstacles.py',CODE/'support_blueprint.py'])}
                    bind_inputs['joint']['semantic_eligibility_code']=memo.digest(CODE/'semantic_eligibility.py')
                    bind_inputs['joint']['candidate_eligibility_code']=memo.digest(CODE/'eligible_candidate_request.py')
                    bind_inputs['joint']['collision_qualification_code']=memo.digest(CODE/'asset_collision_qualification.py')
                    from joint_layout import load_request
                    support_inputs=load_request(config['joint_request']).get('support_surface_feedback',[])
                    bind_inputs['joint']['surface_evidence']=memo.hashes([Path(v['path']) for v in support_inputs])
                    bind_inputs['joint']['shell_geometry']=memo.digest(shell_geometry)
                    bind_inputs['joint']['opening_volume_code']=memo.digest(CODE/'opening_volume_layout.py')
                    bind_inputs['joint']['functional_asset_code']=memo.digest(CODE/'functional_asset_policy.py')
                    if config.get('supplemental_prepared_pool'):
                        bind_inputs['joint']['supplemental_pool']=memo.digest(config['supplemental_prepared_pool'])
                        bind_inputs['joint']['native_pair_consumer']=memo.digest(CODE/'native_kitchen_contract.py')
                if config.get('annotation_index'):
                    bind_inputs['generated_annotations']={'index':memo.digest(config['annotation_index']),
                        'reader':memo.digest(CODE/'annotation_retrieval.py')}
                if config.get('asset_activation_policy') == 'unified_v1':
                    bind_inputs['asset_activation'] = {
                        'policy':config['asset_activation_policy'],
                        'role_budget':config['activation_role_budget'],
                        'preparation_per_role':config['activation_preparation_per_role'],
                        'bundle':report['asset_library_contract'],
                        'code':memo.hashes([CODE/'unified_asset_catalog.py',CODE/'real_dimension_layout.py',CODE/'texture_derivatives.py'])}
                if config.get('asset_selection_policy') == 'content_diverse_v1':
                    bind_inputs['bed_head_window_code']=memo.digest(HELPERS/'bed_head_window_contract.py')
                manifest_path = scene / 'composition_manifest.runtime.json'
                bind_inputs['support_evidence'] = support_evidence_identity(read_json(manifest_path)['entities'],contact_records()) if manifest_path.is_file() else {}
                bind_outputs = [manifest_path, scene / 'SceneManifest.v16.json', scene / 'asset_binding_report.json', scene / 'selection_replay.json',scene/'annotation_dimension_consumption_report.json']
                prepared_valid = False
                if config.get('prepared_asset_pool'):
                    bind_inputs['prepared_pool_sha256']=memo.digest(config['prepared_asset_pool'])
                    bind_inputs['prepared_pool_loader']=memo.digest(CODE/'prepared_asset_pool.py')
                if stages.reusable('bind', bind_inputs):
                    manifest = read_json(manifest_path)
                    prepared_valid = (probe.is_file() and selected_sources_measured(manifest['entities'], read_json(probe), importer_identity)
                                      and selected_contacts_measured(manifest['entities'],contact_records(),**support_context))
                if prepared_valid:
                    row['stages'].append({'name': 'bind', 'status': 'reused', 'passed': True, 'elapsed_s': 0})
                    row['stages'].append({'name': 'prepare_sources', 'status': 'reused', 'passed': True, 'elapsed_s': 0})
                elif config.get('prepared_asset_pool'):
                    command = [config['python'],str(CODE/'bind_fixed_layout.py'),'--source-scene',str(baseline),
                        '--output-scene',str(scene),'--library-root',config['library_root'],'--helpers-dir',str(HELPERS),
                        '--geometry-probe',str(probe),'--support-probe',str(contact_probe),
                        '--source-candidates',config['source_candidates'],'--seed',str(row['seed']),
                        '--reuse-penalty',str(config['reuse_penalty']),'--usage-ledger',ledger,
                        '--annotation-lookup',str(lookup),'--phase','final']
                    for attempt in range(1 if config.get('joint_request') else config['candidate_attempts']):
                        pool_env=dict(env,RHG_PREPARED_POOL_ATTEMPT=str(attempt))
                        result=run_command('bind_prepared_'+str(attempt),command,scene,config,pool_env)
                        row['stages'].append(result)
                        if result['passed']:break
                        row['historical_failures'].extend(archive_failures(scene,attempt_id,('binding_failure.json',)))
                    if not result['passed']:
                        if config.get('joint_request'):
                            raise RuntimeError('joint_layout_failed; see joint_search_report.json and binding log')
                        raise RuntimeError('prepared_pool_has_no_scene_compatible_assignment; offline_pool_update_required')
                    manifest=read_json(manifest_path)
                    if not (selected_sources_measured(manifest['entities'],read_json(probe),importer_identity,blender_version=blender_version)
                            and selected_contacts_measured(manifest['entities'],contact_records(),**support_context)):
                        raise RuntimeError('prepared_pool_source_evidence_stale; rebuild_offline')
                    row['source_preparation']={'mode':'offline_pool_only','online_import_requests':0}
                    bind_inputs['prepared_pool_sha256']=memo.digest(config['prepared_asset_pool'])
                    bind_inputs['support_evidence']=support_evidence_identity(manifest['entities'],contact_records())
                    stages.complete('bind',bind_inputs,bind_outputs)
                else:
                    bind = [config['python'], str(CODE / 'bind_fixed_layout.py'), '--source-scene', str(baseline), '--output-scene', str(scene),
                            '--library-root', config['library_root'], '--helpers-dir', str(HELPERS), '--geometry-probe', str(probe), '--support-probe',str(contact_probe),
                            '--source-candidates', config['source_candidates'],
                            '--seed', str(row['seed']), '--reuse-penalty', str(config['reuse_penalty']), '--usage-ledger', ledger, '--annotation-lookup', str(lookup)]
                    if config.get('source_orientation_overrides'):
                        bind.extend(['--orientation-overrides', config['source_orientation_overrides']])
                    prepared_requests = set()
                    alternative_roles = set()
                    failed_candidate_ranges = set()
                    row['source_preparation'] = []
                    for attempt in range(config['candidate_attempts']):
                        row['historical_failures'].extend(archive_failures(scene, attempt_id, ('binding_failure.json',)))
                        alternatives = ['--preparation-alternatives',str(attempt)]
                        for role in sorted(alternative_roles):
                            alternatives.extend(['--preparation-alternative-role',role])
                        proposal = run_command('propose_' + str(attempt), bind+['--phase','propose',*alternatives], scene, config, env)
                        row['stages'].append(proposal)
                        requests = scene/'source_preparation_manifest.json'
                        if not proposal['passed'] or not requests.is_file():
                            failure_path = scene/'binding_failure.json'
                            if (config.get('asset_activation_policy') == 'unified_v1'
                                    and proposal['exit_code'] == 1 and failure_path.is_file()
                                    and attempt+1 < config['candidate_attempts']):
                                failure = read_json(failure_path)
                                role = failure.get('semantic_key')
                                if role:
                                    alternative_roles.add(role)
                                    row['source_preparation'].append({'attempt':attempt,'status':'proposal_pool_exhausted',
                                        'semantic_key':role,'next_action':'expand_seeded_role_working_set',
                                        'failure_path':str(failure_path)})
                                    continue
                            raise RuntimeError('candidate_proposal_failed; see '+proposal['log'])
                        preparation = read_json(requests)
                        requested = preparation.get('entities',[])
                        probe_data = read_json(probe) if probe.is_file() else {}
                        from source_probe_contract import DependencyHashMemo
                        dependency_memo = DependencyHashMemo()
                        requirements = [entity for entity in requested if not selected_sources_measured([entity],probe_data,importer_identity,
                            dependency_memo=dependency_memo,blender_version=blender_version)]
                        summary = {'attempt':attempt,'requested_count':len(requested),'cache_hit_count':len(requested)-len(requirements),
                                   'pending_count':len(requirements),'alternative_budget':attempt,'alternative_roles':sorted(alternative_roles),
                                   'selected_sources_reused_by_proposal':preparation.get('selected_prepared_count',0),
                                   'cache_misses':[{'asset_id':entity['asset_id'],'role':entity.get('binding_semantic_key',entity.get('role')),
                                       **source_measurement_decision(entity,probe_data,importer_identity,dependency_memo=dependency_memo,blender_version=blender_version)} for entity in requirements],
                                   'manifest_path':str(requests)}
                        row['source_preparation'].append(summary)
                        if len(requirements) != len(requested):
                            atomic_json(requests,{**preparation,'entities':requirements,'preparation_filter':summary})
                        normal_ready = not requirements
                        support_requests = scene/'source_support_preparation_manifest.json'
                        contact_requirements = read_json(support_requests).get('entities',[]) if support_requests.is_file() else []
                        summary['support_pending_count'] = len(contact_requirements)
                        summary['support_cache_misses'] = [{'entity_id':entity['entity_id'],'asset_id':entity.get('asset_id'),
                            'reason':'support_geometry_or_parent_footprint_missing'} for entity in contact_requirements]
                        already_prepared = normal_ready and not contact_requirements
                        if not already_prepared:
                            request_identity = fingerprint([{
                                'source':entity.get('canonical_path'),'asset_sha256':entity.get('asset_sha256'),
                                'runtime':entity.get('runtime_path'),'runtime_sha256':entity.get('runtime_sha256'),
                                'transform':[round(float(value)/float(entity['uniform_scale']),10) if index in (0,1,2,4,5,6,8,9,10) else value for index,value in enumerate(entity['canonical_transform'])],
                                'front':entity.get('canonical_front_axis'),'units':entity.get('units'),'up':entity.get('up_axis')
                            } for entity in requirements+contact_requirements])
                            if request_identity in prepared_requests:
                                raise RuntimeError('candidate_preparation_made_no_progress')
                            prepared_requests.add(request_identity)
                            if not normal_ready:
                                command = [config['blender'], '--background', '--python-exit-code', '1', '--python', str(CODE / 'probe_selected_assets.py'),
                                           '--', '--manifest', str(requests), '--out', str(probe), '--helpers-dir', str(HELPERS)]
                                if config.get('asset_activation_policy') == 'unified_v1':
                                    command = [config['python'],str(CODE/'prepare_sources_resilient.py'),
                                               '--manifest',str(requests),'--out',str(probe),'--helpers-dir',str(HELPERS),
                                               '--blender',config['blender']]
                                prepared = run_command('prepare_sources_' + str(attempt), command, scene, config, env)
                                row['stages'].append(prepared)
                                if prepared['exit_code'] not in (0, 1) or not probe.is_file():
                                    raise RuntimeError('source_preparation_failed; see '+prepared['log'])
                            if contact_requirements:
                                command = [config['blender'],'--background','--python-exit-code','1','--python',str(CODE/'probe_support_contacts.py'),
                                           '--','--manifest',str(support_requests),'--out',str(contact_probe),'--helpers-dir',str(HELPERS),'--geometry-probe',str(probe)]
                                prepared = run_command('prepare_support_contacts_'+str(attempt),command,scene,config,env)
                                row['stages'].append(prepared)
                                if prepared['exit_code'] not in (0,1) or not contact_probe.is_file():
                                    raise RuntimeError('source_support_contact_preparation_failed; see '+prepared['log'])
                        final_args = ['--phase','final']
                        if config.get('asset_activation_policy') == 'unified_v1':
                            final_args += ['--preparation-alternatives',str(attempt)]
                        bound = run_command('bind_' + str(attempt), bind+final_args, scene, config, env)
                        row['stages'].append(bound)
                        if bound['passed']:
                            manifest = read_json(manifest_path)
                            binding_report = read_json(scene/'asset_binding_report.json')
                            prepared_valid = (binding_report.get('binding_phase') == 'final' and binding_report.get('final_binding_passed') is True
                                              and probe.is_file() and selected_sources_measured(manifest['entities'],read_json(probe),importer_identity)
                                              and selected_contacts_measured(manifest['entities'],contact_records(),**support_context))
                            if prepared_valid:
                                break
                            raise RuntimeError('final_binding_has_unprepared_sources')
                        diagnostic_path = scene/'binding_failure.json'
                        if diagnostic_path.is_file():
                            diagnostic = read_json(diagnostic_path)
                            row['binding_diagnostic'] = {key:diagnostic[key] for key in ('semantic_key','candidate_rejections','error','binding_phase') if key in diagnostic}
                            row['binding_diagnostic']['entity_id'] = diagnostic.get('entity',{}).get('entity_id')
                        role = row.get('binding_diagnostic',{}).get('semantic_key')
                        if role:
                            alternative_roles.add(role)
                        failed_range = fingerprint({'diagnostic':row.get('binding_diagnostic',{}),
                            'selected_sources':[{key:entity.get(key) for key in
                                ('entity_id','asset_id','runtime_sha256','source_geometry_probe_key')}
                                for entity in read_json(manifest_path)['entities']]})
                        if already_prepared and (not role or failed_range in failed_candidate_ranges):
                            raise RuntimeError('no_qualified_real_candidates; see '+str(diagnostic_path))
                        failed_candidate_ranges.add(failed_range)
                    if not prepared_valid:
                        raise RuntimeError('candidate_preparation_budget_exhausted')
                    bind_inputs['support_evidence'] = support_evidence_identity(manifest['entities'],contact_records())
                    stages.complete('bind', bind_inputs, bind_outputs)
                    stages.complete('prepare_sources', {'importer': importer_identity, 'manifest': memo.digest(manifest_path),
                                                       'support_code':support_code,'support_context':support_context,'support_evidence':bind_inputs['support_evidence']},
                                    [manifest_path], {'source_keys': [entity.get('source_geometry_probe_key') for entity in manifest['entities']]})
                manifest = read_json(manifest_path)
                if config.get('joint_request'):
                    from metric_layout_freeze import freeze
                    freeze(scene, manifest, config['joint_request'],blender=config['blender'])
                    if config.get('attribute_release'):
                        from metric_layout_freeze import export_consumed_attributes
                        row['attribute_consumption']=export_consumed_attributes(scene,config['attribute_release'])
                from bind_fixed_layout import validate_bound_semantics, validate_bound_functional_dimensions
                semantic = validate_bound_semantics(manifest['entities'])
                atomic_json(scene/'semantic_binding_audit.json', semantic)
                if not semantic['passed']:
                    raise RuntimeError('final_asset_semantic_category_gate_failed')
                functional = validate_bound_functional_dimensions(manifest['entities'])
                atomic_json(scene/'functional_dimension_audit.json', functional)
                if not functional['passed']:
                    raise RuntimeError('final_functional_dimension_gate_failed')
                row['historical_failures'].extend(archive_failures(scene, attempt_id, ('binding_failure.json',)))
                dependencies = {path: expected for entity in manifest['entities'] for path, expected in entity.get('source_dependency_sha256', {}).items()}
                current_dependencies = {path: memo.digest(path) for path in dependencies}
                if current_dependencies != dependencies:
                    raise RuntimeError('source_dependency_changed_after_preparation')
                from children_room_policy import material_room_plan
                material_plan=material_room_plan(manifest.get('floor_plan',{}),manifest.get('room_purposes',{}))
                material_path = scene/'structural_material_manifest.json'
                material_seed = row['seed'] if config['material_seed'] is None else config['material_seed']+index_number
                material_inputs = {'catalog':memo.digest(catalog),'seed':material_seed,'scene_id':scene_id,
                                   'selection_policy':config.get('asset_selection_policy','legacy_weighted'),
                                   'room_floors':[(room['room_id'],room.get('room_type')) for room in manifest.get('floor_plan',{}).get('rooms',[])],
                                   'room_wall_policy':material_plan,
                                   'reuse_penalty':config['material_reuse_penalty'],
                                   'wall_material_id':config['wall_material_id'],'door_family_id':config['door_family_id'],
                                   'selector_code':memo.hashes([CODE/'structural_material_selection.py',CODE/'asset_selection.py',CODE/'children_room_policy.py'])}
                material_started = time.monotonic()
                selected = frozen_material_selection(scene,material_inputs,stages,
                    lambda:select_structural_materials(catalog,scene_id,material_seed,read_counts(ledger),config['material_reuse_penalty'],
                        wall_material_id=config['wall_material_id'],door_family_id=config['door_family_id'],
                        floor_plan=material_plan if config.get('asset_selection_policy') == 'content_diverse_v1' else None,
                        policy=config.get('asset_selection_policy','legacy_weighted')))
                material_outputs = [material_path,scene/'material_selection_replay.json']
                if stages.reusable('select_structural_materials',material_inputs):
                    material_record = {'name':'select_structural_materials','status':'reused','passed':True,'elapsed_s':0}
                else:
                    atomic_json(material_path,selected)
                    material_record = {'name':'select_structural_materials','passed':True,'elapsed_s':round(time.monotonic()-material_started,3)}
                stages.complete('select_structural_materials',material_inputs,material_outputs)
                row['material_seed'] = material_seed
                row['stages'].append(material_record)
                selected = read_json(material_path)
                material_dependencies = {path:memo.digest(path) for path in selected['source_dependency_sha256']}
                if material_dependencies != selected['source_dependency_sha256']:
                    raise RuntimeError('structural_texture_changed_after_selection')
                assembly_inputs = {'baseline': baseline_identity, 'manifest': memo.digest(manifest_path), 'dependencies': current_dependencies,
                                   'assembly_timing_code':memo.digest(CODE/'assembly_timing.py'),
                                   'support_code':support_code,'support_context':support_context,'support_evidence':bind_inputs['support_evidence'],
                                   'importer': importer_identity, 'assembly_code': assembly_code_signature(CODE / 'blender_replace_render.py',RENDERER),
                                   'structural_material_manifest':memo.digest(material_path),'structural_material_dependencies':material_dependencies,
                                   'structural_application_code':memo.digest(CODE/'structural_material_application.py')}
                assembly_inputs['door_design']={'policy':env['RHG_DOOR_DESIGN_POLICY'],'code':memo.digest(CODE/'door_design.py')}
                assembly_inputs['door_kinematics']=memo.digest(CODE/'door_kinematics.py')
                assembly_inputs['door_leaf_fallback']={'policy':env['RHG_DOOR_LEAF_FALLBACK_POLICY'],'code':memo.digest(CODE/'door_leaf_fallback.py')}
                assembly_inputs['support_reconciliation_code']=memo.digest(CODE/'support_reconciliation.py')
                assembly_inputs['door_installation_dependencies']=memo.hashes([
                    CODE/'doorway_projection.py',CODE/'verify_door_sweep.py',
                    HELPERS/'shell_opening_geometry.py'])
                assembly_inputs['source_delivery']=memo.hashes([CODE/'scene_delivery.py',CODE/'presentation_windows.py',CODE/'publication_render.py',CODE/'presentation_wall_overlap.py'])
                if config.get('window_scenery'):
                    assembly_inputs['window_scenery']=memo.digest(config['window_scenery'])
                if env['RHG_STRUCTURAL_FINISH_POLICY']!='legacy':
                    assembly_inputs['structural_finish_correction']={'policy':env['RHG_STRUCTURAL_FINISH_POLICY'],
                        'code':memo.digest(CODE/'structural_finish_correction.py')}
                if config.get('joint_request'):
                    assembly_inputs['actual_support_reader']=memo.hashes([CODE/'surface_contact_readback.py',CODE/'layout_surface_feedback.py',CODE/'native_kitchen_contract.py'])
                    assembly_inputs['metric_layout']=memo.digest(scene/'metric_layout_spec.json')
                    assembly_inputs['metric_guard']=memo.digest(CODE/'metric_layout_freeze.py')
                prior_audit = read_json(scene / 'real_asset_import_audit.json') if (scene / 'real_asset_import_audit.json').is_file() else {}
                if config.get('asset_selection_policy') == 'content_diverse_v1':
                    assembly_inputs['shell_contract_code']=memo.hashes([HELPERS/'bed_head_window_contract.py',
                                                                      HELPERS/'shell_opening_geometry.py',
                                                                      HELPERS/'build_native_shell_blender_v16_1g.py'])
                assembly_inputs['external_resources'] = memo.hashes(prior_audit.get('external_resource_sha256',{}))
                assembly = [config['blender'], '--background', '--python-exit-code', '1', '--python', str(CODE / 'blender_replace_render.py'),
                            '--', '--baseline-scene', str(baseline), '--scene', str(scene), '--helpers-dir', str(HELPERS),
                            '--render-module', str(RENDERER), '--skip-render','--structural-materials',str(material_path)]
                if config.get('window_scenery'):
                    assembly += ['--window-scenery',str(config['window_scenery'])]
                if config.get('joint_request'):
                    assembly[2:2]=['--threads',str(config['threads'])]
                    assembly_inputs['threads']=config['threads']
                blend = scene / (scene_id + '.blend')
                reconciliation_outputs = [scene/'support_reconciliation.json',scene/'support_reconciliation_seal.json',
                                          scene/'support_reconciliation_input.json']
                if config.get('joint_request'):
                    reconciliation_outputs.append(scene/'assembly_numeric_source.json')
                assembled = run_stage('assemble', assembly, scene, assembly_inputs, [blend, scene / 'real_asset_import_audit.json',*reconciliation_outputs], stages)
                row['stages'].append(assembled)
                if (scene/'assembly_timing.json').is_file():
                    row['assembly_timing'] = read_json(scene/'assembly_timing.json')
                if not assembled['passed']:
                    row['support_diagnostic'] = read_json(scene/'real_asset_import_audit.json').get('support_diagnostic') if (scene/'real_asset_import_audit.json').is_file() else None
                    raise RuntimeError('assembly_failed')
                # Assembly adds measured geometry to the binding outputs. Receipts
                # must follow these final durable bytes to make resume equivalent.
                assembly_inputs['manifest'] = memo.digest(manifest_path)
                assembly_inputs['structural_material_manifest'] = memo.digest(material_path)
                assembly_inputs['external_resources'] = memo.hashes(read_json(scene / 'real_asset_import_audit.json').get('external_resource_sha256',{}))
                timing_outputs = [scene/'assembly_timing.json'] if (scene/'assembly_timing.json').is_file() else []
                stages.complete('assemble',assembly_inputs,[blend,scene / 'real_asset_import_audit.json',*bind_outputs,scene / 'blender_report.json',material_path,*timing_outputs,*reconciliation_outputs])
                stages.complete('select_structural_materials',material_inputs,material_outputs)
                stages.complete('bind',bind_inputs,bind_outputs)
                manifest = read_json(manifest_path)
                for filename in ('task_contract_v16.json','BenchmarkEpisode.v16.json'):
                    if (baseline/filename).is_file():
                        shutil.copy2(baseline/filename,scene/filename)
                if (baseline/'request_projection.json').is_file():
                    shutil.copy2(baseline/'request_projection.json',scene/'request_projection.json')
                    original_dir=scene/'original_template'
                    original_dir.mkdir(exist_ok=True)
                    for filename in ('task_contract_v16.json','BenchmarkEpisode.v16.json','SceneManifest.v16.json','composition_manifest.runtime.json'):
                        shutil.copy2(baseline/'original_template'/filename,original_dir/filename)
                if stop_after == 'assemble':
                    row['status'] = 'interrupted_after_assembly'
                    report['status'] = 'intentional_interruption'
                    report['exit_code'] = 75
                    report['elapsed_s'] = round(time.monotonic()-started,3)
                    atomic_json(report_path, report)
                    return 75
                verify_inputs = {'blend': memo.digest(blend), 'audit': memo.digest(scene / 'real_asset_import_audit.json'),
                                 'verifier': memo.digest(CODE / 'verify_saved_blend.py'), 'door_leaf_fallback':memo.digest(CODE/'door_leaf_fallback.py'), 'importer': importer_identity,
                                 'structural_material_manifest':memo.digest(material_path)}
                if config.get('asset_selection_policy') == 'content_diverse_v1':
                    verify_inputs['structural_contract_code']=memo.hashes([HELPERS/'shell_opening_geometry.py',
                                                                          CODE/'structural_material_application.py'])
                verify = [config['blender'], '--background', '--python-exit-code', '1', '--python', str(CODE / 'verify_saved_blend.py'), '--', '--scene', str(scene)]
                if config.get('joint_request'):
                    verify_inputs['metric_layout']=memo.digest(scene/'metric_layout_spec.json')
                    verify_inputs['support_reconciliation']=memo.hashes([*reconciliation_outputs,CODE/'support_reconciliation.py',CODE/'metric_layout_freeze.py'])
                verified = run_stage('verify_saved_scene', verify, scene, verify_inputs, [scene / 'saved_blend_verification.json'], stages)
                row['stages'].append(verified)
                if not verified['passed']:
                    raise RuntimeError('saved_scene_verification_failed')
                if config.get('joint_request'):
                    from metric_layout_freeze import verify_frozen
                    row['metric_layout_verification']=verify_frozen(scene,blender=config['blender'])
                    if not row['metric_layout_verification']['passed']:
                        raise RuntimeError('frozen_metric_layout_changed_during_assembly')
                    independent_inputs={'blend':memo.digest(blend),
                        'metric':memo.digest(scene/'metric_layout_spec.json'),
                        'saved_verification':memo.digest(scene/'saved_blend_verification.json'),
                        'code':memo.hashes([CODE/'verify_scene_geometry.py',CODE/'door_leaf_fallback.py',CODE/'surface_contact_readback.py',
                                           CODE/'native_kitchen_contract.py',CODE/'source_support.py',CODE/'asset_import.py',
                                           CODE/'support_reconciliation.py',CODE/'metric_layout_freeze.py'])}
                    independent_inputs['support_reconciliation']=memo.hashes(reconciliation_outputs+[scene/'metric_layout_verification.json'])
                    independent_inputs['functional_code']=memo.hashes([CODE/'functional_layout_readback.py',CODE/'functional_asset_policy.py'])
                    if (scene/'functional_layout_requirements.json').exists():
                        independent_inputs['functional_requirements']=memo.digest(scene/'functional_layout_requirements.json')
                    independent=run_stage('verify_independent_geometry',
                        [config['blender'],'--background','--threads',str(config['threads']),
                         '--python-exit-code','1','--python',str(CODE/'verify_scene_geometry.py'),
                         '--','--scene',str(scene)],scene,independent_inputs,
                        [scene/'independent_saved_geometry.json'],stages)
                    row['stages'].append(independent)
                    if not independent['passed'] or not read_json(scene/'independent_saved_geometry.json').get('passed'):
                        raise RuntimeError('independent_static_geometry_verification_failed')
                    row['independent_static_geometry_passed']=True
                if config.get('door_physics_policy')=='required':
                    door_inputs={'blend':memo.digest(blend),'manifest':memo.digest(manifest_path),
                        'code':memo.hashes([CODE/'export_door_physics.py',CODE/'verify_door_sweep.py',CODE/'door_joint_pose.py',CODE/'door_leaf_fallback.py',
                            REPO/'scripts/run_validate_house_doors.py',REPO/'scripts/isaac_validate_house_doors.py',REPO/'scripts/physics_app.py'])}
                    worker=config.get('door_physics_worker_config')
                    if worker:door_inputs['worker_config']=memo.digest(worker)
                    command=[sys.executable,str(REPO/'scripts/run_validate_house_doors.py'),
                        '--scene',str(scene),'--blender',config['blender'],'--gpu',str(config['gpu'])]
                    if worker:command+=['--worker-config',worker]
                    door_check=run_stage('verify_door_physics',command,scene,door_inputs,
                        [scene/'door_physics_verification.json'],stages)
                    row['stages'].append(door_check)
                    if not door_check['passed'] or not read_json(scene/'door_physics_verification.json').get('passed'):
                        raise RuntimeError('door_open_close_physics_failed')
                    row['door_physics_passed']=True
                from native_scene_contract import catalog_path, validate as validate_native
                native_catalog=catalog_path(config['library_root'],config.get('native_articulation_catalog')) if config.get('native_articulation_policy')=='reuse_native' else None
                if (config.get('native_articulation_policy')=='reuse_native' and
                        config.get('native_articulation_catalog_sha256') and
                        (not native_catalog or memo.digest(native_catalog)!=config['native_articulation_catalog_sha256'])):
                    raise ValueError('Frozen native articulation catalog changed')
                native_inputs={'blend':memo.digest(blend),'manifest':memo.digest(manifest_path),
                    'policy':config.get('native_articulation_policy','disabled'),
                    'catalog':memo.digest(native_catalog) if native_catalog else None,
                    'registry':memo.digest(Path(config['library_root'])/'registry/asset_index.sqlite3'),
                    'code':memo.hashes([CODE/'native_scene_contract.py',REPO/'packages/asset_registry/articulation.py',
                        REPO/'scripts/run_scene_native_articulations.py',REPO/'scripts/isaac_compile_native_scene.py',
                        REPO/'scripts/isaac_validate_native_articulations.py',REPO/'scripts/physics_app.py'])}
                command=[sys.executable,str(REPO/'scripts/run_scene_native_articulations.py'),'--scene',str(scene),
                    '--library-root',config['library_root'],'--policy',config.get('native_articulation_policy','disabled')]
                if native_catalog:command+=['--catalog',str(native_catalog)]
                if config.get('door_physics_worker_config'):command+=['--worker-config',config['door_physics_worker_config']]
                native=run_stage('reuse_native_articulations',command,scene,native_inputs,
                    [scene/'native_articulation_verification.json',scene/'native_articulation_policy.json'],stages)
                row['stages'].append(native)
                if not native['passed'] or not validate_native(scene)['passed']:
                    raise RuntimeError('native_articulation_scene_gate_failed')
                row['native_articulation_gate']=read_json(scene/'native_articulation_verification.json')
                if config.get('asset_activation_policy') == 'unified_v1':
                    from synchronize_task_bindings import synchronize
                    sync = synchronize(scene,config.get('task_binding_policy','strict'))
                    row['task_binding_passed'] = sync['passed']
                    row['task_binding_geometry_sync'] = {key:value for key,value in sync.items()
                                                        if key not in ('original_bindings','updated_bindings')}
                    row['stages'].append({'name':'sync_task_binding_geometry','passed':sync['passed'],
                                          'scope':sync.get('scope'),'warnings':sync.get('warnings',[])})
                generation = acceptance(scene, config, check_visual=False)
                row['generation_passed'] = generation['generation_passed']
                row['acceptance'] = generation
                if not row['generation_passed']:
                    atomic_json(scene/'acceptance_report.json', generation)
                    raise RuntimeError('generation_acceptance_failed: '+', '.join(generation['failures']))
                choices = manifest['entities']+read_json(material_path)['usage_choices']
                usage_identity = [{'asset_id':item['asset_id'],'source_content_identity':item.get('source_content_identity'),'role':item.get('binding_semantic_key',item.get('role')),
                                   'room_id':item.get('room_id',item.get('room'))} for item in choices]
                policy = config.get('asset_selection_policy','legacy_weighted')
                if row.get('task_binding_passed',True):
                    row['usage_committed'] = commit(ledger,fingerprint([str(output.resolve()),scene_id]),fingerprint(usage_identity),choices,
                                                    replace_scene=True,selection_policy=policy)
                    row['usage_status'] = 'committed' if row['usage_committed'] else 'already_committed'
                else:
                    row['usage_status'] = 'not_committed_task_binding_failed'
                generation['task_binding_passed'] = row.get('task_binding_passed')
                generation['robot_execution_status'] = 'not_run'
                generation.update(attempt_id=attempt_id, completed_at_unix_ns=time.time_ns())
                atomic_json(scene/'acceptance_report.json', generation)
                atomic_json(report_path, report)
                render_started = config['render_profile'] != 'none'
                render_inputs = {'blend': memo.digest(blend), 'verification': memo.digest(scene / 'saved_blend_verification.json'),
                                 'render_code': memo.hashes([CODE / 'render_saved_scene.py', RENDERER]),
                                 'settings': {key: config[key] for key in ('render_profile', 'width', 'height', 'samples', 'render_deadline_s', 'gpu')}}
                if config.get('render_quality') == 'publication':
                    render_inputs['publication']=memo.digest(CODE/'publication_render.py')
                    render_inputs['wall_overlap']=memo.digest(CODE/'presentation_wall_overlap.py')
                if config['render_profile']=='presentation':
                    render_inputs['presentation_cameras']=memo.digest(CODE/'presentation_views.py')
                if config.get('window_scenery'):
                    from presentation_windows import read_manifest
                    scenery=read_manifest(config['window_scenery'])
                    render_inputs['window_scenery']={'manifest':memo.digest(config['window_scenery']),
                        'images':memo.hashes([a['path'] for a in scenery['assets']]),
                        'code':memo.digest(CODE/'presentation_windows.py')}
                render_inputs['device']=config.get('render_device','GPU')
                render_inputs['gpu_backend']=config.get('gpu_backend')
                render_outputs = [scene / 'render_audit.json', scene / 'camera_manifest.json']
                if config['render_profile'] == 'overview':
                    render_outputs.extend(overview_output_paths(scene,scene_id))
                elif config['render_profile'] in {'diagnostic','presentation'} and (scene / 'camera_manifest.json').exists():
                    render_outputs.extend(Path(view['path']) for view in read_json(scene / 'camera_manifest.json').get('views', []))
                render = [config['blender'], '--background','--threads',str(config['threads']), '--python-exit-code', '1', '--python', str(CODE / 'render_saved_scene.py'), '--',
                          '--scene', str(scene), '--helpers-dir', str(HELPERS), '--render-module', str(RENDERER), '--profile', config['render_profile'],
                          '--width', str(config['width']), '--height', str(config['height']), '--samples', str(config['samples']),
                          '--render-deadline-s', str(config['render_deadline_s'])]
                render += ['--device',config.get('render_device','GPU')]
                if config.get('gpu_backend'):render+=['--gpu-backend',config['gpu_backend']]
                if config.get('window_scenery'):render+=['--window-scenery',config['window_scenery']]
                if config.get('render_quality') == 'publication':
                    render += ['--quality','publication']
                if config['render_profile'] == 'none':
                    rendered = {'name':'overview_render','status':'skipped','passed':True,'elapsed_s':0,
                                'reason':'render_not_requested'}
                else:
                    rendered = run_stage('overview_render', render, scene, render_inputs, render_outputs, stages, render=True)
                row['stages'].append(rendered)
                if rendered['passed'] and config['render_profile'] in {'diagnostic','presentation'}:
                    stages.complete('overview_render', render_inputs, render_outputs + [Path(view['path']) for view in read_json(scene / 'camera_manifest.json')['views']])
                row['acceptance'] = complete_visual_acceptance(scene, config, generation, rendered)
                row['acceptance'].update(attempt_id=attempt_id, completed_at_unix_ns=time.time_ns())
                atomic_json(scene / 'acceptance_report.json', row['acceptance'])
                row['passed'] = row['acceptance']['passed']
                row['scene_pipeline_passed'] = row['acceptance']['scene_pipeline_passed']
                row['status'] = ('generation_complete_semantic_review_pending' if config['render_profile'] == 'none'
                                 else 'evidence_ready_semantic_review_pending') if row['passed'] else 'generation_complete_image_failed'
                if not row['passed']:
                    row['failure'] = {'classification':'task_binding_failed' if row['scene_pipeline_passed'] else 'image_output_failed', 'failures':row['acceptance']['failures'],
                                      'attempt_id':attempt_id, 'completed_at_unix_ns':time.time_ns()}
                    atomic_json(scene/'failure_report.json', row['failure'])
            except Exception as error:
                row['status'] = 'generation_complete_output_failed' if row['generation_passed'] else 'failed'
                if row['generation_passed'] and render_started:
                    row['acceptance'] = complete_visual_acceptance(scene, config, generation, {'passed':False})
                    row['acceptance'].update(attempt_id=attempt_id, completed_at_unix_ns=time.time_ns())
                    row['status'] = 'generation_complete_image_failed'
                    atomic_json(scene/'acceptance_report.json', row['acceptance'])
                row['failure'] = {'classification': str(error), 'type': type(error).__name__,
                                  'attempt_id':attempt_id, 'completed_at_unix_ns':time.time_ns()}
                if row.get('binding_diagnostic'):
                    row['failure']['binding_diagnostic'] = row['binding_diagnostic']
                if row.get('support_diagnostic'):
                    row['failure'].update(classification='layout_pair_incompatible',support_diagnostic=row['support_diagnostic'],
                                          global_source_rejection=False,action=row['support_diagnostic']['action'])
                atomic_json(scene / 'failure_report.json', row['failure'])
            row['elapsed_s'] = round(time.monotonic() - scene_started, 3)
            if not row.get('scene_pipeline_passed',row['passed']):
                report['batch_stop'] = {'scene_id':scene_id,'reason':row.get('failure'),
                    'remaining_scene_ids':scene_ids[len(report['scenes']):]}
            atomic_json(report_path, report)
            if not row.get('scene_pipeline_passed',row['passed']):
                break
        if (len(report['scenes']) == config['scene_count']
                and all(row['generation_passed'] for row in report['scenes'])):
            package = output / 'scene_package'
            package_inputs = {'manifests': memo.hashes([output / scene_id / 'composition_manifest.runtime.json' for scene_id in scene_ids]),
                              'scene_payloads':memo.hashes([path for scene_id in scene_ids for path in (output/scene_id).iterdir() if path.is_file() and (path.suffix == '.blend' or path.name in ('SceneManifest.v16.json','task_contract_v16.json','BenchmarkEpisode.v16.json','geometry_audit.json','blender_report.json','structural_material_manifest.json','real_asset_import_audit.json','saved_blend_verification.json','semantic_binding_audit.json','functional_dimension_audit.json','functional_layout_requirements.json','functional_layout_readback.json','asset_binding_report.json','annotation_dimension_consumption_report.json','task_binding_sync_report.json','asset_catalog_coverage.json','generated_annotation_retrieval_report.json'))]),
                              'asset_library_contract':memo.digest(output/'asset_library_contract.json') if (output/'asset_library_contract.json').is_file() else None,
                              'code': memo.hashes([REPO / 'scripts/run_build_scene_package.py',* (REPO / 'scripts/internal/physics_isaac').glob('*.py'),REPO / 'configs/visual_pipeline_v17.json']), 'library': library_identity}
            package_command = [config['python'], str(REPO / 'scripts/run_build_scene_package.py'), '--source-root', str(output), '--out', str(package)]
            package_inputs['native_articulation_receipts']=memo.hashes([output/scene_id/name for scene_id in scene_ids
                for name in ('native_articulation_policy.json','native_articulation_verification.json') if (output/scene_id/name).is_file()])
            if config.get('joint_request'):
                package_inputs['joint_verification_payloads']=memo.hashes([
                    output/scene_id/name for scene_id in scene_ids for name in
                    ('metric_layout_spec.json','metric_freeze_receipt.json','metric_layout_verification.json',
                     'assembly_numeric_source.json','independent_saved_geometry.json','blueprint.svg',
                     'blueprint_support_heights.svg','blueprint_support_table.json','original_scene_request.json')])
                package_command.append('--copy-blend')
            packaged = run_stage('package', package_command, output, package_inputs, [package / 'scene_package_report.json'])
            report['stages'].append(packaged)
            if packaged['passed']:
                package_outputs = [path for path in package.rglob('*') if path.is_file()]
                store.complete('package',package_inputs,package_outputs)
                if packaged.get('status') != 'reused':
                    store.records.pop('validate_package',None)
                validated = run_stage('validate_package', [config['python'], str(REPO / 'scripts/run_validate_package.py'), '--root', str(package), '--report', str(output / 'package_validation.json')],
                                      output, {'package': memo.hashes(package_outputs), 'code': memo.hashes([REPO / 'scripts/run_validate_package.py',* (REPO / 'scripts/internal/physics_isaac').glob('*.py')])}, [output / 'package_validation.json'])
                report['stages'].append(validated)
        report['scene_pipeline_passed'] = bool(report['scenes']) and all(row.get('scene_pipeline_passed',row['passed']) for row in report['scenes']) and all(stage['passed'] for stage in report['stages'])
        report['task_binding_passed'] = bool(report['scenes']) and all(row.get('task_binding_passed',False) for row in report['scenes'])
        report['passed'] = report['scene_pipeline_passed'] and report['task_binding_passed']
        for row in report['scenes']:
            if row.get('task_binding_passed') is False:
                row.setdefault('scene_pipeline_passed',row['passed'])
                row['passed'] = False
                row['status'] = 'scene_complete_task_binding_failed'
                row['failure'] = {'classification':'task_entity_asset_anchor_inconsistent',
                                  'report':'task_binding_sync_report.json','physical_execution':'not_run'}
                atomic_json(output/row['scene_id']/'failure_report.json',row['failure'])
    except Exception as error:
        report['failure'] = {'classification': str(error), 'type': type(error).__name__}
    report['generation_passed'] = bool(report['scenes']) and len(report['scenes']) == config['scene_count'] and all(row['generation_passed'] for row in report['scenes'])
    if config['render_profile'] == 'none':
        report['image_status'] = 'skipped'
    elif report['scenes'] and all(row.get('acceptance',{}).get('image_status') == 'passed' for row in report['scenes']):
        report.update(image_status='passed', visual_review_status='evidence_ready')
    else:
        report['image_status'] = 'failed' if any(row.get('acceptance',{}).get('image_status') == 'failed' for row in report['scenes']) else 'pending'
    report['elapsed_s'] = round(time.monotonic() - started, 3)
    report['hash_cache'] = {'hits': memo.hits, 'misses': memo.misses}
    report['status'] = (('generation_complete_semantic_review_pending' if config['render_profile'] == 'none'
                         else 'evidence_ready_semantic_review_pending') if report['passed'] else
                        'generation_complete_output_failed' if report['generation_passed'] else 'incomplete')
    if report.get('scene_pipeline_passed') and report.get('task_binding_passed') is False:
        report['status'] = 'scene_complete_task_binding_failed'
    report['exit_code'] = 0 if report['passed'] else 1
    atomic_json(report_path, report)
    return 0 if report['passed'] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=REPO / 'configs/stable_real_assets.example.json')
    for key in DEFAULTS:
        if key in ('python', 'baseline_root', 'annotation_sha256', 'threads', 'candidate_attempts'):
            continue
        kind = int if isinstance(DEFAULTS[key], int) or key in ('seed','rplan_index','material_seed') else float if isinstance(DEFAULTS[key], float) else str
        parser.add_argument('--' + key.replace('_', '-'), type=kind, default=None)
    parser.add_argument('--baseline-root', type=str)
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--no-window-scenery', action='store_true', help='Disable photographic window backgrounds for this run.')
    parser.add_argument('--stop-after', choices=('assemble',))
    parser.add_argument('--fast', action='store_true', help='Compatibility flag; stable defaults are already the overview profile.')
    parser.add_argument('--no-astra-cache', action='store_true', help='Compatibility flag; external visual scoring is disabled by default.')
    args = parser.parse_args(argv)
    overrides = {key: getattr(args, key) for key in DEFAULTS
                 if getattr(args, key, None) is not None}
    if args.no_window_scenery:
        if args.window_scenery is not None:parser.error('Choose --window-scenery or --no-window-scenery')
        overrides['window_scenery']=None
    config = load_configuration(args.config, REPO, overrides=overrides)
    for key in ('out_root', 'jobs_root', 'cache_root', 'baseline_root', 'library_root', 'annotation_snapshot', 'annotation_index', 'rplan_seeds', 'source_candidates', 'source_orientation_overrides', 'usage_ledger'):
        if config.get(key):
            value = Path(config[key]).expanduser()
            config[key] = str((REPO / value if not value.is_absolute() else value).resolve())
    config = validate_configuration(config,REPO)
    configured_fields=set(json.loads(Path(args.config).read_text())) if args.config else set()
    if config.get('render_quality') == 'publication':
        for key,value in (('width',1920),('height',1280),('samples',256),('render_deadline_s',1800)):
            if getattr(args,key,None) is None and key not in configured_fields:
                config[key]=max(value,config[key]) if key=='render_deadline_s' else value
    production_door_width(os.environ)
    if args.preflight:
        report = preflight(config)
        print(json.dumps(report, indent=2))
        return 0 if report['passed'] else 2
    from job_identity import resolve_job
    from runtime_configuration import validate_generation_request
    if not args.resume:
        try:validate_generation_request(config)
        except ValueError as error:parser.error(str(error))
    explicit = {key for key in DEFAULTS if getattr(args,key,None) is not None}
    if args.no_window_scenery:explicit.add('window_scenery')
    config,identity = resolve_job(config,resume=args.resume,explicit_keys=explicit)
    try:validate_generation_request(config)
    except ValueError as error:parser.error(str(error))
    if args.resume and args.render_quality == 'publication':
        for key,value in (('width',1920),('height',1280),('samples',256),('render_deadline_s',1800)):
            if getattr(args,key,None) is None and key not in configured_fields:
                config[key]=max(value,config[key]) if key=='render_deadline_s' else value
    print(json.dumps({'event':'job_resolved','job_identity':identity['selection_identity']}),flush=True)
    return execute(config, resume=args.resume, stop_after=args.stop_after)
