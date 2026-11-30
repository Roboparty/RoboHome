"""Summarize measured pipeline runs and replay the historical asset selector."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import sys

CODE = Path(__file__).resolve().parent
sys.path.insert(0, str(CODE))


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def read_json(path, default=None):
    return json.loads(Path(path).read_text()) if Path(path).is_file() else default


def percentile(values, percent):
    values = sorted(float(value) for value in values if value is not None and math.isfinite(float(value)))
    if not values:
        return None
    if not 0 < percent <= 100:
        raise ValueError('Percentile must be in (0, 100]')
    return values[max(0, math.ceil(percent / 100 * len(values)) - 1)]


def measurement_summary(values):
    values = [float(value) for value in values if value is not None and math.isfinite(float(value))]
    return {'sample_count': len(values), 'total_s': sum(values), 'median_s': statistics.median(values) if values else None,
            'p95_s': percentile(values, 95), 'percentile_method': 'nearest_rank',
            'minimum_s': min(values) if values else None, 'maximum_s': max(values) if values else None}


def stage_group(name):
    return re.sub(r'_(\d+)$', '', name) if name.startswith(('bind_', 'propose_', 'prepare_sources_')) else name


def selected_candidate(row, snapshot):
    matches = [candidate for candidate in snapshot if candidate.get('asset_id') == row.get('asset_id')]
    if row.get('canonical_path'):
        matches = [candidate for candidate in matches if candidate.get('canonical_path') == row['canonical_path']]
    if row.get('runtime_path'):
        runtime = [candidate for candidate in matches if (candidate.get('runtime_path') or candidate.get('canonical_path')) == row['runtime_path']]
        if runtime:
            matches = runtime
    return matches[0] if len(matches) == 1 else {}


def finalize_role_counts(observations):
    result = {}
    for role in sorted({item['role'] for item in observations}):
        items = [item for item in observations if item['role'] == role]
        counts = Counter(item['asset_id'] for item in items)
        decision_counts = Counter()
        seen_suites = set()
        for item in items:
            suite = (item['scene_id'], item.get('room_id'), item['asset_id'])
            if role == 'dining_chair':
                if suite in seen_suites:
                    continue
                seen_suites.add(suite)
            decision_counts[item['asset_id']] += 1
        pool_sizes = [item['eligible_pool_size'] for item in items if item.get('eligible_pool_size') is not None]
        result[role] = {'slot_count': len(items), 'eligible_pool_sizes': pool_sizes,
                        'eligible_pool_minimum': min(pool_sizes) if pool_sizes else None,
                        'eligible_pool_maximum': max(pool_sizes) if pool_sizes else None,
                        'selected_use_counts': dict(sorted(counts.items())), 'unique_assets': len(counts),
                        'maximum_use_share': max(counts.values()) / len(items) if items else None,
                        'decision_unit': 'scene_room_suite' if role == 'dining_chair' else 'slot',
                        'decision_use_counts': dict(sorted(decision_counts.items())),
                        'quality_tiers': dict(sorted(Counter(item.get('quality_tier') or 'unspecified' for item in items).items())),
                        'quality_numeric_supplied_count': sum(bool(item.get('quality_numeric_supplied')) for item in items),
                        'source_distribution': dict(sorted(Counter(item.get('source') or 'unspecified' for item in items).items())),
                        'admission_status_distribution': dict(sorted(Counter(item.get('admission_status') or 'unknown' for item in items).items())),
                        'single_candidate_slots': sum(bool(item.get('single_candidate_shortage')) for item in items),
                        'suite_breaks': sum(bool(item.get('suite_break')) for item in items),
                        'eligible_pool_fingerprints': sorted({item['eligible_pool_fingerprint'] for item in items if item.get('eligible_pool_fingerprint')}),
                        'all_library_assets_runtime_accepted': False}
    return result


def legacy_scene_replay(scene_id, binding, baseline_path, snapshot_path, snapshot):
    from diagnostics import legacy_binding_policy as legacy
    baseline = read_json(baseline_path)
    if baseline is None or not snapshot_path.is_file() or not binding:
        return {'status': 'missing_inputs', 'scene_id': scene_id, 'comparisons': [],
                'missing': [str(path) for path in (baseline_path, snapshot_path) if not path.is_file()]}
    selected = {row['entity_id']: row for row in binding.get('entities', [])}
    comparisons = []
    for entity in baseline.get('entities', []):
        row = selected.get(entity['entity_id'])
        if not row:
            comparisons.append({'scene_id': scene_id, 'entity_id': entity['entity_id'],
                                'status': 'integrated_selection_missing', 'role': legacy.semantic_key(entity)})
            continue
        try:
            candidate, scale, dimensions, rejected = legacy.choose_candidate(entity, snapshot)
            integrated = selected_candidate(row, snapshot)
            comparisons.append({'scene_id': scene_id, 'entity_id': entity['entity_id'],
                                'room_id': entity.get('room_id'), 'role': legacy.semantic_key(entity),
                                'status': 'replayed', 'legacy_asset_id': candidate['asset_id'],
                                'integrated_asset_id': row['asset_id'],
                                'same_asset_id': candidate['asset_id'] == row['asset_id'],
                                'legacy_canonical_path': candidate['canonical_path'],
                                'legacy_runtime_path': candidate.get('runtime_path') or candidate['canonical_path'],
                                'integrated_canonical_path': row.get('canonical_path'),
                                'integrated_runtime_path': row.get('runtime_path') or row.get('canonical_path'),
                                'legacy_uniform_scale': scale, 'legacy_dimensions_m': dimensions,
                                'legacy_eligible_pool_size': len(snapshot) - len(rejected),
                                'integrated_eligible_pool_size': row.get('selection', {}).get('eligible_pool_size'),
                                'legacy_quality_tier': candidate.get('quality_tier'),
                                'integrated_quality_tier': integrated.get('quality_tier')})
        except (ValueError, KeyError, TypeError) as error:
            comparisons.append({'scene_id': scene_id, 'entity_id': entity['entity_id'],
                                'role': legacy.semantic_key(entity), 'status': 'legacy_replay_failed', 'reason': str(error)})
    return {'status': 'replayed', 'scene_id': scene_id, 'comparisons': comparisons,
            'baseline_manifest_sha256': sha256(baseline_path), 'candidate_snapshot_sha256': sha256(snapshot_path),
            'binding_report_sha256': sha256(snapshot_path.with_name('asset_binding_report.json'))}


def scene_selection_evidence(scene, scene_id):
    binding_path = scene / 'asset_binding_report.json'
    snapshot_path = scene / '_candidate_snapshot.json'
    binding = read_json(binding_path, {})
    snapshot = read_json(snapshot_path, [])
    manifest = read_json(scene / 'composition_manifest.runtime.json', {})
    entities = {entity['entity_id']: entity for entity in manifest.get('entities', [])}
    observations = []
    for row in binding.get('entities', []):
        selection = row.get('selection', {})
        candidate = selected_candidate(row, snapshot)
        entity = entities.get(row['entity_id'], {})
        weighted = next((item for item in selection.get('weighted_order', []) if item.get('asset_id') == row.get('asset_id')), {})
        observations.append({'scene_id': scene_id, 'entity_id': row['entity_id'],
                             'room_id': entity.get('room_id'), 'role': row.get('semantic_key', entity.get('role', 'unknown')),
                             'asset_id': row['asset_id'], 'eligible_pool_size': selection.get('eligible_pool_size'),
                             'eligible_pool_fingerprint': selection.get('eligible_pool_fingerprint'),
                             'quality_tier': candidate.get('quality_tier') or entity.get('quality_tier') or weighted.get('quality_tier'),
                             'quality_numeric_supplied': weighted.get('quality_score_supplied', any(key in candidate for key in ('quality_overall','quality_score','quality'))),
                             'source': candidate.get('source') or entity.get('source'),
                             'admission_status': candidate.get('asset_index_admission_status') or entity.get('asset_index_admission_status'),
                             'single_candidate_shortage': selection.get('single_candidate_shortage'),
                             'suite_break': selection.get('suite_break'),
                             'bound_scene_structural_verified': read_json(scene / 'saved_blend_verification.json', {}).get('passed', False)})
    return binding, snapshot, observations



def structural_material_summary(root, scene_ids):
    observations = []
    for scene_id in scene_ids:
        scene = Path(root) / scene_id
        path = scene / 'structural_material_manifest.json'
        manifest = read_json(path, {})
        if not manifest:
            continue
        package = Path(root) / 'scene_package/scenes' / scene_id
        visual = read_json(package / 'scene_visual_contract_v16_60.json', {})
        exported = read_json(package / 'visual_usd_textured_delivery_summary_v16_53.json', {})
        for role,spec in manifest.get('roles', {}).items():
            assignments = [item for item in manifest.get('assignments', []) if item['role'] == role]
            observations.append({'scene_id':scene_id,'role':role,'material_id':spec['material_id'],
                                 'family_id':spec['family_id'],'channels_sha256':{key:record['sha256'] for key,record in spec['channels'].items()},
                                 'eligible_pool_size':spec.get('eligible_pool_size'),'eligible_pool_fingerprint':spec.get('eligible_pool_fingerprint'),
                                 'single_candidate_shortage':spec.get('single_candidate_shortage'),'quality_tier':spec.get('quality_tier'),
                                 'assigned_surface_count':len(assignments),'assembly_applied':manifest.get('application',{}).get('passed',False),
                                 'role_target_status':'target_absent' if role in manifest.get('application',{}).get('target_absent_roles',[]) else 'applied' if assignments else 'not_applied',
                                 'role_target_absence_reason':manifest.get('application',{}).get('target_absence_reasons',{}).get(role),
                                 'manifest_sha256':sha256(path),'assignment_sha256':manifest.get('application',{}).get('assignment_sha256'),
                                 'saved_blend_verified':read_json(scene / 'saved_blend_verification.json',{}).get('passed',False),
                                 'package_contract_has_exact_manifest':(visual.get('structural_material_manifest',{}).get('manifest') or {}).get('sha256') == sha256(path),
                                 'usd_export_status':exported.get('structural_material_summary_v16_60',{}).get('selected_material_export_status','pending_actual_export')})
    roles = {}
    for role in sorted({item['role'] for item in observations}):
        items = [item for item in observations if item['role'] == role]
        counts = Counter(item['material_id'] for item in items)
        families = Counter(item['family_id'] for item in items)
        base_hashes = Counter(item['channels_sha256'].get('baseColor') for item in items)
        roles[role] = {'scene_count':len(items),'eligible_pool_sizes':[item['eligible_pool_size'] for item in items],
                       'selected_material_counts':dict(counts),'selected_family_counts':dict(families),
                       'unique_material_ids':len(counts),'unique_family_ids':len(families),
                       'unique_base_color_texture_hashes':len(base_hashes),'base_color_hash_counts':dict(base_hashes),
                       'maximum_material_use_share':max(counts.values())/len(items),
                       'single_candidate_scenes':sum(bool(item['single_candidate_shortage']) for item in items),
                       'applied_scene_count':sum(item['assembly_applied'] for item in items),
                       'actual_role_applied_scene_count':sum(item['role_target_status']=='applied' for item in items),
                       'target_absent_scene_count':sum(item['role_target_status']=='target_absent' for item in items),
                       'saved_blend_verified_count':sum(item['saved_blend_verified'] for item in items),
                       'package_exact_manifest_count':sum(item['package_contract_has_exact_manifest'] for item in items),
                       'usd_export_status_counts':dict(Counter(item['usd_export_status'] for item in items)),
                       'quality_tiers':dict(Counter(item['quality_tier'] or 'unspecified' for item in items)),
                       'decision_unit':'dwelling_finish_suite'}
    return {'observations':observations,'roles':roles,'leaf_frame_same_family':all(
                {role:item['family_id'] for role,item in read_json(Path(root)/scene_id/'structural_material_manifest.json',{}).get('roles',{}).items()}.get('door_leaf') ==
                {role:item['family_id'] for role,item in read_json(Path(root)/scene_id/'structural_material_manifest.json',{}).get('roles',{}).items()}.get('door_frame')
                for scene_id in scene_ids),'claim_scope':'Actual applied assignments and recorded export statuses; catalog choices alone are not scene acceptance'}


def analyze_run(run_root, *, legacy_replay=True, run_report_path=None):
    root = Path(run_root).resolve()
    report_path = Path(run_report_path).resolve() if run_report_path else root / 'run_report.json'
    report = read_json(report_path)
    if report is None:
        raise FileNotFoundError('Run report unavailable: ' + str(report_path))
    config = report.get('configuration', {})
    actual_rows = report.get('scenes', [])
    expected_count = config.get('scene_count', len(actual_rows))
    rows_by_id = {row['scene_id']: row for row in actual_rows}
    scene_ids = [row['scene_id'] for row in actual_rows]
    if len(scene_ids) < expected_count:
        scene_ids.extend(scene_id for index in range(expected_count)
                         if (scene_id := 'fullhome_asset_v16_' + f'{index:03d}') not in rows_by_id)
    all_stages, scenes, observations, legacy_scenes = [], [], [], []
    for stage in report.get('stages', []):
        all_stages.append({'scope': 'batch', 'scene_id': None, 'group': stage_group(stage['name']), **stage})
    for index, scene_id in enumerate(scene_ids):
        row = rows_by_id.get(scene_id, {})
        scene = root / scene_id
        acceptance = row.get('acceptance', {})
        if not acceptance and row and (scene / 'acceptance_report.json').is_file():
            acceptance = read_json(scene / 'acceptance_report.json')
        stage_rows = row.get('stages', [])
        for stage in stage_rows:
            all_stages.append({'scope': 'scene', 'scene_id': scene_id, 'group': stage_group(stage['name']), **stage})
        bind_attempts = [stage for stage in stage_rows if stage_group(stage['name']) == 'bind' and stage.get('status') != 'reused']
        prepare_attempts = [stage for stage in stage_rows if stage_group(stage['name']) == 'prepare_sources' and stage.get('status') != 'reused']
        reused = [stage for stage in stage_rows if stage.get('status') == 'reused']
        render_stages = [stage for stage in stage_rows if stage_group(stage['name']) == 'overview_render' and stage.get('status') != 'reused']
        stage_totals = {name: sum(float(stage.get('elapsed_s', 0)) for stage in stage_rows if stage_group(stage['name']) == name)
                        for name in sorted({stage_group(stage['name']) for stage in stage_rows})}
        if prepare_attempts:
            preparation_class = 'source_preparation_executed'
        elif any(stage_group(stage['name']) == 'prepare_sources' for stage in reused):
            preparation_class = 'stage_reused'
        elif bind_attempts and all(stage.get('passed') for stage in bind_attempts) and stage_totals.get('assemble') is not None:
            preparation_class = 'prepared_sources_available'
        else:
            preparation_class = 'unknown'
        visual = acceptance.get('visual_review_status') or row.get('status')
        item = {'scene_id': scene_id, 'seed': row.get('seed', config.get('seed', 0) + index),
                'started': bool(row), 'passed': bool(row.get('passed')), 'structural_passed': bool(acceptance.get('structural_passed')),
                'status': row.get('status', 'not_started'), 'visual_review_status': visual,
                'semantic_review_status': acceptance.get('semantic_review_status', 'pending'),
                'elapsed_excluding_batch_stages_s': row.get('elapsed_s'), 'stage_totals_s': stage_totals,
                'bind_attempts': len(bind_attempts), 'binding_retries': max(0, len(bind_attempts) - 1),
                'proposal_attempts':sum(stage_group(stage['name']) == 'propose' for stage in stage_rows),
                'source_preparation_attempts': len(prepare_attempts), 'source_preparation_class': preparation_class,
                'reused_stage_count': len(reused), 'render_subprocess_s': sum(stage.get('elapsed_s', 0) for stage in render_stages),
                'render_startup_load_s': sum(stage.get('startup_load_s', 0) for stage in render_stages),
                'render_post_load_s': sum(stage.get('post_load_s', 0) for stage in render_stages),
                'render_timeout_reasons': [stage['timeout_reason'] for stage in render_stages if stage.get('timeout_reason')],
                'failure': row.get('failure'), 'acceptance_failures': acceptance.get('failures', [])}
        scenes.append(item)
        binding, snapshot, selected = scene_selection_evidence(scene, scene_id)
        observations.extend(selected)
        if legacy_replay:
            baseline = Path(config['baseline_root']) if config.get('baseline_root') else root / '_layout'
            legacy_scenes.append(legacy_scene_replay(scene_id, binding, baseline / scene_id / 'composition_manifest.runtime.json',
                                                      scene / '_candidate_snapshot.json', snapshot))
    stage_summaries = {}
    for group in sorted({stage['group'] for stage in all_stages}):
        stages = [stage for stage in all_stages if stage['group'] == group]
        executed = [stage for stage in stages if stage.get('status') != 'reused']
        stage_summaries[group] = {'executed': measurement_summary([stage.get('elapsed_s') for stage in executed]),
                                  'reused_count': sum(stage.get('status') == 'reused' for stage in stages),
                                  'failed_count': sum(not stage.get('passed') for stage in stages),
                                  'scope': sorted({stage['scope'] for stage in stages})}
    comparisons = [item for scene in legacy_scenes for item in scene['comparisons']]
    replayed = [item for item in comparisons if item['status'] == 'replayed']
    legacy_roles = {}
    for role in sorted({item['role'] for item in replayed}):
        selected = [item for item in replayed if item['role'] == role]
        legacy_counts = Counter(item['legacy_asset_id'] for item in selected)
        integrated_counts = Counter(item['integrated_asset_id'] for item in selected)
        legacy_roles[role] = {'compared_slots': len(selected), 'legacy_use_counts': dict(sorted(legacy_counts.items())),
                             'integrated_use_counts': dict(sorted(integrated_counts.items())),
                             'legacy_unique_assets': len(legacy_counts), 'integrated_unique_assets': len(integrated_counts),
                             'legacy_maximum_use_share': max(legacy_counts.values()) / len(selected),
                             'integrated_maximum_use_share': max(integrated_counts.values()) / len(selected),
                             'changed_asset_slots': sum(not item['same_asset_id'] for item in selected),
                             'legacy_quality_tiers': dict(Counter(item.get('legacy_quality_tier') or 'unspecified' for item in selected)),
                             'integrated_quality_tiers': dict(Counter(item.get('integrated_quality_tier') or 'unspecified' for item in selected))}
    stage_batch_totals = {stage['group']: sum(float(item.get('elapsed_s',0)) for item in all_stages
                                             if item['scope'] == 'batch' and item['group'] == stage['group'])
                          for stage in all_stages if stage['scope'] == 'batch'}
    render_s = sum(scene['render_subprocess_s'] for scene in scenes)
    total = report.get('elapsed_s')
    artifact_files = [report_path, root / 'resolved_configuration.json', root / 'stage_checkpoints.json',
                      root / 'annotation_preparation.json', root / 'package_validation.json',
                      root / 'scene_package/scene_package_report.json']
    for scene_id in scene_ids:
        artifact_files.extend(root / scene_id / filename for filename in
                              ('asset_binding_report.json', '_candidate_snapshot.json', 'selection_replay.json',
                               'stage_checkpoints.json', 'composition_manifest.runtime.json', 'real_asset_import_audit.json',
                               'saved_blend_verification.json', 'render_audit.json', 'camera_manifest.json', 'acceptance_report.json',
                               'failure_report.json', 'annotation_consumption_report.json'))
        artifact_files.append(root / scene_id / 'structural_material_manifest.json')
        artifact_files.append(root / '_layout' / scene_id / 'composition_manifest.runtime.json')
    artifacts = {str(path): sha256(path) for path in artifact_files if path.is_file()}
    preparation_report = None
    if config.get('source_candidates'):
        cache = Path(config['source_candidates']).parent
        preparation_report = read_json(cache / 'library_preparation_report.json')
    source_class_summaries = {kind: measurement_summary([scene['elapsed_excluding_batch_stages_s'] for scene in scenes
                                                        if scene['source_preparation_class'] == kind])
                             for kind in sorted({scene['source_preparation_class'] for scene in scenes})}
    return {'schema': 'rhg.stable_pipeline_benchmark.v1', 'run_root': str(root), 'run_report_path': str(report_path),
            'configuration': config, 'run_passed': bool(report.get('passed')), 'resume': bool(report.get('resume')),
            'counts': {'requested_scenes': expected_count, 'recorded_scenes': len(actual_rows),
                       'successful_scenes': sum(scene['passed'] for scene in scenes),
                       'failed_started_scenes': sum(scene['started'] and not scene['passed'] for scene in scenes),
                       'structural_passed_scenes': sum(scene['structural_passed'] for scene in scenes),
                       'visual_pending_scenes': sum(scene['started'] and scene['visual_review_status'] in ('visual_review_pending','skipped') for scene in scenes),
                       'semantic_pending_scenes': sum(scene['started'] and scene['semantic_review_status'] == 'pending' for scene in scenes),
                       'unstarted_scenes': sum(not scene['started'] for scene in scenes),
                       'binding_retries': sum(scene['binding_retries'] for scene in scenes),
                       'reused_scene_stages': sum(scene['reused_stage_count'] for scene in scenes),
                       'source_preparation_executed_scenes': sum(scene['source_preparation_class'] == 'source_preparation_executed' for scene in scenes)},
            'batch_elapsed_s': total, 'batch_stage_totals_s': stage_batch_totals,
            'annotation_preparation': report.get('annotation_preparation'),
            'scene_timings_excluding_batch_stages': measurement_summary([scene['elapsed_excluding_batch_stages_s'] for scene in scenes]),
            'source_preparation_class_scene_timings': source_class_summaries,
            'render_timings': {'subprocess': measurement_summary([scene['render_subprocess_s'] for scene in scenes if scene['render_subprocess_s']]),
                               'startup_load': measurement_summary([scene['render_startup_load_s'] for scene in scenes if scene['render_subprocess_s']]),
                               'post_load': measurement_summary([scene['render_post_load_s'] for scene in scenes if scene['render_subprocess_s']]),
                               'fraction_of_batch_wall_time': render_s / total if total else None},
            'timing_scope': {'scene_elapsed': 'Measured scene loop only; batch layout, annotation preparation and packaging excluded',
                             'batch_layout': 'Measured once for the batch; never divided into invented per-scene timings',
                             'stage_timings': 'Executed attempts include failures; reused stages counted separately',
                             'source_preparation_classes': 'Observed stage execution; not a claim of all dataset first-use costs',
                             'render_load': 'Parent-observed Blender startup through loaded marker; post-load includes setup and rendering'},
            'hash_cache': report.get('hash_cache', {}), 'stage_summaries': stage_summaries,
            'scenes': scenes, 'stages': all_stages, 'role_selection_summary': finalize_role_counts(observations),
            'selection_observations': observations,
            'within_scene_bedroom_diversity': bedroom_diversity_summary(root,scene_ids),
            'structural_material_summary': structural_material_summary(root, scene_ids),
            'legacy_selection_comparison': {'scope': 'Selection replay only; no historical pipeline throughput comparison',
                                            'enabled': legacy_replay, 'scenes': legacy_scenes, 'role_summary': legacy_roles,
                                            'compared_slots': len(replayed),
                                            'failed_slots': sum(item['status'] == 'legacy_replay_failed' for item in comparisons),
                                            'missing_input_scenes': sum(scene['status'] == 'missing_inputs' for scene in legacy_scenes)},
            'asset_bootstrap_evidence': preparation_report,
            'reproducibility': {'reporter_sha256': sha256(__file__),
                                'legacy_policy_sha256': sha256(CODE / 'diagnostics/legacy_binding_policy.py'),
                                'recorded_generation_code_identity': report.get('code_identity', {}),
                                'recorded_library_identity': report.get('library_identity', {}),
                                'current_artifact_sha256': artifacts,
                                'hash_scope': 'Current JSON evidence files; blend/resource identities remain recorded in saved-scene audits'},
            'failure': report.get('failure'), 'vscode_ui_execution': report.get('vscode_ui_execution', 'pending'),
            'usd_physics_isaac': report.get('usd_physics_isaac', 'not_run')}


def bedroom_diversity_summary(root,scene_ids):
    observations = []
    for scene_id in scene_ids:
        report = read_json(Path(root)/scene_id/'asset_binding_report.json',{})
        diversity = report.get('within_scene_bedroom_diversity')
        if not isinstance(diversity,dict):
            observations.append({'scene_id':scene_id,'status':'missing_evidence'})
            continue
        for group in diversity.get('groups',[]):
            observations.append({'scene_id':scene_id,'status':'reported','identity_basis':diversity.get('identity_basis'),**group})
    return {'scope':'Binder source-content assignment evidence; visual placement verification remains separate',
            'observations':observations,
            'constraint_driven_reuse_groups':sum(bool(row.get('constraint_driven_reuse')) for row in observations),
            'missing_evidence_scenes':sum(row['status']=='missing_evidence' for row in observations)}


def write_csv(path, rows, columns):
    with Path(path).open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value, sort_keys=True) if isinstance(value, (dict,list)) else value
                             for key, value in row.items()})


def write_outputs(result, output_prefix):
    prefix = Path(output_prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    path = prefix.with_suffix('.json')
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(result, indent=2) + '\n')
    temporary.replace(path)
    write_csv(prefix.with_name(prefix.name + '_bedroom_diversity.csv'), result['within_scene_bedroom_diversity']['observations'],
              ['scene_id','status','role','identity_basis','bedroom_count','assignment_group_count','distinct_assignment_count',
               'eligible_content_count','constraint_driven_reuse','shortages','assigned_content_identities','source_identities'])
    write_csv(prefix.with_name(prefix.name + '_scenes.csv'), result['scenes'],
              ['scene_id','seed','started','passed','structural_passed','status','visual_review_status',
               'semantic_review_status','elapsed_excluding_batch_stages_s','proposal_attempts','bind_attempts','binding_retries',
               'source_preparation_attempts','source_preparation_class','reused_stage_count','render_subprocess_s',
               'render_startup_load_s','render_post_load_s','render_timeout_reasons','failure','acceptance_failures','stage_totals_s'])
    write_csv(prefix.with_name(prefix.name + '_stages.csv'), result['stages'],
              ['scope','scene_id','name','group','status','passed','elapsed_s','startup_load_s','post_load_s','exit_code','timeout_reason','log'])
    roles = [{'role': role, **summary} for role, summary in result['role_selection_summary'].items()]
    write_csv(prefix.with_name(prefix.name + '_roles.csv'), roles,
              ['role','slot_count','eligible_pool_minimum','eligible_pool_maximum','unique_assets','maximum_use_share',
               'decision_unit','decision_use_counts','selected_use_counts','quality_tiers','quality_numeric_supplied_count',
               'source_distribution','admission_status_distribution','single_candidate_slots','suite_breaks'])
    write_csv(prefix.with_name(prefix.name + '_structural_materials.csv'), result['structural_material_summary']['observations'],
              ['scene_id','role','material_id','family_id','channels_sha256','eligible_pool_size','eligible_pool_fingerprint',
               'single_candidate_shortage','quality_tier','assigned_surface_count','assembly_applied','manifest_sha256',
               'role_target_status','role_target_absence_reason',
               'assignment_sha256','saved_blend_verified','package_contract_has_exact_manifest','usd_export_status'])
    comparisons = [item for scene in result['legacy_selection_comparison']['scenes'] for item in scene['comparisons']]
    write_csv(prefix.with_name(prefix.name + '_legacy_selection.csv'), comparisons,
              ['scene_id','entity_id','room_id','role','status','legacy_asset_id','integrated_asset_id','same_asset_id',
               'legacy_eligible_pool_size','integrated_eligible_pool_size','legacy_quality_tier','integrated_quality_tier','reason'])
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-root', required=True, type=Path)
    parser.add_argument('--run-report', type=Path, help='Saved report from a specific invocation, such as a cold run before resume')
    parser.add_argument('--output-prefix', type=Path)
    parser.add_argument('--skip-legacy-replay', action='store_true')
    args = parser.parse_args()
    result = analyze_run(args.run_root, legacy_replay=not args.skip_legacy_replay, run_report_path=args.run_report)
    path = write_outputs(result, args.output_prefix or args.run_root / 'benchmark_report')
    print(json.dumps({'report': str(path), 'counts': result['counts'], 'batch_elapsed_s': result['batch_elapsed_s'],
                      'legacy_compared_slots': result['legacy_selection_comparison']['compared_slots']}))


if __name__ == '__main__':
    main()
