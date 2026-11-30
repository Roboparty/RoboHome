"""Measure the saved full-house scene through the production refresh adapter."""
import argparse
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from measurement_refresh import refresh_measurements
from run_chain import digest, load, review, save


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--blender', required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    manifest = load(args.manifest)
    support_id = 'dining__dining_table__01__real_dining_table'
    support = next(e for e in manifest['entities'] if e['entity_id'] == support_id)
    task = dict(support_entity_ids=[support_id], target_dimensions_m=[.3, .2, .1],
        support_height_range_m=[.5, 1.], measured_supports=[dict(entity_id=support_id,
            surface=dict(xy_m=support['center_xy_m']))])
    config = dict(task=task, measurement_refresh=dict(timeout_s=1200, command=[
        sys.executable, str(BASE / 'real_test/measure_saved_scene.py'),
        '--manifest', '{manifest}', '--scene', '{scene}', '--output', '{output}',
        '--source-root', '{source_root}', '--requirements', '{requirements}',
        '--blender', args.blender, '--timeout-s', '1100']))
    save(output / 'config.json', config)
    result = refresh_measurements(config, args.manifest, output / 'measurement',
                                  source_root=BASE / 'source', timeout_s=1250)
    save(output / 'refresh.json', result)
    checked = review(manifest, result) if result['passed'] else None
    if checked:
        save(output / 'measured_review.json', checked)
    summary = dict(passed=result['passed'], status=result['status'],
        measured_review=checked, physical_qualified=False, whole_task_acceptance=False,
        manifest_sha256=digest(args.manifest), evidence_manifest_sha256=result['evidence_manifest_sha256'],
        scope='actual_saved_scene_triangle_measurement_and_geometry_review')
    save(output / 'result.json', summary)
    print(summary, flush=True)
    return 0 if summary['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
