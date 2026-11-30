"""Consume a source catalog without promoting unknown fields to qualifications.

The source catalog and prepared pool have distinct record identities. Match the
actual source/runtime bytes and canonical frame; preserve producer rows verbatim.
Prepared geometry remains authoritative for layout and contact. A catalog entry
with a negative usability decision excludes the old prepared candidate.
"""
import math
import json
from pathlib import Path
from functional_front_policy import requires_qualified_front, has_facing_relation
from semantic_eligibility import candidate_suitability, source_semantic_evidence


ARTICULATION_KIND = 'articulation_kinematic_transfer'
ARTICULATION_SCHEMA = 'rhg.functional_front_evidence.articulation.v1'
ARTICULATION_KEY = 'articulation_front_certificate'
ARTICULATION_FRAME = 'canonical right-handed Z-up; positive axis points outward from access face'
ARTICULATION_MAX_CHAMFER = .005      # point-cloud Chamfer distance / bounding-box diagonal
ARTICULATION_MIN_VOTE_SHARE = .8     # share of horizontal joint motions agreeing inside one URDF
ARTICULATION_MIN_AGREEMENT = 1.      # share of matched URDFs agreeing on the axis
AUTHORED_KIND = 'authored_source_front'
AUTHORED_SCHEMA = 'rhg.functional_front_evidence.authored.v1'
AUTHORED_KEY = 'authored_front_certificate'
AUTHORED_TABLE_KEY = 'authored_front_table'
PRIOR_KIND = 'authoring_convention_prior'
PRIOR_SCHEMA = 'rhg.functional_front_evidence.convention_prior.v1'
PRIOR_KEY = 'convention_prior_certificate'
PRIOR_TABLE_KEY = 'convention_prior_table'
PRIOR_MIN_N = 25
PRIOR_MIN_ACCURACY = .97
PRIOR_STANDARD_MATRIX = [1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1]
SAMPLED_KIND = 'sampled_vlm_review'
SAMPLED_SCHEMA = 'rhg.functional_front_evidence.sampled_review.v1'
SAMPLED_KEY = 'sampled_review_certificate'
SAMPLED_TABLE_KEY = 'sampled_review_table'
SAMPLED_MIN_DECIDED = 20
SAMPLED_MAX_ERROR = .02
NONVISUAL_KINDS = {ARTICULATION_KIND: (ARTICULATION_SCHEMA, ARTICULATION_KEY),
                   AUTHORED_KIND: (AUTHORED_SCHEMA, AUTHORED_KEY),
                   PRIOR_KIND: (PRIOR_SCHEMA, PRIOR_KEY),
                   SAMPLED_KIND: (SAMPLED_SCHEMA, SAMPLED_KEY)}


def authored_axis(matrix, up, front):
    """Rotate the dataset-authored up/front vectors into the canonical frame and return the horizontal front axis."""
    rotation = [[matrix[0], matrix[1], matrix[2]], [matrix[4], matrix[5], matrix[6]], [matrix[8], matrix[9], matrix[10]]]
    def rotate(vector):
        return [sum(rotation[i][j] * vector[j] for j in range(3)) for i in range(3)]
    for vector in (up, front):
        if (not isinstance(vector, list) or len(vector) != 3
                or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in vector)):
            raise ValueError('functional_front_authored_vector_invalid')
    canonical_up, canonical_front = rotate(up), rotate(front)
    if canonical_up[2] < .98:
        raise ValueError('functional_front_authored_up_not_canonical_z')
    if abs(canonical_front[2]) > .1:
        raise ValueError('functional_front_authored_front_not_horizontal')
    index = 0 if abs(canonical_front[0]) >= abs(canonical_front[1]) else 1
    if abs(canonical_front[index]) < .9:
        raise ValueError('functional_front_authored_front_not_axis_aligned')
    return ('+' if canonical_front[index] > 0 else '-') + 'XY'[index]


