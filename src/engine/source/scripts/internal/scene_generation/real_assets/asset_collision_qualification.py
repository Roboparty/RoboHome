"""Asset-owned solid eligibility before layout, never a physical-scene proof.

Only exact vertex identity joins material partitions. No hulls, hole filling,
normal repair, positive weld tolerance, or inferred thin-sheet exemptions.
Alternate native colliders stay unknown until production actually exports them;
motion receipts and a collider-shaped bounding box cannot qualify render geometry.
"""
from collections import OrderedDict
import hashlib
import importlib.metadata
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile
from stage_checkpoint import subprocess_timeout


SCHEMA = 'rhg.asset_collision_qualification.v1'
POLICY = 'explicit_structural_collision_nodes.v2'
CACHE_KEY_SCHEMA = 'rhg.asset_collision_cache_key.v2'
DELIVERED_REPRESENTATIONS = {'source_meshes', 'source_frame_nodes'}


class _Reject(Exception):
    def __init__(self, reason, status='unknown'):
        self.reason, self.status = reason, status


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                      allow_nan=False).encode()).hexdigest()


def _sha(path, limit):
    path = Path(path)
    if path.stat().st_size > limit:
        raise _Reject('file_budget_exceeded')
    total = 0
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            total += len(block)
            if total > limit:
                raise _Reject('file_budget_exceeded')
            h.update(block)
    return h.hexdigest(), total


def _ref(ref, limit):
    path = Path(ref['path'])
    data = path.read_bytes() if path.stat().st_size <= limit else None
    if data is None:
        raise _Reject('file_budget_exceeded')
    if hashlib.sha256(data).hexdigest() != ref['sha256']:
        raise _Reject('evidence_hash_mismatch', 'invalid')
    return json.loads(data)


def _solid(mesh, np, backend):
    try:
        vertices = np.asarray(mesh['vertices'], dtype=np.float64)
        raw = mesh['triangles']
        if (vertices.ndim != 2 or vertices.shape[1] != 3 or not len(vertices)
                or not np.isfinite(vertices).all() or not isinstance(raw, list) or not raw
                or any(not isinstance(row, list) or len(row) != 3 or any(
                    type(i) is not int or not 0 <= i < len(vertices) for i in row) for row in raw)):
            return None, 'malformed_geometry'
        triangles = np.asarray(raw, dtype=np.uint64)
        unique, inverse = np.unique(vertices, axis=0, return_inverse=True)
        mapped = inverse[triangles]
        if np.any((mapped[:,0] == mapped[:,1]) | (mapped[:,1] == mapped[:,2]) |
                  (mapped[:,2] == mapped[:,0])):
            return None, 'repeated_vertex_degenerate_triangles'
        faces = unique[mapped]
        if np.any(np.all(np.cross(faces[:,1]-faces[:,0], faces[:,2]-faces[:,0]) == 0, axis=1)):
            return None, 'exact_zero_area_triangles'
        edges = np.concatenate((mapped[:,[0,1]], mapped[:,[1,2]], mapped[:,[2,0]]))
        _, ids, counts = np.unique(np.sort(edges, axis=1), axis=0,
                                   return_inverse=True, return_counts=True)
        if np.any(counts == 1):
            return None, 'open_boundary_edges'
        if np.any(counts != 2):
            return None, 'nonmanifold_edge_incidence'
        winding = np.bincount(ids, weights=np.where(edges[:,0] < edges[:,1], 1, -1))
        if np.any(winding != 0):
            return None, 'inconsistent_edge_winding'
        solid = backend.Manifold(backend.Mesh64(np.ascontiguousarray(unique),
            np.ascontiguousarray(mapped, dtype=np.uint64)))
        if solid.status() != backend.Error.NoError or solid.is_empty():
            return None, 'solid_backend_rejected'
        volume = solid.volume()
        if not math.isfinite(volume) or volume <= 0:
            return None, 'nonpositive_solid_volume'
        return solid, None
    except (ValueError, TypeError, KeyError, OverflowError):
        return None, 'malformed_geometry'


