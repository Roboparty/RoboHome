"""Candidate replacement for complete, saved-geometry support-contact failures.

This never approves a scene or an omission. The existing geometry validator is
authoritative. Unknown, incomplete, mixed, or unbound failures remain terminal.
"""
from pathlib import Path
import math

SUPPORT_CONTACT_BASIS = 'saved_geometry_support_contact_failure'
SUPPORT_CONTACT_CODES = frozenset({'support_contact_invalid', 'support_footprint_outside_region'})


def find_support_contact_failure(output):
    from layout_recovery import read, sha, _cleanly_finished_geometry_failure
    from layout_recovery_evidence import PARENTS
    output = Path(output).resolve()
    paths = sorted(output.glob('chain/round_*/attempt_*/geometry/solid_audit.json'))
    if not paths:
        return None
    audit_path = paths[-1]
    audit = read(audit_path)
    if (audit.get('geometry_passed') is not False or audit.get('complete') is not True
            or audit.get('full_geometry_passed') is not False
            or audit.get('full_geometry_complete') is not True
            or any(audit.get(k) for k in ('pending_fields', 'full_pending_fields', 'skipped_pending_fields'))):
        return None
    pairs, diagnostics = set(), audit.get('diagnostics') or []
    for diagnostic in diagnostics:
        ids, parent = diagnostic.get('entity_ids'), diagnostic.get('support_entity_id')
        if (diagnostic.get('code') not in SUPPORT_CONTACT_CODES
                or not isinstance(ids, list) or len(ids) != 1
                or not isinstance(ids[0], str) or not ids[0]
                or not isinstance(parent, str) or not parent or ids[0] == parent):
            return None
        if diagnostic['code'] == 'support_footprint_outside_region':
            area = diagnostic.get('unsupported_area_m2')
            if type(area) not in (int, float) or not math.isfinite(area) or area <= 0:
                return None
        pairs.add((ids[0], parent))
    if not pairs:
        return None
    attempt = audit_path.parents[1]
    _cleanly_finished_geometry_failure(output, attempt)
    if read(attempt.parent/'result.json').get('command', {}).get('exit_code') != 0:
        raise ValueError('support_contact_native_command_failed')
    joints = sorted(attempt.glob('generated/*/joint_search_report.json'))
    request_path = attempt/'request.json'
    if len(joints) != 1 or not request_path.is_file():
        raise ValueError('support_contact_layout_evidence_missing')
    report, request = read(joints[0]), read(request_path)
    if (report.get('status') != 'feasible' or report.get('passed') is not True
            or report.get('request_sha256') != sha(request_path)):
        raise ValueError('support_contact_layout_report_not_bound')
    entities = {e['entity_id']: e for e in request['entities']}
    for child, parent in pairs:
        if (child not in entities or parent not in entities
                or not any(entities[child].get(k) == parent for k in PARENTS)):
            return None
    result_path, receipt_path = attempt/'geometry/result.json', attempt/'geometry/solid_audit_receipt.json'
    result, receipt = read(result_path), read(receipt_path)
    worker = receipt.get('worker_identity')
    if (result.get('complete') is not True or result.get('geometry_passed') is not False
            or result.get('full_geometry_complete') is not True
            or result.get('full_geometry_passed') is not False
            or any(result.get(k) for k in ('pending_fields', 'full_pending_fields', 'skipped_pending_fields'))
            or result.get('inputs_unchanged') is not True or result.get('diagnostics') != diagnostics
            or receipt.get('exit_code') != 0 or receipt.get('timed_out') is not False
            or receipt.get('cleanup_passed') is not True or receipt.get('cleanup', {}).get('complete') is not True
            or receipt.get('worker_identity_verified') is not True or not worker
            or worker != receipt.get('expected_worker_identity')
            or worker != audit.get('worker_identity') or worker != result.get('worker_identity')):
        raise ValueError('support_contact_saved_audit_incomplete')
    inputs = result.get('input_sha256', {})
    scene = Path(result.get('provenance', {}).get('scene_path', '')).resolve()
    mesh = Path(audit.get('provenance', {}).get('mesh_path', '')).resolve()
    manifest = joints[0].parent/'composition_manifest.runtime.json'
    if (attempt not in scene.parents or attempt not in mesh.parents
            or any(str(p) not in inputs for p in (scene, mesh, manifest, audit_path))
            or result.get('scene_sha256') != inputs.get(str(scene))
            or result.get('manifest_sha256') != inputs.get(str(manifest))
            or audit.get('provenance', {}).get('scene_sha256') != result.get('scene_sha256')
            or audit.get('provenance', {}).get('mesh_sha256') != inputs.get(str(mesh))):
        raise ValueError('support_contact_saved_scene_unbound')
    for path, digest in inputs.items():
        if sha(path) != digest:
            raise ValueError('support_contact_saved_input_changed: '+path)
    evidence_paths = [audit_path, result_path, receipt_path, request_path, joints[0],
                      output/'result.json', output/'chain/result.json', attempt.parent/'result.json']
    return dict(kind=SUPPORT_CONTACT_BASIS, pairs=[list(p) for p in sorted(pairs)],
        path=str(audit_path), sha256=sha(audit_path), attempt=str(attempt),
        report=report, report_path=str(joints[0]), report_sha256=sha(joints[0]),
        request_path=str(request_path), request_sha256=sha(request_path),
        diagnostics=diagnostics, output=str(output),
        evidence_files=[dict(path=str(p), sha256=sha(p)) for p in evidence_paths])


def verify_support_contact_feedback(feedback, selected):
    """Re-read the authoritative artifacts before allocating a replacement."""
    from layout_recovery import read
    replay = find_support_contact_failure(feedback['output'])
    if replay != feedback:
        raise ValueError('support_contact_feedback_changed')
    native = read(feedback['request_path'])
    # Native binding adds fixed placements; it must preserve the selection.
    if ({k: v for k, v in native.items() if k != 'search_constraints'} !=
            {k: v for k, v in selected.items() if k != 'search_constraints'}):
        raise ValueError('support_contact_selected_request_changed')
