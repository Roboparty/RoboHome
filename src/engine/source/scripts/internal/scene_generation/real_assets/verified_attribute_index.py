"""Opt-in hash-verified JSONL offset index; source bytes remain authoritative.

Only index metadata is cached. Each accessed row is decoded from the original
JSONL and checked against its sealed line hash. Mutable row objects are local to
one reader, so functional patches cannot contaminate another reader.
"""
from collections.abc import MutableMapping, Mapping
from pathlib import Path
import hashlib
import copy
import json
import os
import tempfile
from contextlib import contextmanager

SCHEMA = 'rhg.attribute-offset-index.v2'


def _digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _stat(path):
    s = Path(path).stat()
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def _atomic(path, value):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, separators=(',', ':'))
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextmanager
def _lock(path):
    import fcntl
    with path.open('a+b') as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _front_certificate_evidence(row):
    # Match the SelectionSession dependency scan exactly. Unknown malformed
    # structures are deferred to that scan, not rejected by standalone loading.
    front = (row.get('attributes', {}).get('functional_front', {}).get('value') or {})
    if isinstance(front, dict) and front.get('certificate'):
        return row.get('evidence_registry', {}).get(front['certificate'], {})
    return None


class IndexedRows(MutableMapping):
    def __init__(self, path, index):
        self.path = Path(path)
        self.source_identity = _stat(self.path)
        self.entries = {entry[0]: entry for entry in index['entries']}
        self.decoded = {}
        self.asset_view = None
        self.stats = {'decoded_rows': 0, 'row_cache_hits': 0}
        self._front_evidence = index['front_certificate_evidence']
        self._front_fallback = set(index['front_certificate_fallback'])

    def __len__(self):
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries)

    def __contains__(self, key):
        return key in self.entries

    def __getitem__(self, key):
        entry = self.entries[key]
        if _stat(self.path) != self.source_identity:
            raise ValueError('Attribute source changed after index verification')
        if key in self.decoded:
            self.stats['row_cache_hits'] += 1
            return self.decoded[key]
        _, asset_id, offset, length, expected = entry
        with self.path.open('rb') as f:
            f.seek(offset)
            raw = f.read(length)
        if len(raw) != length or hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError('Indexed attribute row differs from source bytes')
        row = json.loads(raw)
        if row.get('record_id') != key or row.get('asset_id') != asset_id:
            raise ValueError('Indexed attribute key differs from source row')
        self.decoded[key] = row
        self.stats['decoded_rows'] += 1
        return row

    def iter_front_certificate_evidence(self):
        """Dependency projection without decoding untouched records.

        Accessed rows can have in-place functional patches or caller mutations;
        their current content takes precedence over the sealed source projection.
        Iterating current keys also preserves top-level insert/delete semantics.
        """
        if _stat(self.path) != self.source_identity:
            raise ValueError('Attribute source changed after index verification')
        for key in self.entries:
            if key in self.decoded or key in self._front_fallback:
                evidence = _front_certificate_evidence(self[key])
            else:
                evidence = self._front_evidence.get(key)
            if evidence is not None:
                yield copy.deepcopy(evidence)

    def __setitem__(self, key, value):
        # by_asset was a separate eager index with references to the old rows.
        # Materialize its original group before replacing the rows mapping entry.
        if key in self.entries and self.asset_view is not None:
            self.asset_view[self.entries[key][1]]
        if key not in self.entries:
            self.entries[key] = [key, value.get('asset_id'), 0, 0, None]
        self.decoded[key] = value

    def __delitem__(self, key):
        if key in self.entries and self.asset_view is not None:
            self.asset_view[self.entries[key][1]]
        del self.entries[key]
        self.decoded.pop(key, None)


class IndexedAssets(Mapping):
    def __init__(self, rows):
        self.rows = rows
        self.keys_by_asset = {}
        self.materialized = {}
        for key, asset, *_ in rows.entries.values():
            self.keys_by_asset.setdefault(asset, []).append(key)
        rows.asset_view = self

    def __len__(self):
        return len(self.keys_by_asset)

    def __iter__(self):
        return iter(self.keys_by_asset)

    def __getitem__(self, asset):
        if asset not in self.materialized:
            self.materialized[asset] = [self.rows[key] for key in self.keys_by_asset[asset]]
        return self.materialized[asset]


def _build(path, scope, source_sha, cache_identity):
    entries = []
    front_evidence = {}
    front_fallback = []
    seen = set()
    parsed_scope = None
    digest = hashlib.sha256()
    with path.open('rb') as f:
        while True:
            offset = f.tell()
            raw = f.readline()
            if not raw:
                break
            digest.update(raw)
            if not raw.strip():
                continue
            row = json.loads(raw)
            if row.get('schema_version') != '1.0.0':
                raise ValueError('Unsupported shared attribute schema version')
            if parsed_scope is not None and row['scope_sha256'] != parsed_scope:
                raise ValueError('Mixed attribute scopes')
            parsed_scope = row['scope_sha256']
            if parsed_scope != scope:
                raise ValueError('Attribute record scope differs from release receipt')
            key, asset = row['record_id'], row['asset_id']
            if key in seen:
                raise ValueError('Duplicate attribute record_id')
            seen.add(key)
            entries.append([key, asset, offset, len(raw), hashlib.sha256(raw).hexdigest()])
            try:
                evidence = _front_certificate_evidence(row)
            except (AttributeError, KeyError, TypeError):
                # Preserve standalone-loader acceptance and the legacy session
                # error for malformed rows, even if this row is never requested.
                front_fallback.append(key)
            else:
                if evidence is not None:
                    front_evidence[key] = evidence
    if digest.hexdigest() != source_sha:
        raise ValueError('Published attribute release changed while indexing')
    return {'schema': SCHEMA, 'cache_identity': cache_identity,
            'scope': parsed_scope, 'source_sha256': source_sha, 'entries': entries,
            'front_certificate_evidence': front_evidence,
            'front_certificate_fallback': front_fallback}


def load_indexed_rows(path, delivery, source_sha, cache_root):
    path, cache_root = Path(path), Path(cache_root)
    # Source SHA was checked by AttributeRelease before this call.
    # Bind cache to parser implementation and delivery scope as well as bytes.
    identity = {'schema': SCHEMA, 'source_sha256': source_sha,
                'scope_sha256': delivery['scope_sha256'],
                'producer_sha256': _digest(__file__)}
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    cache_root.mkdir(parents=True, exist_ok=True)
    index_path = cache_root / (key + '.index.json')
    receipt_path = cache_root / (key + '.receipt.json')
    hit = False
    with _lock(cache_root / (key + '.lock')):
        try:
            receipt = json.loads(receipt_path.read_text())
            raw_index = index_path.read_bytes()
            if receipt['identity'] != identity or hashlib.sha256(raw_index).hexdigest() != receipt['index_sha256']:
                raise ValueError('Index receipt mismatch')
            index = json.loads(raw_index)
            if index.get('schema') != SCHEMA or index.get('cache_identity') != identity:
                raise ValueError('Index identity mismatch')
            hit = True
        except (OSError, ValueError, KeyError, TypeError):
            index = _build(path, delivery['scope_sha256'], source_sha, identity)
            _atomic(index_path, index)
            _atomic(receipt_path, {'identity': identity, 'index_sha256': _digest(index_path)})
    rows = IndexedRows(path, index)
    rows.stats.update(index_cache_hit=hit, total_rows=len(rows))
    return rows, IndexedAssets(rows), index['scope']
