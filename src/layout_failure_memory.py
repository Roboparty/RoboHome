"""Opt-in, cross-case layout failure hints; remembered assets remain candidates.

Budget exhaustion is not proof that an asset cannot fit. These records only
lower priority for the same floor plan, room and furnishing entity.
"""
import json
import os
from pathlib import Path
import tempfile


SCHEMA = 'rhg.layout_failure_memory.v1'


def enabled():
    return os.environ.get('RHG_LAYOUT_FAILURE_MEMORY') == '1'


def floor_plan_key(request):
    """Reuse the frozen shell fingerprint already carried by source_request.

    task_scene_pipeline computes this from manifest['floor_plan'], using the
    same canonical JSON SHA256 as stage_checkpoint.fingerprint. Never hash
    the request/spec: those include seed, furniture and retry-specific state.
    Missing identity disables memory instead of grouping unrelated floor plans.
    """
    key = request.get('floor_plan_sha256')
    if isinstance(key, str) and len(key) == 64 and all(c in '0123456789abcdef' for c in key):
        return key
    return None


def memory_file(runtime, floor_plan_key):
    root = runtime.get('artifact_cache_root')
    if not root or not floor_plan_key:
        return None
    return Path(root) / 'layout_failure_memory' / 'v1' / (floor_plan_key + '.json')


def _load(path):
    try:
        with path.open(encoding='utf-8') as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return dict(schema=SCHEMA, records=[])
    if not isinstance(data, dict) or data.get('schema') != SCHEMA or not isinstance(data.get('records'), list):
        raise ValueError('invalid layout failure memory')
    for row in data['records']:
        if (not isinstance(row, dict)
                or not all(isinstance(row.get(k), str) and row[k] for k in ('room_id', 'entity_id', 'asset_id'))
                or not isinstance(row.get('reason'), str)
                or type(row.get('count')) is not int or row['count'] < 1
                or not isinstance(row.get('cases'), list)
                or not all(isinstance(case, str) for case in row['cases'])):
            raise ValueError('invalid layout failure record')
    return data


def record(runtime, floor_plan_key, room_id, entity_id, asset_id, reason, case):
    """Merge one failure under a persistent lock, then atomically publish it.

    The separate lock file must never be replaced/unlinked: locking the JSON
    inode would stop protecting later writers once os.replace publishes it.
    Storage failures are optional-cache misses and must not abort recovery.
    """
    if not enabled():
        return
    try:
        path = memory_file(runtime, floor_plan_key)
        if path is None or not all(isinstance(value, str) and value for value in (room_id, entity_id, asset_id)):
            return
        import fcntl
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_suffix('.json.lock').open('a') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            data = _load(path)
            row = next((r for r in data['records'] if
                        (r['room_id'], r['entity_id'], r['asset_id']) == (room_id, entity_id, asset_id)), None)
            if row is None:
                row = dict(room_id=room_id, entity_id=entity_id, asset_id=asset_id, count=0, cases=[])
                data['records'].append(row)
            row['count'] += 1
            row['reason'] = str(reason)
            if str(case) not in row['cases']:
                row['cases'].append(str(case))
            fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.tmp')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                    json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
                    stream.write('\n')
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
    except Exception:
        return


def failed_assets(runtime, floor_plan_key, room_id, entity_id):
    """Read one atomic snapshot; absent, unreadable or corrupt memory is empty."""
    if not enabled():
        return set()
    try:
        path = memory_file(runtime, floor_plan_key)
        if path is None:
            return set()
        return {r['asset_id'] for r in _load(path)['records']
                if r['room_id'] == room_id and r['entity_id'] == entity_id}
    except Exception:
        return set()


def deprioritize(ranked, failed):
    """Stable partition without exclusion; return the deferred IDs for auditing."""
    preferred, deferred = [], []
    for hit in ranked:
        (deferred if hit['asset_id'] in failed else preferred).append(hit)
    return preferred + deferred, [hit['asset_id'] for hit in deferred]