def qualify_meshes(meshes, *, max_triangles=1_000_000):
    """Measure unedited triangles. Success means solid eligibility, not dynamics."""
    import numpy as np
    import manifold3d as backend
    if not isinstance(meshes, list) or not meshes:
        return dict(eligible=False, status='unknown', reason='collision_geometry_missing')
    try:
        triangles = sum(len(m['triangles']) for m in meshes)
        vertices = sum(len(m['vertices']) for m in meshes)
    except (TypeError, KeyError):
        return dict(eligible=False, status='invalid', reason='malformed_geometry')
    if triangles > max_triangles or vertices > max_triangles * 3:
        return dict(eligible=False, status='unknown', reason='mesh_budget_exceeded')
    measured = [_solid(m, np, backend) for m in meshes]
    failures = [dict(mesh_name=m.get('name', str(i)), reason=reason)
                for i, (m, (_, reason)) in enumerate(zip(meshes, measured)) if reason]
    method = 'all_source_mesh_parts_closed'
    solids = [solid for solid, reason in measured if reason is None]
    if failures:
        # Match the saved entity policy: join exact material-split positions only.
        # Never attempt a join on malformed/degenerate input, or across native bodies.
        joinable = all(f['reason'] in ('open_boundary_edges', 'nonmanifold_edge_incidence',
                                      'inconsistent_edge_winding') for f in failures)
        parts = [mesh for mesh, (_, reason) in zip(meshes, measured) if reason]
        if joinable:
            combined_vertices, combined_triangles, offset = [], [], 0
            # Closed solids stay separate: touching them must not create false
            # nonmanifold edges in the exact join of material-split surfaces.
            for m in parts:
                combined_vertices.extend(m['vertices'])
                combined_triangles.extend([[i+offset for i in face] for face in m['triangles']])
                offset += len(m['vertices'])
            joined, reason = _solid(dict(vertices=combined_vertices, triangles=combined_triangles), np, backend)
            if reason is None:
                solids.append(joined)
                method = 'exact_position_surface_join'
                failures = []
        if failures:
            malformed = failures[0]['reason'] == 'malformed_geometry'
            return dict(eligible=False, status='invalid' if malformed else 'unknown',
                        reason='invalid_geometry_data' if malformed else 'unqualified_collision_representation',
                        geometry_reason=failures[0]['reason'], asset_defect_established=False,
                        measurement=dict(mesh_count=len(meshes), triangle_count=triangles, failures=failures))
    solid = backend.Manifold.batch_boolean(solids, backend.OpType.Add)
    volume = solid.volume()
    if (solid.status() != backend.Error.NoError or solid.is_empty()
            or not math.isfinite(volume) or volume <= 0):
        return dict(eligible=False, status='unknown', reason='unqualified_collision_representation',
                    geometry_reason='solid_union_rejected', asset_defect_established=False,
                    measurement=dict(mesh_count=len(meshes), triangle_count=triangles))
    return dict(eligible=True, status='qualified', reason='closed_solid_geometry',
                measurement=dict(method=method, mesh_count=len(meshes), triangle_count=triangles,
                                 solid_volume_sum_m3=sum(s.volume() for s in solids),
                                 solid_union_volume_m3=float(volume), physical_proof_complete=False))


