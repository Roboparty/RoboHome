"""Prepare, execute, and audit a task scene against a newly generated shell.

Preparation and generation are distinct explicit commands. The robot task is
saved as a sidecar; the v25 native scene generator does not execute that task.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from engine.scene_spec import parse_text_scene, compile_native_inputs
from task_scene_setup import configure_scene, native_request, preferred_task_anchors, task_workspace
from engine.source.scripts.internal.scene_generation.real_assets.stage_checkpoint import (
    SUBPROCESS_TIMEOUT_DEFAULTS, subprocess_timeout)


ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / 'engine'


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def final_execution_exit_code(case, output, returncode, *, execution_error=None,
                              execution_started=True, prior_ledger_stat=None):
    """Finalize acceptance and the case summary after recovery has stopped.

    Native statuses and attempt exit codes remain evidence for recovery; this
    policy must never be applied to run_attempt or to a retry decision.
    """
    case, output = Path(case).resolve(), Path(output).resolve()
    strict = os.environ.get('RHG_STRICT_WHOLEHOUSE_AUDIT') == '1'
    summary = dict(final_output=str(output), attempt_count=0, exit_code=returncode,
        exit_policy='strict_wholehouse_audit' if strict else 'failed',
        status=None, geometry_passed=None, output_contract_passed=None,
        inputs_unchanged=None, audit_warnings=[])
    if execution_error is not None:
        summary.update(error_type=type(execution_error).__name__, error=str(execution_error))

    def detail(item):
        if isinstance(item, dict):
            return {key: item[key] for key in ('code', 'location') if key in item}
        return dict(code=str(item))

    try:
        if not execution_started:
            return returncode
        ledger_path = case/'layout_recovery_execution.json'
        # Recovery atomically replaces its ledger. After an exception, an
        # unchanged ledger belongs to the previous invocation, even at this path.
        ledger_current = ledger_path.is_file() and ledger_path.stat() != prior_ledger_stat
        ledger = json.loads(ledger_path.read_text()) if ledger_current else {}
        attempts = ledger.get('attempts', [])
        # A fresh --output can share a case with a previous execution. Its old
        # ledger is not evidence for an invocation that failed before saving one.
        if attempts and Path(attempts[0].get('output', '')).resolve() != output:
            ledger, attempts = {}, []
        summary['attempt_count'] = len(attempts)
        final_output = Path(ledger.get('final_output', output)).resolve()
        if case not in final_output.parents:
            return returncode
        summary['final_output'] = str(final_output)
        result_path = final_output/'result.json'
        result = json.loads(result_path.read_text())
        if not attempts and not ledger:
            summary['attempt_count'] = 1
        summary.update({key: result.get(key) for key in (
            'status', 'geometry_passed', 'output_contract_passed', 'inputs_unchanged')})
        audits_path = final_output/'wholehouse_audits.json'
        audits = json.loads(audits_path.read_text()) if audits_path.is_file() else {}
        warnings = []
        for name, audit in audits.items():
            issues = audit.get('issues', []) + audit.get('errors', [])
            unknowns = audit.get('unknowns', []) + audit.get('pending', [])
            if audit.get('passed') is not True or issues or unknowns:
                warnings.append(dict(audit=name, issues=[detail(item) for item in issues],
                                     unknowns=[detail(item) for item in unknowns]))
        if not warnings and result.get('status') == 'wholehouse_audit_failed':
            warnings.append(dict(audit='wholehouse', issues=[dict(code=result['status'])], unknowns=[]))
        summary['audit_warnings'] = warnings
        if (strict or execution_error is not None or returncode not in (0, 1)
                or (attempts and attempts[-1].get('exit_code') not in (0, 1))):
            return returncode
        if not all(result.get(field) is True for field in (
                'geometry_passed', 'output_contract_passed', 'inputs_unchanged')):
            return returncode
        native_success = ('generation_completed_geometry_verified',
                          'generation_completed_pending_native_validation',
                          'generation_completed_pending_measured_review')
        accepted_statuses = native_success + (
            'wholehouse_audit_failed', 'generation_completed_pending_wholehouse_evidence',
            'wholehouse_evidence_verified_pending_native_physics')
        # An audit exception can retain all three flags from native generation.
        # It is still an execution failure, rather than an audit finding.
        if (result.get('error_type') or result.get('error')
                or result.get('status') not in accepted_statuses
                or result.get('native_status', native_success[0]) not in native_success):
            return returncode
        result.update(exit_policy='geometry_verified_audit_as_warning', audit_warnings=warnings)
        save(result_path, result)
        if warnings:
            summaries = []
            for warning in warnings:
                findings = []
                for item in warning['issues'] + warning['unknowns']:
                    finding = str(item.get('code', 'not_passed'))
                    if 'location' in item:
                        finding += ' @ ' + str(item['location'])
                    findings.append(finding)
                summaries.append(warning['audit'] + ': ' + ' '.join(findings or ['not_passed']))
            print('WARNING: wholehouse audit not passed (' +
                  ' '.join('; '.join(summaries).split()) + ')', file=sys.stderr)
        summary.update(exit_code=0, exit_policy='geometry_verified_audit_as_warning')
        return 0
    except (OSError, ValueError, TypeError, AttributeError):
        return returncode
    finally:
        save(case/'execution_summary.json', summary)


def configure_stability_runtime(runtime, environment=None):
    # Persist explicit batch policy before native children clear inherited RHG_*.
    env = os.environ if environment is None else environment
    value = env.get('RHG_DOOR_LEAF_FALLBACK_POLICY', runtime.get('door_leaf_fallback_policy', 'strict'))
    if value not in {'strict', 'open_internal_v1'}:
        raise ValueError('Unknown door leaf fallback policy')
    runtime['door_leaf_fallback_policy'] = value
    from layout_recovery import recovery_limits
    if 'RHG_RECOVERY_SEARCH_BUDGET_POLICY' in env or 'RHG_RECOVERY_MAX_ATTEMPTS' in env:
        configured = runtime.get('layout_recovery_budget', {})
        if not isinstance(configured, dict):
            raise ValueError('layout_recovery_budget_must_be_object')
        configured = dict(configured)
        if 'RHG_RECOVERY_SEARCH_BUDGET_POLICY' in env:
            configured['search_policy'] = env['RHG_RECOVERY_SEARCH_BUDGET_POLICY']
        if 'RHG_RECOVERY_MAX_ATTEMPTS' in env:
            raw_attempts = env['RHG_RECOVERY_MAX_ATTEMPTS']
            if not isinstance(raw_attempts, str) or not raw_attempts.isdecimal():
                raise ValueError('invalid_layout_recovery_max_attempts')
            configured['max_attempts'] = int(raw_attempts)
        runtime['layout_recovery_budget'] = configured
    limits = recovery_limits(runtime)
    runtime['layout_recovery_budget'] = {k:limits[k] for k in ('max_attempts','max_elapsed_s','search_policy') if k in limits}
    return runtime


def configure_window_scenery(runtime, residential_profile=None, environment=None):
    """Persist the bundled window scenery before native children clear RHG_*.

    Residential profiles retain their own manifest policy. The open-source
    default applies only to profile-free generation, with an explicit zero
    switch recorded as ``None`` in the runtime artifact.
    """
    if residential_profile:
        return runtime
    env = os.environ if environment is None else environment
    if env.get('RHG_WINDOW_SCENERY') == '0':
        runtime['window_scenery'] = None
    elif not runtime.get('window_scenery'):
        runtime['window_scenery'] = str((ROOT / 'window_scenery.json').resolve())
    return runtime


def geometry_validation_settings(runtime, environment=None):
    """Persist the batch threshold before native children clear inherited RHG_*."""
    from engine.geometry_validation import settings
    env = os.environ if environment is None else environment
    options = dict(enabled=True, blender=runtime['blender'],
                   timeout_s=subprocess_timeout('RHG_GEOMETRY_VALIDATION_TIMEOUT_S', env))
    if 'RHG_PENETRATION_TOLERANCE_M' in env:
        options['penetration_tolerance_m'] = float(env['RHG_PENETRATION_TOLERANCE_M'])
    settings({'geometry_validation': options})
    return options


def scene_timeout_budgets(runtime, geometry_timeout_s):
    """Keep enclosing supervisors large enough for the declared child budgets."""
    from engine.real_test.run_server_house import native_stage_timeouts
    generation = max(18000, sum(native_stage_timeouts(runtime)) + 600)
    repair = max(21600, 2 * (generation + 3 * geometry_timeout_s) + 600)
    return generation, repair


def interior_render_settings(runtime, gpu):
    return dict(command=['/usr/bin/env', 'CUDA_VISIBLE_DEVICES=' + gpu,
        'RHG_REVIEW_PYTHON=' + runtime['python'],
        'RHG_REVIEW_SITE=' + str(ENGINE / 'inputs/native_site'),
        runtime['blender'], '--background', '--threads', '4', '--python-exit-code', '1',
        '--python', str(ROOT / 'render_task_scene.py'), '--',
        '--scene', '{scene}', '--output', '{evidence_dir}', '--device', 'GPU',
        '--gpu-backend', 'CUDA', '--width', '1280', '--height', '720',
        '--samples', '32', '--denoise', '--time-budget-s', '900'],
        timeout_s=1000, evidence_output='wholehouse_visibility_evidence.json')


def configure_material_runtime(runtime, sdk_root=None, sdk_python=None, *, material_artifact_index=None):
    """Keep controller and native child material configuration consistent.

    Native source/material probes still verify SDK identity and preparation
    scope. File presence here is only an early configuration check. Explicit
    options override runtime values, which override the controller environment.
    """
    material_artifact_index=(material_artifact_index or runtime.get('material_artifact_index')
                             or os.environ.get('RHG_PREPARED_MATERIAL_INDEX'))
    if material_artifact_index:
        material_artifact_index=Path(material_artifact_index).absolute()
        if not material_artifact_index.is_file():
            raise FileNotFoundError('Prepared material artifact index missing: '+str(material_artifact_index))
        runtime['material_artifact_index']=str(material_artifact_index)
        os.environ['RHG_PREPARED_MATERIAL_INDEX']=str(material_artifact_index)
    sdk_root=sdk_root or runtime.get('mdl_sdk_root') or os.environ.get('RHG_MDL_SDK_ROOT')
    sdk_python=sdk_python or runtime.get('mdl_sdk_python') or os.environ.get('RHG_MDL_SDK_PYTHON')
    if bool(sdk_root)!=bool(sdk_python):
        raise ValueError('MDL SDK root and Python must be paired')
    if not sdk_root:
        return
    sdk_root=Path(sdk_root).absolute();sdk_python=Path(sdk_python).absolute()
    if not (sdk_root/'lib/libmdl_sdk.so').is_file() or not sdk_python.is_file():
        raise FileNotFoundError('MDL SDK library or configured worker Python missing')
    runtime.update(mdl_sdk_root=str(sdk_root),mdl_sdk_python=str(sdk_python))
    os.environ.update(RHG_MDL_SDK_ROOT=str(sdk_root),RHG_MDL_SDK_PYTHON=str(sdk_python))


def default_scene_description(plan):
    bedrooms = sum('bedroom' in room['room_type'] for room in plan['rooms'])
    labels = {'living_room': '客厅', 'dining_room': '餐厅', 'kitchen': '厨房',
              'bathroom': '卫生间', 'balcony': '阳台', 'study': '书房'}
    rooms = list(dict.fromkeys(labels[room['room_type']] for room in plan['rooms']
                              if room['room_type'] in labels))
    return '生成完整住宅场景，' + str(bedrooms) + '室，包含' + '、'.join(rooms) + '。'


def prepare(case, rootfs, *, defer_kitchen_sink=False, defer_unqualified_sinks=False,
            defer_unqualified_installations=False, defer_utility_storage=False, asset_plan=None,
            render_gpu=None, seed=2026102901, retrieval_index=None,
            retrieval_rounds=None, preparation_budget=None, prepared_cache=None,
            attribute_release=None, prompt_file=None, appearance_index=None,
            mdl_sdk_root=None, mdl_sdk_python=None, material_artifact_index=None,
            runtime_template=None, prepared_asset_pool=None,
            supplemental_prepared_pool=None, collision_frame_mappings=None, artifact_cache_root=None,
            style_policy=None, residential_profile=None):
    from generation_dependencies import validate_generation_dependencies
    dependencies=validate_generation_dependencies(ENGINE)
    import yaml
    sys.path.insert(0, str(ENGINE))
    from prepare_task_runtime import prepare_runtime, bind_domains
    from real_test.run_three_houses import case_environment, fingerprint
    helpers = ENGINE / 'source/scripts/internal/scene_generation/real_assets'
    sys.path.insert(0, str(helpers))
    from requested_shell import project

    case = Path(case).resolve()
    scene = case / 'layout/fullhome_asset_v16_000'
    if not (scene / 'fullhome_asset_v16_000.blend').is_file():
        raise FileNotFoundError('Build a NEW native RPLAN shell first')
    if (case / 'chain_config.json').exists():
        raise FileExistsError('Refusing to replace prepared configuration')
    save(case / 'generation_dependency_preflight.json',dependencies)
    saved_input_path = case / 'scene_input.json'
    saved_input = json.loads(saved_input_path.read_text()) if saved_input_path.is_file() else {}
    shell = json.loads((scene / 'composition_manifest.runtime.json').read_text())
    # prepare_runtime preserves this template field; the generated chain points
    # at that runtime without overriding it. Native load_configuration supplies
    # DEFAULTS when the field is absent (not stable_pipeline's legacy fallback).
    # Read only the template here, before pool qualification or asset selection.
    from runtime_configuration import DEFAULTS
    from floorplan_exclusions import exclusion
    template_path = runtime_template or os.environ.get('RHG_RUNTIME_TEMPLATE')
    template = (json.loads(Path(template_path).expanduser().resolve().read_text(encoding='utf-8'))
                if template_path else {})
    if not isinstance(template, dict):
        raise ValueError('Runtime template must be a JSON object')
    if template.get('door_installation_policy', DEFAULTS['door_installation_policy']) != 'legacy':
        rejected = exclusion(shell['floor_plan'])
        if rejected:
            save(case / 'floorplan_rejection.json',
                 dict(rejected, passed=False, source_preserved=True, stage='prepare_precheck'))
            raise ValueError('floorplan_excluded: ' + rejected['source_id'] + ': ' + rejected['reason'])
    raw = (Path(prompt_file).read_text(encoding='utf-8') if prompt_file else
           str(saved_input.get('description') or
               default_scene_description(shell['floor_plan'])))
    from scene_input import parse_text_requirements, plan_matches_requirements
    requested = parse_text_requirements(raw)
    if not plan_matches_requirements(shell['floor_plan'], requested):
        raise ValueError(
            'The task description requires rooms absent from the already-built shell. '
            'Re-run build-shell with the same --description or --prompt-file.'
        )
    from furnishing_adapter import shell_room_inventory
    # Explicit constraints were checked above. Bind the unchanged prompt to
    # selected physical rooms before creating any room-local furniture/tasks.
    spec = parse_text_scene(raw, seed=seed, room_inventory=shell_room_inventory(shell))
    profile_path = ENGINE / 'source/configs/robots/task_constraints_v1.yaml'
    profile_sha = hashlib.sha256(profile_path.read_bytes()).hexdigest()
    profile = yaml.safe_load(profile_path.read_text())['robots']['g1']
    spec = configure_scene(spec, profile, profile_sha)
    from furnishing_adapter import align_to_shell, restore_furnishing_fields
    spec = align_to_shell(spec, shell)
    from full_furnishing import enrich_furnishing
    from residential_profile import load_profile
    profile = load_profile(residential_profile) if residential_profile else None
    spec = enrich_furnishing(spec, residential_profile=residential_profile)
    if profile:
        retrieval_rounds = profile['operational_defaults']['retrieval_rounds'] if retrieval_rounds is None else retrieval_rounds
        preparation_budget = profile['operational_defaults']['preparation_budget'] if preparation_budget is None else preparation_budget
        style_policy = 'soft' if style_policy is None else style_policy
    from appearance_requirements import apply_appearance_requirements
    spec = apply_appearance_requirements(spec, raw)
    save(case / 'appearance_input.json',spec.get('constraints',{}).get('appearance_parse',{}))
    if spec.get('constraints',{}).get('appearance_parse',{}).get('unresolved'):
        raise ValueError('Unresolved explicit appearance requirements; see appearance_input.json')
    deferred = []
    if defer_unqualified_installations or defer_utility_storage:
        from furnishing_adapter import defer_unverified_installations
        if defer_utility_storage and not defer_unqualified_installations:
            raise ValueError('Utility storage deferral requires explicit installation deferral mode')
        spec, deferred = defer_unverified_installations(spec, defer_utility_storage=defer_utility_storage)
    if defer_kitchen_sink or defer_unqualified_sinks:
        # User-authorized handling of incomplete installation assets. Preserve
        # the unmet requirement and never call this a complete-home acceptance.
        for entity in spec['entities']:
            if entity['category'] == 'sink' and (defer_unqualified_sinks or entity['room_id'] == 'kitchen'):
                deferred.append(dict(entity=entity,
                    reason='tested_sink_or_required_installation_parent_has_no_qualified_source_collision_geometry',
                    status='deferred_asset_installation_requirement'))
        spec['entities'] = [e for e in spec['entities'] if e['entity_id'] not in
                            {row['entity']['entity_id'] for row in deferred}]
        spec['constraints']['deferred_requirements'] = deferred
        spec['constraints']['complete_home_accepted'] = False
    compiled = compile_native_inputs(spec)
    request = compiled['request']
    if style_policy is not None:
        from style_policy import policy as validate_style_policy
        validate_style_policy({'style_policy':style_policy})
        request['style_policy']=style_policy
    request['source_prompt'] = raw.strip()
    request = native_request(request)
    if profile and 'group_layout' in profile:
        request.setdefault('search',{}).setdefault('residential_soft_layout',copy.deepcopy(profile['group_layout']))
    request = preferred_task_anchors(request, shell['floor_plan'])
    request = restore_furnishing_fields(request, spec)
    from full_furnishing_layout import furnished_anchors
    runtime = prepare_runtime(
        ENGINE, case, Path(rootfs), runtime_template=runtime_template,
        prepared_asset_pool=prepared_asset_pool,
        supplemental_prepared_pool=supplemental_prepared_pool,
        collision_frame_mappings=collision_frame_mappings)
    configure_stability_runtime(runtime)
    configure_window_scenery(runtime, residential_profile=residential_profile)
    # Pin performance settings across native entrypoints that clear RHG_*.
    timeout_overrides = {name: str(subprocess_timeout(name))
        for name in SUBPROCESS_TIMEOUT_DEFAULTS if name in os.environ}
    if timeout_overrides:
        prep = json.loads((case/'runtime-prep.json').read_text())
        prep.setdefault('environment', {}).update(timeout_overrides)
        save(case/'runtime-prep.json', prep)
    if profile:
        from residential_profile import apply_policy
        receipt = apply_policy(request, runtime, profile)
    request = furnished_anchors(request, shell['floor_plan'])
    configure_material_runtime(runtime,mdl_sdk_root,mdl_sdk_python,
                               material_artifact_index=material_artifact_index)
    from artifact_runtime import configure_artifact_reuse
    configure_artifact_reuse(runtime, artifact_cache_root)
    from living_seating_zone import declare_seating_zone
    request = declare_seating_zone(request, spec)
    if asset_plan is not None:
        from furnishing_adapter import apply_asset_plan
        plan = json.loads(Path(asset_plan).read_text())
        request = apply_asset_plan(request, plan)
        save(case / 'asset_plan.json', dict(assets=plan, path=str(asset_plan),
            sha256=hashlib.sha256(Path(asset_plan).read_bytes()).hexdigest()))
    request['floor_plan_sha256'] = fingerprint(shell['floor_plan'])
    if runtime.get('mdl_sdk_root'):
        prep=json.loads((case/'runtime-prep.json').read_text())
        prep['environment'].update(RHG_MDL_SDK_ROOT=runtime['mdl_sdk_root'],
            RHG_MDL_SDK_PYTHON=runtime['mdl_sdk_python'])
        save(case/'runtime-prep.json',prep)
    # External safety cap; the default request has a cooperative 1800 s total
    # search budget so incomplete search can be reported before this stage exits.
    # Wall-clock cutoffs are load-sensitive and do not prove infeasibility.
    runtime.update(seed=spec['seed'], material_seed=spec['seed'], stage_timeout_s=3600,
                   generation_case_root=str(case))
    if retrieval_index is not None:
        runtime['retrieval_index'] = str(Path(retrieval_index).resolve())
    if prepared_cache is not None:
        runtime['supplemental_prepared_pool'] = str(Path(prepared_cache).resolve())
    if attribute_release is not None:
        runtime['attribute_release'] = str(Path(attribute_release).resolve())
    from style_sources import resolve_appearance_index
    runtime['appearance_index']=resolve_appearance_index(runtime,appearance_index)
    # Observers must see the actual configured runtime while selection runs,
    # rather than the earlier bootstrap cache and empty material declarations.
    save(case / 'runtime.json', runtime)
    # Full SQLite is consulted before any prepared-cache domain is generated.
    # Each batch is rebound from source_request.json, preserving real user pins.
    from dynamic_selection import prepare_dynamic_domains
    # Bind budget provenance only after every authored request transformation
    # (seating zones, asset pins and floor-plan identity) is complete.
    # Dynamic selection copies this exact request to source_request.json.
    from recovery_search_budget import configure as configure_recovery_search_budget
    search_budget_receipt = configure_recovery_search_budget(request, runtime)
    if profile:
        receipt.update(effective_search=__import__('copy').deepcopy(request.get('search', {})),
                       effective_recovery=__import__('copy').deepcopy(runtime.get('layout_recovery_budget', {})),
                       retrieval_rounds=retrieval_rounds, preparation_budget=preparation_budget,
                       selected_style=runtime.get('style', spec.get('style')))
        save(case / 'residential_profile.json', receipt)
    if search_budget_receipt is not None:
        save(case/'recovery_search_budget.json', search_budget_receipt)
    runtime, request, candidates_audit = prepare_dynamic_domains(
        runtime, request, spec, case, seed=seed,
        max_rounds=retrieval_rounds, max_new_assets=preparation_budget)
    save(case / 'candidate_domains.json', candidates_audit)
    save(case / 'runtime.json', runtime)
    if not candidates_audit['passed']:
        raise ValueError('Dynamic selection unfinished: ' + candidates_audit['status'] +
                         '; see dynamic_selection.json (no unsuitable-cache fallback)')
    from furnishing_fulfillment import effective_scene_spec
    save(case / 'desired_scene_spec.json', spec)
    if candidates_audit.get('fulfillment'):
        spec=effective_scene_spec(spec,request,candidates_audit['fulfillment'])
    from task_asset_selection import prepared_catalog
    from selection_pipeline import optimize_selection
    catalog, _ = prepared_catalog(runtime)
    request, selection_audits = optimize_selection(request, spec, catalog,
        index_path=Path(runtime.get('retrieval_index') or runtime['annotation_index']), seed=seed)
    for name, evidence in selection_audits.items():
        save(case / ('asset_' + name + '_audit.json'), evidence)
    if selection_audits['retrieval'].get('errors'):
        raise ValueError('Full-index discovery failed; see asset_retrieval_audit.json')
    # Freeze task intentions separately from the native scene-generation episode.
    save(case / 'approved_scene_spec.json', spec)
    save(case / 'deferred_requirements.json', dict(requirements=deferred,
         complete_home_accepted=False, reason='requires_final_full_inventory_and_geometry_acceptance'))
    save(case / 'robot_task_intent.json', dict(
        schema='rhg.robot-task-intent.v1', source_prompt=raw.strip(),
        tasks=spec['tasks'], constraints=spec['constraints'],
        scene_generation_task_kind='scene_generation', robot_execution='not_run',
        start_pose=dict(room_id='living', position_xy_m=[1.,1.], yaw_deg=0.,
                        status='declared_requires_saved_geometry_verification'),
        qualification=dict(navigation=False, ik=False, grasp=False, lift=False)))
    save(case / 'request.json', request)
    # Use exactly the same native projection for before/after invariants.
    from furnishing_adapter import declare_shell_relations
    declared = case / 'declared_layout' / scene.name
    runtime = declare_shell_relations(scene, declared, request, runtime)
    projected = project(declared, case / 'projected_layout' / scene.name, case / 'request.json')
    runtime['joint_request'] = str(case / 'request.json')
    save(case / 'runtime.json', runtime)
    geometry_options = geometry_validation_settings(runtime)
    generation_timeout, repair_timeout = scene_timeout_budgets(runtime, geometry_options['timeout_s'])
    config = dict(schema='rhg.frontier-chain-config.v1',
        manifest=str(projected / 'composition_manifest.runtime.json'),
        request=str(case / 'request.json'), max_attempts=2,
        generation=dict(runtime_template=str(case / 'runtime.json'),
            command=[sys.executable, '-B', str(ENGINE / 'real_test/run_three_houses.py'),
                'native', '--source', '{source_root}', '--runtime', '{runtime}',
                '--request', '{request}', '--output', '{attempt_dir}/generated',
                '--isolation', str(case)],
            manifest_output='generated/fullhome_asset_v16_000/composition_manifest.runtime.json',
            # Safety cap only: layout search is node-budgeted; a 2400 s wall clock killed
            # valid but slow binds under host load.
            timeout_s=generation_timeout),
        geometry_validation=geometry_options,
        collision_frame_mappings=json.loads((case / 'runtime-prep.json').read_text())[
            'environment']['RHG_COLLISION_FRAME_MAPPINGS'],
        # Safety cap only (must exceed the generation timeout above); a 3600 s total made a
        # slow-but-valid first generation fail with total_timeout.
        repair_execution=dict(enabled=True, max_attempts=2, total_timeout_s=repair_timeout),
        wholehouse=dict(width=1280, height=720,
            functional_policy=dict(functional_layout_policy='source_attributes_v1',
                reservations=task_workspace() if any(
                    task.get('kind') == 'lift' and
                    task.get('subject_entity_id') == 'cup'
                    for task in spec.get('tasks', [])) else [])))
    if render_gpu is not None:
        config['wholehouse']['render'] = interior_render_settings(runtime, render_gpu)
    save(case / 'chain_config.json', config)
    save(case / 'input_provenance.json', dict(
        original_prompt_sha256=hashlib.sha256(raw.encode()).hexdigest(),
        baseline='wholehouse-v25', adapter='unified-admission-full-sqlite-v31',
        original_scene_reused=False, entity_count=len(request['entities']),
        bedroom_ids=[r['room_id'] for r in shell['floor_plan']['rooms'] if 'bedroom' in r['room_type']],
        robot='unitree_g1_43dof', robot_selection='explicit_user_selection',
        robot_task_execution_passed=False))
    print(json.dumps(dict(prepared=True, case=str(case), entities=len(request['entities']),
                         robot_execution='not_run'), ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['prepare', 'execute', 'audit'])
    parser.add_argument('--case', type=Path, default=ENGINE / 'runs/threebed_cup_01')
    parser.add_argument('--rootfs', type=Path,
                        default=Path(os.environ['RHG_ROOTFS']) if os.environ.get('RHG_ROOTFS') else None)
    parser.add_argument('--runtime-template', type=Path,
                        help='External native runtime JSON; defaults to RHG_RUNTIME_TEMPLATE')
    parser.add_argument('--prepared-asset-pool', type=Path,
                        help='External prepared SQLite pool with its .receipt.json; defaults to RHG_PREPARED_ASSET_POOL')
    parser.add_argument('--supplemental-prepared-pool', type=Path,
                        help='Optional additive pool with a receipt bound to the main pool')
    parser.add_argument('--collision-frame-mappings', type=Path,
                        help='External collision-frame mappings JSON; defaults to RHG_COLLISION_FRAME_MAPPINGS')
    parser.add_argument('--output', type=Path, help='New execution directory inside the case')
    parser.add_argument('--defer-kitchen-sink', action='store_true',
                        help='Record incomplete sink installation as unmet; never full-home acceptance')
    parser.add_argument('--defer-unqualified-sinks', action='store_true',
                        help='Record kitchen and bathroom sink requirements as unmet, with strict collision retained')
    parser.add_argument('--defer-unqualified-installations', action='store_true',
                        help='Record unresolved new wall/ceiling and washroom-vanity requirements explicitly')
    parser.add_argument('--asset-plan', type=Path, help='Explicit per-entity asset domains, intersected with existing pins')
    parser.add_argument('--defer-unqualified-utility-storage', action='store_true',
                        help='Explicitly defer utility storage when the tested pool has no functional solid cabinet')
    parser.add_argument('--render-gpu', help='GPU UUID/index for native interior rendering and visibility audit in the chain')
    parser.add_argument('--residential-profile', choices=['balanced_visual_v1'])
    parser.add_argument('--style-policy',choices=['hard','soft'],default=None,
                        help='Style categories as hard requirements (default) or metadata preferences')
    parser.add_argument('--seed', type=int, default=2026102901,
                        help='Reproducible scene and grouped asset-preference seed')
    parser.add_argument('--retrieval-index', type=Path,
                        help='Read-only full SQLite index; defaults to native annotation_index')
    parser.add_argument('--retrieval-rounds', type=int, default=None,
                        help='Optional explicit operational limit; default has no round limit')
    parser.add_argument('--preparation-budget', type=int, default=None,
                        help='Optional explicit new-source budget; default pursues remaining candidates')
    parser.add_argument('--prepared-cache', type=Path,
                        help='Optional authenticated additive preparation cache; full SQLite is still queried first')
    parser.add_argument('--artifact-cache-root', type=Path,
                        help='Shared validated asset/material products; scene choices and layouts remain independent')
    parser.add_argument('--attribute-release', type=Path,
                        help='Optional published, hash-pinned source attribute release/set')
    parser.add_argument('--prompt-file',type=Path,
                        help='Task text, including supported explicit per-furniture appearance requirements')
    parser.add_argument('--appearance-index',type=Path,
                        help='Complete published source appearance SQLite; no prepared-pool filter')
    parser.add_argument('--mdl-sdk-root',type=Path,
                        help='Official SDK installation for new MDL asset preparation')
    parser.add_argument('--mdl-sdk-python',type=Path,
                        help='SDK-compatible Python; must accompany --mdl-sdk-root')
    parser.add_argument('--material-artifact-index',type=Path,
                        help='Existing native accepted-material index; explicit > runtime > RHG_PREPARED_MATERIAL_INDEX')
    parser.add_argument('--render', action='store_true',
                        help='Render the verified final scene after successful execution')
    args = parser.parse_args()
    if args.mode == 'prepare':
        if args.rootfs is None:
            parser.error('prepare requires --rootfs or RHG_ROOTFS')
        prepare(args.case, args.rootfs, defer_kitchen_sink=args.defer_kitchen_sink,
                defer_unqualified_sinks=args.defer_unqualified_sinks,
                defer_unqualified_installations=args.defer_unqualified_installations,
                defer_utility_storage=args.defer_unqualified_utility_storage,
                asset_plan=args.asset_plan, render_gpu=args.render_gpu,
                seed=args.seed, retrieval_index=args.retrieval_index,
                retrieval_rounds=args.retrieval_rounds, preparation_budget=args.preparation_budget,
                prepared_cache=args.prepared_cache, attribute_release=args.attribute_release,
                prompt_file=args.prompt_file,appearance_index=args.appearance_index,
                mdl_sdk_root=args.mdl_sdk_root,mdl_sdk_python=args.mdl_sdk_python,
                material_artifact_index=args.material_artifact_index,
                runtime_template=args.runtime_template,
                prepared_asset_pool=args.prepared_asset_pool,
                supplemental_prepared_pool=args.supplemental_prepared_pool,
                collision_frame_mappings=args.collision_frame_mappings,
                artifact_cache_root=args.artifact_cache_root,style_policy=args.style_policy,
                residential_profile=args.residential_profile)
        return 0
    if args.mode == 'audit':
        from audit_furnished_case import audit_case
        audit_case(args.case, args.output or args.case / 'execution')
        return 0
    output = (args.output or args.case / 'execution').resolve()
    execution_started = False
    prior_ledger_stat = None
    try:
        from generation_dependencies import validate_generation_dependencies
        dependencies=validate_generation_dependencies(ENGINE)
        sys.path.insert(0, str(ENGINE))
        if args.case.resolve() not in output.parents:
            raise ValueError('Execution output must remain inside the case')
        if output.exists():
            raise FileExistsError('Execution outputs are immutable; choose a fresh case')
        save(args.case/'execution_dependency_preflight.json',dependencies)
        from layout_recovery import execute_with_recovery
        ledger_path = args.case/'layout_recovery_execution.json'
        prior_ledger_stat = ledger_path.stat() if ledger_path.is_file() else None
        execution_started = True
        returncode = execute_with_recovery(args.case,output,ENGINE)
    except Exception as error:
        final_execution_exit_code(args.case, output, 1, execution_error=error,
                                  execution_started=execution_started, prior_ledger_stat=prior_ledger_stat)
        raise
    execution_code = final_execution_exit_code(args.case, output, returncode)
    if args.render and execution_code == 0:
        from render_case import render_case
        try:
            render_code = render_case(args.case)
        except Exception as error:
            print(f'Rendering failed: {error}', file=sys.stderr)
            return 1
        return 0 if render_code == 0 else 1
    return execution_code


if __name__ == '__main__':
    raise SystemExit(main())
