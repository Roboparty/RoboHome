"""Asset-only native prepared products; immutable generations, atomic entry pointers.

Products retain their absolute native paths. A generation is never renamed after
production; only its small manifest is published, after complete validation.
"""
from contextlib import contextmanager
import fcntl
import json
import shutil
from pathlib import Path
import time
import uuid


def _api():
    import native_asset_activation
    return native_asset_activation


def _preparation_context(row):
    # _prepare_one supplies catalog_roles as manifest roles. The worker selects
    # kitchen_sink specially, otherwise the first sorted role in the intersection.
    # Ordering/duplicates do not affect that selection or semantic membership.
    roles = sorted(set(row.get('catalog_roles') or []))
    role = 'kitchen_sink' if 'kitchen_sink' in roles else next(iter(roles), None)
    return {'catalog_roles': roles, 'role': role,
            # preparation_entity copies this candidate field over the slot default.
            'layout_slot_id': row.get('layout_slot_id', role)}


def identity(runtime, row, native):
    a = _api()
    sources = {}
    for key, expected in (('canonical_path','asset_sha256'),('runtime_path','runtime_sha256')):
        path = row.get(key) or row['canonical_path']
        digest = a._sha(path)
        if digest != row.get(expected):
            raise ValueError('prepared_cache_source_bytes_changed: '+key)
        sources[key] = {'path':str(Path(path).resolve()),'sha256':digest}
    return {'schema':'rhg.prepared_artifact.v1', 'sources':sources,
        'asset_id':row['asset_id'], 'canonical_transform':row['canonical_transform'],
        'preparation_context':_preparation_context(row),
        'canonical_front_axis':row.get('canonical_front_axis'),
        'units':row.get('units'), 'up_axis':row.get('up_axis'),
        'preparation_signature':a._preparation_signature(runtime),
        'importer_signature':native.signature, 'support_signature':native.support_signature,
        'blender_version':native.version, 'mdl_search_paths':runtime.get('mdl_search_paths',[]),
        'material_artifact_index': (a._sha(runtime['material_artifact_index'])
                                    if runtime.get('material_artifact_index') else None)}


def _references(value):
    """Pin existing native path/URI references, including referenced JSON evidence."""
    a = _api(); found = {}; pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            for key,v in item.items():
                if key in ('path','uri') and isinstance(v,str) and Path(v).is_file():
                    path = str(Path(v).resolve())
                    if path not in found:
                        found[path] = a._sha(path)
                        if Path(path).suffix == '.json':
                            try: pending.append(a._read(path))
                            except (ValueError,UnicodeError): pass
                else: pending.append(v)
        elif isinstance(item,list): pending.extend(item)
    return found


def _validate(pool, row, native, runtime):
    a = _api(); receipt=a._checked_pool(pool,native); rows=a._rows(pool)
    if receipt.get('preparation_signature') != a._preparation_signature(runtime):
        raise ValueError('prepared_cache_preparation_signature_changed_or_missing')
    if len(rows)!=1: raise ValueError('prepared_cache_requires_one_source')
    candidate,geometry,support=map(json.loads,rows[0][2:])
    for key in ('asset_id','asset_sha256','runtime_sha256','canonical_path','runtime_path',
                'canonical_transform','canonical_front_axis','units','up_axis','pool_candidate_key'):
        if candidate.get(key)!=row.get(key): raise ValueError('prepared_cache_candidate_changed: '+key)
    if _preparation_context(candidate) != _preparation_context(row):
        raise ValueError('prepared_cache_preparation_context_changed')
    native.validate_row(candidate,geometry,support)
    return _references([candidate,geometry,support])


@contextmanager
def _lock(path, deadline):
    with path.open('a+b') as stream:
        while True:
            try:
                fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB); break
            except BlockingIOError:
                if time.monotonic()>=deadline: raise TimeoutError('prepared_cache_lock_deadline')
                time.sleep(min(.05,max(0,deadline-time.monotonic())))
        try: yield
        finally: fcntl.flock(stream,fcntl.LOCK_UN)


def _entry(runtime,row,native):
    a=_api(); ident=identity(runtime,row,native)
    root=Path(runtime['artifact_cache_root']).resolve()/'prepared'/a._fingerprint(ident)
    root.mkdir(parents=True,exist_ok=True)
    return root,ident


