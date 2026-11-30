"""Source-aware routing into the existing native installation solver.

This module never certifies mounting strength, gaps, saved geometry or collision
clearance. Native qualified domains are its input. A source-authored mount type
can select a native relationship; visual predictions cannot invent that type.
"""
from __future__ import annotations

import copy
import json
import hashlib
import re
from functools import lru_cache
from pathlib import Path

SCHEMA = 'rhg.source_installation_contracts.v1'
INSTALLATIONS = {'range_hood', 'upper_cabinet', 'mirror', 'vanity'}
ATTACHMENT_RULE_ROWS = json.loads(Path(__file__).with_name('attachment_relations.json').read_text())['relations']
ATTACHMENT_RULES = {category: row for row in ATTACHMENT_RULE_ROWS
                    for category in [row['child_category'], *row.get('aliases', [])]}
WALL_SLOTS = {key: value['slot'] for key, value in ATTACHMENT_RULES.items() if 'slot' in value}
WALL_RELATIONS = {key: value['native_relation'] for key, value in ATTACHMENT_RULES.items() if 'native_relation' in value}



def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


@lru_cache(maxsize=8)
def _reader(path, delivery_sha, records_sha, mtime_ns, size):
    # Use the same published-release parser and evidence verifier as native
    # qualification. Cache only immutable hash-pinned releases, never a verdict.
    from style_attribute_consumer import load_attribute_releases
    reader = load_attribute_releases(path)
    if records_sha and getattr(reader, 'sha256', None) != records_sha:
        raise ValueError('installation_release_records_hash_mismatch')
    return reader


def _source_installation(candidate):
    pointer = candidate.get('source_attribute_release') or {}
    path, expected = pointer.get('delivery'), pointer.get('sha256')
    if not path or not expected:
        return None, {}, 'source_installation_evidence_unavailable'
    if _sha(path) != expected:
        raise ValueError('installation_release_delivery_hash_mismatch')
    stat = Path(path).stat()
    reader = _reader(str(path), expected, pointer.get('records_sha256'), stat.st_mtime_ns, stat.st_size)
    from source_attribute_consumer import source_rows
    releases = getattr(reader, 'releases', [reader])
    matches = [(release, row) for release in releases for row in [source_rows(release, candidate)[0]] if row is not None]
    if len(matches) != 1:
        return None, {}, ('installation_source_identity_ambiguous' if matches else 'installation_source_or_canonical_frame_mismatch')
    release, row = matches[0]
    if release.memo.digest(release.path) != release.sha256:
        raise ValueError('installation_cached_release_records_changed')
    field = row.get('attributes', {}).get('installation') or {}
    value = field.get('value') or {}
    basis = dict(release_delivery=str(path), release_delivery_sha256=expected,
                 records_sha256=release.sha256, source_record_id=row['record_id'],
                 source_sha256=candidate.get('asset_sha256'), runtime_sha256=candidate.get('runtime_sha256'),
                 canonical_transform=copy.deepcopy(candidate.get('canonical_transform')),
                 installation_status=field.get('status', 'unknown'),
                 installation_type=value.get('type'), provenance=copy.deepcopy(field.get('provenance') or {}),
                 physical_qualified=False)
    if field.get('status') not in {'measured', 'verified', 'inferred'} or not isinstance(value, dict) or not value.get('type'):
        return None, basis, 'source_installation_type_unverified'
    if field['status'] == 'inferred' and (field.get('provenance') or {}).get('method') != 'source_authored_support_semantics':
        return None, basis, 'installation_type_' + str(value.get('type')) + '_unverified_visual_mount'
    release.verify_files = True
    # Exact frame matching above and native evidence hashing below are separate
    # requirements. A raw candidate installation dictionary is never consumed.
    for name in ('source', 'runtime', 'canonical_transform'):
        release.field(row, 'identity', name, {'measured', 'verified'})
    installation = release.field(row, 'attributes', 'installation', {'measured', 'verified', 'inferred'})
    basis['evidence_references'] = {key: copy.deepcopy(row['evidence_registry'][key]) for key in field['evidence']}
    basis['evidence_verification'] = 'current_evidence_bytes_verified_exact_source_runtime_frame'
    return installation, basis, None


def _category(entity):
    return entity.get('category') or entity.get('procedural_kind') or entity.get('binding_semantic_key') or entity.get('role')