def validate_authored_certificate(row, certificate, axis, matrix):
    """Dataset-authored front (objects.csv up/front), re-derived here; never visual and never verified."""
    if certificate.get('evidence_kind') != AUTHORED_KIND or certificate.get('review_status') != 'inferred':
        raise ValueError('functional_front_authored_certificate_unqualified')
    authored = certificate.get('authored')
    if not isinstance(authored, dict):
        raise ValueError('functional_front_authored_record_missing')
    table = row['evidence_registry'].get(AUTHORED_TABLE_KEY)
    if (not table or table.get('kind') != 'source_authored_front_table'
            or table.get('sha256') != authored.get('table_sha256')):
        raise ValueError('functional_front_authored_table_evidence_mismatch')
    if authored.get('row_id') != str(row['asset_id']).rsplit('/', 1)[-1]:
        raise ValueError('functional_front_authored_row_identity_mismatch')
    if authored_axis(matrix, authored.get('up'), authored.get('front')) != axis:
        raise ValueError('functional_front_authored_axis_mismatch')


def validate_articulation_certificate(row, certificate, axis):
    """Operation-side front transferred from a geometry-matched articulated model.

    Never visual evidence and never a human review: status stays 'inferred'.
    """
    if certificate.get('evidence_kind') != ARTICULATION_KIND or certificate.get('review_status') != 'inferred':
        raise ValueError('functional_front_articulation_certificate_unqualified')
    transfer = certificate.get('transfer')
    if not isinstance(transfer, dict) or transfer.get('front_axis') != axis:
        raise ValueError('functional_front_articulation_axis_mismatch')
    matches = transfer.get('matches')
    if not isinstance(matches, list) or not matches:
        raise ValueError('functional_front_articulation_matches_missing')
    for number, match in enumerate(matches):
        chamfer, share = match.get('chamfer_over_bbox_diag'), match.get('vote_share')
        if (not isinstance(chamfer, (int, float)) or not math.isfinite(chamfer) or chamfer > ARTICULATION_MAX_CHAMFER
                or not isinstance(share, (int, float)) or not math.isfinite(share) or share < ARTICULATION_MIN_VOTE_SHARE
                or match.get('axis') != axis):
            raise ValueError('functional_front_articulation_match_unqualified')
        item = row['evidence_registry'].get('articulation_urdf_' + str(number))
        if not item or item.get('sha256') != match.get('urdf_sha256') or item.get('kind') != 'source_articulation_urdf':
            raise ValueError('functional_front_articulation_urdf_evidence_mismatch')
    agreement = transfer.get('agreement')
    if not isinstance(agreement, (int, float)) or not math.isfinite(agreement) or agreement < ARTICULATION_MIN_AGREEMENT:
        raise ValueError('functional_front_articulation_disagreement')


def validate_prior_certificate(row, certificate, axis, matrix):
    """Statistical authoring-convention prior: never per-asset evidence, never visual, never verified.

    Accepted only for a category whose independently certified fronts (dataset-authored or articulation) in the same
    canonical-frame population agree with this axis at least PRIOR_MIN_ACCURACY over at least PRIOR_MIN_N assets."""
    if certificate.get('evidence_kind') != PRIOR_KIND or certificate.get('review_status') != 'inferred':
        raise ValueError('functional_front_prior_certificate_unqualified')
    if matrix != PRIOR_STANDARD_MATRIX:
        raise ValueError('functional_front_prior_population_mismatch')
    prior = certificate.get('prior')
    if not isinstance(prior, dict) or prior.get('axis') != axis:
        raise ValueError('functional_front_prior_axis_mismatch')
    n, correct = prior.get('n'), prior.get('correct')
    if (isinstance(n, bool) or isinstance(correct, bool) or not isinstance(n, int) or not isinstance(correct, int)
            or n < PRIOR_MIN_N or not 0 <= correct <= n or correct / n < PRIOR_MIN_ACCURACY):
        raise ValueError('functional_front_prior_statistics_unqualified')
    table = row['evidence_registry'].get(PRIOR_TABLE_KEY)
    if (not table or table.get('kind') != 'source_convention_prior_statistics'
            or table.get('sha256') != prior.get('table_sha256')):
        raise ValueError('functional_front_prior_table_evidence_mismatch')


