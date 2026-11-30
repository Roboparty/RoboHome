"""CPU-only acceptance summary from persisted run evidence; never scans assets."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
from pathlib import Path
import sys

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))
spec = importlib.util.spec_from_file_location('persisted_pipeline_benchmark', CODE / 'benchmark_report.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


def analyze_run(run_root, *, legacy_replay=True):
    root = Path(run_root).resolve()
    result = base.analyze_run(root, legacy_replay=legacy_replay)
    evidence = []
    for scene in result['scenes']:
        directory = root / scene['scene_id']
        material = base.read_json(directory / 'structural_material_manifest.json') or {}
        semantic = base.read_json(directory / 'semantic_binding_audit.json')
        annotation = base.read_json(directory / 'annotation_dimension_consumption_report.json')
        preparation = base.read_json(directory / 'source_preparation_manifest.json')
        evidence.append({'scene_id': scene['scene_id'], 'scene_seed': scene.get('seed'),
                         'material_seed': material.get('seed'),
                         'selected_materials': {role: cfg.get('material_id') for role, cfg in material.get('roles', {}).items()},
                         'semantic_category_status': 'missing' if semantic is None else 'passed' if semantic.get('passed') else 'failed',
                         'semantic_category_audit': semantic,
                         'annotation_consumption': annotation,
                         'source_preparation_request': preparation})
    result['persisted_acceptance_evidence'] = evidence
    result['material_seed_variation'] = {
        'configured_material_seed': result['configuration'].get('material_seed'),
        'observations': [{'scene_id': row['scene_id'], 'scene_seed': row['scene_seed'],
                          'material_seed': row['material_seed'], 'selected_materials': row['selected_materials']} for row in evidence],
        'distinct_recorded_material_seeds': len({str(row['material_seed']) for row in evidence if row['material_seed'] is not None}),
        'scope': 'Recorded seeds and choices; causal independence and appearance require separate validation'}
    result['fixed_annotation_diversity_credit'] = {
        'additional_random_seed_variation_credit': 0,
        'reason': 'A fixed annotation snapshot is shared input, not a randomization mechanism',
        'quality_benefit': 'not_measured',
        'consumption_observed_scenes': sum(row['annotation_consumption'] is not None for row in evidence)}
    result['reproducibility']['diagnostic_reporter_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    result['acceptance_scope'] = 'Persisted technical/category evidence; visual semantics and Isaac physics remain separate'
    return result


def write_outputs(result, prefix):
    path = base.write_outputs(result, prefix)
    base.write_csv(Path(prefix).with_name(Path(prefix).name + '_acceptance.csv'),
                   result['persisted_acceptance_evidence'],
                   ['scene_id', 'scene_seed', 'material_seed', 'selected_materials',
                    'semantic_category_status', 'semantic_category_audit', 'annotation_consumption', 'source_preparation_request'])
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-root', required=True, type=Path)
    parser.add_argument('--output-prefix', type=Path)
    parser.add_argument('--skip-legacy-replay', action='store_true')
    args = parser.parse_args()
    result = analyze_run(args.run_root, legacy_replay=not args.skip_legacy_replay)
    print(write_outputs(result, args.output_prefix or args.run_root / 'diagnostic_benchmark'))


if __name__ == '__main__':
    main()
