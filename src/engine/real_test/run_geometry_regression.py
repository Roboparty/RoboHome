"""Retain actual Blender fixture generation, repair and exhaustion evidence."""
import argparse
import os
import copy
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from process_control import execute_command
from run_chain import load, save


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--blender', default=os.environ.get('RHG_BLENDER', 'blender'))
    parser.add_argument('--stage-timeout-s', type=float, default=30)
    args = parser.parse_args()
    if not 1 <= args.stage_timeout_s <= 600:
        raise ValueError('stage-timeout-s must lie in [1,600]')
    stage_timeout = args.stage_timeout_s
    total_timeout = stage_timeout * 4 + 30
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    generator = BASE / 'real_test/generate_geometry_fixture.py'
    initial = output / 'initial'
    command = [args.blender, '--background', '--python-exit-code', '1', '--python',
               str(generator), '--', '--initial', '--output', str(initial)]
    receipt = execute_command(command, BASE, output/'initial.log', max(60, stage_timeout))
    save(output/'initial_command.json', receipt)
    if receipt['exit_code'] or receipt['timed_out'] or not receipt['cleanup_passed']:
        raise RuntimeError('Initial fixture creation failed')
    manifest = load(initial/'generated.json')
    request = dict(schema='rhg.scene_request.v1', mode='locked', task_kind='scene_generation',
        task_text='Procedural saved-scene regression, not a real-asset house.',
        entities=copy.deepcopy(manifest['entities']), furniture=[dict(entity_id=row['entity_id'],
        asset_id=row['asset_id']) for row in manifest['entities']])
    save(output/'request.json', request)
    results = {}
    for name in ('repaired', 'exhausted'):
        generation = [args.blender, '--background', '--python-exit-code', '1', '--python',
            str(generator), '--', '--manifest', '{manifest}', '--request', '{request}',
            '--output', '{attempt_dir}']
        if name == 'exhausted':
            generation.append('--always-collide')
        config = dict(schema='rhg.frontier-chain-config.v1', manifest=str(initial/'generated.json'),
            request=str(output/'request.json'),
            repair_execution=dict(enabled=True, max_attempts=2, total_timeout_s=total_timeout),
            geometry_validation=dict(enabled=True, timeout_s=stage_timeout, blender=args.blender),
            generation=dict(command=generation, manifest_output='generated.json',
                            timeout_s=stage_timeout, native_search_required=False))
        path = output/(name+'.config.json')
        save(path, config)
        command = [sys.executable, '-B', str(BASE/'real_test/run_geometry_chain.py'),
                   '--config', str(path), '--output', str(output/name), '--blender', args.blender, '--execute']
        receipt = execute_command(command, BASE, output/(name+'.log'), total_timeout + 10)
        save(output/(name+'.command.json'), receipt)
        result = load(output/name/'result.json')
        results[name] = {key: result.get(key) for key in ('status','count','geometry_current',
            'geometry_passed','preservation_verified','physical_qualified','whole_task_acceptance')}
    passed = (results['repaired']['status'] == 'generation_completed_geometry_verified'
        and results['repaired']['count'] == 2 and results['repaired']['geometry_passed'] is True
        and results['repaired']['preservation_verified'] is True
        and results['exhausted']['status'] == 'budget_exhausted'
        and results['exhausted']['count'] == 2 and results['exhausted']['geometry_passed'] is False)
    save(output/'result.json', dict(passed=passed, results=results,
        scope='newly_saved_procedural_Blender_geometry_and_bounded_repair_only',
        real_asset_house_generation=False, physical_qualified=False, whole_task_acceptance=False))
    print(dict(passed=passed, results=results))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
