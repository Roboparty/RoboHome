"""Atomic stage receipts with strict content validation and per-process hash reuse."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path

if __package__:
    from . import persistent_digest
else:
    import persistent_digest


SUBPROCESS_TIMEOUT_DEFAULTS = {
    'RHG_GEOMETRY_VALIDATION_TIMEOUT_S': 1800,
    'RHG_SUPPORT_REOPEN_TIMEOUT_S': 600,
    'RHG_SAVED_REOPEN_STAGE_TIMEOUT_S': 1800,
    'RHG_METRIC_REOPEN_STAGE_TIMEOUT_S': 2400,
    'RHG_SCENE_GEOMETRY_STAGE_TIMEOUT_S': 1800,
    'RHG_BLENDER_VERSION_TIMEOUT_S': 600,
    'RHG_PREFLIGHT_TIMEOUT_S': 600,
    'RHG_GPU_QUERY_TIMEOUT_S': 600,
    'RHG_USD_MESH_READ_TIMEOUT_S': 600,
    'RHG_COLLISION_FILTER_TIMEOUT_S': 1800,
    'RHG_ACTIVATION_SOURCE_TIMEOUT_S': 1800,
    'RHG_ACTIVATION_TIMEOUT_S': 3600,
    'RHG_TEXTURE_DECODE_TIMEOUT_S': 600,
    'RHG_JOINT_PROBE_TIMEOUT_S': 600,
    'RHG_JOINT_SETUP_TIMEOUT_S': 600,
    'RHG_REVIEW_ARTIFACT_TIMEOUT_S': 600,
    'RHG_RETRIEVAL_AUDIT_TIMEOUT_S': 1800,
    'RHG_FILESYSTEM_PROBE_TIMEOUT_S': 600,
    'RHG_DYNAMIC_RETRIEVAL_TIMEOUT_S': 1800,
}


def subprocess_timeout(name, environment=None):
    """Read a per-attempt budget; the one explicit retry may double this cap."""
    env = os.environ if environment is None else environment
    raw = env.get(name, SUBPROCESS_TIMEOUT_DEFAULTS[name])
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(name + ' must be a finite positive number <= 7200') from None
    if isinstance(raw, bool) or not math.isfinite(value) or not 0 < value <= 7200:
        raise ValueError(name + ' must be a finite positive number <= 7200')
    return value


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class HashMemo:
    def __init__(self):
        self.records = {}
        self.hits = 0
        self.misses = 0

    def digest(self, path):
        path = Path(path).resolve()
        stat = path.stat()
        identity = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        previous = self.records.get(str(path))
        if previous and previous[0] == identity:
            self.hits += 1
            return previous[1]
        shared_identity = persistent_digest.identity(path, stat=stat)
        cached = persistent_digest.lookup(shared_identity)
        if cached is not None:
            self.hits += 1
            self.records[str(path)] = (identity, cached)
            return cached
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''):
                digest.update(chunk)
        self.misses += 1
        self.records[str(path)] = (identity, digest.hexdigest())
        persistent_digest.record(shared_identity, digest.hexdigest())
        return digest.hexdigest()

    def hashes(self, paths):
        return {str(Path(path).resolve()): self.digest(path) for path in sorted(set(map(str, paths)))}


class StageStore:
    def __init__(self, path, resume=False, memo=None):
        self.path = Path(path)
        self.resume = resume
        self.memo = memo or HashMemo()
        self.records = json.loads(self.path.read_text()) if self.path.exists() else {}

    def reusable(self, name, inputs):
        record = self.records.get(name, {})
        if not self.resume or record.get('input_fingerprint') != fingerprint(inputs):
            return False
        try:
            outputs = record.get('outputs', {})
            return bool(outputs) and self.memo.hashes(outputs) == outputs
        except OSError:
            return False

    def complete(self, name, inputs, outputs, details=None):
        hashes = self.memo.hashes(outputs)
        if not hashes:
            raise ValueError('A reusable stage must have durable outputs')
        self.records[name] = {'input_fingerprint': fingerprint(inputs), 'outputs': hashes,
                              'details': details or {}}
        atomic_json(self.path, self.records)
