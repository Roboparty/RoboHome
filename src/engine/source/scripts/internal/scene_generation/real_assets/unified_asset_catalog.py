"""Versioned OBJECT catalog and seeded, bounded retrieval over all registered sources.

Inventory, placement metadata, source preparation and scene acceptance are separate
states. No legacy ACTIVE flag or provider name grants or denies runtime acceptance.
"""
from __future__ import annotations

from collections import Counter
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3

from stage_checkpoint import HashMemo, atomic_json, fingerprint

SCHEMA = 'rhg.unified_asset_catalog.v1'
TAXONOMY_VERSION = 'rhg.home_roles.v1'
ROLE_ALIASES = {
    'couch': 'sofa', 'tv': 'television', 'tv_stand': 'media_console',
    'tv_cabinet': 'media_console', 'nightstand': 'side_table', 'bedside_table': 'side_table',
    'bedside': 'side_table', 'end_table': 'side_table', 'tea_table': 'coffee_table',
    'bookshelf': 'bookcase', 'closet': 'wardrobe', 'armoire': 'wardrobe',
    'kitchen_wall_cabinet': 'upper_cabinet', 'wall_cabinet': 'upper_cabinet',
    'kitchen_upper_cabinet': 'upper_cabinet', 'kitchen_range_hood': 'range_hood',
    'base_cabinet': 'kitchen_counter', 'kitchen_base_cabinet': 'kitchen_counter',
    'dressing_table': 'vanity', 'writing_table': 'desk', 'work_table': 'desk',
    'bathroom_sink': 'sink', 'washbasin': 'sink', 'mug': 'cup', 'carpet': 'rug',
    'stovetop': 'cooktop', 'floor_lamp': 'lamp', 'table_lamp': 'lamp',
}


def enabled():
    return os.environ.get('RHG_ASSET_ACTIVATION_POLICY', 'legacy') == 'unified_v1'


def role_name(value):
    text = str(value or '').strip().lower().replace('-', '_').replace(' ', '_')
    if text.endswith('_general'):
        text = text[:-8]
    return ROLE_ALIASES.get(text, text)


def bundle_identity(config):
    """Freeze metadata/source identities without equating release dates to compatibility."""
    library = Path(config['library_root'])
    if not config.get('annotation_index'):
        raise ValueError('unified_v1 requires an annotation_index with declared source-ledger provenance')
    paths = {'registry': library / 'registry/assets.jsonl',
             'legacy_index': library / 'registry/asset_index.sqlite3',
             'manifest': library / 'registry/manifest.json',
             'explicit_sources': Path(config['source_candidates'])}
    if config.get('texture_decoder'):
        paths['texture_decoder'] = Path(config['texture_decoder'])
    if config.get('annotation_index'):
        paths['annotation_index'] = Path(config['annotation_index'])
    memo = HashMemo()
    hashes = {name: memo.digest(path) for name, path in paths.items()}
    library_manifest = json.loads(paths['manifest'].read_text())
    registered_hash = library_manifest.get('registry_sha256', {}).get('assets.jsonl')
    if registered_hash and registered_hash != hashes['registry']:
        raise ValueError('Formal asset registry does not match the library manifest')
    with sqlite3.connect(paths['annotation_index'].resolve().as_uri()+'?mode=ro',uri=True) as db:
        row = db.execute("SELECT value_json FROM metadata WHERE key='manifest'").fetchone()
    if not row:
        raise ValueError('Annotation index has no compatibility manifest')
    annotation_manifest = json.loads(row[0])
    if annotation_manifest.get('schema') != 'rhg.annotation_integration.v1':
        raise ValueError('Unsupported annotation index schema')
    if annotation_manifest.get('source_ledger', {}).get('sha256') != config['annotation_sha256']:
        raise ValueError('Annotation index and pinned annotation snapshot are different versions')
    expected_registry = library_manifest.get('source_registry', {}).get('sha256')
    if expected_registry and annotation_manifest.get('registry_sha256') != expected_registry:
        raise ValueError('Annotation index and library source registry are different versions')
    return {'schema': SCHEMA, 'taxonomy_version': TAXONOMY_VERSION,
            'asset_activation_policy': config['asset_activation_policy'],
            'metadata_sha256': hashes,
            'taxonomy_implementation_sha256': memo.digest(__file__),
            'annotation_index_schema': annotation_manifest['schema'],
            'annotation_snapshot_sha256': config['annotation_sha256'],
            'root_resolution': {name: str(path.resolve()) for name, path in paths.items()},
            'runtime_contract': 'source_hash_transform_units_front_material_dependencies_and_importer_signature',
            'acceptance_scope': 'metadata_identity_only_not_geometry_material_or_physics_acceptance'}


