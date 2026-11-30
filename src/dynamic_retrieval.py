"""Full native SQLite discovery; preparation/admission belong to the caller.

Only standard-library modules and the sibling audit's schema/taxonomy/process
helpers are used. No prepared catalog, engine, geometry or network is loaded.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Iterable

from asset_retrieval_audit import REQUIRED_COLUMNS, _reap_worker, _role, _subprocess_timeout
from appearance_matching import appearance_features, assess_appearance
from style_policy import policy as style_policy, soft_need, rank_memberships

WALL_TIMEOUT_S = 1800
# A saturated host (other jobs on the same machine) can need more than 50 s to read the index; RHG_QUERY_TIMEOUT_S raises the limit.
QUERY_TIMEOUT_S = float(os.environ.get('RHG_QUERY_TIMEOUT_S', 50))
# Assets that must never be selected (visually broken or implausible). One JSON list of
# {"asset_id", "reason"} next to this file; a missing file means an empty list.
ASSET_BLOCKLIST_PATH = Path(__file__).resolve().with_name('asset_blocklist.json')
ASSET_BLOCKLIST = frozenset(r['asset_id'] for r in json.loads(ASSET_BLOCKLIST_PATH.read_text())) if ASSET_BLOCKLIST_PATH.is_file() else frozenset()
# Candidates whose size/style score lies in the same band are treated as equally suitable and
# ordered by the seeded tie hash, so different seeds pick different assets instead of always the
# single closest width. 0 restores strict closest-first ordering.
SCORE_BAND = 0.15


def _base(path):
    return dict(schema='rhg.dynamic_retrieval.v1', status='failed',
                database={'path': str(path)}, needs=[], errors=[],
                scope='full_sqlite_request_driven', raw_hits_are_admitted=False,
                unverified=['native_admission_not_checked', 'metadata_dimensions_unmeasured'])


def retrieve_candidates(index_path: Path, needs: list[dict], *, seed: int = 0,
                        batch_size: int = 4,
                        exclude_asset_ids: Iterable[str] = (),appearance_index=None) -> dict:
    """Rank every matching-role index row and return at most batch_size per need.

    Errors are explicit failed reports; partial coverage is never an OK result.
    The outer deadline includes filesystem access, SQLite and all row processing.
    Exclusions are caller-supplied failed/current assets, never a cache universe.
    """
    result = _base(index_path)
    try:
        if type(seed) is not int or type(batch_size) is not int or not 1 <= batch_size <= 256:
            raise ValueError('invalid_seed_or_batch_size: integer seed, batch_size in 1..256')
        if not isinstance(needs, list) or len(needs) > 256:
            raise ValueError('invalid_needs: expected list of at most 256 needs')
        if isinstance(exclude_asset_ids, (str, bytes)):
            raise ValueError('invalid_exclusions: expected iterable of asset ID strings')
        excluded = list(exclude_asset_ids)
        if any(not isinstance(a, str) or not a for a in excluded):
            raise ValueError('invalid_exclusions: expected nonempty strings')
        wall_timeout = _subprocess_timeout('RHG_DYNAMIC_RETRIEVAL_TIMEOUT_S', WALL_TIMEOUT_S)
        payload = json.dumps(dict(path=str(index_path), needs=needs, seed=seed,
                                  batch_size=batch_size, excluded=excluded,
                                  appearance_index=str(appearance_index) if appearance_index else None), allow_nan=False)
        process = subprocess.Popen([sys.executable, '-B', os.path.abspath(__file__), '--worker'],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        try:
            output, error = process.communicate(payload, timeout=wall_timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            # A process blocked in hard-NFS I/O may not die immediately: never join it here.
            threading.Thread(target=_reap_worker, args=(process,), daemon=True).start()
            result['errors'].append('index_io_timeout: worker exceeded wall deadline')
            return result
        if process.returncode:
            raise ValueError('retrieval_worker_failed: ' + error[-1000:])
        return json.loads(output)
    except (OSError, ValueError, TypeError) as exc:
        result['errors'].append(type(exc).__name__ + ': ' + str(exc))
        return result


def _object(text):
    try:
        value = json.loads(text) if isinstance(text, str) else text
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def _positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def _triple(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, list) and len(value) == 3 and all(map(_positive, value)) else None


def _tokens(value):
    """Normalize explicit labels only; do not parse prose, paths or filenames."""
    if isinstance(value, str):
        token = value.strip().casefold().replace('-', '_').replace(' ', '_')
        return {token} if token and token not in {'unknown', 'unspecified', 'none', 'n/a'} else set()
    if isinstance(value, list):
        return set().union(*(_tokens(v) for v in value)) if value else set()
    if isinstance(value, dict):
        # A style dict is a structured collection of explicit labels. Numeric weights
        # and confidence values deliberately contribute no tokens.
        return set().union(*(_tokens(v) for k, v in value.items()
                             if k not in {'source', 'basis', 'status', 'confidence', 'weights'})) if value else set()
    return set()


def _style(record):
    features,basis=appearance_features(record)
    return set(features['style_tags']),basis['style_tags']


def _validate_need(need):
    style_policy(need)
    if not isinstance(need, dict) or not isinstance(need.get('entity_id'), str) or not need['entity_id']:
        raise ValueError('invalid_need: nonempty entity_id required')
    role = _role(need.get('role'))
    if not role:
        raise ValueError('invalid_need_role: ' + need['entity_id'])
    if 'domain_style_ids' in need and (not isinstance(need['domain_style_ids'],list) or
            not 1<=len(need['domain_style_ids'])<=32 or any(not isinstance(s,str) or not s for s in need['domain_style_ids'])):
        raise ValueError('invalid_domain_style_ids')
    if need.get('explicit_style_match','all') not in {'all','any'}:
        raise ValueError('invalid_explicit_style_match')
    for key in ('min_width_m', 'target_width_m', 'max_width_m', 'min_height_m', 'max_height_m'):
        if need.get(key) is not None and not _positive(need[key]):
            raise ValueError('invalid_size_constraint: ' + key)
    for axis in ('width', 'height'):
        lo, hi = need.get('min_' + axis + '_m'), need.get('max_' + axis + '_m')
        if lo is not None and hi is not None and lo > hi:
            raise ValueError('invalid_size_range: ' + axis)
    if 'residential_desk_preference' in need:
        if not isinstance(need['residential_desk_preference'],bool):
            raise ValueError('invalid_residential_desk_preference: expected boolean')
        if need['residential_desk_preference']:
            preferences=need.get('size_preferences')
            if role!='desk' or not isinstance(preferences,dict) or any(not _positive(v) for v in preferences.values()):
                raise ValueError('invalid_residential_desk_preference: expected positive dimensions for desk')
            for axis in ('depth','height'):
                low=preferences.get('min_'+axis+'_m'); high=preferences.get('max_'+axis+'_m')
                target=preferences.get('target_'+axis+'_m')
                if ((low is not None and high is not None and low>high) or
                    (target is not None and low is not None and target<low) or
                    (target is not None and high is not None and target>high)):
                    raise ValueError('invalid_residential_desk_preference: unordered '+axis)
    room = need.get('room_dimensions_m')
    if room is not None and not (isinstance(room, list) and len(room) in (2, 3) and all(map(_positive, room))):
        raise ValueError('invalid_room_dimensions_m')
    if 'asset_id' in need and (not isinstance(need['asset_id'], str) or not need['asset_id']):
        raise ValueError('invalid_asset_pin')
    for key in ('exclude_asset_ids', 'candidate_asset_ids'):
        if key in need and (not isinstance(need[key], list) or any(
                not isinstance(a, str) or not a for a in need[key])):
            raise ValueError('invalid_need_' + key + ': expected list of nonempty asset ID strings')
    for key in ('style', 'style_tags', 'tags', 'function_tags'):
        if key in need and not isinstance(need[key], (dict, list, str)):
            raise ValueError('invalid_need_' + key)
    for key in ('explicit_appearance','style_preferences'):
        value=need.get(key,{})
        if not isinstance(value,dict) or set(value)-{'style_tags','colors','materials','shapes'}:
            raise ValueError('invalid_'+key+': supported dimensions: style_tags/colors/materials/shapes')
        for dimension,terms in value.items():
            if (not isinstance(terms,list) or not terms or
                    any(not isinstance(t,str) or not t.strip() for t in terms)):
                raise ValueError('invalid_'+key+'_'+dimension)
    weights = need.get('weights', {})
    if not isinstance(weights, dict) or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0
                                           for v in weights.values()):
        raise ValueError('invalid_ranking_weights')
    return role


def _matrix(value):
    if not (isinstance(value, list) and len(value) == 16 and
            all(type(v) in (int, float) and math.isfinite(v) for v in value)):
        return None
    if any(abs(value[i]) > 1e-9 for i in (12, 13, 14)) or abs(value[15]-1) > 1e-9:
        return None
    determinant = (value[0]*(value[5]*value[10]-value[6]*value[9]) -
                   value[1]*(value[4]*value[10]-value[6]*value[8]) +
                   value[2]*(value[4]*value[9]-value[5]*value[8]))
    return value if abs(determinant) > 1e-12 else None


def _same_dimensions(a, b):
    return bool(_triple(a) and _triple(b) and all(
        math.isclose(x, y, rel_tol=1e-6, abs_tol=1e-6) for x, y in zip(a, b)))


def _canonical_metadata(dims, record):
    fields = _object(record.get('field_values'))
    dimensions = _object(fields.get('dimensions'))
    coordinates = _object(fields.get('coordinate_transform'))
    scope = str(record.get('canonical_transform_scope', '')) + ' ' + str(coordinates.get('transform_scope', ''))
    # The inspected preview tuples already include an offline rotation. Neither
    # this rotation nor the Z-up label establishes the final native import frame.
    if 'offline' in scope or 'preview' in scope:
        return None, 'metadata_frame_unknown: offline_preview_not_native_contract'
    declared = record.get('dimensions_frame')
    if declared in ('canonical_z_up', 'canonical_X_Y_Z_extents',
                    'measured_import_canonical_XYZ_m'):
        return dims, 'declared_canonical_Z_up_no_transform'
    if not declared and _same_dimensions(dimensions.get('dimensions_m'), dims):
        declared = dimensions.get('measurement_frame')
    matrix = _matrix(coordinates.get('source_to_canonical'))
    strict = coordinates.get('transform_scope') in ('source_to_canonical', 'existing_strict_evidence')
    if declared in ('right_handed_Z_up_X_preserved', 'canonical_z_up', 'canonical_X_Y_Z_extents') and matrix and strict:
        return dims, 'canonical_measurement_with_native_contract_no_transform'
    if declared in ('source', 'source_native', 'source_frame') and matrix and strict:
        units = _object(record.get('units_and_up_axis')) or _object(fields.get('units_and_up_axis'))
        up = {'X': 0, 'Y': 1, 'Z': 2}.get(str(units.get('up_axis', '')).upper())
        # Dimensions already have metre units; an unresolved unit conversion
        # cannot safely be applied a second time through a source transform.
        if up is None or units.get('meters_per_unit') != 1:
            return None, 'metadata_frame_unknown: source_units_or_up_unproven'
        vector = [matrix[4*i+up] for i in range(3)]
        if abs(vector[0]) > 1e-8 or abs(vector[1]) > 1e-8 or vector[2] <= 0:
            return None, 'metadata_frame_unknown: source_up_not_canonical_Z'
        transformed = [sum(abs(matrix[4*i+j])*dims[j] for j in range(3)) for i in range(3)]
        return transformed, 'source_metre_aabb_abs_linear3x3_native_contract'
    return None, 'metadata_frame_unknown: no_bound_canonical_measurement'


def _dimensions(row, record):
    choices = [('assets.dimensions_json', row['dimensions_json'], _object(row['asset_record_json'])),
               ('annotations.record_json.dimensions_m', record.get('dimensions_m'), record),
               ('annotations.record_json.field_values.dimensions.dimensions_m',
                _object(_object(record.get('field_values')).get('dimensions')).get('dimensions_m'), record)]
    for basis, value, owner in choices:
        dims = _triple(value)
        if not dims:
            continue
        canonical, frame_basis = _canonical_metadata(dims, owner)
        if canonical is None and basis == 'assets.dimensions_json' and _same_dimensions(dims, record.get('dimensions_m')):
            # Equal tuples in one joined asset snapshot may share the annotation
            # contract. Differing assets metadata never borrows a frame by ID.
            same_path = (not owner.get('canonical_path') or
                         owner.get('canonical_path') == record.get('canonical_path'))
            if same_path and not owner.get('dimensions_frame'):
                canonical, frame_basis = _canonical_metadata(dims, record)
        if canonical is None:
            return None, basis, frame_basis, dims
        suffix = '+abs_linear3x3' if 'abs_linear3x3' in frame_basis else ''
        return canonical, basis+suffix, frame_basis, dims
    return None, 'dimensions_unavailable', 'dimensions_unavailable', None


def _fit(need, dims, record):
    axis = record.get('canonical_front_axis') or record.get('functional_front_axis') or record.get('front_axis')
    direction = _object(record.get('direction_annotation'))
    axis = axis or direction.get('functional_front_axis') or direction.get('front_axis')
    axis = str(axis or '').upper().lstrip('+-')
    width = dims[1] if axis == 'X' else dims[0]
    width_basis = 'native_Y_perpendicular_to_front_X' if axis == 'X' else (
        'native_X_perpendicular_to_front_Y' if axis == 'Y' else 'native_X_axis_front_unknown')
    for name, value in [('width', width), ('height', dims[2])]:
        if need.get('min_' + name + '_m') is not None and value < need['min_' + name + '_m']:
            return None
        if need.get('max_' + name + '_m') is not None and value > need['max_' + name + '_m']:
            return None
    room = need.get('room_dimensions_m')
    if room and not ((dims[0] <= room[0] and dims[1] <= room[1]) or
                     (dims[1] <= room[0] and dims[0] <= room[1])):
        return None
    if room and len(room) == 3 and dims[2] > room[2]:
        return None
    target = need.get('target_width_m')
    return width, width_basis, abs(width-target) if target is not None else 0.


def _residential_desk_fit(need, dims, width_basis):
    """Soft discovery cost from proven canonical metadata; never admission.

    A known Z-up tuple alone does not identify the front/depth axis. Unknown
    fronts keep depth unknown; preview/source tuples never supply either axis.
    """
    if not need.get('residential_desk_preference'):
        return None
    evidence=dict(status='metadata_frame_unknown' if dims is None else 'canonical_metadata_only',
                  depth_m=None,height_m=None,depth_status='metadata_frame_unknown',penalty=0.,
                  functional_use_verified=False,hard_filter=False)
    if dims is None:return evidence
    preferences=need.get('size_preferences',{})
    depth=(dims[0] if width_basis=='native_Y_perpendicular_to_front_X' else
           dims[1] if width_basis=='native_X_perpendicular_to_front_Y' else None)
    evidence.update(depth_m=depth,height_m=dims[2],
                    depth_status='canonical_metadata_only' if depth is not None else 'metadata_front_unknown')
    penalty=0.
    for axis,value in (('depth',depth),('height',dims[2])):
        if value is None:continue
        low=preferences.get('min_'+axis+'_m');high=preferences.get('max_'+axis+'_m')
        target=preferences.get('target_'+axis+'_m')
        if target:penalty+=abs(value-target)/target
        if low and value<low:penalty+=(low-value)/low
        if high and value>high:penalty+=(value-high)/high
    evidence['penalty']=penalty
    return evidence


def _schema(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, required in REQUIRED_COLUMNS.items():
        if table not in tables or not required <= {r[1] for r in db.execute('PRAGMA table_info(' + table + ')')}:
            raise ValueError('unsupported_index_schema: missing table/columns ' + table)
    row = db.execute("SELECT value_json FROM metadata WHERE key='manifest'").fetchone()
    manifest = _object(row[0]) if row else {}
    if manifest.get('schema') != 'rhg.annotation_integration.v1':
        raise ValueError('unsupported_index_manifest: expected rhg.annotation_integration.v1')
    return manifest


def _compact_record(text):
    record = _object(text)
    # Strip large hierarchy/runtime-evidence trees after extracting ranking fields.
    keep = {'asset_id', 'category', 'dimensions_m', 'dimensions_frame', 'canonical_transform_scope', 'units_and_up_axis', 'canonical_front_axis', 'functional_front_axis',
            'front_axis', 'direction_annotation', 'tags', 'style', 'style_tags',
            'style_metadata', 'design_style', 'aesthetic_style', 'source', 'canonical_path',
            'canonical_source_path', 'asset_sha256', 'source_sha256', 'canonical_source_sha256',
            'runtime_path', 'runtime_sha256', 'content_hash', 'annotation_source', 'runtime_preflight',
            'colors','color','color_tags','materials','material','material_tags','shapes','shape','shape_tags',
            'canonical_transform','annotation_status','canonical_role','primary_role','functional_slots'}
    compact = {k: v for k, v in record.items() if k in keep}
    fields = _object(record.get('field_values'))
    compact['field_values'] = {k: v for k, v in fields.items() if k in
                              {'dimensions', 'coordinate_transform', 'units_and_up_axis', 'semantic', 'direction', 'function', 'style', 'style_tags', 'style_metadata',
                               'design_style', 'aesthetic_style', 'tags', 'colors','color','color_tags',
                               'materials','material','material_tags','shapes','shape','shape_tags'}}
    compact['attributes']={k:v for k,v in _object(record.get('attributes')).items()
                           if k in {'style','colors','materials','shape'}}
    return compact


def _admission_metadata(record):
    """Decision inputs read by native build_candidate, without evidence trees.

    The full raw record/hash is still hydrated for the selected source. This
    projection only drives metadata prechecks, not preparation or provenance.
    """
    keys=('asset_id','category','canonical_role','primary_role','canonical_path',
          'dimensions_m','canonical_transform','annotation_status',
          'canonical_front_axis','functional_front_axis','front_axis','functional_slots')
    result={k:record[k] for k in keys if k in record}
    direction={'screen_front_axis','head_axis','door_front_axis','functional_front_axis',
               'front_axis','overlay_front_axis','render_front_axis','axis_frame',
               'overlay_frame','orientation_policy'}
    units={'up_axis','meters_per_unit'}
    def subset(value, fields):
        if not isinstance(value,dict):return value
        selected={k:v for k,v in value.items() if k in fields}
        # Native top-level direction/units use `top or field_values`. A truthy
        # top object with only unconsumed keys must continue to mask the fallback.
        return selected or ({'_projection_presence':True} if value else {})
    for key, fields in [('direction_annotation',direction),('units_and_up_axis',units)]:
        if key in record:result[key]=subset(record[key],fields)
    fields=record.get('field_values') or {}
    result['field_values']={k:subset(fields[k],wanted) for k,wanted in (
        ('direction',direction),('units_and_up_axis',units),
        ('coordinate_transform',{'source_to_canonical','source_to_offline_canonical'}),
        ('semantic',{'fine_type'}),('function',{'functional_slots'})) if k in fields}
    return result


def _matching_roles(label):
    role = _role(label)
    roles = {role}
    if role in {'gas_hob', 'electric_hob', 'induction_hob', 'hob', 'stove',
                'gas_stove', 'electric_stove', 'range', 'gas_range', 'electric_range', 'oven'}:
        roles.add('cooktop')
    # These are discovery families: only native source/component qualification
    # can establish that a cabinet or island actually supplies a usable counter.
    if role in {'cabinet', 'base_cabinet', 'kitchen_cabinet', 'sideboard',
                'counter', 'kitchen_island'}:
        roles.add('kitchen_counter')
    # Discovery only: bathroom wash units retain their source type; native
    # source semantics and installation checks still determine usable function.
    if role == 'bathroom_vanity':
        roles.add('vanity')
    return roles


def _domain_rows(db, role, data, deadline, *, scoped=False):
    """Cache scoped and complete role domains independently within one batch."""
    if scoped:
        needs=[n for n in data['needs'] if _role(n['role'])==role
               and n.get('domain_style_ids') and style_policy(n)!='soft']
        scope_key=(role,tuple(sorted({s for n in needs for s in n['domain_style_ids']})),
                   tuple(sorted(n['asset_id'] for n in needs)) if all(n.get('asset_id') for n in needs) else ())
        domains=data.setdefault('_scoped_domains',{})
        if scope_key in domains:return domains[scope_key]
        styles=scope_key[1]
        # Frozen indexes may predate a discovery-family alias. Resolve their
        # stored labels at read time without rewriting index or style membership.
        role_labels=sorted(label for label, in db.execute(
            'SELECT DISTINCT role FROM style_role_candidates')
            if role in _matching_roles(label)) or [role]
        query=('SELECT DISTINCT style_id,asset_id FROM style_role_candidates WHERE role IN ('
               +','.join('?' for _ in role_labels)+') AND style_id IN ('
               +','.join('?' for _ in styles)+')')
        params=[*role_labels,*styles]
        if scope_key[2]:
            query+=' AND asset_id IN ('+','.join('?' for _ in scope_key[2])+')';params.extend(scope_key[2])
        pairs=list(db.execute(query,params))
        members=sorted({r[1] for r in pairs})
        data.setdefault('_scoped_memberships',set()).update((r[0],role,r[1]) for r in pairs)
        data.setdefault('_tags',{})
        for start in range(0,len(members),400):
            ids=members[start:start+400]
            for aid,label in db.execute('SELECT asset_id,tag FROM function_tags WHERE asset_id IN ('+','.join('?' for _ in ids)+')',ids):
                data['_tags'].setdefault(aid,set()).add(label)
        # The union is filtered by each need's memberships during ranking.
        # Never populate the complete-role cache with this restricted pool.
        rows=_decode_rows(db,members,data,deadline)
        domains[scope_key]=rows
        return rows
    if '_domains' not in data:
        data['_domains'] = {}
        data['_members'] = {}
        data.setdefault('_tags', {})
        requested_roles = {_role(n['role']) for n in data['needs']}
        # DISTINCT category enumeration uses the native category indexes, avoiding
        # a cold NFS scan of large JSON-bearing rows unrelated to requested roles.
        for table, column in [('annotations', 'category'), ('assets', 'normalized_category'),
                              ('asset_descriptors', 'category')]:
            labels = [r[0] for r in db.execute('SELECT DISTINCT ' + column + ' FROM ' + table)
                      if _matching_roles(r[0]) & requested_roles]
            for start in range(0, len(labels), 400):
                chunk = labels[start:start+400]
                query = ('SELECT asset_id,' + column + ' FROM ' + table + ' WHERE ' +
                         column + ' IN (' + ','.join('?' for _ in chunk) + ')')
                for aid, label in db.execute(query, chunk):
                    if time.monotonic() > deadline:
                        raise ValueError('index_query_timeout: domain membership incomplete')
                    for matched_role in _matching_roles(label) & requested_roles:
                        data['_members'].setdefault(matched_role, set()).add(aid)
        for table, column in [('functional_slots', 'slot'), ('function_tags', 'tag')]:
            for aid, label in db.execute('SELECT asset_id,' + column + ' FROM ' + table):
                if time.monotonic() > deadline:
                    raise ValueError('index_query_timeout: domain membership incomplete')
                for canonical in _matching_roles(label) & requested_roles:
                    data['_members'].setdefault(canonical, set()).add(aid)
                if table == 'function_tags':
                    data['_tags'].setdefault(aid, set()).add(label)
    if role in data['_domains']:
        return data['_domains'][role]
    rows = _decode_rows(db, data['_members'].get(role, set()), data, deadline)
    data['_domains'][role] = rows
    return rows


def _decode_rows(db, members, data, deadline):
    rows = []
    query = '''SELECT a.*, g.dimensions_json, g.source AS asset_source,
        g.record_json AS asset_record_json, d.descriptor_json, d.asset_sha256,
        d.source AS descriptor_source, d.canonical_path AS descriptor_path
        FROM annotations a LEFT JOIN assets g ON g.asset_id=a.asset_id
        LEFT JOIN asset_descriptors d ON d.asset_id=a.asset_id
        WHERE a.asset_id IN ({placeholders})'''
    members = sorted(members)
    for start in range(0, len(members), 400):
        chunk = members[start:start+400]
        for row in db.execute(query.format(placeholders=','.join('?' for _ in chunk)), chunk):
            if time.monotonic() > deadline:
                raise ValueError('index_query_timeout: full role metadata incomplete')
            row = dict(row)
            raw = row['record_json']
            row['_raw_sha256'] = hashlib.sha256(raw.encode()).hexdigest() if isinstance(raw, str) else None
            for field in ('record_json', 'asset_record_json', 'descriptor_json'):
                row[field] = _compact_record(row[field])
            rows.append(row)
    if data.get('appearance_index'):
        from appearance_observations import load_observations
        observations=load_observations(data['appearance_index'],members,deadline=deadline)
        for row in rows:
            row['_appearance_observation']=observations.get(row['asset_id'])
    return rows


def _cross_style_members(db, role, data, deadline):
    """Role members across all styles, for a function whose style domain has no
    candidate. Same membership sources as the unscoped discovery (category
    columns, functional slots, function tags); cached per role."""
    cache = data.setdefault('_cross_style_members', {})
    if role in cache:
        return cache[role]
    members = set()
    for table, column in [('annotations', 'category'), ('assets', 'normalized_category'),
                          ('asset_descriptors', 'category'), ('functional_slots', 'slot'),
                          ('function_tags', 'tag')]:
        labels = [r[0] for r in db.execute('SELECT DISTINCT ' + column + ' FROM ' + table)
                  if role in _matching_roles(r[0])]
        for start in range(0, len(labels), 400):
            chunk = labels[start:start+400]
            for aid, in db.execute('SELECT asset_id FROM ' + table + ' WHERE ' + column +
                                   ' IN (' + ','.join('?' for _ in chunk) + ')', chunk):
                if time.monotonic() > deadline:
                    raise ValueError('index_query_timeout: cross-style role membership incomplete')
                members.add(aid)
    tags = data.setdefault('_tags', {})
    ids = sorted(members - set(tags))
    for start in range(0, len(ids), 400):
        chunk = ids[start:start+400]
        for aid, label in db.execute('SELECT asset_id,tag FROM function_tags WHERE asset_id IN ('
                                     + ','.join('?' for _ in chunk) + ')', chunk):
            tags.setdefault(aid, set()).add(label)
    cache[role] = members
    return members


def _cross_style_domain_rows(db, role, data, deadline, pinned=None):
    """Decoded cross-style role rows; a pin decodes only that one member row."""
    members = _cross_style_members(db, role, data, deadline)
    if pinned is not None:
        return _decode_rows(db, {pinned} & members, data, deadline)
    cache = data.setdefault('_cross_style_domains', {})
    if role not in cache:
        cache[role] = _decode_rows(db, members, data, deadline)
    return cache[role]


def _soft_memberships(db,role,rows,data,deadline):
    cache=data.setdefault('_soft_memberships',{}).setdefault(role,{})
    ids=sorted({r['asset_id'] for r in rows}-set(cache))
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='style_role_candidates'").fetchone():
        return cache
    for start in range(0,len(ids),400):
        chunk=ids[start:start+400]
        for aid in chunk:cache[aid]=[]
        query='SELECT asset_id,style_id,membership_status,role FROM style_role_candidates WHERE asset_id IN ('+','.join('?' for _ in chunk)+')'
        for aid,sid,status,label in db.execute(query,chunk):
            if time.monotonic()>deadline:raise ValueError('index_query_timeout: style membership incomplete')
            if role in _matching_roles(label):cache[aid].append(dict(style_id=sid,membership_status=status))
    return cache


def _rank_need(db, need, role, data, deadline, cross_style=False):
    if style_policy(need)=='soft':
        return _rank_need_in_domain(db,soft_need(need),role,data,deadline,True)
    explicit_style = (need.get('explicit_appearance') or {}).get('style_tags')
    if need.get('style_domain_exhausted') and need.get('domain_style_ids') and not explicit_style:
        # Every candidate of the style domain was rejected downstream: rank the
        # full cross-style role domain (closest style first) for this function.
        report = _rank_need_in_domain(db, need, role, data, deadline, True)
        report['style_domain_fallback'] = dict(status='cross_style_fallback_style_domain_exhausted',
                                               domain_style_ids=list(need['domain_style_ids']))
        return report
    report = _rank_need_in_domain(db, need, role, data, deadline, cross_style)
    # Scene style is a preference: style-domain membership is the style signal,
    # so any available domain member is used first. Only when the style domain
    # has no available candidate for this function, rank the full cross-style
    # role domain with the same style penalty (closest first). Per-item explicit
    # appearance requirements stay hard. An asset pin (e.g. hydrating a source
    # chosen by this fallback) still resolves to exactly that one asset.
    if (not cross_style and need.get('domain_style_ids')
            and not (need.get('explicit_appearance') or {}).get('style_tags')
            and not report.get('ranked_assets')):
        fallback = _rank_need_in_domain(db, need, role, data, deadline, True)
        fallback['style_domain_fallback'] = dict(
            status='cross_style_fallback_empty_style_domain',
            domain_style_ids=list(need['domain_style_ids']),
            style_domain_status=report['status'],
            style_domain_available_count=report['available_count'],
            style_domain_style_counts=report['style_counts'])
        if fallback['ranked_assets'] or not report['ranked_assets']:
            return fallback
    return report


def _rank_need_in_domain(db, need, role, data, deadline, cross_style=False):
    soft=style_policy(need)=='soft'
    combination_first=need.get('style_selection_mode')=='combination_first'
    requested_style = _tokens(need.get('style')) | _tokens(need.get('style_tags')) | _tokens(need.get('tags'))
    requested_functions = _tokens(need.get('function_tags'))
    report = dict(entity_id=need['entity_id'], role=role, full_match_count=0, examined_count=0,
                  dimensionally_suitable_count=0, available_count=0, excluded_count=0,
                  dimensional_status='metadata_only',
                  dimensional_basis='proven_canonical_metadata_frame_width_height_and_room_envelope',
                  dimension_frame_unknown_count=0, unresolved_assets=[],
                  role_evidence_status=('component_discovery_requires_native_gate' if role == 'cooktop'
                                        else 'counter_family_discovery_requires_native_gate' if role == 'kitchen_counter'
                                        else 'metadata_role_discovery_only'),
                  style_status='style_requested' if requested_style else 'style_not_requested',
                  style_basis='explicit_style_fields_or_style_namespaced_tags_only',
                  requested_style_tags=sorted(requested_style), style_counts={}, hits=[],
                  pin_status='explicit_asset_pin' if 'asset_id' in need else 'not_pinned',
                  match_basis='annotation_asset_descriptor_category_or_slot_or_role_tag',
                  status='no_candidates')
    excluded = set(data['excluded']) | set(need.get('exclude_asset_ids', [])) | ASSET_BLOCKLIST
    allowed = set(need['candidate_asset_ids']) if 'candidate_asset_ids' in need else None
    best, styles, ranked = [], Counter(), []
    explicit_counts=Counter();combination_counts=Counter()
    rows = (_cross_style_domain_rows(db, role, data, deadline, need.get('asset_id')) if cross_style
            else _domain_rows(db, role, data, deadline, scoped=bool(need.get('domain_style_ids'))))
    memberships=_soft_memberships(db,role,rows,data,deadline) if soft else {}
    if soft:report.update(style_policy='soft',domain_scope='complete_role_domain',domain_count=len(rows))
    for row in rows:
        if time.monotonic() > deadline:
            raise ValueError('index_query_timeout: full role coverage incomplete')
        aid, raw = row['asset_id'], row['record_json']
        if need.get('domain_style_ids') and not cross_style:
            if not any((sid,role,aid) in data['_scoped_memberships'] for sid in need['domain_style_ids']):continue
        report['full_match_count'] += 1
        report['examined_count'] += 1
        record = _object(raw)
        if not record or record.get('asset_id') != aid:
            continue
        dims, dimensions_basis, frame_basis, metadata_dims = _dimensions(row, record)
        frame_unknown = dims is None and frame_basis.startswith('metadata_frame_unknown')
        if frame_unknown:
            report['dimension_frame_unknown_count'] += 1
            # A preview frame cannot reject the source or prove dimensional fit.
            # Use width only as a soft activation-order hint, with no hard limits.
            hint_need = {'target_width_m': need.get('target_width_m')}
            fit = _fit(hint_need, metadata_dims, record)
        else:
            fit = _fit(need, dims, record) if dims else None
            if fit is None:
                continue
            report['dimensionally_suitable_count'] += 1
        function_tags = data['_tags'].get(aid, set())
        labels, style_basis = _style(record)
        for tag in function_tags:
            if isinstance(tag, str) and tag.casefold().startswith('style:'):
                labels.update(_tokens(tag.split(':', 1)[1]))
                style_basis.append('function_tags.tag[style:]')
        for prefix, text in [('assets.record_json', row['asset_record_json']),
                             ('asset_descriptors.descriptor_json', row['descriptor_json'])]:
            tags, origins = _style(_object(text))
            labels.update(tags)
            style_basis += [prefix + '.' + origin for origin in origins]
        observation=row.get('_appearance_observation')
        if observation:
            labels=set(observation.get('features',{}).get('style_tags',[]))
            style_basis=observation.get('basis',{}).get('style_tags',[])
        if not requested_style:
            style_status, style_penalty = 'style_not_requested', 0
        elif not labels:
            style_status, style_penalty = 'style_unknown', 1
        elif requested_style & labels:
            style_status, style_penalty = 'style_match', 0
        elif labels & requested_style:
            style_status, style_penalty = 'style_partial_match', .5
        else:
            style_status, style_penalty = 'style_mismatch', 2
        style_rank=None
        if soft:
            style_rank=rank_memberships(role,need.get('preferred_style_ids'),memberships.get(aid,[]))
            style_status=('style_exempt' if style_rank['style_exempt'] else 'style_match' if style_rank['tier']==0 else 'style_family_match' if style_rank['tier']==1 else 'style_mismatch' if style_rank['tier']==2 else 'style_unknown')
            style_penalty=0
        styles[style_status] += 1
        if aid in excluded:
            report['excluded_count'] += 1
            continue
        if 'asset_id' in need and aid != need['asset_id']:
            continue
        if allowed is not None and aid not in allowed:
            continue
        if requested_functions and not requested_functions <= _tokens(list(function_tags)):
            continue
        appearance,appearance_basis=appearance_features(record)
        for prefix,text in [('assets.record_json',row['asset_record_json']),
                            ('asset_descriptors.descriptor_json',row['descriptor_json'])]:
            more,origins=appearance_features(_object(text))
            for dimension in appearance:
                appearance[dimension]=sorted(set(appearance[dimension])|set(more[dimension]))
                appearance_basis[dimension]+=[prefix+'.'+v for v in origins[dimension]]
        appearance['style_tags']=sorted(set(appearance['style_tags'])|labels)
        appearance_basis['style_tags']+=style_basis
        observation=row.get('_appearance_observation')
        if observation:
            # The joined source release is independent of preparation caches.
            # Its source identity must also match the actual native candidate
            # before the controller may rely on these appearance observations.
            appearance={k:sorted(set(observation.get('features',{}).get(k,[]))) for k in appearance}
            appearance_basis=observation.get('basis',{})
            labels=set(appearance['style_tags'])
            if requested_style and not soft:
                style_status=('style_unknown' if not labels else 'style_match' if requested_style&labels else
                              'style_partial_match' if requested_style&labels else 'style_mismatch')
        assessment=assess_appearance(appearance,need.get('style_preferences'),need.get('explicit_appearance'),
                                    style_match=need.get('explicit_style_match','all'))
        explicit_counts[assessment['explicit_appearance_status']]+=1
        combination_counts[assessment['combination_status']]+=1
        if assessment['explicit_appearance_status'] in {'unknown','mismatch'}:
            continue
        report['available_count'] += 1
        width, width_basis, distance = fit
        weights = need.get('weights', {})
        score = (weights.get('dimension', 1.) * distance / (need.get('target_width_m') or 1.) +
                 weights.get('style', 1.) * style_penalty)
        desk_fit=_residential_desk_fit(need,dims,width_basis)
        if desk_fit is not None:
            score+=weights.get('dimension',1.)*desk_fit['penalty']
        wardrobe_fit=None
        if role=='wardrobe' and need.get('adaptive_wardrobe_preference'):
            cap=need.get('size_preferences',{}).get('max_width_m')
            known_width=not frame_unknown and width_basis in (
                'native_Y_perpendicular_to_front_X','native_X_perpendicular_to_front_Y')
            proxy_width=max(dims[:2]) if not frame_unknown and dims is not None and not known_width else None
            ranking_width=width if known_width else proxy_width
            basis=('canonical_metadata_only' if known_width else
                   'canonical_long_side_front_unknown_proxy' if proxy_width is not None else 'metadata_width_unknown')
            overshoot=max(0.,ranking_width-cap) if ranking_width is not None and cap is not None and cap>0 else 0.
            penalty=overshoot/cap if cap is not None and cap>0 else 0.
            # The same provisional long side drives target distance and overflow;
            # it never certifies functional width or changes hard admission.
            if proxy_width is not None and need.get('target_width_m'):
                score+=weights.get('dimension',1.)*(abs(proxy_width-need['target_width_m'])-distance)/need['target_width_m']
            wardrobe_fit=dict(width_m=width if known_width else None,ranking_width_m=ranking_width,
                soft_max_width_m=cap,wall_run_overshoot_m=overshoot,penalty=penalty,hard_filter=False,
                status=basis,basis=basis)
            score+=weights.get('dimension',1.)*penalty
        tie_group = need.get('pair_group') or need.get('pair_id') or need['entity_id']
        tie = hashlib.sha256(json.dumps([data['seed'], tie_group, aid], ensure_ascii=False).encode()).hexdigest()
        band = math.floor(score / SCORE_BAND) if SCORE_BAND > 0 else score
        key = (int(frame_unknown), band, tie, score, aid)
        if soft:
            if role=='wardrobe' and need.get('adaptive_wardrobe_preference'):
                # Keep source-frame certainty and explicit appearance filtering;
                # default appearance must not outrank the bedroom storage width.
                key=(style_rank['tier'],style_rank['membership_penalty'],
                     int(frame_unknown),band,*assessment['combination_rank'][1:],tie,score,aid)
            else:
                key=(style_rank['tier'],style_rank['membership_penalty'],*assessment['combination_rank'][1:],*key)
        elif combination_first:
            key=tuple(assessment['combination_rank'])+key
        raw_sha256 = row['_raw_sha256']
        dimensional_status = 'metadata_frame_unknown' if frame_unknown else 'metadata_only'
        compact = dict(asset_id=aid, score=score, style_status=style_status,
                       raw_record_sha256=raw_sha256, dimensions_m=dims,
                       dimensional_status=dimensional_status, dimension_frame_basis=frame_basis,
                       dimensional_fit_verified=False)
        # Preserve the exact lightweight annotation inputs needed by the native
        # placement builder for every ranked source, including beyond raw hits.
        # This is metadata for early rejection, never preparation evidence.
        admission_metadata = _admission_metadata(record)
        if desk_fit is not None:
            compact['residential_desk_fit']=desk_fit
            compact['score_basis']=('provisional_unverified_width_hint_and_style' if frame_unknown else
                                    'canonical_metadata_width_desk_depth_height_and_style')
        if wardrobe_fit is not None:compact['adaptive_wardrobe_fit']=wardrobe_fit
        if soft:compact.update(style_policy='soft',style_rank=style_rank)
        compact['source_admission_metadata'] = admission_metadata
        compact['source_admission_projection'] = 'native_annotation_entry_v1'
        if combination_first or need.get('explicit_appearance'):
            compact.update(assessment,appearance_features=appearance,appearance_basis=appearance_basis)
            if observation:
                compact['appearance_observation']={k:observation.get(k) for k in (
                    'record_id','record_sha256','source_sha256','runtime_sha256','status')}
        if frame_unknown:
            compact.update(metadata_dimensions_m=metadata_dims, dimensions_basis=dimensions_basis,
                           score_basis='provisional_unverified_width_hint_and_style')
            report['unresolved_assets'].append(compact)
        ranked.append((key, compact))
        if len(best) >= data['batch_size'] and key >= best[-1][0]:
            continue
        identities = {k: record[k] for k in (
            'source', 'canonical_path', 'canonical_source_path', 'asset_sha256',
            'source_sha256', 'canonical_source_sha256', 'runtime_path', 'runtime_sha256',
            'content_hash', 'annotation_source', 'runtime_preflight') if record.get(k) is not None}
        for prefix, text in [('assets.record_json', row['asset_record_json']),
                             ('asset_descriptors.descriptor_json', row['descriptor_json'])]:
            source_record = _object(text)
            supplied = {k: source_record[k] for k in (
                'source', 'canonical_path', 'canonical_source_path', 'asset_sha256',
                'source_sha256', 'canonical_source_sha256', 'runtime_path', 'runtime_sha256',
                'content_hash', 'annotation_source', 'runtime_preflight') if source_record.get(k) is not None}
            if supplied:
                identities[prefix] = supplied
        for k, v in [('asset_source', row['asset_source']), ('descriptor_source', row['descriptor_source']),
                     ('descriptor_asset_sha256', row['asset_sha256']), ('descriptor_canonical_path', row['descriptor_path'])]:
            if v is not None:
                identities[k] = v
        hit = dict(asset_id=aid, admitted=False, status='discovery_only_unprepared',
                   raw_record_sha256=raw_sha256,
                   source_identities=identities, dimensions_m=dims, dimensions_basis=dimensions_basis,
                   metadata_width_m=None if frame_unknown else width,
                   metadata_width_hint_m=width if frame_unknown else None,
                   width_basis=('unverified_hint:'+width_basis if frame_unknown else width_basis),
                   target_distance_m=None if frame_unknown else distance,
                   provisional_target_distance_m=distance if frame_unknown else None,
                   dimensional_status=dimensional_status, dimension_frame_basis=frame_basis,
                   dimensional_fit_verified=False, metadata_dimensions_m=metadata_dims,
                   score_basis=('provisional_unverified_width_hint_and_style' if frame_unknown
                                else 'canonical_metadata_width_and_style'), style_status=style_status,
                   style_tags=sorted(labels), style_basis=sorted(set(style_basis)),
                   function_tags=sorted(function_tags), score=score,
                   index_flags={k: row[k] for k in ('core_complete', 'generation_eligible', 'runtime_verified')})
        if desk_fit is not None:
            hit['residential_desk_fit']=desk_fit
            if not frame_unknown:hit['score_basis']='canonical_metadata_width_desk_depth_height_and_style'
        if soft:hit.update(style_policy='soft',style_rank=style_rank)
        hit['source_admission_metadata'] = admission_metadata
        hit['source_admission_projection'] = 'native_annotation_entry_v1'
        if combination_first or need.get('explicit_appearance'):
            hit.update(assessment,appearance_features=appearance,appearance_basis=appearance_basis)
            if observation:hit['appearance_observation']=observation
        best.append((key, hit))
        best.sort(key=lambda item: item[0])
        del best[data['batch_size']:]
    report['style_counts'] = dict(styles)
    report['explicit_appearance_counts']=dict(explicit_counts)
    report['combination_counts']=dict(combination_counts)
    report['selection_order']='explicit_requirements_then_combination_then_size' if combination_first else 'legacy_style_and_size'
    if soft:report['selection_order']='style_tier_membership_then_nonstyle_appearance_frame_size'
    report['appearance_qualified']=False
    ranked.sort(key=lambda item: item[0])
    report['ranked_assets'] = [item for _, item in ranked]
    report['cache_identity_status'] = 'native_source_identity_verification_required'
    report['hits'] = [hit for _, hit in best]
    for hit in report['hits']:
        hit['raw_record_json'] = db.execute('SELECT record_json FROM annotations WHERE asset_id=?',
                                           (hit['asset_id'],)).fetchone()[0]
    report['unresolved_assets'] = [item for _, item in ranked if item['dimensional_status'] == 'metadata_frame_unknown']
    if report['dimension_frame_unknown_count']:
        report['dimensional_status'] = ('metadata_only_with_unresolved_frames' if any(
            item['dimensional_status'] == 'metadata_only' for _, item in ranked) else 'metadata_frame_unknown')
    report['hits_truncated'] = report['available_count'] > len(best)
    report['status'] = 'candidates_found' if best else (
        'explicit_appearance_evidence_missing_or_mismatch' if need.get('explicit_appearance') else
        'pinned_asset_unavailable' if 'asset_id' in need else 'no_candidates')
    return report


def _worker(data):
    result = _base(data['path'])
    try:
        roles = [_validate_need(need) for need in data['needs']]
        ids = [n['entity_id'] for n in data['needs']]
        if len(set(ids)) != len(ids):
            raise ValueError('duplicate_entity_id')
        path = Path(data['path']).absolute()
        if not path.is_file():
            raise ValueError('missing_index: ' + str(path))
        path = path.resolve()
        if any(path.with_name(path.name + suffix).exists() for suffix in ('-wal', '-shm')):
            raise ValueError('unsupported_index_wal_snapshot: supply a quiescent standalone index')
        before = path.stat()
        appearance_path=Path(data['appearance_index']).resolve() if data.get('appearance_index') else None
        appearance_before=appearance_path.stat() if appearance_path else None
        if appearance_path:
            if any(appearance_path.with_name(appearance_path.name+s).exists() for s in ('-wal','-shm')):
                raise ValueError('unsupported_appearance_wal_snapshot')
            result['appearance_database']=dict(path=str(appearance_path),size_bytes=appearance_before.st_size,
                mtime_ns=appearance_before.st_mtime_ns,scope='source_appearance_observations_not_native_admission')
        deadline = time.monotonic() + QUERY_TIMEOUT_S
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.25) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA query_only=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 2000)
            db.create_function('retrieval_role', 1, _role, deterministic=True)
            db.execute('BEGIN')
            manifest = _schema(db)
            result['database'].update(resolved_path=str(path), size_bytes=before.st_size,
                                      mtime_ns=before.st_mtime_ns, manifest=manifest,
                                      source_identities={k: manifest[k] for k in (
                                          'source_ledger', 'registry_sha256', 'preflight_sha256') if k in manifest})
            for need, role in zip(data['needs'], roles):
                result['needs'].append(_rank_need(db, need, role, data, deadline))
        after = path.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
            raise ValueError('database_changed_during_retrieval')
        if appearance_path:
            appearance_after=appearance_path.stat()
            if (appearance_before.st_size,appearance_before.st_mtime_ns,appearance_before.st_ino)!=(
                    appearance_after.st_size,appearance_after.st_mtime_ns,appearance_after.st_ino):
                raise ValueError('appearance_database_changed_during_retrieval')
        result['status'] = 'ok'
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        result['needs'] = []
        message = ('index_query_timeout: SQLite interrupted; full coverage incomplete'
                   if isinstance(exc, sqlite3.OperationalError) and str(exc) == 'interrupted'
                   else type(exc).__name__ + ': ' + str(exc))
        result['errors'].append(message)
        result['unverified'].append('coverage_incomplete')
    return result


if __name__ == '__main__':
    if sys.argv[1:] != ['--worker']:
        raise SystemExit('Library API: retrieve_candidates(Path(index), needs)')
    print(json.dumps(_worker(json.load(sys.stdin)), allow_nan=False))