def sampled_error_estimate(strata):
    """Population-weighted error rate of a stratified human-reviewed sample; every stratum needs a decided answer."""
    population = 0
    weighted = 0.
    for stratum in strata:
        pop, decided, wrong = stratum.get('population'), stratum.get('decided'), stratum.get('wrong')
        if any(isinstance(v, bool) or not isinstance(v, int) for v in (pop, decided, wrong)) or pop < 1 or decided < 1 or not 0 <= wrong <= decided:
            raise ValueError('functional_front_sampled_stratum_invalid')
        population += pop
        weighted += pop * wrong / decided
    return weighted / population


def validate_sampled_certificate(row, certificate, axis):
    """Front proposed by a vision-language vote and accepted for a whole category because a stratified human check
    of that category measured an error rate at or below SAMPLED_MAX_ERROR. Never verified, never per-asset."""
    if certificate.get('evidence_kind') != SAMPLED_KIND or certificate.get('review_status') != 'inferred':
        raise ValueError('functional_front_sampled_certificate_unqualified')
    vlm = certificate.get('vlm')
    if not isinstance(vlm, dict) or vlm.get('axis') != axis:
        raise ValueError('functional_front_sampled_axis_mismatch')
    sample = certificate.get('sample')
    if not isinstance(sample, dict) or not isinstance(sample.get('strata'), list) or not sample['strata']:
        raise ValueError('functional_front_sampled_statistics_missing')
    decided = sum(x.get('decided', 0) for x in sample['strata'] if isinstance(x.get('decided'), int) and not isinstance(x.get('decided'), bool))
    estimate = sampled_error_estimate(sample['strata'])
    reported = sample.get('estimated_error')
    if (decided < SAMPLED_MIN_DECIDED or not isinstance(reported, (int, float)) or not math.isfinite(reported)
            or abs(reported - estimate) > 1e-9 or estimate > SAMPLED_MAX_ERROR or not sample.get('seed')):
        raise ValueError('functional_front_sampled_statistics_unqualified')
    table = row['evidence_registry'].get(SAMPLED_TABLE_KEY)
    if (not table or table.get('kind') != 'source_sampled_review_table'
            or table.get('sha256') != sample.get('table_sha256')):
        raise ValueError('functional_front_sampled_table_evidence_mismatch')


def validate_front_certificate(reader, row, front, axis, source, runtime, transform):
    key = front.get('certificate') if isinstance(front,dict) else None
    kind = front.get('evidence_kind') if isinstance(front,dict) else None
    articulation = kind in NONVISUAL_KINDS
    if not key:
        if articulation:
            raise ValueError('functional_front_articulation_certificate_required')
        return  # Earlier scoped visual reviews retain their original evidence contract.
    ref = row['evidence_registry'][key]
    cache = getattr(reader, '_front_certificates', None)
    if cache is None:
        cache = reader._front_certificates = {}
    if ref['sha256'] not in cache:
        cache[ref['sha256']] = json.loads(Path(ref['uri']).read_text())
    certificate = cache[ref['sha256']]
    expected = {'schema':NONVISUAL_KINDS[kind][0] if articulation else 'rhg.functional_front_evidence.v1', 'record_id':row['record_id'],
                'asset_id':row['asset_id'], 'source_sha256':source['sha256'],
                'runtime_sha256':runtime['sha256'], 'canonical_transform':transform['matrix_row_major'],
                'canonical_axis':axis, 'scene_yaw_already_applied':False, 'geometry_changed':False}
    if any(certificate.get(k) != value for k,value in expected.items()):
        raise ValueError('functional_front_certificate_identity_or_frame_mismatch')
    if certificate.get('review_status') not in {'inferred','verified','measured'}:
        raise ValueError('functional_front_certificate_unqualified')
    if kind == ARTICULATION_KIND:
        validate_articulation_certificate(row, certificate, axis)
    elif kind == AUTHORED_KIND:
        validate_authored_certificate(row, certificate, axis, transform['matrix_row_major'])
    elif kind == PRIOR_KIND:
        validate_prior_certificate(row, certificate, axis, transform['matrix_row_major'])
    elif kind == SAMPLED_KIND:
        validate_sampled_certificate(row, certificate, axis)


