"""Bounded native preparation after full-index discovery; pools are reuse caches.

Run on the execution host, inside its private read-only NFS namespace. Native
engine files are read/imported, never patched. Only output_dir is written.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import signal
import shutil
import sqlite3
import subprocess
import sys
import threading
import time

try:
    import persistent_digest as _persistent_digest
except Exception:
    _persistent_digest = None

POOL_SCHEMA = 'rhg.prepared_asset_pool.v2'
_COLUMNS = 'candidate_key,asset_id,candidate_json,geometry_json,support_json'


def _read(path):
    return json.loads(Path(path).read_text())


def _write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + '\n')
    temporary.replace(path)


def _sha(path):
    path = Path(path)
    before = path.stat()
    ident = None
    if _persistent_digest is not None:
        ident = _persistent_digest.identity(path, stat=before)
        cached = _persistent_digest.lookup(ident)
        if cached is not None:
            after = path.stat()
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError('input_changed_during_hash: ' + str(path))
            return cached
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            digest.update(block)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise ValueError('input_changed_during_hash: ' + str(path))
    value = digest.hexdigest()
    if _persistent_digest is not None:
        _persistent_digest.record(ident, value)
    return value


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _rows(path):
    with sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True) as db:
        db.execute('PRAGMA query_only=ON')
        return list(db.execute('SELECT ' + _COLUMNS + ' FROM candidates ORDER BY candidate_key'))


def _checked_pool(path, native, parent=None):
    path = Path(path)
    receipt = _read(path.with_suffix('.receipt.json'))
    if receipt.get('schema') != POOL_SCHEMA or _sha(path) != receipt.get('sha256'):
        raise ValueError('pool_integrity_changed: ' + str(path))
    for key, expected in [('importer_signature', native.signature),
                          ('support_signature', native.support_signature),
                          ('blender_version', native.version)]:
        if receipt.get(key) != expected:
            raise ValueError('pool_' + key + '_changed: ' + str(path))
    if parent and receipt.get('parent_pool_sha256') != parent['sha256']:
        raise ValueError('supplement_parent_changed')
    if parent and receipt.get('source_metadata_identity') != parent.get('source_metadata_identity'):
        raise ValueError('supplement_metadata_identity_changed')
    return receipt


def _indexed_release_records(delivery, ref, wanted):
    """Records of the wanted assets through the opt-in verified offset index.

    Same contract as the full scan: the whole records file must still hash to
    the published digest, and every returned row is re-read from its byte range
    and checked against its sealed line hash. None means: use the full scan
    (index not configured or not importable, or the cache directory unusable).
    """
    cache_root = os.environ.get('RHG_ATTRIBUTE_INDEX_CACHE')
    if not cache_root:
        return None
    try:
        from verified_attribute_index import load_indexed_rows
    except ImportError:
        return None
    records = Path(ref['uri'])
    if _sha(records) != ref['sha256']:
        raise ValueError('source_release_records_changed: ' + str(ref['uri']))
    try:
        rows, by_asset, _ = load_indexed_rows(records, delivery, ref['sha256'], cache_root)
    except OSError:
        return None
    found = []
    for aid in sorted(wanted):
        if aid in by_asset:
            found.extend(copy.deepcopy(row) for row in by_asset[aid])
    return found


def _release_records(specification, wanted):
    """Look up the complete real release before declaring any asset missing."""
    if isinstance(specification, (str, Path)):
        path = Path(specification)
        value = _read(path)
        if value.get('schema') in {'rhg.attribute_release_set.v1', 'rhg.attribute_release_catalog.v1'}:
            members = value['releases']
        else:
            members = [{'delivery': str(path), 'sha256': _sha(path)}]
    elif isinstance(specification, dict) and 'releases' in specification:
        members = specification['releases']
    else:
        members = [specification]
    result = {aid: [] for aid in wanted}
    for member in members:
        path = Path(member.get('delivery') or member['delivery_uri'])
        expected = member.get('sha256') or member.get('delivery_sha256')
        if not expected or _sha(path) != expected:
            raise ValueError('source_release_delivery_changed: ' + str(path))
        delivery = _read(path)
        ref = delivery['artifacts']['records.jsonl']
        found = _indexed_release_records(delivery, ref, wanted)
        if found is None:
            digest = hashlib.sha256()
            # Decode only matching records; do not load the 768 MB release into RAM.
            needles = [json.dumps(aid, ensure_ascii=False).encode() for aid in wanted]
            found = []
            with Path(ref['uri']).open('rb') as stream:
                for line in stream:
                    digest.update(line)
                    if any(needle in line for needle in needles):
                        record = json.loads(line)
                        if record.get('asset_id') in wanted:
                            found.append(record)
            if digest.hexdigest() != ref['sha256']:
                raise ValueError('source_release_records_changed: ' + str(ref['uri']))
        for record in found:
            result[record['asset_id']].append({'record': record,
                'release': {'delivery': str(path), 'sha256': expected}})
    return result


def _coerce_candidate(original, native):
    if 'raw_record_json' not in original:
        return copy.deepcopy(original)
    raw = original['raw_record_json']
    if not isinstance(raw, str) or hashlib.sha256(raw.encode('utf-8')).hexdigest() != original.get('raw_record_sha256'):
        raise ValueError('retrieval_raw_record_sha256_mismatch')
    record = json.loads(raw)
    if record.get('asset_id') != original.get('asset_id'):
        raise ValueError('retrieval_envelope_asset_id_mismatch')
    row = native.build_candidate(record, original['role'])
    if original.get('source_release_record_id'):
        row['source_release_record_id'] = original['source_release_record_id']
    for key in ('explicit_source_pins', 'activation_requirements', 'activation_entity'):
        if key in original:
            row[key] = copy.deepcopy(original[key])
    row['retrieval_provenance'] = {k: copy.deepcopy(original[k]) for k in
        ('raw_record_sha256', 'source_identities', 'role', 'entity_id') if k in original}
    return row


def _read_preparation_reference(ref):
    if not ref.get('uri') or not ref.get('sha256'):
        raise ValueError('candidate_preparation_reference_missing_or_changed')
    raw = Path(ref['uri']).read_bytes()
    if hashlib.sha256(raw).hexdigest() != ref['sha256']:
        raise ValueError('candidate_preparation_reference_missing_or_changed')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('candidate_preparation_reference_identity_mismatch')
    return value


def _stage_candidate(original, entries, runtime):
    """Prefer current bytes, then one verified published variant of the same asset.

    Annotation identities describe observations. Only explicit_source_pins (and
    the legacy explicit record selector) constrain a user's source selection.
    """
    row = copy.deepcopy(original)
    blockers = row.get('annotation_replacement_blockers') or []
    if set(blockers) - {'placement_direction_unresolved'}:
        raise ValueError('placement_metadata_pending: ' + repr(row['annotation_replacement_blockers']))
    observed_errors = {}
    def observed_hash(key, path):
        try:
            return _sha(path)
        except FileNotFoundError as exc:
            observed_errors[key] = str(exc)
            return None
    source_sha = observed_hash('source', row['canonical_path'])
    runtime_sha = observed_hash('runtime', row.get('runtime_path') or row['canonical_path'])
    pins = copy.deepcopy(row.get('explicit_source_pins') or {})
    if not isinstance(pins, dict):
        raise ValueError('explicit_source_pins_must_be_mapping')
    pinned_record = pins.get('record_id') or original.get('source_release_record_id')
    if (pins.get('record_id') and original.get('source_release_record_id')
            and pins['record_id'] != original['source_release_record_id']):
        raise ValueError('source_release_identity_conflicting_record_pins')
    matches = []; rejected = []
    for entry in entries:
        record = entry['record']; identity = record['identity']
        source, target = identity['source']['value'], identity['runtime']['value']
        actual = {'asset_id': record['asset_id'], 'record_id': record['record_id'],
                  'source_sha256': source['sha256'], 'asset_sha256': source['sha256'],
                  'runtime_sha256': target['sha256'], 'canonical_path': source['uri'],
                  'source_path': source['uri'], 'runtime_path': target['uri'],
                  'canonical_transform': identity['canonical_transform']['value']['matrix_row_major']}
        unknown = set(pins) - set(actual)
        if unknown:
            raise ValueError('source_release_identity_unsupported_explicit_pins: ' + repr(sorted(unknown)))
        if (record['asset_id'] != row['asset_id']
                or actual['canonical_transform'] != row['canonical_transform']
                or (pinned_record and record['record_id'] != pinned_record)
                or any(value is not None and actual[key] != value for key, value in pins.items())):
            continue
        if record['processing']['pool_status'] != 'prepared':
            rejected.append({'record_id': record['record_id'], 'reason': 'source_release_not_prepared',
                             'pool_status': record['processing']['pool_status']})
            continue
        matches.append(entry)
    exact = [e for e in matches if e['record']['identity']['source']['value']['sha256'] == source_sha
             and e['record']['identity']['runtime']['value']['sha256'] == runtime_sha]
    maximum = min(int(runtime.get('activation_max_published_variants', 16)), 64)
    if len(matches) > maximum:
        raise ValueError('source_release_identity_variant_limit_exceeded')
    verified = []
    for group in (exact, [entry for entry in matches if entry not in exact]):
        for entry in group:
            record = entry['record']; identity = record['identity']
            try:
                for key in ('source', 'runtime'):
                    value = identity[key]['value']
                    if _sha(value['uri']) != value['sha256']:
                        raise ValueError('source_release_identity_changed: ' + key)
                for dependency in identity['dependencies']['value']:
                    if _sha(dependency['uri']) != dependency['sha256']:
                        raise ValueError('source_release_dependency_changed')
                verified.append(entry)
            except (OSError, ValueError) as exc:
                rejected.append({'record_id': record['record_id'], 'reason': str(exc)})
        if verified:
            break
    matches = verified
    if len(matches) != 1:
        raise ValueError('source_release_identity_' + ('ambiguous' if matches else 'missing_or_mismatched')
                         + ': ' + json.dumps({'records': [e['record']['record_id'] for e in matches], 'rejected': rejected}))
    entry = matches[0]; record = entry['record']; identity = record['identity']
    selected_exact = (identity['source']['value']['sha256'] == source_sha
                      and identity['runtime']['value']['sha256'] == runtime_sha)
    roles = row.get('catalog_roles') or row.get('annotation_roles') or row.get('functional_slots')
    if not roles:
        raise ValueError('candidate_roles_missing')
    if not isinstance(roles, list) or not all(isinstance(r, str) and r for r in roles):
        raise ValueError('invalid_candidate_roles')
    dims = row['dimensions_m']
    if len(dims) != 3 or any(isinstance(v, bool) or not math.isfinite(float(v)) or float(v) <= 0 for v in dims):
        raise ValueError('invalid_candidate_dimensions')
    if row.get('canonical_front_axis') not in {'+X', '-X', '+Y', '-Y'}:
        registry = record.get('evidence_registry') or {}
        ref = registry.get('direct_execution_candidate') or registry.get('input') or {}
        payload = _read_preparation_reference(ref)
        direct = bool(registry.get('direct_execution_candidate'))
        reference = payload if direct else payload.get('candidate')
        expected = {'asset_id': row['asset_id'], 'asset_sha256': identity['source']['value']['sha256'],
                    'runtime_sha256': identity['runtime']['value']['sha256'],
                    'canonical_path': identity['source']['value']['uri'],
                    'runtime_path': identity['runtime']['value']['uri'], 'canonical_transform': row['canonical_transform']}
        if not isinstance(reference, dict) or any(reference.get(k) != v for k, v in expected.items()):
            raise ValueError('candidate_preparation_reference_identity_mismatch')
        axis = reference.get('canonical_front_axis') if direct else None
        if direct:
            if reference.get('front_axis_is_import_placeholder_only') is not True:
                raise ValueError('candidate_preparation_reference_identity_mismatch')
        else:
            # r9's frozen input is nested and has no placeholder declaration.
            # Only its separately hash-pinned actual import measurement supplies
            # a reference axis; historical geometry/support is never admitted.
            geometry_ref = registry.get('geometry_contract') or {}
            contract = _read_preparation_reference(geometry_ref)
            measured = contract.get('measurement') or {}
            frame = identity['canonical_transform']
            transform = frame['value']
            if (contract.get('schema') != 'rhg.geometry_contract.v2' or contract.get('passed') is not True
                    or contract.get('source_sha256') != expected['asset_sha256']
                    or contract.get('runtime_sha256') != expected['runtime_sha256']
                    or contract.get('canonical_transform') != expected['canonical_transform']
                    or frame.get('status') not in {'verified', 'measured'}
                    or (transform.get('units'), transform.get('up_axis'), transform.get('handedness')) != ('m', 'Z', 'right')
                    or measured.get('asset_id') != expected['asset_id']
                    or measured.get('runtime_path') != expected['runtime_path']
                    or any(measured.get(kind+'_sha256_'+suffix) != expected[key]
                           for kind, key in (('asset', 'asset_sha256'), ('runtime', 'runtime_sha256'))
                           for suffix in ('actual', 'expected'))
                    or any(measured.get(kind+'_sha256_verified') is not True for kind in ('asset', 'runtime'))):
                raise ValueError('candidate_preparation_reference_identity_mismatch')
            axis = measured.get('canonical_front_axis')
            row['source_preparation_geometry_reference'] = copy.deepcopy(geometry_ref)
        if axis not in {'+X', '-X', '+Y', '-Y'}:
            raise ValueError('candidate_preparation_reference_axis_missing')
        row.update(canonical_front_axis=axis,
                   front_axis_is_import_placeholder_only=True, functional_front_status='unknown',
                   source_preparation_reference=copy.deepcopy(ref))
    for key in ('source_support_geometry', 'source_geometry_probe_key', 'probe_implementation_sha256',
                'prepared_source_frame_contract', 'source_dependency_sha256', 'prepared_material_artifact',
                'source_material_pipeline_sha256', 'runtime_material_pair_qualification', 'texture_derivative_plan'):
        row.pop(key, None)
    row.update(canonical_path=identity['source']['value']['uri'], runtime_path=identity['runtime']['value']['uri'],
               asset_sha256=identity['source']['value']['sha256'], runtime_sha256=identity['runtime']['value']['sha256'],
               source_release_record_id=record['record_id'], catalog_roles=sorted(set(roles)),
               catalog_state='placement_candidate_unprepared', provisional_geometry_dimensions=True,
               oneoff_validation_required=True,
               annotation_dimension_consumption={'action': 'hint', 'comparable': False,
                   'snapshot_sha256': runtime['annotation_sha256'], 'lookup_sha256': None,
                   'reason': 'full_index_discovery_only; source_release_bytes_require_fresh_native_measurement'})
    row['activation_discovery'] = {'canonical_path': original['canonical_path'],
        'source_sha256': source_sha, 'annotation_source': copy.deepcopy(original.get('annotation_source')),
        'source_selection': ('explicit_published_release_variant' if pinned_record else 'exact_bytes' if selected_exact
                             else 'published_variant_selected_for_same_asset'),
        'published_source_differs_from_discovery': source_sha != row['asset_sha256'] or runtime_sha != row['runtime_sha256'],
        'observed_annotation_source_sha256': original.get('asset_sha256'),
        'observed_annotation_runtime_sha256': original.get('runtime_sha256'),
        'discovery_source_errors': observed_errors, 'explicit_source_pins': pins,
        'rejected_published_variants': rejected,
        'retrieval_provenance': copy.deepcopy(original.get('retrieval_provenance')),
        'prepared_cache_is_retrieval_boundary': False}
    row['pool_candidate_key'] = _fingerprint([row['asset_id'], row['canonical_path'],
        row['canonical_transform'], row['canonical_front_axis'], row['runtime_path']])
    return row, entry['release']


def _measured_fit(candidate, geometry, requirements):
    """Apply explicit numeric limits to native measurements in the prepared frame."""
    dimensions = geometry.get('dimensions_m')
    if not dimensions:
        if requirements:
            raise ValueError('native_measured_dimensions_missing')
        return {'status': 'not_available', 'functional_front_certified': False}
    if len(dimensions) != 3 or any(isinstance(x, bool) or not math.isfinite(float(x)) or float(x) <= 0 for x in dimensions):
        raise ValueError('native_measured_dimensions_invalid')
    x, y, z = map(float, dimensions)
    axis = candidate.get('canonical_front_axis')
    if axis not in {'+X', '-X', '+Y', '-Y'}:
        raise ValueError('native_measured_reference_axis_missing')
    width, depth = (x, y) if axis[-1] == 'Y' else (y, x)
    values = {'width': width, 'depth': depth, 'height': z}
    checks = []
    for name, value in values.items():
        for kind in ('min', 'max'):
            key = kind + '_' + name + '_m'
            if key not in requirements:
                continue
            limit = requirements[key]
            if isinstance(limit, bool) or not math.isfinite(float(limit)) or float(limit) <= 0:
                raise ValueError('invalid_activation_size_limit: ' + key)
            passed = value >= float(limit) if kind == 'min' else value <= float(limit)
            checks.append({'limit': key, 'value_m': float(limit), 'measured_m': value, 'passed': passed})
    result = {'status': 'measured_limits_passed' if checks else 'measured_no_limits_requested',
              'dimensions_m': list(dimensions), 'width_m': width, 'depth_m': depth, 'height_m': z,
              'basis': 'native_prepared_reference_frame', 'checks': checks,
              'functional_front_certified': False}
    if any(not check['passed'] for check in checks):
        raise ValueError('measured_size_outside_limits: ' + json.dumps(result))
    return result


def _run(command, log, timeout):
    """Bound the entire descendant process group, including native Blender workers."""
    if timeout <= 0:
        raise TimeoutError('activation_deadline_exhausted')
    with Path(log).open('w') as stream:
        process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL, start_new_session=True,
                                   env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Native workers create their own process groups. Kill descendants
            # as well as the outer group; never wait indefinitely for NFS D-state.
            try:
                listing = subprocess.run(['ps', '-eo', 'pid=,ppid='], capture_output=True,
                                         text=True, timeout=2, check=True).stdout
                pairs = [tuple(map(int, line.split())) for line in listing.splitlines()]
                descendants = {process.pid}
                for _ in range(len(pairs)):
                    more = {pid for pid, parent in pairs if parent in descendants}
                    if more <= descendants:
                        break
                    descendants.update(more)
                for pid in descendants - {process.pid}:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                threading.Thread(target=process.wait, daemon=True).start()
            raise TimeoutError('native_process_timeout: ' + str(log))
    if code:
        raise RuntimeError('native_process_exit_' + str(code) + ': ' + str(log))


def _source_root(runtime):
    explicit = runtime.get('native_source_root')
    if explicit:
        root = Path(explicit)
    else:
        root = None
        for key in ('baseline_root', 'cache_root', 'prepared_asset_pool'):
            if not runtime.get(key):
                continue
            for ancestor in Path(runtime[key]).resolve().parents:
                if (ancestor/'source/scripts/prepare_asset_pool.py').is_file():
                    root = ancestor/'source'; break
            if root:
                break
        if root is None:
            raise ValueError('native_source_root_required')
    if not (root/'scripts/prepare_asset_pool.py').is_file():
        raise ValueError('native_prepare_script_missing')
    return root.resolve()


BLENDER_VERSION_TIMEOUT_S = 600

class ActivationInfrastructureError(RuntimeError):
    """Shared activation configuration failed; do not reject individual assets."""


class _Native:
    def __init__(self, runtime, output):
        self.runtime = runtime
        self.root = _source_root(runtime)
        self.code = self.root/'scripts/internal/scene_generation/real_assets'
        # A worker process has one engine. Refuse accidental reuse of another engine.
        for name in ('source_probe_contract', 'support_contact_cache', 'bind_fixed_layout'):
            module = sys.modules.get(name)
            if module and Path(module.__file__).resolve().parent != self.code:
                raise ValueError('native_module_from_different_engine: ' + name)
        sys.path.insert(0, str(self.code))
        self.probe = importlib.import_module('source_probe_contract')
        self.support = importlib.import_module('support_contact_cache')
        self.bind = importlib.import_module('bind_fixed_layout')
        from stage_checkpoint import subprocess_timeout
        # Blender's start-up can take minutes when the host is saturated; a 30 s limit turned a slow machine into a failed selection.
        version = subprocess.run([runtime['blender'], '--version'], capture_output=True,
                                 text=True, check=True,
                                 timeout=subprocess_timeout('RHG_BLENDER_VERSION_TIMEOUT_S')).stdout
        self.version = self.probe.parse_blender_version(version)
        self.probe.configure_preparation_context(runtime.get('mdl_search_paths', []), self.version,
                                                 material_runtime=runtime)
        self.signature = self.probe.implementation_signature(self.code, self.code.parent)
        self.support_signature = self.support.implementation_signature(self.code, self.signature)
        self.readers = {}

    def build_candidate(self, record, role):
        from annotation_retrieval import build_candidate
        return build_candidate(record, role=role)

    def validate_row(self, candidate, geometry, support):
        signature = self.probe.implementation_signature(self.code, self.code.parent)
        if signature != self.signature or self.support.implementation_signature(self.code, signature) != self.support_signature:
            raise ValueError('native_implementation_changed_during_activation')
        from source_support import support_geometry_prepared
        # Native predicates verify current source/runtime/dependency bytes, frame,
        # implementation scope, Blender context and actual support measurements.
        entity = dict(candidate, uniform_scale=1)
        if not geometry.get('passed') or not self.bind.prepared_candidate(candidate):
            raise ValueError('fresh_geometry_not_prepared')
        for key in ('asset_id', 'asset_sha256', 'runtime_sha256', 'canonical_transform'):
            if geometry.get(key) != candidate.get(key):
                raise ValueError('fresh_geometry_candidate_identity_mismatch: ' + key)
        if self.support.qualified_geometry_item(entity, {'lookup': {geometry['key']: geometry}}, signature) is None:
            raise ValueError('fresh_geometry_native_identity_rejected')
        if (not support.get('passed') or not support_geometry_prepared(support)
                or not self.support.record_matches(entity, support, blender_version=self.version,
                    mdl_search_paths=self.runtime.get('mdl_search_paths', []),
                    importer_signature=signature, support_signature=self.support_signature)):
            raise ValueError('fresh_support_native_identity_rejected')
        if geometry.get('prepared_material_artifact') or geometry.get('source_material_compatibility', {}).get('translated_materials'):
            ref = geometry.get('prepared_material_artifact') or {}
            acceptance = ref.get('acceptance') or {}
            evidence = _read(acceptance['path'])
            if (_sha(ref['path']) != ref['sha256'] or _sha(acceptance['path']) != acceptance['sha256']
                    or evidence.get('passed') is not True or evidence.get('manifest_sha256') != ref['sha256']
                    or any(_sha(e['path']) != e['sha256'] for e in evidence['evidence'])):
                raise ValueError('fresh_material_acceptance_rejected')

    def eligibility(self, candidate, release, entity=None):
        from style_attribute_consumer import AttributeRelease
        path = release['delivery']
        if _sha(path) != release['sha256']:
            raise ValueError('eligibility_release_changed')
        if path not in self.readers:
            self.readers[path] = AttributeRelease(path)
        request = copy.deepcopy(self.runtime.get('activation_attribute_request') or {})
        actual_context = entity is not None
        if actual_context:
            entity = copy.deepcopy(entity)
        else:
            role = candidate.get('binding_semantic_key') or candidate['catalog_roles'][0]
            entity = dict(candidate, entity_id='activation', role=role, binding_semantic_key=role,
                          layout_slot_id=role, room_id='activation_room', base_z_m=0)
        evidence, reason = self.readers[path].consume(candidate, request, entity, verify_files=True)
        return {'eligible': evidence is not None, 'reason': reason, 'evidence': evidence,
                'entity_context': 'actual_request_entity' if actual_context else 'synthetic_source_precheck',
                'style_requested': bool(request.get('style')),
                'style_eligible': (evidence is not None) if request.get('style') else None,
                'scope': 'native_source_attributes_only; final_layout_and_collision_required'}


def _preparation_signature(runtime):
    """Hash the executed producer and its native preparation/policy helpers."""
    root = _source_root(runtime)
    code = root/'scripts/internal/scene_generation/real_assets'
    paths = [root/'scripts/prepare_asset_pool.py', code/'source_release_preparation.py']
    # Native importer/support signatures cover geometry, material and support
    # helpers. These additional modules implement producer orchestration/policy.
    for name in ('stage_checkpoint', 'annotation_overlay', 'unified_asset_catalog',
                 'texture_derivatives', 'prepared_asset_pool', 'bind_fixed_layout'):
        path = code/(name+'.py')
        if path.is_file(): paths.append(path)
    values = {str(path.relative_to(root)): _sha(path) for path in sorted(paths)}
    # Finalize's quarantine registry and worker's optional orientation policy
    # are executable policy inputs too. Missing is a distinct pinned state.
    for path in (root/'configs/prepared_asset_quarantine.json',
                 code/'source_orientation_overrides.json'):
        values[str(path.relative_to(root))] = _sha(path) if path.exists() else None
    # Only child_environment is called by the preparation producer; unrelated
    # scene layout/assembly changes in stable_pipeline must not invalidate it.
    stable = code/'stable_pipeline.py'
    if stable.is_file():
        import ast
        tree = ast.parse(stable.read_text())
        node = next(n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and n.name == 'child_environment')
        values['stable_pipeline.child_environment'] = ast.dump(node, include_attributes=False)
    configuration = code/'runtime_configuration.py'
    if configuration.is_file():
        tree = ast.parse(configuration.read_text())
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                    and n.name == 'production_door_width')
        values['runtime_configuration.production_door_width'] = ast.dump(node, include_attributes=False)
    return _fingerprint(values)


def _native_context(runtime, output):
    return _Native(runtime, output)


def _prepare_one(runtime, row, release, output, native, deadline):
    preparation_signature = _preparation_signature(runtime)
    output.mkdir(parents=True, exist_ok=False)
    (output/'tasks').mkdir(); (output/'results').mkdir()
    cfg = copy.deepcopy(runtime)
    cfg.update(cache_root=str(output/'cache'), out_root=str(output/'generated'),
               cuda_kernel_cache_root=str(output/'cuda-cache'), mdl_bake_cache=str(output/'mdl-cache'))
    _write(output/'configuration.json', cfg)
    _write(output/'tasks/00000.json', [row])
    base = _checked_pool(Path(runtime['prepared_asset_pool']), native)
    _write(output/'manifest.json', {'schema': 'rhg.prepared_pool_build.v1',
        'candidate_count': 1, 'task_count': 1, 'roles': row['catalog_roles'], 'fixed_denominator': True,
        'source_metadata_identity': base['source_metadata_identity'], 'source_attribute_release': release,
        'legacy_annotation_consumed': False,
        'qualification': 'source_import_material_geometry_support; final_scene_acceptance_still_required',
        'discovery': 'caller_full_index_shortlist'})
    script = _source_root(runtime)/'scripts/prepare_asset_pool.py'
    common = [runtime['python'], '-B', str(script)]
    extra = (['--material-artifact-index', runtime['material_artifact_index']]
             if runtime.get('material_artifact_index') else [])
    from stage_checkpoint import subprocess_timeout
    source_timeout = float(runtime.get('activation_source_timeout_s',
        subprocess_timeout('RHG_ACTIVATION_SOURCE_TIMEOUT_S')))
    source_deadline = min(deadline, time.monotonic() + source_timeout)
    _run(common + ['worker', '--pool', str(output)] + extra, output/'worker.log', source_deadline-time.monotonic())
    receipt = _read(output/'results/00000/receipt.json')
    records = receipt['records']
    if len(records) != 1 or records[0]['candidate_key'] != row['pool_candidate_key']:
        raise ValueError('native_task_receipt_identity_mismatch')
    if records[0]['status'] != 'prepared':
        # Native preparation reports environment failures inside source receipts.
        # Match the adapter's configuration error exactly, not MDL/compiler errors
        # in general: an authored shader failure must remain source-specific.
        missing_sdk = ('Official MDL SDK requires RHG_MDL_SDK_ROOT and '
                       'RHG_MDL_SDK_PYTHON; no fallback material is created')
        if missing_sdk in str(records[0].get('error', '')):
            raise ActivationInfrastructureError('native_preparation_environment_failed: ' +
                                                json.dumps(records[0]))
        raise ValueError('native_source_preparation_failed: ' + json.dumps(records[0]))
    if receipt['task_sha256'] != _sha(output/'tasks/00000.json'):
        raise ValueError('native_task_bytes_changed')
    if receipt['importer_signature'] != native.signature or receipt['blender_version'] != native.version:
        raise ValueError('native_worker_context_changed')
    _run(common + ['finalize', '--pool', str(output)] + extra, output/'finalize.log', source_deadline-time.monotonic())
    pool = output/'prepared_assets.sqlite3'
    _checked_pool(pool, native)
    rows = _rows(pool)
    if len(rows) != 1 or rows[0][0] != row['pool_candidate_key']:
        raise ValueError('native_finalize_rejected_or_quarantined_source')
    if _preparation_signature(runtime) != preparation_signature:
        raise ValueError('preparation_signature_changed_during_build')
    receipt = _read(pool.with_suffix('.receipt.json'))
    receipt['preparation_signature'] = preparation_signature
    _write(pool.with_suffix('.receipt.json'), receipt)
    return pool


def _seal(base_pool, old_pool, fresh_pools, out, native):
    """Merge exact SQL rows only after independent current native validation."""
    out = Path(out)
    if out.exists() or out.with_suffix('.receipt.json').exists():
        raise FileExistsError(out)
    base = _checked_pool(base_pool, native)
    original_keys = {r[0] for r in _rows(base_pool)}
    previous = _checked_pool(old_pool, native, base) if old_pool else None
    existing = _rows(old_pool) if old_pool else []
    merged = {r[0]: r for r in existing}
    if original_keys.intersection(merged):
        raise ValueError('supplement_overwrites_base')
    fresh_receipts = []
    for pool in fresh_pools:
        receipt = _checked_pool(pool, native)
        if receipt['source_metadata_identity'] != base['source_metadata_identity']:
            raise ValueError('fresh_parent_metadata_mismatch')
        for raw in _rows(pool):
            key, aid, c, g, s = raw
            candidate, geometry, support = map(json.loads, (c, g, s))
            if candidate['pool_candidate_key'] != key or candidate['asset_id'] != aid:
                raise ValueError('fresh_sql_candidate_identity_mismatch')
            native.validate_row(candidate, geometry, support)
            if key in original_keys:
                raise ValueError('fresh_overwrites_base')
            if key in merged and merged[key] != raw:
                raise ValueError('fresh_duplicate_identity_changed')
            merged[key] = raw
        fresh_receipts.append({'path': str(pool), 'sha256': receipt['sha256'],
                               'receipt_sha256': _sha(Path(pool).with_suffix('.receipt.json'))})
    out.parent.mkdir(parents=True, exist_ok=True)
    temporary = out.with_suffix('.tmp')
    if temporary.exists():
        raise FileExistsError(temporary)
    with sqlite3.connect(temporary) as db:
        db.execute('CREATE TABLE candidates(candidate_key TEXT PRIMARY KEY, asset_id TEXT, candidate_json TEXT, geometry_json TEXT, support_json TEXT)')
        db.executemany('INSERT INTO candidates VALUES(?,?,?,?,?)', [merged[k] for k in sorted(merged)])
        db.execute('CREATE INDEX asset_lookup ON candidates(asset_id)')
    # Detect changed parents again before publishing a child receipt.
    if _checked_pool(base_pool, native)['sha256'] != base['sha256']:
        raise ValueError('parent_changed_during_seal')
    if old_pool:
        if _checked_pool(old_pool, native, base)['sha256'] != previous['sha256']:
            raise ValueError('previous_supplement_changed_during_seal')
    temporary.replace(out)
    receipt = {k: copy.deepcopy(base[k]) for k in
               ('schema', 'source_metadata_identity', 'importer_signature', 'support_signature', 'blender_version')}
    receipt.update(sha256=_sha(out), parent_pool_path=str(base_pool), parent_pool_sha256=base['sha256'],
        qualified_count=len(merged), candidate_count=len(merged), created_at=time.time(),
        qualification='native_source_preparation_only; native_attributes_and_final_scene_acceptance_required',
        fresh_pools=fresh_receipts, records=[{'candidate_key': k, 'asset_id': r[1], 'status': 'prepared'} for k,r in sorted(merged.items())])
    if old_pool:
        receipt['previous_supplement'] = {'path': str(old_pool), 'sha256': previous['sha256'],
            'actual_candidate_count': len(existing), 'receipt_candidate_count': previous.get('candidate_count'),
            'original_candidates_preserved': True}
    _write(out.with_suffix('.receipt.json'), receipt)
    return receipt


def _activation_timeout(runtime):
    # The copied activation worker starts before native modules are on sys.path.
    # Keep this outer budget check stdlib-only.
    def checked(value, name):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(name + ' must be a finite positive number <= 7200') from None
        if isinstance(value, bool) or not math.isfinite(number) or not 0 < number <= 7200:
            raise ValueError(name + ' must be a finite positive number <= 7200')
        return number
    if 'activation_timeout_s' in runtime:
        return checked(runtime['activation_timeout_s'], 'activation_timeout_s')
    total = checked(os.environ.get('RHG_ACTIVATION_TIMEOUT_S', 3600), 'RHG_ACTIVATION_TIMEOUT_S')
    source = checked(runtime.get('activation_source_timeout_s',
        os.environ.get('RHG_ACTIVATION_SOURCE_TIMEOUT_S', 1800)), 'RHG_ACTIVATION_SOURCE_TIMEOUT_S')
    return max(total, source + 600)


def _activation_workers(runtime, pending_count):
    if pending_count <= 1:
        return 1
    raw = runtime.get('activation_workers')
    if raw is None:
        raw = os.environ.get('RHG_ACTIVATION_WORKERS')
    if raw is None:
        default = min(4, max(1, (os.cpu_count() or 1) // 2))
        return min(default, pending_count)
    try:
        workers = int(raw)
    except (TypeError, ValueError):
        return 1
    return max(1, min(workers, 8, pending_count))


def _activate_candidates(runtime, candidate_rows, output_dir, *, attribute_release=None, _output_created=False):
    """Prepare a caller's bounded full-index shortlist, then seal an additive pool.

    ``candidate_rows`` are native build_candidate/normalized rows, never the
    prepared catalog used as a discovery universe. ``attribute_release`` accepts
    a delivery pin dict, release-set dict, or path to a delivery/release set.
    Per-source failures are retained and do not abort other sources. A returned
    prepared pool is not a claim of semantic/front/style/layout eligibility.
    """
    started = time.monotonic()
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=_output_created)
    runtime = copy.deepcopy(runtime)
    rows = copy.deepcopy(list(candidate_rows))
    report = {'schema': 'rhg.native_asset_activation.v1', 'status': 'running', 'phase': 'initializing',
        'requested_count': len(rows),
        'retrieval_boundary': 'caller_full_index_shortlist', 'prepared_pools_are_reuse_cache': True,
        'assets': [], 'supplemental_prepared_pool': runtime.get('supplemental_prepared_pool'),
        'report_path': str(output/'activation_report.json'), 'errors': []}
    _write(output/'runtime.input.json', runtime)
    _write(output/'candidates.input.json', rows)
    _write(output/'activation_report.json', report)
    deadline = time.monotonic() + _activation_timeout(runtime)
    try:
        if len(rows) > int(runtime.get('activation_max_candidates', 8)) or len(rows) > 64:
            raise ValueError('bounded_candidate_limit_exceeded')
        native = _native_context(runtime, output)
        base_path = Path(runtime['prepared_asset_pool'])
        base = _checked_pool(base_path, native)
        old_path = Path(runtime['supplemental_prepared_pool']) if runtime.get('supplemental_prepared_pool') else None
        if old_path:
            _checked_pool(old_path, native, base)
        report['native_context'] = {'importer_signature': native.signature,
            'support_signature': native.support_signature, 'blender_version': native.version}
        spec = attribute_release or runtime.get('attribute_release')
        if spec is None:
            raise ValueError('full_source_attribute_release_required')
        report['phase'] = 'full_source_release_lookup'
        _write(output/'activation_report.json', report)
        releases = _release_records(spec, {r['asset_id'] for r in rows})
        cache = _rows(base_path) + (_rows(old_path) if old_path else [])
        requested_ids = {r.get('asset_id') for r in rows}
        cache_by_asset = {}
        for raw in cache:
            aid = raw[1] if len(raw) > 1 else None
            if aid and aid not in requested_ids:
                continue
            cached_candidate = json.loads(raw[2])
            cache_by_asset.setdefault(cached_candidate.get('asset_id'), []).append((raw, cached_candidate))
        fresh = []; seen = set()
        pending_work = []
        for index, original in enumerate(rows):
            report['phase'] = 'source_preparation'
            result = {'asset_id': original['asset_id'], 'entity_id': original.get('entity_id'),
                      'role': original.get('role'), 'candidate_key': original.get('pool_candidate_key'),
                      'explicit_source_pins': copy.deepcopy(original.get('explicit_source_pins') or {}),
                      'activation_status': 'preparing',
                      'attribute_eligibility': {'eligible': False, 'reason': 'not_evaluated'}}
            report['assets'].append(result)
            _write(output/'activation_report.json', report)
            try:
                if time.monotonic() >= deadline:
                    raise TimeoutError('activation_deadline_exhausted')
                discovered = _coerce_candidate(original, native)
                row, release = _stage_candidate(discovered, releases.get(original['asset_id'], []), runtime)
                result.update(candidate_key=row['pool_candidate_key'], source_release=release,
                              source_release_record_id=row['source_release_record_id'],
                              discovery=row['activation_discovery'], entity_id=original.get('entity_id'))
                asset_entries = cache_by_asset.get(row['asset_id'])
                if asset_entries is None and row['asset_id'] not in requested_ids:
                    asset_entries = [(raw, json.loads(raw[2])) for raw in cache
                                     if json.loads(raw[2]).get('asset_id') == row['asset_id']]
                matches = [raw for raw, cached in (asset_entries or ())
                           if all(cached.get(k) == row.get(k) for k in
                                  ('asset_sha256', 'runtime_sha256', 'canonical_transform', 'canonical_front_axis'))]
                if matches:
                    if len(matches) != 1:
                        raise ValueError('prepared_cache_identity_ambiguous')
                    candidate, geometry, support = map(json.loads, matches[0][2:])
                    native.validate_row(candidate, geometry, support)
                    result.update(activation_status='reused', candidate_key=candidate['pool_candidate_key'])
                    result['measured_size'] = _measured_fit(candidate, geometry, row.get('activation_requirements') or {})
                    try:
                        result['attribute_eligibility'] = native.eligibility(candidate, release,
                            entity=original.get('activation_entity'))
                    except Exception as exc:
                        result['attribute_eligibility'] = {'eligible': False, 'reason': str(exc)}
                else:
                    from early_surface_precheck import check_before_preparation
                    surface_check = check_before_preparation(runtime, row, original.get('activation_entity'), native)
                    if surface_check is not None:
                        result['surface_preparation_precheck'] = surface_check
                        if surface_check['status'] == 'rejected':
                            raise ValueError('surface_preparation_capability_unavailable: ' + json.dumps(surface_check, sort_keys=True))
                    try:
                        from early_installation_precheck import check_before_preparation as installation_precheck
                        installation_check = installation_precheck(row, release, original.get('activation_entity'))
                    except Exception as exc:
                        # A broken reader, release or shared checker is not proof
                        # that this individual asset can never be prepared.
                        raise ActivationInfrastructureError('installation_precheck_infrastructure_failed: ' + str(exc)) from exc
                    if installation_check is not None:
                        result['installation_preparation_precheck'] = installation_check
                        if installation_check['reason'] is not None:
                            result['attribute_eligibility'] = {
                                'eligible': False, 'reason': installation_check['reason'],
                                'entity_context': 'actual_request_entity',
                                'scope': installation_check['scope']}
                            raise ValueError('installation_preparation_rejected: ' + installation_check['reason'])
                    pending_work.append((index, original, row, release, result))
            except Exception as exc:
                result.update(activation_status='failed', error=str(exc), error_type=type(exc).__name__)
                if isinstance(exc, ActivationInfrastructureError):
                    result['error_scope'] = 'infrastructure'
                    raise
            _write(output/'activation_report.json', report)

        def _run_prepare(item):
            index, original, row, release, _result = item
            source_started = time.monotonic()
            details = None
            if time.monotonic() >= deadline:
                raise TimeoutError('activation_deadline_exhausted')
            if runtime.get('artifact_cache_root'):
                from prepared_artifact_cache import get_or_prepare
                asset_row = copy.deepcopy(row)
                for field in ('activation_entity', 'activation_requirements', 'entity_id',
                              'explicit_source_pins', 'activation_discovery', 'retrieval_provenance'):
                    asset_row.pop(field, None)
                shared_runtime = copy.deepcopy(runtime)
                for field in ('activation_attribute_request', 'supplemental_prepared_pool'):
                    shared_runtime.pop(field, None)
                shared_pool, details = get_or_prepare(runtime, row, native,
                    lambda destination: _prepare_one(shared_runtime, asset_row, release, destination, native, deadline), deadline)
                # Shared products have asset identity only. Current case metadata
                # and parent receipts belong to this local copy and _seal.
                local = output/'sources'/f'{index:04d}'
                local.mkdir(parents=True, exist_ok=False)
                pool = local/'prepared_assets.sqlite3'
                shutil.copyfile(shared_pool, pool)
                local_receipt = _checked_pool(shared_pool, native)
                local_receipt = copy.deepcopy(local_receipt)
                local_receipt.update(sha256=_sha(pool), source_metadata_identity=base['source_metadata_identity'])
                _write(pool.with_suffix('.receipt.json'), local_receipt)
            else:
                pool = _prepare_one(runtime, row, release, output/'sources'/f'{index:04d}', native, deadline)
            return pool, details, time.monotonic() - source_started

        has_duplicate_keys = len({item[2]['pool_candidate_key'] for item in pending_work}) != len(pending_work)
        workers = 1 if has_duplicate_keys else _activation_workers(runtime, len(pending_work))
        outcomes = {}
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [(item[0], executor.submit(_run_prepare, item)) for item in pending_work]
                for index, future in futures:
                    try:
                        outcomes[index] = (True, future.result())
                    except Exception as exc:
                        outcomes[index] = (False, exc)
        for item in pending_work:
            index, original, row, release, result = item
            try:
                if row['pool_candidate_key'] in seen:
                    raise ValueError('duplicate_candidate_in_batch')
                if workers > 1:
                    ok, payload = outcomes[index]
                    if not ok:
                        raise payload
                    pool, details, prep_elapsed = payload
                else:
                    pool, details, prep_elapsed = _run_prepare(item)
                if details is not None:
                    result['artifact_cache'] = details
                result['preparation_elapsed_s'] = prep_elapsed
                prepared = _rows(pool)
                if len(prepared) != 1:
                    raise ValueError('fresh_source_count_mismatch')
                candidate, geometry, support = map(json.loads, prepared[0][2:])
                native.validate_row(candidate, geometry, support)
                result.update(activation_status=('reused' if result.get('artifact_cache', {}).get('status') == 'reused' else 'prepared'),
                              prepared_pool=str(pool), candidate_key=candidate['pool_candidate_key'])
                seen.add(row['pool_candidate_key'])
                result['measured_size'] = _measured_fit(candidate, geometry, row.get('activation_requirements') or {})
                fresh.append(pool)
                try:
                    result['attribute_eligibility'] = native.eligibility(candidate, release,
                        entity=original.get('activation_entity'))
                except Exception as exc:
                    result['attribute_eligibility'] = {'eligible': False, 'reason': str(exc)}
            except Exception as exc:
                result.update(activation_status='failed', error=str(exc), error_type=type(exc).__name__)
                if isinstance(exc, ActivationInfrastructureError):
                    result['error_scope'] = 'infrastructure'
                    raise
            _write(output/'activation_report.json', report)
        if fresh:
            report['phase'] = 'sealing'
            _write(output/'activation_report.json', report)
            target = output/'additive_supplement/prepared_assets.sqlite3'
            report['seal'] = _seal(base_path, old_path, fresh, target, native)
            report['supplemental_prepared_pool'] = str(target)
        failures = sum(r['activation_status'] == 'failed' for r in report['assets'])
        report.update(status='partial' if failures and failures < len(rows) else 'failed' if failures else 'completed',
            prepared_count=sum(r['activation_status'] == 'prepared' for r in report['assets']),
            reused_count=sum(r['activation_status'] == 'reused' for r in report['assets']), failed_count=failures)
    except Exception as exc:
        report['status'] = 'failed'
        infrastructure = isinstance(exc, ActivationInfrastructureError)
        error = {'error': str(exc), 'error_type': type(exc).__name__}
        if infrastructure:
            error['error_scope'] = 'infrastructure'
        report['errors'].append(error)
        for asset in report['assets']:
            if asset.get('activation_status') == 'preparing':
                asset.update(activation_status='not_evaluated' if infrastructure else 'failed', **error)
        reported = len(report['assets'])
        report['assets'].extend({'asset_id': r.get('asset_id'), 'entity_id': r.get('entity_id'),
            'activation_status': 'not_evaluated' if infrastructure else 'failed', **error,
            'attribute_eligibility': {'eligible': False, 'reason': 'not_evaluated'}} for r in rows[reported:])
    report['phase'] = 'finished'
    report['elapsed_s'] = time.monotonic() - started
    report['artifact_cache_miss_count'] = sum(r.get('artifact_cache', {}).get('status') == 'prepared' for r in report['assets'])
    _write(output/'activation_report.json', report)
    return report


def activate_candidates(runtime, candidate_rows, output_dir, *, attribute_release=None):
    """Activate full-index hits in a disposable, deadline-bounded native process.

    Accepts native candidate rows or retriever envelopes containing asset_id,
    role, raw_record_json (original text), raw_record_sha256, source_identities,
    and entity_id. Full SQLite size/style discovery is the caller's first step.
    Source failures are per-asset. Preparation does not imply native attribute
    eligibility; use the returned pool path for subsequent native qualification.
    Call from a controller background worker to keep its UI responsive.
    """
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=False)
    helper = output/'_activation_worker.py'
    helper.write_bytes(Path(__file__).read_bytes())
    shutil.copyfile(helper, output/'native_asset_activation.py')
    # The worker is copied to a case directory; ship its cache module alongside it.
    cache_module = Path(__file__).with_name('prepared_artifact_cache.py')
    if cache_module.is_file():
        shutil.copyfile(cache_module, output/'prepared_artifact_cache.py')
    # A copied worker already has a sibling; the controller uses the engine copy.
    for digest_module in (Path(__file__).with_name('persistent_digest.py'),
                          Path(__file__).resolve().parent/'engine/source/scripts/internal/scene_generation/real_assets/persistent_digest.py'):
        if digest_module.is_file():
            shutil.copyfile(digest_module, output/'persistent_digest.py')
            break
    # The early guard and its unchanged inventory policy travel with the worker.
    for name in ('early_surface_precheck.py', 'furnishing_fulfillment.py',
                 'early_installation_precheck.py', 'installation_contracts.py', 'attachment_relations.json'):
        dependency = Path(__file__).with_name(name)
        if dependency.is_file():
            shutil.copyfile(dependency, output/name)
    request = output/'_activation_request.json'
    _write(request, {'runtime': runtime, 'candidate_rows': list(candidate_rows),
                     'attribute_release': attribute_release, 'output_dir': str(output)})
    try:
        timeout = _activation_timeout(runtime)
        _run([runtime['python'], '-B', str(helper), '--activation-worker', str(request)],
             output/'activation_worker.log', timeout)
        return _read(output/'activation_report.json')
    except Exception as exc:
        path = output/'activation_report.json'
        report = _read(path) if path.exists() else {
            'schema': 'rhg.native_asset_activation.v1', 'assets': [],
            'supplemental_prepared_pool': runtime.get('supplemental_prepared_pool'),
            'retrieval_boundary': 'caller_full_index_shortlist',
            'prepared_pools_are_reuse_cache': True, 'errors': [], 'report_path': str(path)}
        report['status'] = 'timed_out' if isinstance(exc, TimeoutError) else 'failed'
        report['phase'] = 'finished'
        report['errors'].append({'error': str(exc), 'error_type': type(exc).__name__})
        inputs = _read(request)['candidate_rows']
        for row in report['assets']:
            if row.get('activation_status') == 'preparing':
                row.update(activation_status='failed', error=str(exc), error_type=type(exc).__name__)
        report['assets'].extend({'asset_id': r.get('asset_id'), 'entity_id': r.get('entity_id'),
            'activation_status': 'failed', 'error': str(exc), 'error_type': type(exc).__name__,
            'attribute_eligibility': {'eligible': False, 'reason': 'not_evaluated'}} for r in inputs[len(report['assets']):])
        _write(path, report)
        return report


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--activation-worker':
        raise SystemExit('Use activate_candidates(runtime, candidate_rows, output_dir, *, attribute_release=None)')
    request = _read(sys.argv[2])
    _activate_candidates(request['runtime'], request['candidate_rows'], request['output_dir'],
                         attribute_release=request['attribute_release'], _output_created=True)
