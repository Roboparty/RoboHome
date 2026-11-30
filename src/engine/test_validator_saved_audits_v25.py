"""Replay frozen saved exports using the actual v2.5 root worker, without export.

Run with --output-dir runs/validator_v25_saved_audits_<unique>.
This deliberately does not write any frozen workspace or acceptance inventory.
"""
import argparse
import importlib
import json
from pathlib import Path
import time

import geometry_validation as geometry


def replay(case, frozen, output):
    output.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    original_path = frozen / 'runs/root_geometry_final_01' / case / 'result.json'
    previous_path = frozen / 'runs/contact_verifier_patch_01/actual_recheck_final' / case / 'solid_audit.json'
    original = json.loads(original_path.read_text())
    previous = json.loads(previous_path.read_text())
    provenance = original['provenance']
    mesh = Path(provenance['mesh_path'])
    scene = Path(provenance['scene_path'])
    manifest = scene.parent / 'composition_manifest.runtime.json'
    pins = {str(p): geometry._file_sha256(p) for p in (
        original_path, previous_path, mesh, scene, manifest, frozen / 'geometry_validation.py',
        frozen / 'runs/contact_verifier_patch_01/geometry_validation.py')}
    assert pins[str(mesh)] == provenance['mesh_sha256']
    assert pins[str(scene)] == provenance['scene_sha256']
    assert pins[str(manifest)] == original['manifest_sha256']
    identity = geometry.implementation_identity()
    result = geometry._audit_in_worker(manifest, mesh,
        {'contact_tolerance_m': original['contact_tolerance_m']}, output, 900.)
    assert result['worker_identity'] == identity
    assert result['pair_checks'] == previous['pair_checks'], 'Collision evidence changed'
    assert result['full_pending_fields'] == previous['pending_fields'], 'Strict unknowns changed'
    assert result['pending_fields'] == [f for f in previous['pending_fields']
        if f not in result['skipped_pending_fields']], 'Other blocking unknowns changed'
    assert result['diagnostics'] == previous['diagnostics'], 'Measured failures changed'
    before = {c['entity_id']: c for c in previous['contact_checks']}
    changed = []
    for contact in result['contact_checks']:
        old = before[contact['entity_id']]
        if contact == old:
            continue
        assert contact['status'] == 'skipped' and old['status'] == 'pending'
        assert contact['support_type'] == 'inset' and contact['passed'] is None
        assert contact['reason'] == 'asset_installation_evidence_incomplete'
        assert contact['pending_fields'] == old['pending_fields']
        changed.append(contact['entity_id'])
    assert not result['complete'] and not result['geometry_passed']
    assert not result['full_geometry_complete'] and not result['full_scope_qualified']
    assert result['physical_qualified'] is False and result['whole_task_acceptance'] is False
    after = {p: geometry._file_sha256(p) for p in pins}
    assert after == pins, 'Frozen inputs changed'
    report = dict(case=case, worker_identity=identity, inputs_unchanged=True,
        input_sha256=pins, collision_pairs_identical=True, full_pending_fields_identical=True,
        blocking_pending_fields_exclude_only_skipped_support=True,
        measured_diagnostics_identical=True, changed_contact_entity_ids=changed,
        skipped_checks=result['skipped_checks'], acceptance_scope=result['acceptance_scope'],
        complete=result['complete'], geometry_passed=result['geometry_passed'],
        contact_counts={status: sum(c['status'] == status for c in result['contact_checks'])
                        for status in ('measured', 'pending', 'skipped')},
        failed_contacts=[c['entity_id'] for c in result['contact_checks'] if c['passed'] is False],
        physical_qualified=False, whole_task_acceptance=False,
        elapsed_s=time.monotonic()-started)
    (output / 'replay_receipt.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({k: v for k, v in report.items() if k != 'input_sha256'}), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    frozen = importlib.import_module('wholehouse_generation_20261024_repair_v2_4')
    root = Path(next(iter(frozen.__path__))).resolve()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    reports = [replay(case, root, args.output_dir / case) for case in ('case01', 'case02', 'case03')]
    (args.output_dir / 'summary.json').write_text(json.dumps(reports, indent=2) + '\n')


if __name__ == '__main__':
    main()