def qualified_front_value(reader, row, source, runtime, transform):
    field = row['attributes']['functional_front']
    raw = field.get('value')
    kind = raw.get('evidence_kind') if isinstance(raw,dict) else None
    articulation = kind in NONVISUAL_KINDS
    front = reader.field(row,'attributes','functional_front',{'verified','measured','inferred'},visual=not articulation)
    if not isinstance(front,dict):
        raise ValueError('functional_front_payload_unqualified')
    visual = front.get('visual') or {}
    axis = visual.get('axis') or front.get('axis')
    if axis not in {'+X','-X','+Y','-Y','radial','no_unique_front'}:
        raise ValueError('functional_front_axis_unqualified')
    if articulation:
        # A kinematic operation side is always one concrete horizontal side.
        if axis not in {'+X','-X','+Y','-Y'}:
            raise ValueError('functional_front_axis_unqualified')
        if (front.get('axis_frame') != ARTICULATION_FRAME or front.get('certificate') != NONVISUAL_KINDS[kind][1]
                or NONVISUAL_KINDS[kind][1] not in field['evidence']):
            raise ValueError('functional_front_frame_unqualified')
    else:
        labelled = front.get('axis_frame') == 'labelled_canonical_camera_frame'
        independent = (front.get('axis_frame') == 'canonical right-handed Z-up; positive axis points outward from access face'
                       and front.get('independent_visual_axis') == axis
                       and 'independent_visual_audit' in field['evidence'])
        if not (labelled or independent):
            raise ValueError('functional_front_frame_unqualified')
    confidence = visual.get('confidence',field.get('confidence'))
    if not isinstance(confidence,(int,float)) or not math.isfinite(confidence) or not .9 <= confidence <= 1:
        raise ValueError('functional_front_confidence_unavailable')
    validate_front_certificate(reader,row,front,axis,source,runtime,transform)
    return front,axis


def source_rows(reader, candidate):
    rows = reader.by_asset.get(candidate['asset_id'], [])
    matched = []
    for row in rows:
        identity = row.get('identity', {})
        source = identity.get('source', {}).get('value') or {}
        runtime = identity.get('runtime', {}).get('value') or {}
        transform = identity.get('canonical_transform', {}).get('value') or {}
        if (source.get('sha256') == candidate.get('asset_sha256')
                and runtime.get('sha256') == (candidate.get('runtime_sha256') or candidate.get('asset_sha256'))
                and transform.get('matrix_row_major') == candidate.get('canonical_transform')):
            matched.append(row)
    if len(matched) > 1:
        return None, 'attribute_source_identity_ambiguous'
    if not matched:
        return None, 'attribute_source_or_canonical_frame_mismatch' if rows else 'outside_attribute_release_scope'
    return matched[0], None


