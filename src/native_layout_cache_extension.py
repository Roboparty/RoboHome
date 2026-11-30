"""Add source-measured layout evidence after discovery and native admission.

Call on the execution host inside its private read-only source namespace.
This helper writes only output_dir. It never changes the engine, request,
prepared pools, existing indices, shared attributes, or source geometry.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time

from native_asset_activation import (_checked_pool, _native_context, _read, _rows,
                                     _run, _sha, _write, _source_root)


# This negative capability check is deliberately version-bound. It describes
# what this producer can emit, not whether an asset physically has a tabletop.
# Unknown producer versions retain the complete measurement path.
_SURFACE_PRODUCER_POLICY = {
    'capture_pool_surfaces.py': '0212cc725b8309d8abd4085d1f05bcc5d9accede67e246cc407e86b2aafa590e',
    'prepare_cabinet_layout_evidence.py': '19d8ff93f3ad15d565e753cca183d1ddcda33eee4ef768cec492564cace53c55',
}
_SURFACE_CAPTURE_ROLES = frozenset({
    'kitchen_counter', 'sink', 'side_table', 'dining_table', 'desk',
    'vanity', 'coffee_table', 'media_console', 'rug',
})


def _unsupported_surface_parents(candidates, missing, producer_hashes):
    """Prove only missing surfaces that the pinned producer must skip.

    Existing identity-checked evidence wins over role metadata. Unknown/malformed
    roles and changed producer implementations defer to the original producer.
    Floor-body and unsupported-geometry claims cannot be inferred from roles.
    """
    if any(producer_hashes.get(name) != digest
           for name, digest in _SURFACE_PRODUCER_POLICY.items()):
        return {}
    blocked = {}
    for key, needs in missing.items():
        if 'surface' not in needs:
            continue
        roles = candidates[key].get('catalog_roles')
        if (not isinstance(roles, list) or not roles or
                not all(isinstance(role, str) and role for role in roles)):
            continue
        if not set(roles).intersection(_SURFACE_CAPTURE_ROLES):
            blocked[key] = {
                'asset_id': candidates[key].get('asset_id'),
                'catalog_roles': roles,
                'missing': [field for field in needs if field in ('surface', 'obstacles')],
                'reason': 'current_surface_producer_skips_all_catalog_roles',
            }
    return blocked


CLOSURE_MEMO_SCHEMA = 'rhg.layout_closure_memo.v1'
PRODUCER_CRASH_RETRIES = 2


def _closure_option_enabled(runtime, key):
    """Explicit runtime booleans override environment switches; default on."""
    if key in runtime:
        return bool(runtime[key])
    return os.environ.get('RHG_' + key.upper(), '1').strip().lower() not in (
        '0', 'false', 'no', 'off')


def _closure_memo_dir(runtime):
    """Memo directory, or None when disabled or without an artifact cache root."""
    if not _closure_option_enabled(runtime, 'layout_closure_memo'):
        return None
    root = runtime.get('artifact_cache_root')
    return Path(root).resolve()/'layout_closure_memo/v1' if root else None


def _closure_memo_file(memo_dir, input_hashes):
    """Memo file for one exact input state.

    ``input_hashes`` maps absolute input path -> sha256 (pools, pool receipts, both
    layout indices and every source they list, request surface feedback files,
    producer scripts). The file is ``memo_dir / (fingerprint(sorted items) + '.json')``;
    any changed digest or any added/removed path gives a different file.
    """
    from stage_checkpoint import fingerprint
    return Path(memo_dir)/(fingerprint(sorted(input_hashes.items())) + '.json')


def _verdict_key(record_key, raw_candidate_json, *, parent, floor, require_obstacles):
    """Fingerprint of one candidate's closure question.

    Inputs: the prepared-pool record key, the exact candidate JSON text from the
    pool row (``row[2]``), whether the record is a surface parent, whether it is a
    floor-supported record, and whether support obstacles are required.
    """
    from stage_checkpoint import fingerprint
    return fingerprint([record_key, raw_candidate_json, parent, floor, require_obstacles])


def _load_verdicts(path):
    """Set of verdict keys proven by earlier complete closures; empty set when the
    file is missing, unreadable, or has another schema."""
    try:
        data = _read(path)
        if data.get('schema') != CLOSURE_MEMO_SCHEMA:
            return set()
        keys = data['verdicts']
        if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
            return set()
        return set(keys)
    except Exception:
        return set()


def _record_verdicts(path, keys):
    """Add ``keys`` to the memo file (union with what is there), atomically.

    Concurrent writers from other cases may update the same file: take an
    exclusive ``fcntl.flock`` on ``path.with_suffix('.lock')`` around read-merge-write,
    write a unique temporary file in the same directory and ``os.replace`` it. The
    file holds ``{'schema': CLOSURE_MEMO_SCHEMA, 'verdicts': sorted(keys)}``.
    """
    import fcntl
    from stage_checkpoint import atomic_json
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            merged = _load_verdicts(path) | set(keys)
            atomic_json(path, dict(schema=CLOSURE_MEMO_SCHEMA, verdicts=sorted(merged)))
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _input_hashes(runtime, request):
    """Hash every closure input, using the same scope as the initial pins."""
    paths = []
    for key in ('prepared_asset_pool', 'supplemental_prepared_pool'):
        if runtime.get(key):
            path = Path(runtime[key])
            paths.extend((path, path.with_suffix('.receipt.json')))
    for key in ('prepared_support_surfaces', 'prepared_floor_body_geometry'):
        paths.append(runtime[key])
        index = _read(runtime[key])
        paths.extend(ref['path'] for ref in
                     index.get('sources', []) + index.get('support_obstacle_sources', []))
    paths.extend(ref['path'] for ref in request.get('support_surface_feedback', []))
    source = _source_root(runtime)
    code = source/'scripts/internal/scene_generation/real_assets'
    paths.extend((source/'scripts/prepare_cabinet_layout_evidence.py',
                  source/'scripts/capture_pool_surfaces.py',
                  code/'probe_floor_body_geometry.py', code/'probe_support_obstacles.py'))
    return {str(Path(path).resolve()): _sha(path) for path in paths}


def _identity(candidate):
    return {k: candidate.get(k) for k in
            ('asset_id', 'asset_sha256', 'runtime_sha256', 'canonical_transform')}


def _select_rows(rows, request):
    """Admitted domains determine scope; a prepared pool is never discovery."""
    selected = {}
    rules = request.get('furniture')
    if not isinstance(rules, list) or not rules:
        raise ValueError('admitted_furniture_domains_required')
    by_asset = {}
    unindexed = []
    for key, raw in rows.items():
        aid = raw[1] if len(raw) > 1 else None
        if aid:
            by_asset.setdefault(aid, []).append((key, raw))
        else:
            unindexed.append((key, raw))
    parsed_cache = {}

    def parsed_row(key, raw):
        c = parsed_cache.get(key)
        if c is None:
            c = json.loads(raw[2])
            parsed_cache[key] = c
        return c

    for rule in rules:
        matches = {}
        allowed = ({rule['asset_id']} if rule.get('asset_id') else
                   set(rule.get('candidate_asset_ids', [])))
        record_id = rule.get('record_id')
        has_candidate_record_ids = 'candidate_record_ids' in rule
        candidate_record_ids = set(rule.get('candidate_record_ids', [])) if has_candidate_record_ids else None
        if record_id:
            pool_items = [(record_id, rows[record_id])] if record_id in rows else []
        elif has_candidate_record_ids:
            pool_items = [(k, rows[k]) for k in candidate_record_ids if k in rows]
        else:
            pool_items = []
            for aid in allowed:
                pool_items.extend(by_asset.get(aid, ()))
            if unindexed:
                pool_items.extend(unindexed)
        pins_check = [(pin, field) for pin, field in
                      (('source_sha256', 'asset_sha256'), ('asset_sha256', 'asset_sha256'),
                       ('runtime_sha256', 'runtime_sha256'), ('canonical_transform', 'canonical_transform'))
                      if rule.get(pin) is not None]
        for key, raw in pool_items:
            if record_id and key != record_id:
                continue
            if has_candidate_record_ids and key not in candidate_record_ids:
                continue
            c = parsed_row(key, raw)
            if c['asset_id'] not in allowed:
                continue
            if pins_check and any(rule[pin] != c.get(field) for pin, field in pins_check):
                continue
            matches[key] = raw
        if not matches:
            raise ValueError('empty_admitted_domain: ' + str(rule.get('entity_id')))
        # Every explicit admitted variant must exist, even when another survives.
        pins = candidate_record_ids if has_candidate_record_ids else set()
        if pins and pins - set(matches):
            raise ValueError('admitted_records_unavailable: ' + str(sorted(pins - set(matches))))
        selected.update(matches)
    return selected


def _missing(candidates, surfaces, floor, parent_keys, require_obstacles, floor_keys=None):
    floor_keys = set(candidates) if floor_keys is None else floor_keys
    missing = {}
    for key, c in candidates.items():
        identity = _identity(c)
        for records in (surfaces, floor):
            if key in records and records[key]['identity'] != identity:
                raise ValueError('cache_identity_changed: ' + key)
        needs = []
        # The native loader may create an identity-bound entry containing only
        # support obstacles. Its key alone is not evidence of a floor mesh.
        if key in floor_keys and not floor.get(key, {}).get('triangles_xyz_m'):
            needs.append('floor_body')
        if key in parent_keys:
            if key not in surfaces:
                needs.append('surface')
            obstacles = floor.get(key, {}).get('_support_obstacles')
            if obstacles and obstacles['identity'] != identity:
                raise ValueError('cache_identity_changed: obstacles:' + key)
            if require_obstacles and not obstacles:
                needs.append('obstacles')
        if needs:
            missing[key] = needs
    return missing


def _closure(candidates, surfaces, floor, parent_keys, require_obstacles, floor_keys=None):
    floor_keys = set(candidates) if floor_keys is None else floor_keys
    missing = _missing(candidates, surfaces, floor, parent_keys, require_obstacles, floor_keys)
    if missing:
        raise ValueError('native_consumer_closure_incomplete: ' + json.dumps(missing, sort_keys=True))
    return dict(passed=True, admitted_records=len(candidates), parent_records=len(parent_keys),
                floor_body_records=len(floor_keys), surface_records=len(parent_keys),
                support_obstacle_records=len(parent_keys) if require_obstacles else 0)


def _subset(path, rows, parents):
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE candidates(candidate_key TEXT PRIMARY KEY, asset_id TEXT, '
                   'candidate_json TEXT, geometry_json TEXT, support_json TEXT)')
        db.executemany('INSERT INTO candidates VALUES (?,?,?,?,?)',
                       [rows[k] for k in sorted(rows)])
    _write(path.with_suffix('.receipt.json'), dict(schema='rhg.layout_probe_subset.v1',
        sha256=_sha(path), parents=parents, candidate_count=len(rows),
        candidate_rows_preserved_exactly=True, purpose='native_layout_probe_input_only'))


def _producer_crash(error, output):
    """Recognize native exits only, using logs from this producer invocation.

    Blender children log separately; Python's CalledProcessError also preserves
    their signal termination. Never infer a crash from a generic Python failure
    or from a stale crash dump in a shared temporary directory.
    """
    match = re.match(r'^native_process_exit_(-?\d+): ', str(error))
    if not isinstance(error, RuntimeError) or not match or int(match[1]) == 0:
        return None
    paths = [output/'producer.log'] + [output/'evidence'/(name + '.log')
                                      for name in ('floor', 'surfaces', 'obstacles')]
    logs = {}
    for path in paths:
        try:
            logs[str(path)] = path.read_text(errors='replace')
        except OSError:
            continue
    reason = 'producer_signal' if int(match[1]) < 0 else None
    for text in logs.values():
        if re.search(r'died with (?:<Signals\.SIG[A-Z0-9]+: \d+>|signal \d+)', text):
            reason = reason or 'blender_child_signal'
        if (re.search(r'^Writing: .+\.crash\.txt\s*$', text, re.MULTILINE) or
                ('Blender' in text and re.search(r'^# backtrace\b', text, re.MULTILINE))):
            reason = reason or 'blender_crash_log'
    if reason is None:
        return None
    return dict(reason=reason, error=str(error), log_path=str(output/'producer.log'),
                logs=list(logs))


def _producer_candidate_geometry_failure(error, output):
    """Recognize a terminal geometry traceback from this producer invocation.

    _run truncates producer.log for each call, and retries have their own output
    directories. Earlier exceptions and child logs cannot establish this failure.
    """
    match = re.match(r'^native_process_exit_(-?\d+): ', str(error))
    if not isinstance(error, RuntimeError) or not match or int(match[1]) == 0:
        return None
    path = output/'producer.log'
    try:
        lines = path.read_text(errors='replace').rstrip().splitlines()
    except OSError:
        return None
    starts = [index for index, line in enumerate(lines)
              if line == 'Traceback (most recent call last):']
    if not starts:
        return None
    # The final traceback's frames/source are indented; its first unindented
    # line is the exception summary. Ignore shutdown logs after that summary.
    terminal = next((line for line in lines[starts[-1] + 1:]
                     if line and not line[0].isspace()), '')
    # A GEOS exception followed by a different terminal exception is not proof.
    if not re.match(r'^[\w.]+(?::|$)', terminal):
        return None
    if not (re.match(r'^shapely\.errors\.GEOSException(?::|$)', terminal) or
            'TopologyException' in terminal):
        return None
    return dict(reason='candidate_geometry_invalid', error=str(error),
                log_path=str(path), logs=[str(path)])


def _produce_evidence(runtime, script, rows, parents, output):
    subset = output/'selected_sources.sqlite3'
    _subset(subset, rows, parents)
    _write(output/'producer_config.json', runtime)
    _run([runtime['python'], '-B', str(script), '--pool', str(subset),
          '--config', str(output/'producer_config.json'), '--out', str(output/'evidence')],
         output/'producer.log', float(runtime.get('layout_cache_timeout_s', 600)))
    receipt = _read(output/'evidence/receipt.json')
    if receipt.get('passed') is not True:
        raise ValueError('native_layout_producer_failed')
    return receipt['configuration']


def _producer_crash_retries(runtime):
    retries = runtime.get('layout_cache_crash_retries', PRODUCER_CRASH_RETRIES)
    if type(retries) is not int or not 0 <= retries <= 5:
        raise ValueError('layout_cache_crash_retries_outside_bounds')
    return retries


def _read_producer_attempts(output):
    """Recover attempts even when the worker could not return a report."""
    try:
        attempts = _read(output/'producer_attempts.json')
        return attempts if isinstance(attempts, list) else []
    except (OSError, ValueError):
        return []


def _produce_evidence_with_retries(runtime, script, rows, parents, output, attempts, audit_output):
    """Retry only classified native crashes, preserving each invocation's files."""
    retries = _producer_crash_retries(runtime)
    for retry in range(retries + 1):
        attempt_output = output if retry == 0 else output/('retry_%d' % retry)
        if retry:
            attempt_output.mkdir(parents=True)
        # Journal before launching: the parent's deadline can kill this worker
        # before it can classify or finish the current attempt.
        attempt = dict(output_dir=str(attempt_output), crashed=None, reason=None, status='started')
        attempts.append(attempt)
        _write(audit_output/'producer_attempts.json', attempts)
        try:
            updates = _produce_evidence(runtime, script, rows, parents, attempt_output)
        except Exception as exc:
            geometry = _producer_candidate_geometry_failure(exc, attempt_output)
            crash = None if geometry else _producer_crash(exc, attempt_output)
            failure = geometry or crash
            attempt.update(status='failed', crashed=crash is not None,
                           reason=failure['reason'] if failure else None,
                           error_type=type(exc).__name__, error=str(exc))
            _write(audit_output/'producer_attempts.json', attempts)
            if crash is None or retry == retries:
                raise
        else:
            attempt.update(status='completed', crashed=False)
            _write(audit_output/'producer_attempts.json', attempts)
            return updates


