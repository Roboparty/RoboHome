"""Source semantic exclusions shared by candidate domains and final binding.

This is a semantic suitability gate, not a physical function certification.
Original producer fields are retained without changing the frozen catalogs.
"""
import copy
import re


def _text(value):
    if isinstance(value, (dict, list, tuple)):
        return ' '.join(_text(v) for v in (value.values() if isinstance(value, dict) else value))
    return str(value or '').lower().replace('_', ' ').replace('-', ' ')


def _matches(pattern, value):
    return re.search(pattern, _text(value)) is not None


def source_semantic_evidence(reader, candidate, *, verify_files=False):
    """Return original source hints from an exact source/runtime/frame match.

Works with AttributeRelease and AttributeReleaseSet, including the style path
which does not delegate to source_attribute_consumer.consume.
    """
    if reader is None:
        return copy.deepcopy(candidate.get('source_semantic_evidence') or {})
    from source_attribute_consumer import source_rows
    releases = getattr(reader, 'releases', [reader])
    matches = [(release, row) for release in releases
               if hasattr(release, 'by_asset')
               for row in [source_rows(release, candidate)[0]] if row is not None]
    if len(matches) != 1:
        return {'qualification_error': 'semantic_source_identity_ambiguous' if matches
                else 'semantic_source_evidence_unavailable'}
    release, row = matches[0]
    attributes = row.get('attributes') or {}
    pose = attributes.get('pose_qualification') or {}
    authored = (pose.get('provenance') or {}).get('authored_orientation_readback') or {}
    refs = {key: ref for key, ref in row.get('evidence_registry', {}).items()
            if key in {'authored_semantic_record', 'authored_semantic_csv', 'direct_scope'}}
    if verify_files:
        for ref in refs.values():
            if release.memo.digest(ref['uri']) != ref['sha256']:
                raise ValueError('semantic_source_evidence_bytes_changed')
    identity = row.get('identity') or {}
    return copy.deepcopy({'schema':'rhg.source_semantic_evidence.v1',
        'asset_id':row['asset_id'], 'record_id':row['record_id'],
        'source_sha256':(identity.get('source', {}).get('value') or {}).get('sha256'),
        'runtime_sha256':(identity.get('runtime', {}).get('value') or {}).get('sha256'),
        'canonical_transform':(identity.get('canonical_transform', {}).get('value') or {}).get('matrix_row_major'),
        'authored_source':authored,
        'semantic_role':(attributes.get('semantic_role') or {}).get('value') or {},
        'import_scope':(row.get('scope') or {}).get('value') or {},
        'evidence_references':refs,
        'evidence_verification':'current_bytes_verified' if verify_files else 'sealed_release_metadata',
        'physical_function_certified':False})


def _evidence(candidate, evidence):
    if evidence and 'source_semantic_evidence' in evidence:
        evidence = evidence['source_semantic_evidence']
    return evidence or candidate.get('source_semantic_evidence') or (
        candidate.get('style_attribute_consumption') or {}).get('source_semantic_evidence') or {}


def _authored_source(candidate, evidence):
    authored = evidence.get('authored_source')
    if authored:
        return authored
    metadata = candidate.get('source_record_metadata') or {}
    return dict(metadata, **(metadata.get('metadata') or {}))


