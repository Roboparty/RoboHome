"""Prepare a case-private native runtime and immutable prepared-asset domains.

prepare_runtime(engine, case, rootfs) -> runtime dict (also writes runtime.json).
bind_domains(runtime, request) -> (deep-copied request, audit dict).
Always gate execution on audit['passed']; this is asset filtering, not geometry
or robot qualification. No source, pool, receipt or shared configuration is edited.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile

from task_candidate_policy import MAX_GRIP_M, SUPPORT_HEIGHT_M, task_candidate_reason
OUTPUTS = {'baseline_root': 'layout', 'out_root': 'generated', 'cache_root': 'cache',
           'jobs_root': 'jobs', 'usage_ledger': 'usage.json',
           'cuda_kernel_cache_root': 'cuda-cache', 'mdl_bake_cache': 'mdl-cache',
           'joint_request': 'request.json'}


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _sha(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def _write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     prefix=path.name + '.', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _native(engine):
    engine = Path(engine).absolute()
    source = engine / 'source'
    code = source / 'scripts/internal/scene_generation/real_assets'
    for path in reversed((code, source, engine)):
        if str(path) in sys.path:
            sys.path.remove(str(path))
        sys.path.insert(0, str(path))
    # Never silently import another release already cached in this controller.
    for name in ('runtime_configuration', 'task_asset_selection', 'bind_fixed_layout',
                 'real_dimension_layout', 'source_probe_contract',
                 'support_contact_cache', 'prepared_asset_pool'):
        loaded = sys.modules.get(name)
        if loaded is not None and Path(loaded.__file__).parent != code:
            raise RuntimeError('Native module from another engine already imported: ' + name)
    return importlib.import_module('runtime_configuration')


def _pool_identity(path):
    path = Path(path)
    receipt_path = path.with_suffix('.receipt.json')
    if not receipt_path.is_file():
        raise FileNotFoundError('Missing immutable native pool receipt: ' + str(receipt_path))
    receipt = _json(receipt_path)
    digest = _sha(path)
    if receipt.get('schema') != 'rhg.prepared_asset_pool.v2' or receipt.get('sha256') != digest:
        raise ValueError('Native prepared-pool receipt/hash mismatch: ' + str(path))
    return {'path': str(path), 'sha256': digest, 'receipt_path': str(receipt_path),
            'receipt_sha256': _sha(receipt_path),
            'parent_pool_sha256': receipt.get('parent_pool_sha256')}


def _qualification_preflight(engine, identities):
    """Use the native signature gate, including its actual helper-file scope.

    Report transport sidecars but never delete them or alter signature inputs.
    Only native code decides which bytes participate in qualification.
    """
    from source_probe_contract import implementation_signature
    from support_contact_cache import implementation_signature as support_signature

    code = Path(engine) / 'source/scripts/internal/scene_generation/real_assets'
    helpers = code.parent
    transport = []
    for path in sorted((helpers / 'base').rglob('*.py')):
        if path.name.startswith('._'):
            with path.open('rb') as stream:
                magic = stream.read(4)
            transport.append({'path': str(path), 'appledouble_magic': magic == b'\x00\x05\x16\x07'})
    importer = implementation_signature(code, helpers)
    support = support_signature(code, importer)
    for identity in identities:
        receipt = _json(identity['receipt_path'])
        for key, actual in (('importer_signature', importer), ('support_signature', support)):
            if receipt.get(key) != actual:
                raise ValueError(
                    'Native pool ' + key + ' mismatch before domain binding: '
                    + str(identity['path']) + '; expected=' + str(receipt.get(key))
                    + '; actual=' + actual + '; helper_transport_sidecars='
                    + json.dumps(transport, ensure_ascii=False)
                    + '. Preserve source/receipt bytes; verify transport integrity offline.')
    return {'passed': True, 'importer_signature': importer,
            'support_signature': support, 'helpers': str(helpers),
            'helper_transport_sidecars': transport,
            'gate': 'native implementation_signature and support_signature; no overrides'}


def prepare_runtime(engine: Path, case: Path, rootfs: Path, *,
                    runtime_template: Path | None = None,
                    prepared_asset_pool: Path | None = None,
                    supplemental_prepared_pool: Path | None = None,
                    collision_frame_mappings: Path | None = None) -> dict:
    """Write only CASE files; return a native-key-compatible configuration.

    Runtime settings, prepared pools and collision mappings are supplied by the
    caller or environment. Pool receipts are mandatory; the project never
    fabricates or replaces them.
    """
    engine, case, rootfs = map(lambda p: Path(p).absolute(), (engine, case, rootfs))
    if case == engine or engine not in case.parents:
        raise ValueError('case must be a new directory below engine')
    if 'wholehouse-v25' in case.parts:
        raise ValueError('Refusing to write a frozen v25 case')
    native = _native(engine)
    def configured_path(value, variable, *, required):
        configured = value or os.environ.get(variable)
        if not configured:
            if required:
                raise ValueError(f'Configure {variable} or pass its command-line option')
            return None
        path = Path(configured).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f'{variable} file not found: {path}')
        return path

    template = configured_path(runtime_template, 'RHG_RUNTIME_TEMPLATE', required=True)
    runtime = _json(template)
    if not isinstance(runtime, dict):
        raise ValueError('Runtime template must be a JSON object')
    if 'attribute_index_cache_root' not in runtime and os.environ.get('RHG_ATTRIBUTE_INDEX_CACHE'):
        runtime['attribute_index_cache_root'] = os.environ['RHG_ATTRIBUTE_INDEX_CACHE']
    removed = sorted(set(runtime) - set(native.DEFAULTS))
    runtime = {key: value for key, value in runtime.items() if key in native.DEFAULTS}
    if 'layout_surface_role_precheck' in native.DEFAULTS:
        runtime.setdefault('layout_surface_role_precheck',True)
        if type(runtime['layout_surface_role_precheck']) is not bool:
            raise ValueError('layout_surface_role_precheck must be boolean')
    attribute_cache = runtime.get('attribute_index_cache_root')
    if attribute_cache is not None:
        if not isinstance(attribute_cache,str) or not attribute_cache.strip():
            raise ValueError('attribute_index_cache_root must be a nonempty path string or null')
        cache_path = Path(attribute_cache).expanduser()
        if not cache_path.is_absolute():
            cache_path = engine/'source'/cache_path
        runtime['attribute_index_cache_root'] = str(cache_path.resolve())
    missing_runtime_keys = [key for key in ('blender', 'library_root', 'annotation_index')
                            if not runtime.get(key)]
    if missing_runtime_keys:
        raise ValueError('Runtime template must configure: ' +
                         ', '.join(missing_runtime_keys))
    pool = configured_path(prepared_asset_pool or runtime.get('prepared_asset_pool'),
                           'RHG_PREPARED_ASSET_POOL', required=True)
    supplemental = configured_path(
        supplemental_prepared_pool or runtime.get('supplemental_prepared_pool'),
        'RHG_SUPPLEMENTAL_PREPARED_POOL', required=False)
    collision = configured_path(collision_frame_mappings, 'RHG_COLLISION_FRAME_MAPPINGS',
                                required=True)
    redirects, external = [], []

    def redirect(value):
        if not isinstance(value, str) or not value.startswith('/mnt/'):
            return value
        local = rootfs / value.lstrip('/')
        # The asset-library directory is a partial metadata mirror, not a
        # complete asset tree. Preserve canonical source identities for native
        # consumers; the controller supplies its private read-only NFS mount.
        if (value == runtime.get('library_root') or not local.exists()):
            external.append(value)
            return value
        mapped = str(local)
        redirects.append({'source': value, 'destination': mapped})
        return mapped

    for key in native.PATH_KEYS:
        if key not in OUTPUTS and key not in {'python', 'blender', 'attribute_index_cache_root'} and runtime.get(key):
            runtime[key] = redirect(runtime[key])
    runtime['mdl_search_paths'] = [redirect(p) for p in runtime.get('mdl_search_paths', [])]
    runtime.update({key: str(case / value) for key, value in OUTPUTS.items()})
    runtime.update(asset_bundle=None, generation_mode='joint', scene_count=1,
                   prepared_asset_pool=str(pool),
                   supplemental_prepared_pool=str(supplemental) if supplemental else None,
                   candidate_selection_policy='declared', task_entity_policy='validate_only',
                   task_prompt=None, task_prompt_file=None, task_selection_response=None,
                   task_selection_response_sha256=None,
                   rplan_seeds=os.environ.get(
                       'RHG_RPLAN_SEEDS',
                       str(engine / 'source/configs/floorplans/demo_floorplans.json')))
    # Native defaults otherwise write this cache underneath the user's home.
    for key, value in OUTPUTS.items():
        runtime[key] = str(case / value)
    os.environ['RHG_COLLISION_FRAME_MAPPINGS'] = str(collision)
    if runtime.get('attribute_index_cache_root'):
        os.environ['RHG_ATTRIBUTE_INDEX_CACHE'] = runtime['attribute_index_cache_root']
    else:
        os.environ.pop('RHG_ATTRIBUTE_INDEX_CACHE',None)
    # Report final dependencies only, excluding overridden historical settings.
    external = [runtime[key] for key in native.PATH_KEYS
                if key != 'attribute_index_cache_root' and isinstance(runtime.get(key), str) and runtime[key].startswith('/mnt/')]
    external.extend(p for p in runtime.get('mdl_search_paths', []) if p.startswith('/mnt/'))
    missing = []
    for key in native.PATH_KEYS:
        if (key not in OUTPUTS and key != 'attribute_index_cache_root' and runtime.get(key)
                and not str(runtime[key]).startswith('/mnt/')
                and not Path(runtime[key]).exists()):
            missing.append({'key': key, 'path': runtime[key]})
    identities, pool_error, qualification = [], None, None
    try:
        identities.append(_pool_identity(runtime['prepared_asset_pool']))
        if runtime.get('supplemental_prepared_pool'):
            identities.append(_pool_identity(runtime['supplemental_prepared_pool']))
        if len(identities) == 2 and identities[1]['parent_pool_sha256'] != identities[0]['sha256']:
            raise ValueError('Supplement parent differs from configured main pool')
        qualification = _qualification_preflight(engine, identities)
    except (OSError, ValueError) as error:
        pool_error = str(error)
    ledger = Path(runtime['usage_ledger'])
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger_created = False
    try:
        # Exclusive creation also preserves a ledger created by another caller
        # between checking the case and preparing its runtime.
        with ledger.open('x', encoding='utf-8') as stream:
            json.dump({'counts': {}, 'scenes': {}}, stream)
            stream.write('\n')
        ledger_created = True
    except FileExistsError:
        pass
    receipt = {'schema': 'rhg.task_runtime_prep.v1', 'engine': str(engine),
               'case': str(case), 'rootfs': str(rootfs), 'template': str(template),
               'template_sha256': _sha(template), 'removed_non_native_keys': removed,
               'redirects': redirects, 'missing_inputs': missing,
               'external_dependencies': sorted(set(external)),
               'requires_external_mounts': bool(external),
               'ready_for_generation': False,
               'generation_readiness_reason': 'external dependencies require namespace preflight; shell and request checked by controller',
               'pool_identities': identities, 'pool_error': pool_error,
               'native_qualification': qualification,
               'usage_ledger_created': ledger_created,
               'runtime_template_path': str(template),
               'prepared_asset_pool': str(pool),
               'supplemental_prepared_pool': str(supplemental) if supplemental else None,
               'environment': {'RHG_COLLISION_FRAME_MAPPINGS': str(collision),
                               'PYTHONDONTWRITEBYTECODE': '1'},
               'collision_sha256': _sha(collision),
               'ready_for_domain_binding': pool_error is None,
               'generation_started': False, 'physical_execution': 'not_run',
               'source_metadata_modified': False}
    if runtime.get('attribute_index_cache_root'):
        receipt['environment']['RHG_ATTRIBUTE_INDEX_CACHE'] = runtime['attribute_index_cache_root']
    _write(case / 'runtime.json', runtime)
    _write(case / 'runtime-prep.json', receipt)
    return runtime


def bind_domains(runtime: dict, request: dict, *, session=None) -> tuple[dict, dict]:
    """Return a copied native request with asset AND record domains, plus audit.

    Empty input pool domains mean expand from the verified native catalogue;
    nonempty asset/record/hash pins are intersected and never widened. Locked
    requests retain locked semantics. Any receipt failure raises before a
    request can be returned. Empty admitted domains return audit.passed=False.
    Candidate provenance paths and signatures remain byte-for-byte untouched.
    """
    result = copy.deepcopy(request)
    from native_asset_activation import _source_root
    # Recovery can nest its declared layout several levels below the case.
    # Resolve the installed source tree instead of assuming a fixed depth.
    engine = _source_root(runtime).parent
    _native(engine)
    from task_asset_selection import prepared_catalog
    from bind_fixed_layout import semantic_key, semantic_match, prepared_candidate
    from real_dimension_layout import dimension_reason

    identities = [_pool_identity(runtime['prepared_asset_pool'])]
    if runtime.get('supplemental_prepared_pool'):
        identities.append(_pool_identity(runtime['supplemental_prepared_pool']))
        if identities[1]['parent_pool_sha256'] != identities[0]['sha256']:
            raise ValueError('Supplement parent differs from configured main pool')
    qualification = _qualification_preflight(engine, identities)
    catalog, native_identities = (session.prepared_catalog(runtime, prepared_catalog)
                                  if session is not None else prepared_catalog(runtime))
    entities = result.get('entities')
    if not isinstance(entities, list) or not entities:
        raise ValueError('Request must contain explicit native entity definitions')
    entity_ids = [e['entity_id'] for e in entities]
    if len(entity_ids) != len(set(entity_ids)):
        raise ValueError('Duplicate request entity_id')
    rules = result.get('furniture', [])
    rule_ids = [r['entity_id'] for r in rules]
    if len(rule_ids) != len(set(rule_ids)) or set(rule_ids) - set(entity_ids):
        raise ValueError('Duplicate or unknown furniture entity_id')
    if result.get('mode', 'pool') not in {'pool', 'locked'}:
        raise ValueError('Unsupported request mode')
    locked = result.get('mode') == 'locked'
    by_id = {r['entity_id']: r for r in rules}
    definitions = {e['entity_id']: e for e in entities}
    single_object_subjects = {task.get('subject_entity_id') for task in result.get('tasks', [])
                              if task.get('kind') in {'grasp', 'lift'}}
    semantic_reader = None
    rows, furniture = [], []
    for entity in entities:
        eid = entity['entity_id']
        rule = copy.deepcopy(by_id.get(eid, {'entity_id': eid}))
        if locked and not rule.get('asset_id'):
            raise ValueError('Locked request missing asset_id for ' + eid)
        key = semantic_key(entity)
        parent_id = entity.get('supported_by_entity_id') or entity.get('support_entity_id')
        parent = definitions.get(parent_id)
        counter_cooktop = key == 'cooktop' and parent is not None and semantic_key(parent) == 'kitchen_counter'
        single_object_cup = key == 'cup' and (eid in single_object_subjects
                                             or entity.get('task_requires_single_object') is True)
        declared = {rule['asset_id']} if rule.get('asset_id') else set(rule.get('candidate_asset_ids', []))
        records = set(rule.get('candidate_record_ids', []))
        if rule.get('record_id'):
            records = {rule['record_id']} if not records else records & {rule['record_id']}
            if not records:
                raise ValueError('Conflicting record pins for ' + eid)
        accepted, rejected, policy_rejections, single_object_evidence = [], {}, [], []
        record_rejections={}
        for record, candidate in sorted(catalog.items()):
            if declared and candidate['asset_id'] not in declared:
                continue
            if records and record not in records:
                continue
            reason = None
            if rule.get('source_sha256') and candidate.get('asset_sha256') != rule['source_sha256']:
                reason = 'source_hash_mismatch'
            elif not prepared_candidate(candidate):
                reason = 'source_preparation_required'
            elif not semantic_match(key, candidate):
                reason = 'native_semantic_mismatch'
            else:
                reason = dimension_reason(key, candidate)
            if reason is None:
                reason = task_candidate_reason(entity, candidate, result, semantic_key=key)
                if counter_cooktop and reason:
                    policy_rejections.append({'asset_id': candidate['asset_id'], 'record_id': record,
                        'dimensions_m': copy.deepcopy(candidate.get('source_dimensions_m') or candidate.get('dimensions_m')),
                        'reason': reason})
            if reason is None and single_object_cup:
                from style_attribute_consumer import load_attribute_releases
                from semantic_eligibility import source_semantic_evidence
                if semantic_reader is None:
                    if not runtime.get('attribute_release'):
                        raise ValueError('Task cup requires an authenticated native attribute_release')
                    semantic_reader = (session.attribute_reader(runtime, load_attribute_releases)
                                       if session is not None else load_attribute_releases(runtime['attribute_release']))
                evidence = source_semantic_evidence(semantic_reader, candidate, verify_files=False)
                flag = (evidence.get('authored_source') or {}).get('has_multiple_objects')
                reason = task_candidate_reason(entity, candidate, result, evidence, semantic_key=key)
                proof = {'asset_id': candidate['asset_id'], 'record_id': record,
                         'has_multiple_objects': flag, 'source_sha256': evidence.get('source_sha256'),
                         'runtime_sha256': evidence.get('runtime_sha256'),
                         'evidence_references': evidence.get('evidence_references'),
                         'verification': 'source_metadata_observed_not_single_object_certification',
                         'single_object_proof_required': False}
                if reason:
                    policy_rejections.append(dict(proof, reason=reason))
                else:
                    single_object_evidence.append(proof)
            if reason is None and entity.get('furnishing_function') == 'utility_storage':
                from style_attribute_consumer import load_attribute_releases
                from semantic_eligibility import source_semantic_evidence
                from furnishing_asset_policy import storage_semantic_reason
                if semantic_reader is None:
                    if not runtime.get('attribute_release'):
                        raise ValueError('Utility storage requires authenticated source semantics')
                    semantic_reader = (session.attribute_reader(runtime, load_attribute_releases)
                                       if session is not None else load_attribute_releases(runtime['attribute_release']))
                evidence = source_semantic_evidence(semantic_reader, candidate, verify_files=False)
                reason = storage_semantic_reason(candidate, evidence)
                if reason:
                    policy_rejections.append(dict(asset_id=candidate['asset_id'],record_id=record,
                        reason=reason,source_semantic_role=evidence.get('semantic_role'),
                        source_name=(evidence.get('authored_source') or {}).get('source_name')))
            if reason:
                rejected[reason] = rejected.get(reason, 0) + 1
                record_rejections[record]=reason
            else:
                accepted.append(record)
        assets = sorted({catalog[r]['asset_id'] for r in accepted})
        if not locked:
            rule.pop('asset_id', None)
            rule['candidate_asset_ids'] = assets
        rule['candidate_record_ids'] = accepted
        furniture.append(rule)
        rows.append({'entity_id': eid, 'semantic_key': key,
                     'candidate_count': len(accepted), 'asset_count': len(assets),
                     'candidate_record_ids': accepted, 'rejections': rejected,
                     'record_rejections':record_rejections,
                     'policy_rejections': policy_rejections,
                     'task_requires_single_object': single_object_cup,
                     'single_object_evidence': single_object_evidence,
                     'declared_assets_missing_from_catalog': sorted(declared - {c['asset_id'] for c in catalog.values()})})
    result['furniture'] = furniture
    audit = {'schema': 'rhg.task_domain_binding.v1', 'passed': all(r['candidate_count'] for r in rows),
             'catalog_candidate_count': len(catalog), 'pools': identities,
             'native_qualification': qualification,
             'native_catalog_identities': native_identities, 'entities': rows,
             'empty_entities': [r['entity_id'] for r in rows if not r['candidate_count']],
             'filters': ['native_prepared_candidate', 'native_semantic_key_and_match',
                         'native_dimension_reason', 'g1_cup_max_xy', 'g1_table_nominal_height',
                         'counter_cooktop_height_max_0_25m_or_floor_range_0_75_to_1_10m',
                         'task_cup_reject_known_compound_no_extra_single_object_proof',
                         'utility_storage_positive_generic_cabinet_source_semantics'],
             'counter_supported_cooktop_max_height_m': .25,
             'g1_max_grip_m': MAX_GRIP_M, 'g1_support_height_m': list(SUPPORT_HEIGHT_M),
             'support_height_basis': 'native_asset_height_proxy_requires_measured_surface',
             'physical_execution': 'not_run', 'geometry_validation': 'not_run'}
    return result, audit


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', required=True, type=Path)
    parser.add_argument('--case', required=True, type=Path)
    parser.add_argument('--rootfs', required=True, type=Path)
    parser.add_argument('--runtime-template', type=Path)
    parser.add_argument('--prepared-asset-pool', type=Path)
    parser.add_argument('--supplemental-prepared-pool', type=Path)
    parser.add_argument('--collision-frame-mappings', type=Path)
    parser.add_argument('--request', type=Path, help='write request.bound.json and domains.audit.json')
    args = parser.parse_args(argv)
    runtime = prepare_runtime(
        args.engine, args.case, args.rootfs,
        runtime_template=args.runtime_template,
        prepared_asset_pool=args.prepared_asset_pool,
        supplemental_prepared_pool=args.supplemental_prepared_pool,
        collision_frame_mappings=args.collision_frame_mappings)
    if args.request:
        request, audit = bind_domains(runtime, _json(args.request))
        _write(args.case / 'request.bound.json', request)
        _write(args.case / 'domains.audit.json', audit)
        print(json.dumps(audit, ensure_ascii=False))
        return 0 if audit['passed'] else 2
    receipt = _json(args.case / 'runtime-prep.json')
    print(json.dumps(receipt, ensure_ascii=False))
    return 0 if receipt['ready_for_domain_binding'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
