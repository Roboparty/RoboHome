"""Exercise native search against a complete, previously saved real house."""
import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor


BASE = Path(__file__).resolve().parents[1]
CODE = BASE / 'source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(BASE), str(CODE), str(BASE / 'source')]
from feedback import plan_repair
from run_chain import base_identity, digest, load, save


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-run', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    baseline = args.baseline_run.resolve()
    scene = baseline / 'chain/attempt_01/generated/fullhome_asset_v16_000'
    files = [scene / name for name in ('composition_manifest.runtime.json',
        'eligible_scene_request.json', '_candidate_snapshot.json', 'joint_search_report.json')]
    files.append(baseline / 'runtime_template.json')
    pins = {str(path): digest(path) for path in files}
    result = dict(passed=False, cases=[], physical_qualified=False, whole_task_acceptance=False,
        saved_scene_regenerated=False, scope='full_inventory_real_asset_native_search_only')
    started = time.monotonic()
    try:
        if not base_identity()['passed']:
            raise ValueError('Derived source identity failed')
        manifest, request, candidates, prior, runtime = [
            json.loads(path.read_text()) for path in files]
        from stable_pipeline import child_environment
        runtime = dict(runtime, cache_root=str(output / 'cache'), out_root=str(output), gpu='')
        os.environ.update(child_environment(runtime, output))
        if prior.get('window_geometry_readback'):
            shell = Path(prior['window_geometry_readback'])
            pins[str(shell)] = digest(shell)
            os.environ['RHG_WINDOW_GEOMETRY'] = str(shell)
        from source_probe_contract import configure_preparation_context, parse_blender_version
        version = parse_blender_version(subprocess.check_output([runtime['blender'], '--version'], text=True))
        configure_preparation_context(runtime['mdl_search_paths'], version, material_runtime=runtime)
        from style_attribute_consumer import load_attribute_releases
        reader = load_attribute_releases(runtime['attribute_release'])
        # Read independent evidence files concurrently; native consume still
        # checks every selected source and stat-bound digest in this process.
        from stage_checkpoint import HashMemo
        from source_attribute_consumer import source_rows
        releases = getattr(reader, 'releases', [reader])
        evidence = {}
        for entity in manifest['entities']:
            for release in releases:
                row = release.rows.get(entity.get('pool_candidate_key'))
                if row is None and release.source_catalog:
                    row, _ = source_rows(release, entity)
                if row is None:
                    continue
                consumed = (entity.get('style_attribute_consumption') or {}).get('consumed_fields', [])
                keys = set()
                for name in consumed:
                    field = (row.get('identity', {}).get(name.split('.', 1)[1])
                             if name.startswith('identity.') else row.get('attributes', {}).get(name))
                    if isinstance(field, dict):
                        keys.update(field.get('evidence', []))
                registry = row.get('evidence_registry', {})
                keys.update(key for key, item in registry.items() if item.get('kind') in
                            ('source_material_render', 'actual_source_material_image'))
                for item in (registry[key] for key in keys):
                    name, expected = item['uri'], item['sha256']
                    if name in evidence and evidence[name] != expected:
                        raise ValueError('Evidence gives conflicting source hashes: ' + name)
                    evidence[name] = expected
        memo = HashMemo()
        def check_evidence(item):
            name, expected = item
            if memo.digest(name) != expected:
                raise ValueError('Actual source evidence changed: ' + name)
        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(check_evidence, evidence.items()))
        for release in releases:
            release.memo.records.update(memo.records)
        result['fresh_evidence_prefetch'] = dict(files=len(evidence), workers=8, passed=True)
        save(output / 'evidence_prefetch.json', dict(files_sha256=evidence, **result['fresh_evidence_prefetch']))
        from joint_layout import load_request, solve
        rows = {row['entity_id']: row for row in manifest['entities']}
        constraints = dict(schema='rhg.search-constraints.v1',
            asset_locks=copy.deepcopy(manifest['entities']),
            fixed_entities=copy.deepcopy(manifest['entities']), nogoods=[], reservations=[])
        frozen = dict(copy.deepcopy(request), search_constraints=constraints)
        frozen.pop('_sha256', None)

        def run_case(name, data):
            target = output / name
            target.mkdir()
            save(target / 'request.json', data)
            native = load_request(target / 'request.json')
            before = time.monotonic()
            choices, report = solve(manifest, candidates, native, target, reader)
            actual = copy.deepcopy(manifest)
            for entity in actual['entities']:
                candidate, pose, _ = choices[entity['entity_id']]
                for key in ('center_xy_m', 'yaw_deg', 'base_z_m'):
                    entity[key] = copy.deepcopy(pose[key])
                if (candidate['asset_id'] != entity['asset_id']
                        or candidate['dimensions_m'] != entity['dimensions_m']):
                    raise ValueError('Native asset identity or dimensions changed')
            receipt = dict(name=name, passed=report['passed'], entity_count=len(choices),
                fixed_entity_count=len(data['search_constraints']['fixed_entities']),
                nodes=sum(r['nodes'] for r in report['rooms']),
                elapsed_s=round(time.monotonic()-before, 3),
                constraints=report.get('search_constraints'),
                changed_entity_ids=[row['entity_id'] for row in actual['entities']
                    if any(row[key] != rows[row['entity_id']][key]
                           for key in ('center_xy_m', 'yaw_deg', 'base_z_m'))])
            save(target / 'logical_pose_manifest.json', actual)
            result['cases'].append(receipt)
            save(output / 'progress.json', result)
            return actual

        run_case('all_fixed', frozen)
        identifier = 'balcony__plant__05'
        diagnostic = [dict(code='access_blocked', entity_ids=[identifier],
                           message='Predeclared native repair test; exclude the old plant footprint.')]
        plan = plan_repair(manifest, request, diagnostic)
        repair = plan['next_request']
        entity = rows[identifier]
        x, y = entity['center_xy_m']
        repair['search_constraints']['reservations'].append(dict(room_id=entity['room_id'],
            bounds_xy_m=[x-.01, y-.01, x+.01, y+.01], purpose='fixed test approach reservation'))
        actual = run_case('local_repair', repair)
        changed = [row['entity_id'] for row in actual['entities']
                   if any(row[key] != rows[row['entity_id']][key]
                          for key in ('center_xy_m', 'yaw_deg', 'base_z_m'))]
        verification = dict(passed=set(changed) <= set(plan['resample_entity_ids']),
            preservation_verified=set(changed) <= set(plan['resample_entity_ids']),
            changed_entity_ids=changed, fixed_entity_ids=plan['preserved_entity_ids'],
            scope='native_selected_poses_and_candidate_identity_only',
            saved_scene_regenerated=False, physical_qualified=False, whole_task_acceptance=False)
        save(output / 'preservation_verification.json', verification)
        if not verification['passed'] or identifier not in verification['changed_entity_ids']:
            raise ValueError('Local repair did not preserve the rest of the house')
        result.update(passed=True, preservation_verified=True, entity_count=len(rows),
                      changed_entity_ids=verification['changed_entity_ids'])
    except Exception as error:
        result.update(error_type=type(error).__name__, error=str(error), traceback=traceback.format_exc())
    finally:
        result['inputs_unchanged'] = all(Path(path).is_file() and digest(path) == sha
                                         for path, sha in pins.items())
        result['input_sha256'] = pins
        result['base_identity_after'] = base_identity()
        result['passed'] &= result['inputs_unchanged'] and result['base_identity_after']['passed']
        result['elapsed_s'] = round(time.monotonic()-started, 3)
        save(output / 'result.json', result)
    print(json.dumps(result), flush=True)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