def freeze_bundle(config, output, *, resume=False):
    current = bundle_identity(config)
    path = Path(output) / 'asset_library_contract.json'
    if resume and path.is_file():
        original = json.loads(path.read_text())
        # Relocation may change roots, but content and schema must remain identical.
        keys = ('schema', 'taxonomy_version', 'taxonomy_implementation_sha256', 'asset_activation_policy', 'metadata_sha256',
                'annotation_snapshot_sha256')
        changed = [key for key in keys if original.get(key) != current.get(key)]
        if changed:
            raise ValueError('Asset bundle changed during resume: ' + ', '.join(changed))
    else:
        atomic_json(path, current)
    return current


def _roles(candidate, formal, required_roles, legacy_match):
    contract = candidate.get('annotation_role_contract') or {}
    if contract.get('source_version_verified'):
        if contract.get('conflict'):
            return []
        values = contract.get('roles') or []
    else:
        values = candidate.get('annotation_roles') or []
        if not values and formal:
            values = [formal.get('canonical_role')]
    roles = {role_name(value) for value in values if value}
    if 'desk' in roles or 'vanity' in roles:
        roles.update(('desk', 'vanity'))
    text = ' '.join(str(candidate.get(key) or '') for key in
                    ('asset_id', 'category', 'normalized_category', 'display_name')).lower()
    if 'chair' in roles and not any(term in text for term in
            ('office', 'gaming', 'wheelchair', 'bar_stool', 'bar chair', 'desk_chair', 'armchair')):
        roles.add('dining_chair')
    # Name-based matching is a fallback for legacy/manual records, not an override
    # of a verified annotation conflict. Structured roles remain authoritative.
    if (not roles or not candidate.get('annotation_import_contract')
            or candidate.get('annotation_retrieval_reference')) and not (
                contract.get('source_version_verified') and contract.get('conflict')):
        roles.update(role for role in required_roles if legacy_match(role, candidate))
    if 'bed' in roles and any(token in text for token in
            ('medical_equipment', 'hospital', 'delivery_bed', 'sickbed', 'loft_bed_with_desk')):
        roles.discard('bed')
    if 'cabinet' in roles and any(token in text for token in ('lab_cabinet', 'poison_cabinet')):
        roles.discard('cabinet')
    return sorted(roles)


def _read_registry(library):
    path = Path(library) / 'registry/assets.jsonl'
    with path.open() as stream:
        records = [json.loads(line) for line in stream if line.strip()]
    return path, {row['asset_id']: row for row in records}


def refresh_verified_roles(candidates, required_roles, legacy_match):
    """Honor source-bound overlay conflicts after the bounded source verification."""
    for row in candidates:
        row['catalog_roles'] = _roles(row, None, required_roles, legacy_match)
    return candidates


def _compact(candidate):
    """Keep source provenance but avoid copying entire annotation ledgers per slot."""
    result = dict(candidate)
    fields = result.get('annotation_field_values') or {}
    result['annotation_field_values'] = {key: fields[key] for key in
        ('semantic', 'dimensions', 'direction', 'coordinate_transform', 'units_and_up_axis') if key in fields}
    result.pop('source_record_metadata', None)
    return result


def _individual_entry_kind_conflict(candidate, formal):
    """Some collection-level ROOM tags cover explicit individual prop USDs.

    Only recognize explicit single-prop entry structure, not an arbitrary room
    whose name happens to contain a furniture word. This is a provisional type
    resolution; current-source geometry/material preparation is still required.
    """
    if formal.get('asset_kind') != 'ROOM':
        return False
    path = Path(candidate.get('canonical_path') or '')
    text = str(path).lower()
    if path.suffix.lower() not in {'.usd','.usda','.usdc'}:
        return False
    dims = candidate.get('dimensions_m') or []
    if len(dims) != 3 or any(not isinstance(v,(int,float)) or not math.isfinite(v) or v <= 0 for v in dims):
        return False
    if max(dims) > 3.2 or math.prod(dims) > 12:
        return False
    if 'lightwheel' in text:
        return '/props/' in text or path.stem.lower() == path.parent.name.lower()
    if '/artvip/' in text and any(part in text for part in ('/scenes/','/interactive_scene/')):
        # Exact per-item layout plus existing structured prop role. Whole-room
        # roots and furniture bundles cannot pass this entry check.
        role = role_name(candidate.get('role'))
        return (role in {'book','plant','rug','bottle','bowl','plate','cup','lamp','mirror'}
                and path.stem.lower() == 'model_'+path.parent.name.lower())
    return False