def _glb_meshes(data, selected_nodes=None):
    import trimesh
    # Reject deformation/unsupported geometry instead of certifying an accidental
    # static view or only the subset the loader understood.
    if len(data) < 20 or data[:4] != b'glTF':
        raise _Reject('malformed_glb', 'invalid')
    _, version, size = struct.unpack_from('<4sII', data)
    chunk_size, chunk_type = struct.unpack_from('<II', data, 12)
    if version != 2 or size != len(data) or chunk_type != 0x4e4f534a:
        raise _Reject('malformed_glb', 'invalid')
    metadata = json.loads(data[20:20+chunk_size])
    if metadata.get('skins') or metadata.get('animations'):
        raise _Reject('deformed_source_requires_pinned_collision_evidence')
    if metadata.get('extensionsRequired'):
        raise _Reject('required_gltf_extension_requires_collision_evidence')
    if any(b.get('uri') for b in metadata.get('buffers', [])):
        raise _Reject('external_geometry_requires_pinned_collision_evidence')
    for mesh in metadata.get('meshes', []):
        for primitive in mesh.get('primitives', []):
            if primitive.get('mode', 4) != 4 or primitive.get('targets'):
                raise _Reject('nontriangle_or_morph_geometry_requires_collision_evidence')
    scene = trimesh.load(io.BytesIO(data), file_type='glb', force='scene',
                         process=False, skip_materials=True)
    meshes = []
    available_nodes = sorted(scene.graph.nodes_geometry)
    if selected_nodes is not None:
        selected_nodes = set(selected_nodes)
        if not selected_nodes or not selected_nodes <= set(available_nodes):
            raise _Reject('collision_frame_node_missing', 'invalid')
        nodes = [node for node in available_nodes if node in selected_nodes]
    else:
        nodes = available_nodes
    for node in nodes:
        transform, geometry = scene.graph[node]
        mesh = scene.geometry[geometry]
        if not isinstance(mesh, trimesh.Trimesh):
            raise _Reject('unsupported_imported_geometry')
        vertices = trimesh.transform_points(mesh.vertices, transform)
        # Mirror transforms reverse orientation, as the source importer does.
        import numpy as np
        faces = mesh.faces[:, ::-1] if np.linalg.det(transform[:3,:3]) < 0 else mesh.faces
        meshes.append(dict(name=str(node), vertices=vertices.tolist(), triangles=faces.tolist()))
    return meshes