def _parent(entity):
    return entity.get('supported_by_entity_id') or entity.get('support_entity_id')


def _is_cooktop(entity):
    return entity.get('role') == 'oven' and (entity.get('procedural_kind') == 'cooktop' or _category(entity) in {'cooktop', 'stove'})


def _contract(entity, category, mode, entities, rules, catalog, relations, ordinal, *, context=None):
    text = str(entity.get('layout_relation', '')).lower()
    if mode != 'wall':
        if mode == 'floor' and category == 'vanity' and not _parent(entity) and not any(t in text for t in ('wall_mounted', 'wall-mounted', 'ceiling')):
            return {}, None
        return None, 'installation_type_' + str(mode) + '_unsupported_for_' + category
    if category not in WALL_SLOTS:
        return None, 'wall_vanity_installation_envelope_unsupported'
    support_relation = str(entity.get('support_relation', '')).strip().lower().replace('-', '_')
    surface_layout = (text.strip() == 'surface' or re.search(
        r'\b(?:on_surface|on_top|surface_mounted|surface_supported|surface_support|inset_sink|inset)\b',
        text.replace('-', '_')))
    if support_relation in {'on_surface', 'on_top', 'surface', 'inset', 'inset_sink'} or surface_layout or 'ceiling' in text:
        return None, 'source_wall_mount_conflicts_with_explicit_installation'
    if entity.get('supported_by_entity_id') and entity.get('support_entity_id') and entity['supported_by_entity_id'] != entity['support_entity_id']:
        return None, 'conflicting_explicit_installation_parents'
    by_id = {e['entity_id']: e for e in entities}
    room = entity.get('room_id')
    existing_parent = _parent(entity)
    parent = by_id.get(existing_parent) if existing_parent else None
    if existing_parent and parent is None:
        return None, 'explicit_installation_parent_missing'
    if parent and parent.get('room_id') != room:
        return None, 'installation_parent_room_mismatch'
    target = None
    above = [r['object'] for r in relations if r.get('subject') == entity['entity_id'] and r.get('kind') == 'above']
    if category != 'range_hood' and parent is not None and above and set(above) != {parent['entity_id']}:
        return None, 'conflicting_explicit_installation_parents'
    if category == 'range_hood':
        cooktops = [e for e in entities if e.get('room_id') == room and _is_cooktop(e)]
        if not cooktops:
            return None, 'same_room_cooktop_missing'
        # Native augment chooses the first same-room oven. Do not pretend that
        # attaching a different target ID overrides that native behavior.
        ovens = [e for e in entities if e.get('room_id') == room and e.get('role') == 'oven']
        target = ovens[0]
        if not _is_cooktop(target):
            return None, 'native_hood_first_oven_is_not_cooktop'
        if not any(ref in catalog for ref in rules.get(target['entity_id'], {}).get('candidate_record_ids', [])):
            return None, 'installation_cooktop_has_no_native_qualified_domain'
        if above and set(above) != {target['entity_id']}:
            return None, 'native_hood_target_conflicts_with_explicit_relation'
        if parent is None:
            parent = by_id.get(_parent(target))
            if parent is None or _category(parent) != 'kitchen_counter':
                return None, 'same_room_cooktop_counter_parent_missing'
    elif parent is None:
        if above:
            if len(set(above)) != 1:
                return None, 'conflicting_explicit_installation_parents'
            parent = by_id.get(above[0])
            if parent is None:
                return None, 'explicit_installation_parent_missing'
        else:
            allowed = {'kitchen_counter'} if category == 'upper_cabinet' else {'vanity', 'sink', 'washbasin'}
            parents = [e for e in entities if e.get('room_id') == room and _category(e) in allowed]
            if entity.get('wall_anchor'):
                parents = [p for p in parents if p.get('wall_anchor') == entity['wall_anchor']]
            parents = [p for p in parents if any(ref in catalog for ref in rules.get(p['entity_id'], {}).get('candidate_record_ids', []))]
            if not parents:
                return None, 'same_room_qualified_installation_parent_missing'
            parent = parents[ordinal % len(parents)]
    if parent.get('room_id') != room:
        return None, 'installation_parent_room_mismatch'
    allowed_parents = {'kitchen_counter', 'stove', 'cooktop'} if category == 'range_hood' else (
        {'kitchen_counter'} if category == 'upper_cabinet' else {'vanity', 'sink', 'washbasin'})
    if _category(parent) not in allowed_parents:
        return None, 'explicit_installation_parent_function_mismatch'
    if not any(ref in catalog for ref in rules.get(parent['entity_id'], {}).get('candidate_record_ids', [])):
        return None, 'installation_parent_has_no_native_qualified_domain'
    if context is not None:
        context['parent_entity_id'] = parent['entity_id']
    anchor = parent.get('wall_anchor')
    if not anchor and _parent(parent) in by_id:
        anchor = by_id[_parent(parent)].get('wall_anchor')
    if entity.get('wall_anchor'):
        if anchor and anchor != entity['wall_anchor']:
            return None, 'explicit_installation_wall_conflicts_with_parent'
        anchor = entity['wall_anchor']
    if anchor not in {'N', 'S', 'E', 'W'}:
        return None, 'installation_parent_wall_anchor_missing'
    slot = WALL_SLOTS[category]
    if entity.get('layout_slot_id') and entity['layout_slot_id'] != slot:
        return None, 'explicit_installation_slot_unsupported'
    additions = dict(wall_anchor=anchor, layout_slot_id=slot,
                     layout_relation=(str(entity.get('layout_relation', '')).strip() + ' ' + WALL_RELATIONS[category]).strip())
    if not existing_parent:
        additions['supported_by_entity_id'] = parent['entity_id']
    return additions, None