def _consumer_records(runtime, request, parsed_cache=None, wanted_keys=None):
    from layout_surface_feedback import load as load_surfaces
    from floor_body_geometry import load as load_floor
    surface_index = _read(runtime['prepared_support_surfaces'])
    if surface_index['schema'] != 'rhg.prepared_support_surfaces.v1':
        raise ValueError('unsupported_surface_index')
    refs = copy.deepcopy(request.get('support_surface_feedback', []))
    for ref in surface_index['sources']:
        if ref not in refs:
            refs.append(ref)
    floor_path = runtime['prepared_floor_body_geometry']
    floor_ref = dict(path=floor_path, sha256=_sha(floor_path))
    floor_kwargs = dict(parsed_cache=parsed_cache)
    if wanted_keys is not None:
        floor_kwargs['wanted_keys'] = wanted_keys
    return (load_surfaces(dict(support_surface_feedback=refs), parsed_cache=parsed_cache),
            load_floor(floor_ref, **floor_kwargs))


def _ensure(runtime, request, output):
    """Worker implementation; the parent bounds all I/O and native descendants."""
    _producer_crash_retries(runtime)
    producer_attempts = []
    native = _native_context(runtime, output)
    source = native.root
    sys.path.insert(0, str(source.parent/'inputs/native_site'))
    if request.get('floor_body_geometry_index'):
        # Native read_request uses setdefault: runtime updates cannot replace
        # an explicit request reference. The caller must rebind it explicitly.
        raise ValueError('explicit_request_floor_index_requires_rebind')
    snapshots = {}
    def pin(path):
        path = str(Path(path).resolve())
        digest = _sha(path)
        if path in snapshots and snapshots[path] != digest:
            raise ValueError('input_changed: ' + path)
        snapshots[path] = digest
        return dict(path=path, sha256=digest)

    parents = []; rows = {}; base = None
    for key in ('prepared_asset_pool', 'supplemental_prepared_pool'):
        if not runtime.get(key):
            continue
        path = Path(runtime[key]); receipt = _checked_pool(path, native, base)
        if key == 'prepared_asset_pool':
            base = receipt
        parents.append(pin(path)); pin(path.with_suffix('.receipt.json'))
        for row in _rows(path):
            if row[0] in rows and rows[row[0]] != row:
                raise ValueError('conflicting_prepared_record: ' + row[0])
            rows[row[0]] = row
    selected = _select_rows(rows, request)
    if len(selected) > int(runtime.get('layout_cache_max_admitted', 512)):
        raise ValueError('layout_cache_admitted_budget_exceeded')
    candidates = {key: json.loads(row[2]) for key, row in selected.items()}
    from source_support import support_mode
    entities = request['entities']
    parent_entities = {e.get('supported_by_entity_id') or e.get('support_entity_id')
                       for e in entities if support_mode(e) == 'surface'}
    parent_request = dict(request, furniture=[rule for rule in request['furniture']
                                            if rule['entity_id'] in parent_entities])
    parent_keys = set(_select_rows(rows, parent_request)) if parent_request['furniture'] else set()
    # The native rug/body gate needs lower faces of floor-supported entities.
    # Surface-supported cups, lamps, screens and cooktops use their native
    # bottom-contact geometry and their parent's measured surface/obstacles.
    floor_entities = {e['entity_id'] for e in entities if support_mode(e) != 'surface'}
    floor_request = dict(request, furniture=[rule for rule in request['furniture']
                                           if rule['entity_id'] in floor_entities])
    floor_keys = set(_select_rows(rows, floor_request)) if floor_request['furniture'] else set()
    for key in ('prepared_support_surfaces', 'prepared_floor_body_geometry'):
        pin(runtime[key]); index = _read(runtime[key])
        for ref in index.get('sources', []) + index.get('support_obstacle_sources', []):
            if pin(ref['path'])['sha256'] != ref['sha256']:
                raise ValueError('index_source_hash_changed: ' + ref['path'])
    for ref in request.get('support_surface_feedback', []):
        if pin(ref['path'])['sha256'] != ref['sha256']:
            raise ValueError('request_surface_hash_changed')
    scripts = [source/'scripts/prepare_cabinet_layout_evidence.py',
               source/'scripts/capture_pool_surfaces.py',
               native.code/'probe_floor_body_geometry.py', native.code/'probe_support_obstacles.py']
    for script in scripts:
        pin(script)
    floor_index = _read(runtime['prepared_floor_body_geometry'])
    obstacles = floor_index['schema'] in ('rhg.floor_body_mesh_index.v2', 'rhg.floor_body_mesh_index.v3')
    parsed_cache = {}
    memo_report = dict(hit=False, recorded=0)
    memo_dir = None
    verdicts = set()
    try:
        memo_dir = _closure_memo_dir(runtime)
        if memo_dir is not None:
            verdicts = {_verdict_key(key, selected[key][2], parent=key in parent_keys,
                                    floor=key in floor_keys, require_obstacles=obstacles)
                        for key in candidates}
            # The pins already establish the exact validated input state.
            memo_file = _closure_memo_file(memo_dir, snapshots)
            if verdicts <= _load_verdicts(memo_file):
                memo_report = dict(hit=True, file=str(memo_file))
    except Exception:
        pass
    if memo_report['hit']:
        missing = {}
    else:
        surfaces, floor = _consumer_records(runtime, request, parsed_cache=parsed_cache, wanted_keys=set(candidates))
        missing = _missing(candidates, surfaces, floor, parent_keys, obstacles, floor_keys)
    _write(output/'plan.json', dict(admitted_record_ids=sorted(selected),
        parent_record_ids=sorted(parent_keys), floor_record_ids=sorted(floor_keys),
        missing=missing, input_hashes=snapshots))
    if len(missing) > int(runtime.get('layout_cache_max_new', 64)):
        raise ValueError('layout_cache_new_source_budget_exceeded')
    updates = {}
    crashed_candidates = []
    if missing:
        for key in missing:
            raw = selected[key]
            candidate, geometry, support = map(json.loads, raw[2:])
            native.validate_row(candidate, geometry, support)
            for field in ('canonical_path', 'runtime_path'):
                expected = candidate['asset_sha256' if field == 'canonical_path' else 'runtime_sha256']
                if pin(candidate[field])['sha256'] != expected:
                    raise ValueError('prepared_source_changed: ' + key)
            for path, digest in candidate.get('source_dependency_sha256', {}).items():
                if pin(path)['sha256'] != digest:
                    raise ValueError('prepared_dependency_changed: ' + key)
        # Validate all original inputs before considering the short circuit:
        # bad receipts, source hashes and missing dependencies remain real errors.
        if runtime.get('layout_surface_role_precheck', True):
            producer_hashes = {script.name: snapshots[str(script.resolve())] for script in scripts}
            blocked = _unsupported_surface_parents(candidates, missing, producer_hashes)
            _write(output/'surface_role_precheck.json', dict(
                schema='rhg.surface_role_precheck.v1', rejected=blocked,
                producer_hashes=producer_hashes, geometry_qualified=False,
                scope='missing_surface_for_exact_known_producer_only'))
            if blocked:
                for path, digest in snapshots.items():
                    if _sha(path) != digest:
                        raise ValueError('input_changed_during_probe: ' + path)
                # Keep the controller's existing candidate-level recovery contract.
                # Do not include other unmeasured floor/surface gaps in this proof.
                proven_gaps = {key: value['missing'] for key, value in blocked.items()}
                raise ValueError('native_consumer_closure_incomplete: ' +
                                 json.dumps(proven_gaps, sort_keys=True))
        os.environ.update(RHG_PRESERVE_ASSET_MATERIALS='1',
            RHG_BASE_BLENDER_SCRIPT=str(native.code.parent/'base/rhg_fullhome_test_blender_v2.py'),
            RHG_BLENDER_COMPOSER_PATH=str(native.code.parent/'base/blender_compose_asset_first_scene.py'),
            PYTHONPATH=os.pathsep.join([str(source.parent/'inputs/native_site'), str(native.code), str(source)]))
        try:
            updates = _produce_evidence_with_retries(runtime, scripts[0],
                {k: selected[k] for k in missing}, parents, output, producer_attempts, output)
        except RuntimeError as exc:
            attempt_output = Path(producer_attempts[-1]['output_dir'])
            failure = (_producer_candidate_geometry_failure(exc, attempt_output) or
                       _producer_crash(exc, attempt_output))
            if failure is None:
                raise
            if len(missing) == 1:
                key = next(iter(missing))
                crashed_candidates.append(dict(record_key=key, asset_id=candidates[key]['asset_id'], **failure))
            else:
                survivors = {}
                for number, key in enumerate(sorted(missing)):
                    isolated = output/'isolated'/str(number)
                    isolated.mkdir(parents=True)
                    try:
                        _produce_evidence_with_retries(runtime, scripts[0], {key: selected[key]},
                            parents, isolated, producer_attempts, output)
                    except RuntimeError as single_exc:
                        attempt_output = Path(producer_attempts[-1]['output_dir'])
                        failure = (_producer_candidate_geometry_failure(single_exc, attempt_output) or
                                   _producer_crash(single_exc, attempt_output))
                        if failure is None:
                            raise
                        crashed_candidates.append(dict(record_key=key,
                            asset_id=candidates[key]['asset_id'], **failure))
                    else:
                        survivors[key] = selected[key]
                if survivors:
                    # Rebuild against the original indices: individual receipts
                    # are not composable (in particular obstacle/surface refs).
                    combined = output/'surviving_candidates'
                    combined.mkdir()
                    updates = _produce_evidence_with_retries(runtime, scripts[0], survivors,
                        parents, combined, producer_attempts, output)
    effective = dict(runtime, **updates)
    crashed_keys = {entry['record_key'] for entry in crashed_candidates}
    closure_candidates = {k: c for k, c in candidates.items() if k not in crashed_keys}
    closure_parents = parent_keys - crashed_keys
    closure_floor = floor_keys - crashed_keys
    validated_hashes = None
    if not memo_report['hit'] and memo_dir is not None:
        try:
            # Capture new producer outputs before consumer validation as well.
            validated_hashes = _input_hashes(effective, request) if updates else dict(snapshots)
        except Exception:
            pass
    if memo_report['hit']:
        closure = dict(passed=True, admitted_records=len(candidates), parent_records=len(parent_keys),
                       floor_body_records=len(floor_keys), surface_records=len(parent_keys),
                       support_obstacle_records=len(parent_keys) if obstacles else 0)
    else:
        # Without new indices, the initial records still cover the exact pinned
        # inputs. Keep closure/attach checks and the final snapshot verification.
        if updates or not _closure_option_enabled(runtime, 'layout_closure_reuse_consumers'):
            surfaces, floor = _consumer_records(effective, request, parsed_cache=parsed_cache, wanted_keys=set(closure_candidates))
        closure = _closure(closure_candidates, surfaces, floor, closure_parents, obstacles, closure_floor)
        from layout_surface_feedback import attach as attach_surface
        from floor_body_geometry import attach as attach_floor
        for key, c in closure_candidates.items():
            actual = attach_floor(attach_surface(c, surfaces), floor)
            if key in floor_keys and not actual.get('_floor_body_geometry'):
                raise ValueError('native_floor_attach_failed: ' + key)
            if key in parent_keys and (not actual.get('_surface_feedback') or
                                       (obstacles and not actual.get('_support_obstacles'))):
                raise ValueError('native_surface_attach_failed: ' + key)
    for path, digest in snapshots.items():
        if _sha(path) != digest:
            raise ValueError('input_changed_during_probe: ' + path)
    for key in updates:
        old = _read(runtime[key]); new = _read(updates[key])
        for field, value in old.items():
            if field in ('sources', 'support_obstacle_sources'):
                if new[field][:len(value)] != value:
                    raise ValueError('previous_index_references_not_preserved')
            elif new.get(field) != value:
                raise ValueError('previous_index_metadata_changed: ' + field)
    report = dict(schema='rhg.native_layout_cache_extension.v1', passed=True, status='completed',
        runtime_updates=updates, new_record_count=len(missing), native_consumer_closure=closure,
        producer_attempts=producer_attempts,
        previous_indices_preserved=True, input_hashes=snapshots,
        output_hashes={key: _sha(effective[key]) for key in
                       ('prepared_support_surfaces', 'prepared_floor_body_geometry')},
        native_producers=[str(p) for p in scripts], geometry_modified=False,
        scope='source_layout_evidence_only; final_layout_contact_and_collision_still_required')
    if crashed_candidates:
        # Keep failures atomic: the validated survivor evidence stays on disk,
        # while selection advances using its existing record-level gap contract.
        report.update(passed=False, status='failed', runtime_updates={},
            new_record_count=len(missing) - len(crashed_keys), crashed_candidates=crashed_candidates,
            errors=[dict(error_type='ValueError', error='native_consumer_closure_incomplete: ' +
                         json.dumps({k: missing[k] for k in sorted(crashed_keys)}, sort_keys=True))])
    if not crashed_candidates and not memo_report['hit'] and memo_dir is not None and verdicts:
        try:
            hashes = _input_hashes(effective, request)
            # Do not associate the proven closure with inputs changed after validation.
            if hashes == validated_hashes:
                memo_file = _closure_memo_file(memo_dir, hashes)
                _record_verdicts(memo_file, verdicts)
                memo_report['recorded'] = len(verdicts)
        except Exception:
            pass
    report['closure_memo'] = memo_report
    return report