class CollisionQualifier:
    """Bounded content cache with process-local, stat-bound source hash reuse.

    evidence_index maps pool_candidate_key (or asset_sha256) to {path, sha256}.
    A frame mapping is an explicit asset-preparation contract. It names source
    geometry nodes and binds them to the exact source/runtime bytes; it is not a
    geometry heuristic or a hypothetical collider certificate.
    Source hash memoization is process-local and keyed by full file stat identity;
    production selected-source verification must still freshly measure all bytes.
    """
    def __init__(self, cache_dir, evidence_index=None, *, max_triangles=1_000_000,
                 max_file_bytes=256*1024*1024, max_total_bytes=1024*1024*1024,
                 max_cache_entries=512, max_hash_entries=4096):
        if min(max_triangles, max_file_bytes, max_total_bytes, max_cache_entries, max_hash_entries) < 1:
            raise ValueError('Collision qualification budgets must be positive')
        self.cache_dir = Path(cache_dir)
        self.evidence_index = evidence_index or {}
        self.frame_mappings, self.frame_mappings_sha256 = self._load_frame_mappings()
        self.max_triangles, self.max_file_bytes = max_triangles, max_file_bytes
        self.max_total_bytes, self.max_cache_entries = max_total_bytes, max_cache_entries
        self.max_hash_entries = max_hash_entries
        self._hashes = OrderedDict()
        self._cache = OrderedDict()
        self._disk_entries = None
        self._implementation = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        self._versions = {}
        self._usd_reader_identity = None
        for name in ('trimesh', 'numpy', 'manifold3d'):
            try:
                self._versions[name] = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                self._versions[name] = 'unavailable'

    @staticmethod
    def _load_frame_mappings():
        import os
        path = os.environ.get('RHG_COLLISION_FRAME_MAPPINGS')
        if not path:
            return {}, None
        raw = Path(path).read_bytes()
        payload = json.loads(raw)
        if payload.get('schema') != 'rhg.asset_frame_collision_mapping.v1':
            raise ValueError('Unsupported collision frame mapping schema')
        mappings = payload.get('mappings')
        if not isinstance(mappings, dict):
            raise ValueError('Collision frame mappings must be an object')
        return mappings, hashlib.sha256(raw).hexdigest()

    def _digest(self, path, fresh):
        path = Path(path)
        stat = path.stat()
        key = (str(path.resolve()), stat.st_dev, stat.st_ino, stat.st_size,
               stat.st_mtime_ns, stat.st_ctime_ns)
        if not fresh and key in self._hashes:
            self._hashes.move_to_end(key)
            return self._hashes[key]
        result = _sha(path, self.max_file_bytes)
        after = path.stat()
        if (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns) != (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise _Reject('source_changed_during_qualification', 'invalid')
        self._hashes[key] = result
        while len(self._hashes) > self.max_hash_entries:
            self._hashes.popitem(last=False)
        return result

    def _identity(self, candidate, fresh):
        identity = {k: candidate[k] for k in ('asset_sha256', 'runtime_sha256', 'canonical_transform')}
        dependencies = candidate.get('source_dependency_sha256')
        if not isinstance(dependencies, dict) or not dependencies:
            raise _Reject('source_dependency_identity_missing')
        pins = dict(dependencies)
        for path, digest in ((candidate['canonical_path'], candidate['asset_sha256']),
                             (candidate['runtime_path'], candidate['runtime_sha256'])):
            if path in pins and pins[path] != digest:
                raise _Reject('conflicting_source_identity', 'invalid')
            pins[path] = digest
        total = 0
        for path, expected in sorted(pins.items()):
            actual, size = self._digest(path, fresh)
            total += size
            if total > self.max_total_bytes:
                raise _Reject('dependency_budget_exceeded')
            if actual != expected:
                raise _Reject('source_hash_mismatch', 'invalid')
        import numpy as np
        frame = np.asarray(identity['canonical_transform'], dtype=float)
        if (frame.size != 16 or not np.isfinite(frame).all()
                or abs(np.linalg.det(frame.reshape(4,4))) < 1e-15):
            raise _Reject('invalid_canonical_transform', 'invalid')
        return dict(identity, source_dependency_sha256=dependencies)

    def _evidence(self, candidate, identity):
        ref = (self.evidence_index.get(candidate.get('pool_candidate_key'))
               or self.evidence_index.get(candidate['asset_sha256'])
               or candidate.get('collision_qualification_evidence'))
        if ref is None:
            return None
        cert = _ref(ref, self.max_file_bytes)
        if cert.get('schema') != 'rhg.asset_collision_evidence.v1':
            raise _Reject('unsupported_collision_evidence_schema')
        if any(cert.get(k) != v for k, v in identity.items()):
            raise _Reject('collision_evidence_identity_mismatch', 'invalid')
        raise _Reject('native_collider_delivery_unverified')

    def _frame_mapping(self, candidate, identity):
        key = candidate.get('pool_candidate_key') or candidate.get('asset_sha256')
        mapping = self.frame_mappings.get(key) or self.frame_mappings.get(candidate.get('asset_id'))
        if mapping is None:
            return None
        if (mapping.get('asset_id') != candidate.get('asset_id')
                or mapping.get('asset_sha256') != identity['asset_sha256']
                or mapping.get('runtime_sha256') != identity['runtime_sha256']
                or mapping.get('runtime_path') != candidate.get('runtime_path')
                or not isinstance(mapping.get('frame_nodes'), list)
                or not mapping['frame_nodes']):
            raise _Reject('collision_frame_mapping_identity_mismatch', 'invalid')
        return mapping

    def _remember(self, key, result):
        self._cache[key] = result
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_cache_entries:
            self._cache.popitem(last=False)

    def _cached(self, key, cache_identity):
        try:
            result = self._cache.get(key)
            if result is None:
                result = json.loads((self.cache_dir / (key + '.json')).read_text())
            if (not isinstance(result, dict)
                    or result.get('schema') != SCHEMA or result.get('policy') != POLICY
                    or result.get('qualification_key') != key
                    or result.get('cache_identity') != cache_identity
                    or _fingerprint(cache_identity) != key
                    or result.get('identity') != cache_identity['identity']
                    or result.get('representation') != cache_identity['representation']
                    or type(result.get('eligible')) is not bool
                    or result.get('status') not in {'qualified', 'unknown', 'invalid'}
                    or result['eligible'] is not (result['status'] == 'qualified')
                    or not isinstance(result.get('reason'), str)
                    or result.get('frame_mapping') != cache_identity['frame_mapping']):
                return None
            mapping = cache_identity['frame_mapping']
            if mapping and result.get('frame_mapping_entry_sha256') != _fingerprint(mapping):
                return None
            if result['eligible']:
                measurement = result.get('measurement', {})
                volume = measurement.get('solid_union_volume_m3')
                triangles = measurement.get('triangle_count')
                if (type(volume) not in (int, float) or not math.isfinite(volume) or volume <= 0
                        or type(triangles) is not int or not 0 < triangles <= self.max_triangles):
                    return None
            self._remember(key, result)
            return result
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def _disk_inventory(self):
        if self._disk_entries is None:
            entries = []
            for path in self.cache_dir.glob('*.json'):
                try:
                    entries.append((path.stat().st_mtime_ns, path.name))
                except FileNotFoundError:
                    continue
            self._disk_entries = OrderedDict((name, None) for _, name in sorted(entries))
        return self._disk_entries

    def _save(self, key, result):
        self._remember(key, result)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        entries = self._disk_inventory()
        name = key + '.json'
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', dir=self.cache_dir, suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(result, stream, allow_nan=False)
            temporary.replace(self.cache_dir / name)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        entries[name] = None
        entries.move_to_end(name)
        while len(entries) > self.max_cache_entries:
            oldest, _ = entries.popitem(last=False)
            (self.cache_dir / oldest).unlink(missing_ok=True)

    def qualify(self, candidate, *, fresh_source_verification=False):
        """Fail closed on invalid/unknown; persist only byte-bound geometry verdicts."""
        base = dict(schema=SCHEMA, policy=POLICY, asset_id=candidate.get('asset_id'),
                    record_id=candidate.get('pool_candidate_key'), asset_sha256=candidate.get('asset_sha256'),
                    runtime_sha256=candidate.get('runtime_sha256'), qualification_key=None,
                    representation=None, cache_hit=False, next_action='next_asset',
                    scope='pre_layout_asset_solid_eligibility_only', physical_proof_complete=False,
                    asset_defect_established=False, placement_defect_established=False)
        try:
            if 'unavailable' in self._versions.values():
                raise _Reject('collision_backend_unavailable')
            identity = self._identity(candidate, fresh_source_verification)
            self._evidence(candidate, identity)
            frame_mapping = self._frame_mapping(candidate, identity)
            path = Path(candidate['runtime_path'])
            usd = path.suffix.lower() in {'.usd', '.usda', '.usdc'}
            usd_reader = None
            if usd:
                if self._usd_reader_identity is None:
                    blender = os.environ.get('RHG_COLLISION_BLENDER')
                    if not blender:
                        try:
                            import bpy
                            blender = bpy.app.binary_path
                        except ImportError:
                            raise _Reject('usd_mesh_reader_blender_unconfigured')
                    worker = Path(__file__).with_name('read_usd_collision_meshes.py')
                    self._usd_reader_identity = dict(blender=str(Path(blender).resolve()),
                        blender_sha256=self._digest(blender, fresh_source_verification)[0],
                        worker_sha256=hashlib.sha256(worker.read_bytes()).hexdigest())
                usd_reader = self._usd_reader_identity
            representation = 'source_frame_nodes' if frame_mapping else 'source_meshes'
            # Persist every producer input. Legacy verdicts without this envelope
            # are cache misses; migration requires fresh qualification, not rekeying.
            cache_identity = dict(schema=CACHE_KEY_SCHEMA, policy=POLICY,
                identity=identity, representation=representation,
                implementation=self._implementation, versions=self._versions,
                importer_identity={k: candidate.get(k) for k in ('probe_implementation_sha256',
                    'source_geometry_probe_key', 'source_geometry_variant')},
                budgets=dict(max_triangles=self.max_triangles, max_file_bytes=self.max_file_bytes,
                             max_total_bytes=self.max_total_bytes),
                frame_mapping=frame_mapping)
            if usd_reader:
                cache_identity['usd_reader'] = usd_reader
            key = _fingerprint(cache_identity)
            base.update(qualification_key=key, representation=representation, identity=identity,
                        cache_identity=cache_identity)
            if frame_mapping:
                base.update(frame_mapping=dict(frame_mapping),
                            frame_mapping_entry_sha256=_fingerprint(frame_mapping),
                            frame_mapping_sha256=self.frame_mappings_sha256)
            cached = self._cached(key, cache_identity)
            if cached is not None:
                return {**cached, **base, 'cache_hit': True,
                        'next_action': 'layout_then_bounded_reposition' if cached['eligible'] else 'next_asset'}
            nodes = frame_mapping['frame_nodes'] if frame_mapping else None
            if usd:
                meshes = self._read_usd(path, candidate['runtime_sha256'], nodes, usd_reader)
                if self._identity(candidate, True) != identity:
                    raise _Reject('source_changed_during_qualification', 'invalid')
            elif path.suffix.lower() == '.glb':
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != candidate['runtime_sha256']:
                    raise _Reject('source_changed_during_qualification', 'invalid')
                meshes = _glb_meshes(data, nodes)
            else:
                raise _Reject('unsupported_source_mesh_format')
            result = qualify_meshes(meshes, max_triangles=self.max_triangles)
            result.update(base)
            if result['eligible']:
                result['next_action'] = 'layout_then_bounded_reposition'
            self._save(key, result)
            return result
        except _Reject as exc:
            return dict(base, eligible=False, status=exc.status, reason=exc.reason)
        except (OSError, ValueError, TypeError, KeyError, ImportError, AttributeError, struct.error) as exc:
            return dict(base, eligible=False, status='unknown', reason='qualification_unavailable',
                        error_type=type(exc).__name__, detail=str(exc)[:500])

    def _read_usd(self, path, expected_sha, selected_nodes, reader):
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='usd_read_', dir=self.cache_dir) as temporary:
            work = Path(temporary)
            output = work / 'meshes.json'
            command = [reader['blender'], '--background', '--factory-startup', '--threads', '4',
                '--python-exit-code', '1', '--python',
                str(Path(__file__).with_name('read_usd_collision_meshes.py')), '--',
                '--input', str(path), '--output', str(output), '--max-triangles', str(self.max_triangles)]
            if selected_nodes is not None:
                nodes = work / 'nodes.json'
                nodes.write_text(json.dumps(selected_nodes))
                command.extend(['--selected-nodes', str(nodes)])
            try:
                result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, timeout=subprocess_timeout('RHG_USD_MESH_READ_TIMEOUT_S'), check=False)
            except subprocess.TimeoutExpired:
                raise _Reject('usd_source_mesh_read_timeout')
            if result.returncode or not output.is_file():
                raise _Reject('usd_source_mesh_read_failed:' + result.stdout[-700:])
            if output.stat().st_size > self.max_total_bytes:
                raise _Reject('usd_mesh_payload_budget_exceeded')
            payload = json.loads(output.read_text())
            if (payload.get('schema') != 'rhg.usd-source-mesh-read.v1'
                    or payload.get('source_sha256') != expected_sha
                    or payload.get('geometry_repair_applied') is not False):
                raise _Reject('usd_mesh_read_identity_mismatch', 'invalid')
            return payload['meshes']


