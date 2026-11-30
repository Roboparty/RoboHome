"""Native source metadata pruning before preparation, never final admission.

Call inside the existing private read-only source namespace with native helpers
on sys.path. The full native release loader is used once; no prepared pool is
read. None means either no known hard rejection or insufficient metadata, not
qualification. ``check.last_result`` distinguishes those outcomes for audit.
Actual annotation frame, source bytes, fresh geometry, collision and final
native qualification remain mandatory downstream. Published dimensions belong
only to the temporary source metadata view, never to the preparation input.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Mapping
from urllib.parse import urlsplit
from task_candidate_policy import task_candidate_reason


def _members(reader, seen=None):
    seen = set() if seen is None else seen
    if id(reader) in seen:
        return
    seen.add(id(reader))
    if isinstance(getattr(reader, 'by_asset', None), Mapping):
        yield reader
        return
    children = getattr(reader, 'releases', None) or getattr(reader, 'readers', ())
    if isinstance(children, dict):
        children = children.values()
    for child in children:
        yield from _members(child, seen)


def _sha(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value.lower())


def _numbers(value, length, positive=False):
    return (isinstance(value, list) and len(value) == length and
            all(type(v) in (int, float) and math.isfinite(v) and
                (not positive or v > 0) for v in value))


def _hard_reason(reason, candidate):
    """Only immutable source decisions; unknown preparation inputs defer."""
    if not isinstance(reason, str):
        return False
    plain = reason.removeprefix('attribute_evidence:')
    if plain == 'functional_front_conflict' and not candidate.get('canonical_front_axis'):
        return False  # Raw annotation's prior axis has not been hydrated yet.
    if plain.startswith(('functional_front_', 'r9_source_not_qualified:',
                         'source_not_prepared_or_quarantined')):
        return True
    if plain=='functional_front:actual_material_image_evidence_required':
        return True
    return (plain.startswith('semantic_') and plain not in {
        'semantic_source_evidence_unavailable', 'semantic_source_identity_ambiguous'})


def _unscaled_axis_frame(matrix):
    # Arbitrary rotation, scaling, shear and translated origins defer to native
    # staging. A signed-axis permutation preserves the measured canonical axes.
    if not _numbers(matrix, 16) or matrix[12:] != [0, 0, 0, 1]:
        return False
    if any(matrix[i] != 0 for i in (3, 7, 11)):
        return False
    rows = [matrix[i:i+3] for i in (0, 4, 8)]
    return (all(sum(v != 0 for v in row) == 1 and all(v in (-1, 0, 1) for v in row) for row in rows)
            and all(sum(rows[i][j] != 0 for i in range(3)) == 1 for j in range(3)))


def _source_size_pin_compatible(request, entity, candidate):
    pin = next((r for r in request.get('furniture', [])
                if r.get('entity_id') == entity.get('entity_id')), {})
    # Compact discovery cannot resolve an explicitly pinned prepared variant.
    if pin.get('record_id') or pin.get('candidate_record_ids'):
        return False
    expected = dict(source_sha256=candidate['asset_sha256'],
                    asset_sha256=candidate['asset_sha256'],
                    runtime_sha256=candidate['runtime_sha256'],
                    canonical_transform=candidate['canonical_transform'])
    return all(not pin.get(key) or pin[key] == value for key, value in expected.items())


def build_precheck(runtime, *, session=None):
    """Return check(hit, request, entity) -> native hard reason or None.

    Loader/configuration failures propagate to the controller; they must not
    silently remove every candidate. No native style switch is introduced.
    User pins are enforced by the controller. Appearance observation hashes,
    when present, constrain this lookup to the same observed source variant.
    """
    from style_attribute_consumer import load_attribute_releases
    from semantic_eligibility import source_semantic_evidence, candidate_suitability
    from joint_layout import annotation_blocker_reason

    reader = (session.attribute_reader(runtime, load_attribute_releases)
              if session is not None else load_attribute_releases(runtime['attribute_release']))
    members = list(_members(reader))
    if not members:
        raise ValueError('source_precheck_release_has_no_source_asset_index')

    def check(hit, request, entity):
        audit = dict(asset_id=hit['asset_id'], entity_id=entity.get('entity_id'),
            status='deferred', reason=None, appearance_qualified=False,
            current_bytes_verified=False, geometry_qualified=False,
            collision_qualified=False, scope='source_attribute_metadata_only')
        check.last_result = audit

        def finish(reason=None, status='deferred'):
            audit.update(status=status, reason=reason)
            return reason if status == 'rejected' else None

        # Mirror the native staging entry check before source hashing/Blender.
        # It is computed from the actual annotation, not guessed from a filename.
        view = None
        raw = hit.get('raw_record_json')
        metadata = (json.loads(raw) if isinstance(raw, str) else hit.get('source_admission_metadata')
                    if hit.get('source_admission_projection') == 'native_annotation_entry_v1' else None)
        if isinstance(metadata, dict):
            from annotation_retrieval import build_candidate
            view = build_candidate(metadata, role=entity.get('procedural_kind') or
                                   entity.get('category') or entity.get('role'))
            blockers = set(view.get('annotation_replacement_blockers') or []) - {'placement_direction_unresolved'}
            if blockers:
                return finish('source_precheck_native_placement_metadata_pending:'+
                              ','.join(sorted(blockers)), 'rejected')

        observation = hit.get('appearance_observation') or {}
        source_sha = observation.get('source_sha256')
        runtime_sha = observation.get('runtime_sha256')
        bound = bool(source_sha or runtime_sha)
        if bound and not (_sha(source_sha) and _sha(runtime_sha)):
            return finish('source_precheck_observed_identity_incomplete')
        matches = []
        identity_pending = False
        for member in members:
            for row in member.by_asset.get(hit['asset_id'], []):
                identity = row.get('identity') or {}
                source = (identity.get('source') or {}).get('value') or {}
                target = (identity.get('runtime') or {}).get('value') or {}
                if not isinstance(source, dict) or not isinstance(target, dict):
                    identity_pending = True
                    continue
                if any((identity.get(k) or {}).get('status') not in {'verified', 'measured'}
                       for k in ('source', 'runtime')) or not (_sha(source.get('sha256')) and _sha(target.get('sha256'))):
                    identity_pending = True
                if bound and (source.get('sha256') != source_sha or target.get('sha256') != runtime_sha):
                    continue
                matches.append((member, row))
        if not matches:
            if identity_pending:
                return finish('source_precheck_identity_metadata_pending')
            if bound and any(m.by_asset.get(hit['asset_id']) for m in members):
                return finish('source_precheck_observed_variant_missing', 'rejected')
            return finish('source_precheck_source_metadata_unavailable')
        if len(matches) != 1:
            # The raw annotation's transform and explicit request source pins
            # are resolved by native staging. Compact metadata cannot establish
            # that every variant is invalid, so preserve the source for it.
            return finish('source_precheck_identity_ambiguous')
        member, row = matches[0]
        audit['source_release_record_id'] = row.get('record_id')
        identity = row.get('identity') or {}
        for name in ('source', 'runtime', 'canonical_transform'):
            field = identity.get(name) or {}
            if field.get('status') not in {'verified', 'measured'} or not isinstance(field.get('value'), dict):
                return finish('source_precheck_identity_metadata_pending')
        source, target, transform = (identity[k]['value'] for k in ('source', 'runtime', 'canonical_transform'))
        matrix = transform.get('matrix_row_major')
        if (not _sha(source.get('sha256')) or not _sha(target.get('sha256')) or
                not source.get('uri') or not target.get('uri') or not _numbers(matrix, 16)):
            return finish('source_precheck_identity_metadata_incomplete')
        # Runtime format is handled by the actual source importer. USD and GLB
        # both proceed to byte-bound native geometry and collision checks.
        geometry = (row.get('attributes') or {}).get('geometry') or {}
        value = geometry.get('value')
        dims = value.get('dimensions_xyz_m') if isinstance(value, dict) else None
        if geometry.get('status') not in {'verified', 'measured'} or not _numbers(dims, 3, True):
            return finish('source_precheck_geometry_metadata_pending')
        candidate = dict(asset_id=row['asset_id'], canonical_path=source['uri'],
            runtime_path=target['uri'], asset_sha256=source['sha256'],
            runtime_sha256=target['sha256'], canonical_transform=copy.deepcopy(matrix),
            dimensions_m=copy.deepcopy(dims), provisional_geometry_dimensions=True,
            canonical_front_axis=hit.get('canonical_front_axis'),
            annotation_replacement_blockers=copy.deepcopy(hit.get('annotation_replacement_blockers', [])))
        candidate['pool_candidate_key'] = hashlib.sha256(json.dumps([
            candidate['asset_id'], candidate['asset_sha256'], candidate['runtime_sha256'],
            matrix, row.get('record_id')], sort_keys=True).encode()).hexdigest()
        audit.update(source_sha256=source['sha256'], runtime_sha256=target['sha256'],
                     canonical_transform=copy.deepcopy(matrix))
        consumer = reader if callable(getattr(reader, 'consume', None)) else member
        try:
            # The native task/semantic/front policies and attribute consumers
            # only read request branches. Keep a local top-level view instead
            # of copying the whole scene for every source candidate. Entity,
            # candidate and returned audit evidence remain independent copies.
            context, actual_request = copy.deepcopy(entity), dict(request)
            source_evidence = source_semantic_evidence(consumer, candidate, verify_files=False)
            reason = task_candidate_reason(context, candidate, actual_request, source_evidence,
                                           metadata_only=True)
            if reason:
                return finish(reason, 'rejected')
            reason = candidate_suitability(context, candidate, actual_request, source_evidence)
            if reason:
                return finish(reason, 'rejected' if _hard_reason(reason, candidate) else 'deferred')
            evidence, reason = consumer.consume(candidate, actual_request, context, verify_files=False)
            if reason:
                return finish(reason, 'rejected' if _hard_reason(reason, candidate) else 'deferred')
            if evidence is None:
                return finish('source_precheck_native_evidence_pending')
            reason = annotation_blocker_reason(candidate, evidence, consumer,
                                               request=actual_request, entity=context)
            if reason:
                return finish(reason)  # Hydrated annotation/preparation remains authoritative.
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return finish('source_precheck_metadata_pending:'+type(exc).__name__+': '+str(exc))
        from furnishing_suitability import outdoor_table_size_rejection
        # Native source_attribute_consumer accepts at most 2 mm measurement
        # discrepancy. Only reject if even that smaller native readback fails
        # the exact same gate; borderline candidates still get prepared.
        size_reason = outdoor_table_size_rejection(entity, [max(0., d-.002) for d in dims])
        # Discovery dimensions alone cannot reject a source. Require a unique
        # measured release, exact observed identity/frame and current bytes.
        if (size_reason and bound and isinstance(view, dict)
                and view.get('canonical_transform') == matrix
                and _unscaled_axis_frame(matrix)
                and _source_size_pin_compatible(request, entity, candidate)):
            try:
                verified, verification_reason = consumer.consume(
                    candidate, actual_request, context, verify_files=True)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                audit['dimension_precheck'] = dict(status='deferred', reason=type(exc).__name__+': '+str(exc))
            else:
                if (verification_reason is None and isinstance(verified, dict)
                        and verified.get('evidence_verification') == 'current_bytes_verified'
                        and verified.get('match_status') == 'exact_source_runtime_and_canonical_frame'):
                    audit.update(current_bytes_verified=True, dimension_precheck=dict(
                        status='rejected', reason=size_reason,
                        measured_dimensions_xyz_m=copy.deepcopy(dims),
                        source_release_record_id=row.get('record_id'),
                        scope='same_source_runtime_and_unscaled_axis_canonical_frame',
                        rule='furnishing_suitability.outdoor_table_size_rejection',
                        final_native_checks_preserved=True))
                    return finish(size_reason, 'rejected')
                audit['dimension_precheck'] = dict(status='deferred',
                    reason=verification_reason or 'current_source_geometry_not_verified')
        return finish(status='metadata_precheck_passed')

    check.last_result = None
    return check