def _static_yaw_contract(row):
    """Declare a layout freedom, not an inferred functional front or symmetry.

    These static props have no facing requirement in the current placement task.
    Their authored up axis and transform are still required, and preparation must
    verify actual geometry, materials and support contact before final placement.
    """
    blockers = row.get('annotation_replacement_blockers') or []
    if blockers != ['placement_direction_unresolved']:
        return
    roles = set(row['catalog_roles'])
    free_yaw_roles = {'bowl','plate','bottle','plant','rug'}
    states = row.get('annotation_status') or {}
    direction = (row.get('annotation_field_values') or {}).get('direction') or {}
    contract = row.get('annotation_import_contract') or {}
    if (not roles & free_yaw_roles or roles - free_yaw_roles
            or states.get('semantic') != 'confirmed'
            or direction.get('orientation_policy') != 'not_applicable'
            or any(word in str(states.get('direction','')).lower() for word in ('blocked','conflict','rejected','fail'))
            or not contract.get('source_to_canonical')
            or contract.get('source_up_axis') not in ('Y','Z')
            or not contract.get('source_meters_per_unit')):
        return
    row['canonical_front_axis'] = '+Y'
    row['annotation_replacement_blockers'] = []
    row['annotation_import_contract'] = dict(contract, orientation_field='static_role_yaw_unconstrained',
        orientation_mapping='canonical_yaw_reference_not_functional_front', yaw_reference_only=True)
    row['placement_orientation_policy'] = {
        'schema':'rhg.static_yaw_freedom.v1','roles':sorted(roles),
        'basis':'confirmed_semantic_role_and_no_facing_constraint_in_static_scene_task',
        'functional_front_inferred':False,'rotational_symmetry_claimed':False,
        'physical_upright_verified':False,'source_preparation_required':True}


def normalize_candidates(candidates, library, cache_dir, *, required_roles, legacy_match, metadata_identity=None):
    registry_path, registry = _read_registry(library)
    required_roles = set(required_roles)
    rejected, result = [], []
    present = set()
    for original in candidates:
        formal = registry.get(original['asset_id'])
        resolved_kind_conflict = bool(formal and _individual_entry_kind_conflict(original, formal))
        if formal and formal['asset_kind'] != 'OBJECT' and not resolved_kind_conflict:
            rejected.append({'asset_id': original['asset_id'], 'reason': 'formal_kind_' + formal['asset_kind']})
            continue
        row = _compact(original)
        row['catalog_roles'] = _roles(row, formal, required_roles, legacy_match)
        _static_yaw_contract(row)
        row['catalog_schema'] = SCHEMA
        row['catalog_origin'] = ('generated_annotation' if row.get('annotation_import_contract')
                                 and not row.get('annotation_retrieval_reference') else 'legacy_or_derivative')
        row['catalog_formal_kind'] = formal['asset_kind'] if formal else 'unregistered_alias_or_derivative'
        row['catalog_effective_kind'] = 'OBJECT'
        row['catalog_kind_resolution'] = ('individual_collection_prop_entry_pending_source_probe'
                                          if resolved_kind_conflict else 'formal_object_or_explicit_derivative')
        row['catalog_formal_role'] = formal.get('canonical_role') if formal else None
        # Unresolved placement metadata stays searchable; it is never silently
        # counted as an import failure or promoted into an accepted asset.
        if row.get('annotation_replacement_blockers'):
            row['catalog_state'] = 'placement_metadata_pending'
        elif not row.get('canonical_path') or not row.get('dimensions_m'):
            row['catalog_state'] = 'source_metadata_pending'
        elif not set(row['catalog_roles']) & required_roles:
            row['catalog_state'] = 'outside_requested_roles'
        else:
            row['catalog_state'] = 'placement_candidate_unprepared'
        result.append(row)
        present.add(row['asset_id'])
    report = {'schema': SCHEMA, 'taxonomy_version': TAXONOMY_VERSION,
              'source_metadata_identity':dict(metadata_identity or {}),
              'formal_registry_path': str(registry_path),
              'formal_registry_sha256': HashMemo().digest(registry_path),
              'formal_kind_counts': dict(Counter(row['asset_kind'] for row in registry.values())),
              'input_candidate_rows': len(candidates), 'catalog_candidate_rows': len(result),
              'catalog_states': dict(Counter(row['catalog_state'] for row in result)),
              'excluded_kind_counts': dict(Counter(row['reason'] for row in rejected)),
              'provisional_kind_conflicts': sum(row['catalog_formal_kind'] == 'ROOM' for row in result),
              'static_yaw_reference_contracts': sum(bool(row.get('placement_orientation_policy')) for row in result),
              'formal_objects_without_candidate_record': sum(row['asset_kind'] == 'OBJECT' and aid not in present
                                                             for aid, row in registry.items()),
              'required_roles': sorted(required_roles), 'all_source_families_retained': True,
              'qualification_is_separate': True}
    role_counts = {}
    for role in sorted(required_roles):
        matching = [row for row in result if role in row['catalog_roles']]
        role_counts[role] = {'searchable': len(matching),
                            'placement_metadata_ready': sum(row['catalog_state'] == 'placement_candidate_unprepared'
                                                            for row in matching),
                            'sources': dict(Counter(str(row.get('source') or 'unknown') for row in matching))}
    report['roles'] = role_counts
    # Materialize a common inventory/type/role index for inspection and consumers.
    # Model blobs remain at their source. JSON values preserve their pending state.
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    identity = fingerprint({'report': report, 'code': HashMemo().digest(__file__),
                            'candidate_metadata': result})
    index = cache / ('unified_catalog_' + identity + '.sqlite3')
    if not index.is_file():
        temporary = index.with_suffix('.' + str(os.getpid()) + '.tmp')
        with sqlite3.connect(temporary) as db:
            db.execute('CREATE TABLE inventory(asset_id TEXT PRIMARY KEY, asset_kind TEXT NOT NULL, canonical_role TEXT, canonical_path TEXT, status TEXT)')
            db.executemany('INSERT INTO inventory VALUES(?,?,?,?,?)',
                ((aid, row['asset_kind'], role_name(row.get('canonical_role')),
                  row.get('canonical_library_locator'), row['acceptance_status']) for aid, row in sorted(registry.items())))
            db.execute('CREATE TABLE candidates(candidate_key TEXT PRIMARY KEY, asset_id TEXT, source TEXT, canonical_path TEXT, state TEXT, metadata_json TEXT)')
            db.execute('CREATE TABLE roles(candidate_key TEXT, role TEXT, PRIMARY KEY(candidate_key,role))')
            seen = set()
            for row in result:
                key = fingerprint([row['asset_id'], row.get('canonical_path'), row.get('runtime_path')])
                if key in seen:
                    continue
                seen.add(key)
                db.execute('INSERT INTO candidates VALUES(?,?,?,?,?,?)',
                    (key, row['asset_id'], row.get('source'), row.get('canonical_path'), row['catalog_state'], json.dumps(row, separators=(',', ':'))))
                db.executemany('INSERT INTO roles VALUES(?,?)', ((key, role) for role in row['catalog_roles']))
            db.execute('CREATE INDEX role_lookup ON roles(role)')
            db.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT)')
            db.executemany('INSERT INTO metadata VALUES(?,?)', [('schema', SCHEMA), ('taxonomy_version', TAXONOMY_VERSION),
                                                               ('report', json.dumps(report))])
        temporary.replace(index)
    report['index_path'] = str(index)
    report['catalog_identity'] = identity
    atomic_json(cache/'current_catalog.json',{'schema':SCHEMA,'taxonomy_version':TAXONOMY_VERSION,
        'index_path':str(index),'catalog_identity':identity,'formal_registry_sha256':report['formal_registry_sha256'],
        'source_metadata_identity':report['source_metadata_identity']})
    return result, report