def consume(reader, candidate, request, entity, verify_files):
    key = candidate.get('pool_candidate_key')
    row, reason = source_rows(reader, candidate)
    base = {'pool_candidate_key': key, 'release_sha256': reader.sha256,
            'scope_sha256': reader.scope, 'release_status': reader.delivery['status'],
            'release_name': reader.delivery['release'], 'cost': 0., 'features': {},
            'physical_qualification': 'not_established_by_attributes'}
    if reason == 'outside_attribute_release_scope':
        return None, reason
    if reason:
        return None, reason
    try:
        reader.verify_files = verify_files
        semantic_evidence = source_semantic_evidence(reader,candidate,verify_files=verify_files)
        semantic_reason = candidate_suitability(entity,candidate,request,semantic_evidence)
        if semantic_reason:
            return None, semantic_reason
        if row['processing']['pool_status'] != 'prepared':
            raise ValueError('r9_source_not_qualified:'+row['processing']['pool_status'])
        source = reader.field(row, 'identity', 'source', {'verified','measured'})
        runtime = reader.field(row, 'identity', 'runtime', {'verified','measured'})
        transform = reader.field(row, 'identity', 'canonical_transform', {'verified','measured'})
        if (transform.get('units'),transform.get('up_axis'),transform.get('handedness')) != ('m','Z','right'):
            raise ValueError('unsupported_canonical_frame')
        if verify_files:
            for path, expected in ((candidate['canonical_path'], source['sha256']),
                                   (candidate.get('runtime_path') or candidate['canonical_path'], runtime['sha256'])):
                if reader.memo.digest(path) != expected:
                    raise ValueError('selected_source_bytes_changed')
        dependencies = reader.field(row,'identity','dependencies',{'verified','measured'})
        if not isinstance(dependencies,list):
            raise ValueError('unsupported_dependency_records')
        if verify_files:
            for dependency in dependencies:
                if reader.memo.digest(dependency['uri']) != dependency['sha256']:
                    raise ValueError('source_dependency_bytes_changed')
        geom = reader.field(row, 'attributes', 'geometry', {'verified','measured'})
        dims = geom['dimensions_xyz_m']
        if len(dims) != 3 or any(abs(a-b) > .002 for a,b in zip(dims,candidate['dimensions_m'])):
            raise ValueError('measured_dimensions_mismatch')
        reader.field(row, 'attributes', 'quality', {'verified','measured'})
        fields = ['identity.source','identity.runtime','identity.canonical_transform','geometry','quality']
        opening=row['attributes'].get('opening_envelope',{})
        if (opening.get('status') in {'verified','measured'} and
                isinstance(opening.get('value'),dict) and
                opening['value'].get('schema')=='rhg.opening_swept_volumes.v1'):
            reader.field(row,'attributes','opening_envelope',{'verified','measured'})
            fields.append('opening_envelope')
        warnings = []
        front_field = row['attributes']['functional_front']
        front = front_field.get('value') or {}
        visual = (front.get('visual') or {}) if isinstance(front,dict) else {}
        axis = visual.get('axis') or (front.get('axis') if isinstance(front,dict) else front)
        prior = (candidate.get('functional_front_resolution') or {}).get('prior_axis', candidate.get('canonical_front_axis'))
        resolution = {'status':front_field['status'],'prior_axis':prior,
                      'semantic_front_verified':False,'geometry_transform_changed':False,
                      'qualification_required':requires_qualified_front(request,entity)}
        if front_field['status'] in {'verified','measured','inferred'} and axis in {'+X','-X','+Y','-Y'}:
            front,axis=qualified_front_value(reader,row,source,runtime,transform)
            policy = request.get('functional_front_policy','prefer_visual')
            if policy == 'legacy_strict' and axis != prior:
                raise ValueError('functional_front_conflict')
            resolution.update(status='inferred',effective_axis=axis,visual_axis=axis,policy=policy,
                axis_frame=front['axis_frame'],source_sha256=source['sha256'],runtime_sha256=runtime['sha256'],
                canonical_transform=transform['matrix_row_major'],extra_rotation_applied=False,
                resolution='visual_priority_over_prior_declaration' if axis!=prior else 'consistent_with_prior_declaration')
            fields.append('functional_front')
        elif front_field['status'] in {'verified','measured','inferred'} and axis in {'radial','no_unique_front'}:
            front,axis=qualified_front_value(reader,row,source,runtime,transform)
            if has_facing_relation(request,entity):
                raise ValueError('functional_front_unique_axis_required_by_faces_relation')
            resolution['status']='no_unique_front'
            fields.append('functional_front_no_unique_axis')
        else:
            if requires_qualified_front(request,entity):
                raise ValueError('functional_front_'+front_field['status'])
            warnings.append('functional_front_'+front_field['status']+':prepared_axis_retained_without_semantic_certification')
        reader.used[key] = row
        return dict(base,record_id=row['record_id'],match_status='exact_source_runtime_and_canonical_frame',
            evidence_verification='current_bytes_verified' if verify_files else 'sealed_release_metadata_only_pending_selection',
            field_statuses={k:v['status'] for k,v in row['attributes'].items()},
            unknown_fields={k:v['status'] for k,v in row['attributes'].items() if v['status'] in {'unknown','conflict','failed'}},
            consumed_fields=fields+['source_semantics'],warnings=warnings,functional_front_resolution=resolution,
            source_semantic_evidence=semantic_evidence,
            measured_geometry=geom,measured_support_planes=[],scope=row['scope']['value']), None
    except (ValueError,KeyError,TypeError,OSError) as error:
        return None, 'attribute_evidence:'+str(error)