def ensure_layout_caches(runtime, result, output_dir):
    """Return (runtime_updates, report) for every admitted request variant.

    No mutation of runtime/result; no updates on any failure or bounded timeout.
    Call once before marking dynamic selection ready for native layout.
    """
    output = Path(output_dir).resolve(); output.mkdir(parents=True, exist_ok=False)
    report = dict(schema='rhg.native_layout_cache_extension.v1', passed=False,
                  status='failed', runtime_updates={}, errors=[], producer_attempts=[])
    start = time.monotonic()
    try:
        timeout = float(runtime.get('layout_cache_timeout_s', 600))
        if not 0 < timeout <= 3600:
            raise ValueError('layout_cache_timeout_s_outside_bounds')
        _producer_crash_retries(runtime)
        import native_asset_activation
        for path in (Path(__file__).resolve(), Path(native_asset_activation.__file__).resolve()):
            shutil.copyfile(path, output/path.name)
        for digest_module in (
                Path(__file__).with_name('persistent_digest.py'),
                Path(native_asset_activation.__file__).with_name('persistent_digest.py'),
                Path(__file__).resolve().parent/'engine/source/scripts/internal/scene_generation/real_assets/persistent_digest.py'):
            if digest_module.is_file():
                shutil.copyfile(digest_module, output/'persistent_digest.py')
                break
        _write(output/'input.json', dict(runtime=runtime, request=result))
        _run([runtime['python'], '-B', str(output/Path(__file__).name), '--worker',
              str(output/'input.json')], output/'worker.log', timeout)
        report = _read(output/'report.json')
        if report.get('passed') is not True:
            report['runtime_updates'] = {}
    except Exception as exc:
        report.update(passed=False, status='timed_out' if isinstance(exc, TimeoutError) else 'failed',
                      runtime_updates={}, errors=[dict(error_type=type(exc).__name__, error=str(exc))],
                      producer_attempts=_read_producer_attempts(output))
    report['elapsed_s'] = round(time.monotonic() - start, 3)
    _write(output/'report.json', report)
    return report.get('runtime_updates', {}) if report['passed'] else {}, report


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--worker':
        raise SystemExit('Use ensure_layout_caches(runtime, admitted_request, output_dir)')
    payload = _read(sys.argv[2]); output = Path(sys.argv[2]).parent
    try:
        report = _ensure(payload['runtime'], payload['request'], output)
    except Exception as exc:
        report = dict(schema='rhg.native_layout_cache_extension.v1', passed=False, status='failed',
                      runtime_updates={}, errors=[dict(error_type=type(exc).__name__, error=str(exc))],
                      producer_attempts=_read_producer_attempts(output))
    _write(output/'report.json', report)