def shortlist(candidates, *, seed, scene_id, roles, limit_per_role, attempt=0):
    """Rotate a bounded preparation working set over the full searchable catalog.

    This limits per-scene work, not global inventory. Always retain a small seeded
    legacy/derivative reserve to keep paired appliance and mounting contracts.
    """
    selected = {}
    report = {'schema': 'rhg.scene_candidate_shortlist.v1', 'seed': seed, 'scene_id': scene_id,
              'attempt': attempt, 'roles': {}, 'selection_basis': 'seeded_canonical_source_path_no_payload_hash_scan'}
    limit = min(256, max(1, int(limit_per_role)) * (1 + max(0, attempt)))
    for role in sorted(set(roles)):
        pool = [row for row in candidates if role in row['catalog_roles']
                and row['catalog_state'] == 'placement_candidate_unprepared']
        def rank(row):
            path = row.get('canonical_path') or row['asset_id']
            return hashlib.sha256(json.dumps([seed, scene_id, role, path], separators=(',', ':')).encode()).hexdigest()
        ordered = sorted(pool, key=rank)
        reserve = [row for row in ordered if row['catalog_origin'] == 'legacy_or_derivative'][:8]
        # A verified component is the only compatible source for some authored
        # sink/counter pairs. Random shortlisting must not erase that contract.
        required_derivatives = [row for row in ordered if row.get('source_component_provenance')]
        chosen = required_derivatives + reserve + ordered[:limit]
        for row in chosen:
            key = (row['asset_id'], row.get('canonical_path'), row.get('runtime_path'))
            selected[key] = row
        report['roles'][role] = {'available_rows': len(pool), 'working_set_budget': limit,
                                 'legacy_reserve_rows': len(reserve),
                                 'required_derivative_rows': len(required_derivatives),
                                 'selected_rows': len({(r['asset_id'], r.get('canonical_path'), r.get('runtime_path')) for r in chosen}),
                                 'not_selected_status': 'eligible_for_other_seed_or_next_attempt_not_rejected'}
    report['total_selected_rows'] = len(selected)
    return list(selected.values()), report