def bed_source_reason(candidate, evidence=None):
    """Reject source class/name conflicts before any downstream bed alias."""
    evidence = _evidence(candidate, evidence)
    if evidence.get('qualification_error'):
        return evidence['qualification_error']
    if evidence.get('asset_id') and evidence['asset_id'] != candidate.get('asset_id'):
        return 'semantic_source_identity_mismatch'
    for key in ('source_sha256', 'runtime_sha256'):
        actual = candidate.get('asset_sha256' if key == 'source_sha256' else key)
        if actual and evidence.get(key) and actual != evidence[key]:
            return 'semantic_source_identity_mismatch'
    authored = _authored_source(candidate, evidence)
    classes = [authored.get(k) for k in ('wordnet_synset', 'wnsynsetkey', 'source_category', 'main_category', 'main_wnsynsetkey')]
    if _matches(r'\b(?:chaise longue|chair|armchair|sofa|couch|lounger|recliner|bench|stool)(?:\b|\.)', classes):
        return 'semantic_source_class_conflicts_with_bed'
    for value in classes:
        if not isinstance(value, str) or not value.strip():
            continue
        stem = _text(value).split('.')[0].strip()
        if stem in {'furniture','furniture set','object','physical entity','unknown'}:
            continue
        if not re.search(r'\b(?:beds?|bedsteads?|bedframes?|bed frames?|cribs?|cots?|bassinets?|cradles?)\b', stem):
            return 'semantic_source_class_conflicts_with_bed'
    names = [authored.get(k) for k in ('source_name', 'name', 'display_name')]
    names += [candidate.get(k) for k in ('display_name', 'category', 'normalized_category')]
    role = evidence.get('semantic_role') or {}
    names += [role.get(k) for k in ('contextual_category', 'model_primary_category', 'subtype_refinement_reason')]
    if _matches(r'\b(?:loungers?|chaise(?: longue)?|recliners?|sunbeds?|sun beds?|deck chairs?|poolside beds?|hammocks?|sofa beds?|daybeds?|(?:dog|cat|pet) beds?)\b', names):
        return 'semantic_non_sleeping_bed_subtype'
    if _matches(r'\b(?:bedside|nightstands?|bed ?sheets?|bedcovers?|bed rails?)\b', names):
        return 'semantic_bed_component_or_accessory'
    source_names = [authored.get(k) for k in ('source_name', 'name', 'display_name')]
    if not any(source_names):
        source_names = [candidate.get('display_name')]
    if (_matches(r'\bheadboards?\b', source_names)
            and not _matches(r'\b(?:beds?|bedsteads?)\b', source_names)
            and authored.get('wordnet_synset') != 'bed.n.01'):
        return 'semantic_bed_component_or_accessory'
    scope = evidence.get('import_scope') or {}
    # hasMultipleObjects/compound_set alone also describe assembled bed+bedding.
    # Only reject an explicitly detached, unqualified member, never the whole
    # measured import merely because the historical scope says compound_set.
    if isinstance(scope, dict) and scope.get('kind') in {'component', 'member', 'component_only', 'separate_member'} and not scope.get('separate_member_placement_qualified'):
        return 'semantic_unqualified_component_scope'
    return None


def child_sleeping_requested(entity, request):
    """Read only this entity/room's explicit request, never global task prose."""
    eid, room = entity.get('entity_id'), entity.get('room_id') or entity.get('room')
    rows = [entity]
    for key in ('furniture', 'entities', 'rooms', 'room_program'):
        values = request.get(key) or []
        if isinstance(values, dict):
            values = [dict(v, room_id=k) for k, v in values.items() if isinstance(v, dict)]
        for row in values:
            if isinstance(row, dict) and ((eid and row.get('entity_id') == eid)
                    or (room and (row.get('room_id') or row.get('id')) == room and not row.get('entity_id'))):
                rows.append(row)
    population = [row.get(k) for row in rows for k in ('sleeping_population', 'occupant_type', 'intended_user', 'age_group')]
    if _matches(r'\b(?:adult|adults|ordinary|master)\b', population):
        return False
    if _matches(r'\b(?:child|children|kids?|toddler|infant|baby|nursery)\b', population):
        return True
    local = [row.get(k) for row in rows for k in ('room_id','room','room_type','room_name','name','requested_subtype','bed_subtype')]
    return _matches(r'\b(?:child|children|kids?|toddler|infant|baby|nursery)\b', local)