def _lookup(root,ident,row,native,runtime):
    a=_api(); manifest=a._read(root/'entry.json')
    if (not isinstance(manifest,dict) or not isinstance(manifest.get('identity'),dict)
            or not isinstance(manifest.get('pool'),str) or not manifest['pool']
            or not all(isinstance(manifest.get(k),str) for k in ('pool_sha256','receipt_sha256'))
            or not isinstance(manifest.get('references'),dict)
            or not all(isinstance(p,str) and bool(p) and isinstance(d,str)
                       for p,d in manifest['references'].items())):
        raise ValueError('prepared_cache_malformed_manifest')
    if manifest.get('identity')!=ident: raise ValueError('prepared_cache_identity_changed')
    pool=Path(manifest['pool'])
    if a._sha(pool)!=manifest['pool_sha256'] or a._sha(pool.with_suffix('.receipt.json'))!=manifest['receipt_sha256']:
        raise ValueError('prepared_cache_pool_changed')
    for path,digest in manifest['references'].items():
        if a._sha(path)!=digest: raise ValueError('prepared_cache_product_changed: '+path)
    if _validate(pool,row,native,runtime)!=manifest['references']: raise ValueError('prepared_cache_references_changed')
    return pool


def lookup_prepared_candidate(runtime,row,native):
    """Read-only validated hit for an already staged source, or None."""
    if not runtime.get('artifact_cache_root'): return None
    try:
        root,ident=_entry(runtime,row,native)
        pool=_lookup(root,ident,row,native,runtime)
        return json.loads(_api()._rows(pool)[0][2])
    except (OSError,ValueError,KeyError,TypeError): return None


def get_or_prepare(runtime,row,native,producer,deadline):
    """producer(output_directory) -> single-source native pool, called under lock."""
    a=_api(); started=time.monotonic(); root,ident=_entry(runtime,row,native)
    with _lock(root/'writer.lock',deadline):
        try:
            pool=_lookup(root,ident,row,native,runtime)
            return pool,{'status':'reused','elapsed_s':time.monotonic()-started,'key':root.name}
        except (OSError,ValueError,KeyError,TypeError) as exc:
            miss=type(exc).__name__+': '+str(exc)
        if time.monotonic()>=deadline: raise TimeoutError('prepared_cache_preparation_deadline')
        pool=Path(producer(root/('generation-'+uuid.uuid4().hex)))
        refs=_validate(pool,row,native,runtime)
        if identity(runtime,row,native)!=ident: raise ValueError('prepared_cache_source_changed_during_build')
        manifest={'identity':ident,'pool':str(pool),'pool_sha256':a._sha(pool),
            'receipt_sha256':a._sha(pool.with_suffix('.receipt.json')),'references':refs}
        temporary=root/('entry-'+uuid.uuid4().hex+'.tmp')
        temporary.write_text(json.dumps(manifest,sort_keys=True)+'\n'); temporary.replace(root/'entry.json')
        return pool,{'status':'prepared','miss':miss,'elapsed_s':time.monotonic()-started,'key':root.name}


def import_prepared_pool(runtime,row,native,pool,deadline,*,prior_source_root=None):
    """Validate prior single-source pool with CURRENT native signatures, then publish.

    Old verdicts are never sufficient: source bytes, native geometry/support and
    product references are rechecked. Keep the prior pool/products available.
    Legacy receipts require prior_source_root identifying the immutable actual
    producer checkout, corroborated by caller provenance. Its code must match the
    current producer exactly. The original pool/receipt are never modified.
    """
    a=_api(); pool=Path(pool).resolve()
    if prior_source_root is None:
        return get_or_prepare(runtime,row,native,lambda unused:pool,deadline)
    # This explicit argument is a caller provenance assertion: it must identify
    # the immutable checkout that actually produced the legacy pool.
    signature=a._preparation_signature(dict(runtime,native_source_root=str(prior_source_root)))
    if signature != a._preparation_signature(runtime):
        raise ValueError('prepared_cache_preparation_signature_origin_changed')
    def import_legacy(output):
        receipt=a._checked_pool(pool,native)
        if receipt.get('preparation_signature',signature) != signature:
            raise ValueError('prepared_cache_preparation_signature_origin_mismatch')
        output.mkdir(parents=True)
        destination=output/pool.name
        shutil.copyfile(pool,destination)
        receipt=dict(receipt, preparation_signature=signature,
                     preparation_origin_source_root=str(Path(prior_source_root).resolve()),
                     preparation_origin_pool={'path':str(pool),'sha256':a._sha(pool)},
                     preparation_origin_receipt={'path':str(pool.with_suffix('.receipt.json')),
                                                 'sha256':a._sha(pool.with_suffix('.receipt.json'))})
        a._write(destination.with_suffix('.receipt.json'),receipt)
        return destination
    return get_or_prepare(runtime,row,native,import_legacy,deadline)