def bind_installation_contracts(request: dict, catalog: dict) -> tuple[dict, dict]:
    """Filter installation candidates and transmit only source-backed contracts.

    Candidate rejections are entity-local input to the caller's existing
    same-style fallback. Explicit pins, source request fields and relations are
    retained; exhausted pinned domains remain blocked. Infrastructure/evidence
    corruption errors are configuration_errors, never asset fallback signals.
    """
    result = copy.deepcopy(request)
    rules = {r['entity_id']: r for r in result.get('furniture', [])}
    entities = result.get('entities', [])
    report = dict(schema=SCHEMA, passed=True, entities=[], candidate_rejections=[], configuration_errors=[],
                  pending_entity_ids=[], pending_dependencies=[],
                  physical_qualified=False, layout_qualified=False,
                  scope='installation_relationship_routing_only_native_saved_geometry_gates_required')
    ordinals = {}
    # A vanity domain may be a mirror parent; resolve it before mirrors.
    ordered = sorted(entities, key=lambda e: _category(e) == 'mirror')
    for entity in ordered:
        category = _category(entity)
        if category not in INSTALLATIONS:
            continue
        eid = entity['entity_id']; rule = rules.get(eid, {})
        refs = list(rule.get('candidate_record_ids', []))
        row = dict(entity_id=eid, category=category, status='pending_native_candidate_domain',
                   accepted_record_ids=[], candidate_rejections=[], metadata_basis={}, physical_qualified=False)
        key = (entity.get('room_id'), category)
        ordinal = ordinals.get(key, 0); ordinals[key] = ordinal + 1
        contracts = {}
        for ref in refs:
            candidate = catalog.get(ref)
            basis = {}; additions = None; context = {}
            try:
                if candidate is None:
                    reason = 'installation_candidate_absent_from_prepared_catalog'
                else:
                    value, basis, reason = _source_installation(candidate)
                    if not reason:
                        additions, reason = _contract(entity, category, value.get('type'), entities, rules, catalog,
                                                       result.get('relations', []), ordinal, context=context)
            except (OSError, ValueError, KeyError, TypeError, ImportError) as error:
                report['configuration_errors'].append(dict(entity_id=eid, record_id=ref,
                    reason='installation_evidence_configuration_error', detail=str(error)))
                row['status'] = 'installation_evidence_configuration_error'
                continue
            pending_ids = []
            if reason in {'installation_parent_has_no_native_qualified_domain', 'same_room_qualified_installation_parent_missing',
                          'installation_cooktop_has_no_native_qualified_domain', 'installation_parent_wall_anchor_missing'}:
                by_id = {e['entity_id']: e for e in entities}
                if reason == 'installation_parent_wall_anchor_missing':
                    # Missing placement context does not disqualify this source.
                    # The controller waits without preparing another mirror.
                    pending_ids = [context['parent_entity_id']] if context.get('parent_entity_id') else []
                elif reason == 'installation_cooktop_has_no_native_qualified_domain':
                    pending_ids = [e['entity_id'] for e in entities if e.get('room_id') == entity.get('room_id') and _is_cooktop(e)][:1]
                elif _parent(entity):
                    pending_ids = [_parent(entity)]
                elif category == 'range_hood':
                    pending_ids = [_parent(e) for e in entities if e.get('room_id') == entity.get('room_id') and _is_cooktop(e) and _parent(e) in by_id][:1]
                else:
                    parent_types = {'kitchen_counter'} if category == 'upper_cabinet' else {'vanity', 'sink', 'washbasin'}
                    pending_ids = [e['entity_id'] for e in entities if e.get('room_id') == entity.get('room_id') and _category(e) in parent_types]
            if pending_ids:
                if eid not in report['pending_entity_ids']:
                    report['pending_entity_ids'].append(eid)
                report['pending_dependencies'].append(dict(entity_id=eid, record_id=ref,
                    asset_id=candidate.get('asset_id'), parent_entity_ids=pending_ids, reason=reason,
                    metadata_basis=basis, status=('pending_parent_layout_context'
                        if reason == 'installation_parent_wall_anchor_missing'
                        else 'pending_parent_qualification_or_fulfillment_exhaustion')))
                row['status'] = 'pending_installation_dependencies'
            elif reason:
                rejection = dict(entity_id=eid, record_id=ref, asset_id=(candidate or {}).get('asset_id'), reason=reason,
                                 metadata_basis=basis, hard_pin_blocked=bool(rule.get('asset_id') or rule.get('record_id') or rule.get('source_sha256')))
                row['candidate_rejections'].append(rejection)
                report['candidate_rejections'].append(rejection)
            else:
                row['accepted_record_ids'].append(ref)
                contracts[ref] = additions
                row['metadata_basis'] = basis
        if report['configuration_errors'] and any(e['entity_id'] == eid for e in report['configuration_errors']):
            report['passed'] = False
            report['entities'].append(row)
            continue
        accepted = row['accepted_record_ids']
        if accepted:
            # One entity has one native relationship. Accepted candidates must
            # all route identically; current supported modes guarantee this.
            entity.update(contracts[accepted[0]])
            entity['furnishing_installation'] = dict(entity.get('furnishing_installation') or {}, schema=SCHEMA,
                status='source_mount_type_bound_pending_native_geometry', kind='source_qualified_installation',
                source_record_ids=accepted, physical_qualified=False,
                native_gates=['mounting_height_policy', 'source_identity', 'wall_and_window_clearance', 'saved_geometry_collision'])
            row['status'] = 'bound_pending_native_geometry'
        else:
            report['passed'] = False
            if eid in report['pending_entity_ids']:
                row['status'] = 'pending_installation_dependencies'
            else:
                row['status'] = 'unsupported_installation' if refs else 'pending_native_candidate_domain'
        if eid in rules:
            rule['candidate_record_ids'] = accepted
            if 'candidate_asset_ids' in rule:
                rule['candidate_asset_ids'] = sorted({catalog[ref]['asset_id'] for ref in accepted})
            if 'preferred_candidate_record_ids' in rule:
                rule['preferred_candidate_record_ids'] = [ref for ref in rule['preferred_candidate_record_ids'] if ref in accepted]
        report['entities'].append(row)
    report['status'] = 'installation_contracts_bound_pending_native_geometry' if report['passed'] else (
        'installation_configuration_error' if report['configuration_errors'] else 'unsupported_or_unverified_installation')
    return result, report


def attachment_intent(entity, entities):
    """Describe requested mounting without certifying source installation."""
    rule = ATTACHMENT_RULES.get(_category(entity))
    if rule is None:
        return None
    candidates = [e for e in entities if e.get('room_id') == entity.get('room_id')
                  and _category(e) in rule['parent_categories']
                  and e.get('entity_id') != entity.get('entity_id')]
    explicit = _parent(entity)
    if explicit:
        candidates = [e for e in candidates if e['entity_id'] == explicit]
    parent = candidates[0]['entity_id'] if len(candidates) == 1 else None
    return dict(layout_kind=rule['layout_kind'], parent=parent,
                relation=rule['relation'], physical_qualified=False,
                status=('wall_anchor_required' if not rule['parent_categories'] else
                        'parent_resolved' if parent else
                        'parent_ambiguous' if candidates else 'parent_missing'))