COOKING_SLOT_DENIED_CLASSES = (r'\b(?:rugs?|carpets?|cushions?|pillows?|clocks?|mirrors?|radiators?|cups?|baskets?|beds?|'
                                r'dressers?|wardrobes?|lamps?|lights?|kitchenware|decorative(?: object)?s?|furniture)\b')
COOKING_SLOT_ALLOWED_CLASSES = r'\b(?:cooktops?|stove(?:tops?)?s?|cookers?|ranges?|hobs?|burners?)\b'
COOKING_SOURCE_CONFLICTS = r'\b(?:dishwashers?|washing machines?|microwaves?|(?:range|cooker|extractor) hoods?|cabinets?|kitchen cabinets?)\b'


def cooktop_source_reason(candidate, evidence=None):
    """Source function takes precedence over inferred catalog labels.

    A surface cooking slot may use a combined range and oven, but an oven
    alone does not satisfy it. Missing source semantics remain unknown.
    """
    evidence = _evidence(candidate, evidence)
    if evidence.get('qualification_error'):
        return evidence['qualification_error']
    if evidence.get('asset_id') and evidence['asset_id'] != candidate.get('asset_id'):
        return 'semantic_source_identity_mismatch'
    for key in ('source_sha256', 'runtime_sha256'):
        actual = candidate.get('asset_sha256' if key == 'source_sha256' else key)
        if actual and evidence.get(key) and actual != evidence[key]:
            return 'semantic_source_identity_mismatch'
    authored = _authored_source(candidate, evidence)
    classes = [authored.get(k) for k in ('wordnet_synset', 'wnsynsetkey', 'source_category', 'main_category', 'main_wnsynsetkey')]
    names = [authored.get(k) for k in ('source_name', 'name', 'display_name')]
    source = classes + names
    if _matches(COOKING_SOURCE_CONFLICTS, source):
        return 'semantic_source_class_conflicts_with_cooktop'
    if _matches(COOKING_SLOT_ALLOWED_CLASSES, source):
        return None
    if _matches(r'\bovens?\b', source):
        return 'semantic_oven_without_cooktop'
    if _matches(COOKING_SLOT_DENIED_CLASSES, source):
        return 'semantic_source_class_conflicts_with_cooktop'
    labels = [candidate.get(k) for k in ('category', 'normalized_category', 'display_name')]
    if _matches(COOKING_SOURCE_CONFLICTS, labels):
        return 'semantic_source_class_conflicts_with_cooktop'
    if _matches(COOKING_SLOT_ALLOWED_CLASSES, labels):
        return None
    if _matches(r'\bovens?\b', labels):
        return 'semantic_oven_without_cooktop'
    if _matches(COOKING_SLOT_DENIED_CLASSES, labels):
        return 'semantic_source_class_conflicts_with_cooktop'
    return None


def candidate_suitability(entity, candidate, request, evidence=None):
    """Return a stable rejection reason, or None; do not rank or mutate assets."""
    role = entity.get('binding_semantic_key') or entity.get('role')
    if any(entity.get(k) in ('cooktop', 'stove') for k in ('binding_semantic_key', 'category', 'procedural_kind', 'role')):
        return cooktop_source_reason(candidate, evidence)
    if role != 'bed':
        return None
    reason = bed_source_reason(candidate, evidence)
    if reason:
        return reason
    source = _evidence(candidate, evidence)
    authored = _authored_source(candidate, source)
    names = [authored.get(k) for k in ('source_name','name','display_name','wordnet_synset','source_category')]
    names += [candidate.get(k) for k in ('display_name','category','normalized_category')]
    names += [source.get('semantic_role', {}).get(k) for k in ('contextual_category','model_primary_category')]
    if _matches(r'\b(?:toddlers?|cribs?|cots?|cotside|cradles?|bassinets?|infants?|bab(?:y|ies)|child(?:ren)?(?:\x27s)?|kids?(?:\x27s)?|junior|nursery)\b', names):
        if not child_sleeping_requested(entity, request or {}):
            return 'semantic_child_bed_requires_child_request'
    return None