def qualify_source_candidate(candidate, qualifier, *, fresh_source_verification=False):
    """Parent admission/backstop hook. Only the measured source representation passes."""
    result = qualifier.qualify(candidate, fresh_source_verification=fresh_source_verification)
    if result['eligible'] and (result['representation'] not in DELIVERED_REPRESENTATIONS
                               or result['status'] != 'qualified'):
        return dict(result, eligible=False, status='unknown',
                    reason='non_source_mesh_verdict_rejected', next_action='next_asset')
    return result


def select_collision_candidates(candidates, qualifier, *, max_checks=64):
    """Filter an already semantically eligible ordered domain without silent drain.

    The parent records this report before raising on either exhaustion status.
    Unchecked candidates never enter layout; a budget limit is not pool exhaustion.
    """
    if max_checks < 1:
        raise ValueError('max_checks must be positive')
    candidates = list(candidates)
    admitted, rejections = [], []
    checked = min(max_checks, len(candidates))
    for key, candidate in candidates[:checked]:
        verdict = qualify_source_candidate(candidate, qualifier)
        if verdict['eligible'] is True:
            admitted.append((key, dict(candidate, collision_qualification=verdict)))
        else:
            rejections.append(dict(record_id=key, asset_id=candidate.get('asset_id'),
                                   reason=verdict['reason'], collision_qualification=verdict))
    unchecked = len(candidates) - checked
    status = 'budget_exhausted' if unchecked else 'qualified' if admitted else 'domain_exhausted'
    return dict(schema='rhg.collision_candidate_domain.v1', status=status, admitted=admitted,
                rejections=rejections, checked_count=checked, total_count=len(candidates),
                unchecked_count=unchecked, max_checks=max_checks,
                eligible_count=len(admitted), complete=unchecked == 0)
