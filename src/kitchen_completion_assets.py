"""Immutable source/review binding for the additive kitchen stage.

Reviewed rigid mounting is a scene placement decision, not structural load,
manufacturer compliance, native-pool qualification or articulated-door proof.
"""
import rhg_paths
import hashlib
import json
import math
from pathlib import Path


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def load_catalog(path):
    path = Path(path)
    data = rhg_paths.resolve(json.loads(path.read_text()))
    if data.get('schema') != 'rhg.kitchen-completion-catalog.v1':
        raise ValueError('Unsupported kitchen completion catalog')
    rows = data['assets']
    ids = set()
    checked = {}
    for row in rows:
        aid = row['asset_id']
        if aid in ids:
            raise ValueError('Duplicate catalog asset ' + aid)
        ids.add(aid)
        dims = row['dimensions_m']
        if len(dims) != 3 or not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in dims):
            raise ValueError('Invalid dimensions ' + aid)
        if row.get('canonical_front_axis') not in {'+X','-X','+Y','-Y'}:
            raise ValueError('Missing reviewed front ' + aid)
        if row.get('reviewed_installation') not in {'floor','wall','surface'}:
            raise ValueError('Missing reviewed installation ' + aid)
        m = row['canonical_transform']
        if len(m) != 16 or not all(type(v) in (int,float) and math.isfinite(v) for v in m):
            raise ValueError('Invalid rigid canonical transform ' + aid)
        rotation = [m[:3],m[4:7],m[8:11]]
        if (any(abs(m[k] - v) > 1e-6 for k,v in ((3,0),(7,0),(11,0),(12,0),(13,0),(14,0),(15,1)))
                or any(abs(sum(rotation[i][k]*rotation[j][k] for k in range(3)) - int(i==j)) > 1e-6 for i in range(3) for j in range(3))):
            raise ValueError('Non-rigid canonical transform ' + aid)
        determinant = sum(rotation[0][i] * (rotation[1][(i+1)%3]*rotation[2][(i+2)%3] - rotation[1][(i+2)%3]*rotation[2][(i+1)%3]) for i in range(3))
        if abs(determinant-1) > 1e-6:
            raise ValueError('Canonical transform is not a proper rigid rotation ' + aid)
        roles = set()
        files = [(row['canonical_path'],row['asset_sha256']), (row['runtime_path'],row['runtime_sha256'])]
        for evidence in row.get('evidence',[]):
            roles.update(evidence.get('roles', []))
            files.append((evidence['path'],evidence['sha256']))
        missing = {'source_identity','canonical_geometry','front','installation'} - roles
        if missing:
            raise ValueError('Missing evidence roles: ' + ', '.join(sorted(missing)))
        for filename, expected in files:
            actual = digest(filename)
            if not isinstance(expected,str) or actual != expected:
                raise ValueError('Source/review hash mismatch: ' + filename)
            checked[filename] = actual
    return rows, dict(schema='rhg.kitchen-completion-catalog-check.v1',
        catalog_sha256=digest(path), source_and_evidence_hashes_verified=True,
        structural_qualification_claimed=False, checked_files=checked)
