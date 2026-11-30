"""One controller's validated objects, with dependency-bound invalidation.

Public integration API (there is deliberately no global/default session):
    session = SelectionSession()
    session.attribute_reader(runtime, load_attribute_releases)
    session.prepared_catalog(runtime, prepared_catalog)
    session.bind(runtime, request, bind_loader)

The native loaders still validate receipts/hashes on a miss. A hit requires the
same loader/module identities, configuration, and full stat identities of the
validated inputs, including receipt SHA declarations, release members/patches,
and discovered candidate dependencies. No byte-verification claim is promoted.
Reader objects are shared; catalog/binding results are copied before return.
Only a single controller invocation may own an instance. Never serialize it in
runtime.json, use a module singleton, or share it between concurrent controllers.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import time


_MODULES = ('style_attribute_consumer', 'verified_attribute_index', 'source_attribute_consumer',
    'semantic_eligibility', 'functional_front_policy', 'joint_layout',
    'task_asset_selection', 'bind_fixed_layout', 'real_dimension_layout',
    'prepared_asset_pool', 'source_probe_contract', 'support_contact_cache',
    'prepare_task_runtime', 'task_candidate_policy', 'furnishing_asset_policy')
_OUTPUTS = {'attribute_index_cache_root', 'baseline_root', 'cache_root', 'out_root', 'jobs_root', 'usage_ledger',
    'cuda_kernel_cache_root', 'mdl_bake_cache', 'joint_request',
    'artifact_cache_root', 'generation_case_root'}


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
        allow_nan=False, default=lambda v: str(v) if isinstance(v, Path) else
        (_ for _ in ()).throw(TypeError('Non-JSON session input'))).encode()).hexdigest()


_FILE_FIELDS = {'path', 'uri', 'canonical_path', 'runtime_path', 'source_path',
    'source_uri', 'runtime_uri', 'file_path', 'authored_layer'}
_SDF_FIELDS = {'prim_path', 'target_prim', 'target_prim_path', 'property_path',
    'target_property', 'target_property_path', 'sdf_path', 'usd_prim_path'}
_USD_PRIM_TYPES = {'Mesh', 'Xform', 'Scope', 'Material', 'Shader', 'GeomSubset',
    'SkelRoot', 'Skeleton', 'Camera', 'PointInstancer'}


def _paths(value, *, field=None, semantic=False, filesystem=False):
    """Separate USD scene references from explicit filesystem dependencies.

    The containing JSON is still stat-bound. File fields and dependency-map keys
    take precedence over property-looking filenames; unknown I/O still disables
    reuse rather than suppressing native verification.
    """
    if isinstance(value, (str, Path)) and os.path.isabs(str(value)):
        if semantic:return
        if not filesystem and any(tag in Path(value).name for tag in ('.inputs:', '.outputs:', '.info:')):
            return
        yield str(value)
    elif isinstance(value, dict):
        prim = (isinstance(value.get('type'), str) and value['type'] in _USD_PRIM_TYPES and
                any(k in value for k in ('purpose','visibility','world_matrix_row_vector')))
        for k, v in value.items():
            yield from _paths(k, filesystem=field == 'source_dependency_sha256')
            if k in _OUTPUTS or field == 'cuda_kernel_cache' and k == 'path':continue
            scene_reference = (k in _SDF_FIELDS or
                k == 'attribute' and field == 'appearance_attributes' or
                k in {'path','parent'} and (prim or field == 'prim_parent_transforms'))
            yield from _paths(v, field=k, semantic=scene_reference,
                              filesystem=k in _FILE_FIELDS and not scene_reference)
    elif isinstance(value, (list, tuple)):
        for v in value:yield from _paths(v, field=field, semantic=semantic, filesystem=filesystem)


def _stamp(path):
    path = Path(path)
    try:
        stat = path.stat()
        # On POSIX Python 3.10+, Path.resolve() wraps realpath() and stats
        # the resolved result again. The stat above already validates this
        # leaf (including symlink loops); avoid that duplicate filesystem call.
        # Python 3.9 uses a faster readlink resolver without the extra stat.
        resolved = (os.path.realpath(path) if os.name == 'posix' and sys.version_info >= (3, 10)
                    else str(path.resolve()))
        return (resolved, stat.st_dev, stat.st_ino,
                stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except FileNotFoundError:
        return (str(path.absolute()), 'missing')


def _snapshot(paths):
    return tuple((p, _stamp(p)) for p in sorted(set(map(str, paths))))


def _dependencies_match(pins, snapshot):
    # Linux filesystems can report identical nanosecond stat fields for two
    # same-size writes in one clock tick. A stat hit alone is not byte identity.
    if _snapshot(pins) != snapshot:return False
    for path, expected in pins.items():
        digest = hashlib.sha256()
        with Path(path).open('rb') as stream:
            for block in iter(lambda:stream.read(4*1024*1024),b''):
                digest.update(block)
        if digest.hexdigest() != expected:return False
    return _snapshot(pins) == snapshot


def _native_paths(runtime):
    root = runtime.get('native_source_root')
    if not root and runtime.get('baseline_root'):
        for parent in Path(runtime['baseline_root']).parents:
            if (parent/'source/scripts').is_dir():root = str(parent/'source'); break
    if root and Path(root).is_dir():
        yield from (str(p) for p in Path(root).rglob('*.py'))
    for name in _MODULES:
        path = getattr(sys.modules.get(name), '__file__', None)
        if path:yield path


class SelectionInputChanged(ValueError):
    """The loader result is discarded; changed dependencies remain diagnosable."""
    def __init__(self, kind, before, after):
        old, new = dict(before), dict(after)
        self.kind = kind
        self.changes = [
            dict(path=path, before=old.get(path), after=new.get(path))
            for path in sorted(old.keys() | new.keys()) if old.get(path) != new.get(path)]
        super().__init__('session_input_changed_during_' + kind + ': ' +
                         json.dumps(self.changes, sort_keys=True))


class _UncacheableReaderInput(Exception):
    """Only the native loader can interpret this manifest shape."""


class SelectionSession:
    def __init__(self):
        self._entries = {}
        self._documents = {}
        self._collision = {}
        self.stats = {}

    def _document_paths(self, path, seen=None):
        """Follow small manifests, not the full records corpus or source files."""
        path = str(path); seen = set() if seen is None else seen
        if path in seen:return set()
        seen.add(path); result = {path}
        stamp = _stamp(path)
        if len(stamp) == 2 or Path(path).suffix.lower() != '.json' or stamp[3] > 4*1024*1024:
            return result
        saved = self._documents.get(path)
        if saved is None or saved[0] != stamp:
            try:value = json.loads(Path(path).read_text())
            except (ValueError, UnicodeError):return result  # Native loader owns validation.
            if _stamp(path) != stamp:raise ValueError('session_input_changed_during_manifest_read')
            saved = (stamp, set(_paths(value))); self._documents[path] = saved
        for dependency in saved[1]:result.update(self._document_paths(dependency, seen))
        return result

    def _inputs(self, runtime, kind):
        if kind == 'attribute_reader':
            config = {k:runtime[k] for k in ('attribute_release','native_source_root') if k in runtime}
            paths = self._reader_paths(runtime['attribute_release'])
        else:
            config = runtime
            paths = set()
            for key, value in runtime.items():
                if key not in _OUTPUTS:
                    paths.update(_paths(value, field=key, filesystem=key in _FILE_FIELDS))
            if runtime.get('attribute_release'):
                paths.update(self._reader_paths(runtime['attribute_release']))
            for key in ('prepared_asset_pool','supplemental_prepared_pool'):
                if runtime.get(key):paths.add(str(Path(runtime[key]).with_suffix('.receipt.json')))
        paths.update(_native_paths(runtime))
        return config, paths

    def _reader_paths(self, path, seen=None):
        try:
            return self._native_reader_paths(path, seen)
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise _UncacheableReaderInput() from exc

    def _native_reader_paths(self, path, seen=None):
        """Exactly the files read by load_attribute_releases/AttributeRelease.

        Delivery provenance is data, not a transitive input manifest. Patch and
        certificate JSONs are leaves, just as in the native consumers.
        """
        path = str(path); seen = set() if seen is None else seen
        if path in seen:return set()
        seen.add(path); paths = {path}; p = Path(path)
        if p.suffix == '.json':
            value = json.loads(p.read_text())
            if value.get('schema') in {'rhg.attribute_release_set.v1','rhg.attribute_release_catalog.v1'}:
                for item in value['releases']:
                    paths.update(self._reader_paths(item.get('delivery') or item['delivery_uri'], seen))
                paths.update(str(ref['path']) for ref in value.get('functional_patches', []))
                return paths
        delivery = p if p.name == 'delivery.json' else p.parent/'delivery.json'
        paths.add(str(delivery))
        value = json.loads(delivery.read_text())
        paths.add(str(value['artifacts']['records.jsonl']['uri']))
        return paths

    def _get(self, kind, runtime, loader, invoke, request=None):
        # Cache discovery is optional. Absolute USD property paths can resemble
        # filesystem dependencies, and inspecting them must not precede or replace
        # the native loader's decision. Keep native I/O failures observable and
        # never invoke a successful loader twice after post-load discovery fails.
        started = time.perf_counter()
        native_started = native_completed = False
        value = None

        def load_once():
            nonlocal native_started, native_completed, value
            native_started = True
            value = invoke()
            native_completed = True
            return value

        try:
            return self._get_cached(kind, runtime, loader, load_once, request)
        except SelectionInputChanged as error:
            # Catalog loading is read-only and validates pool receipts on every
            # native call. Retry it once from a fresh dependency snapshot. A
            # repeatedly changing input, or a native integrity error, still fails.
            if kind != 'prepared_catalog' or not native_completed:
                raise
            self._entries.clear()
            self._documents.clear()
            stat = self.stats[kind]
            stat['input_change_retries'] = stat.get('input_change_retries', 0) + 1
            stat['last_input_changes'] = error.changes
            return self._get_cached(kind, runtime, loader, invoke, request)
        except (OSError, _UncacheableReaderInput):
            self._entries.pop(kind, None)
            if native_started and not native_completed:
                raise  # This is the native loader's error, not a cache probe.
        if not native_completed:
            load_once()  # Outside the handler: propagate native verification errors.
        stat = self.stats[kind]
        stat['loads'] += 1
        stat['uncached'] = stat.get('uncached', 0) + 1
        stat['elapsed_s'] += time.perf_counter()-started
        return value if kind == 'attribute_reader' else copy.deepcopy(value)

    def _get_cached(self, kind, runtime, loader, invoke, request=None):
        started = time.perf_counter()
        stat = self.stats.setdefault(kind, dict(loads=0, hits=0, elapsed_s=0.))
        config, paths = self._inputs(runtime, kind)
        modules = tuple(sys.modules.get(name) for name in _MODULES)
        key = (_fingerprint([config, request, dict(os.environ)]), id(loader), tuple(map(id, modules)))
        old = self._entries.get(kind)
        if old and old['key'][:2] == key[:2] and old['modules'] != modules:
            # Initial imports from the already stat-bound native source tree do
            # not change parsed release data. Existing module replacement always
            # invalidates, including fixtures that reuse the same __file__.
            covered = {str(Path(p).resolve()):stamp for p,stamp in old['snapshot']}
            lazy_only = True
            for previous, current in zip(old['modules'], modules):
                if previous is current:continue
                path = getattr(current, '__file__', None)
                if (previous is not None or not path or
                        covered.get(str(Path(path).resolve())) != _stamp(path)):
                    lazy_only = False; break
            if lazy_only:
                old['key'] = key; old['modules'] = modules
        before = None
        if old and old['key'] == key:
            paths.update(old['dependencies'])
            before = _snapshot(paths)
            if before == old['snapshot']:
                stat['hits'] += 1; stat['elapsed_s'] += time.perf_counter()-started
                return old['value'] if kind == 'attribute_reader' else copy.deepcopy(old['value'])
        # A failed hit check already took the before-load snapshot. No loader
        # or dependency discovery runs between that check and this boundary.
        if before is None:before = _snapshot(paths)
        value = invoke()
        after = _snapshot(paths)
        if after != before:raise SelectionInputChanged(kind, before, after)
        if kind == 'prepared_catalog':paths.update(_paths(value))
        # Reuse of reader-internal certificate parsing must also notice current
        # certificate files. Metadata/image evidence remains unverified, not cached
        # as a positive qualification; native consume still runs per entity.
        if kind == 'attribute_reader':
            members = getattr(value, 'releases', None) or getattr(value, 'readers', None) or [value]
            if isinstance(members, dict):members = members.values()
            for member in members:
                rows = getattr(member, 'rows', {})
                projected = getattr(rows, 'iter_front_certificate_evidence', None)
                if callable(projected):
                    for evidence in projected():
                        paths.update(_paths(evidence))
                else:
                    for row in rows.values():
                        front = (row.get('attributes', {}).get('functional_front', {}).get('value') or {})
                        if isinstance(front, dict) and front.get('certificate'):
                            paths.update(_paths(row.get('evidence_registry', {}).get(front['certificate'], {})))
        # Binding may have used the already validated catalog. Include its source
        # dependency closure so a changed source cannot retain an old domain.
        if kind == 'bind' and self._entries.get('prepared_catalog'):
            paths.update(self._entries['prepared_catalog']['dependencies'])
        # Native loaders can import helpers on their first call. Record the
        # resulting module identities rather than causing a redundant cold load.
        modules = tuple(sys.modules.get(name) for name in _MODULES)
        key = (key[0], id(loader), tuple(map(id, modules)))
        paths.update(_native_paths(runtime)); snapshot = _snapshot(paths)
        self._entries[kind] = dict(key=key, loader=loader, modules=modules,
            dependencies=paths, snapshot=snapshot,
            value=value if kind == 'attribute_reader' else copy.deepcopy(value))
        stat['loads'] += 1; stat['elapsed_s'] += time.perf_counter()-started
        return value if kind == 'attribute_reader' else copy.deepcopy(value)

    def attribute_reader(self, runtime, loader):
        return self._get('attribute_reader', runtime, loader, lambda:loader(runtime['attribute_release']))

    def prepared_catalog(self, runtime, loader):
        return self._get('prepared_catalog', runtime, loader, lambda:loader(runtime))

    def bind(self, runtime, request, loader):
        return self._get('bind', runtime, loader, lambda:loader(runtime, copy.deepcopy(request)), request)

    def collision_context(self, runtime):
        try:
            return self._collision_context(runtime)
        except OSError:
            # No reusable context; the bridge must still run native verification.
            return None

    def _collision_context(self, runtime):
        config = {k:v for k,v in runtime.items() if k not in _OUTPUTS | {
            'prepared_asset_pool','supplemental_prepared_pool','attribute_release'}}
        paths = set(_native_paths(runtime))
        paths.update((__file__, str(Path(__file__).with_name('native_collision_filter.py'))))
        for key, value in config.items():
            if key not in {'prepared_asset_pool','supplemental_prepared_pool','attribute_release'}:
                paths.update(_paths(value, field=key, filesystem=key in _FILE_FIELDS))
        mapping = os.environ.get('RHG_COLLISION_FRAME_MAPPINGS')
        if mapping:paths.add(mapping)
        return _fingerprint([config, dict(os.environ), _snapshot(paths)])

    def collision_key(self, context, candidate):
        """None means no reusable proof is possible (unknown/missing/I/O input)."""
        if context is None:return None
        try:
            paths = set(_paths(candidate))
            for key in ('canonical_path','runtime_path'):
                if not candidate.get(key):return None
                paths.add(candidate[key])
            snapshot = _snapshot(paths)
            if any(len(stamp) == 2 for _, stamp in snapshot):return None
            return _fingerprint([context, candidate, snapshot])
        except (OSError, ValueError, TypeError):return None

    def collision_get(self, key):
        entry = self._collision.get(key) if key is not None else None
        if entry is None:return None
        value, dependencies, pins = entry
        try:
            if _dependencies_match(pins,dependencies):
                return copy.deepcopy(value)
        except (OSError, ValueError, TypeError):
            pass
        self._collision.pop(key,None)
        return None

    def collision_put(self, key, verdict):
        if (key is not None and verdict.get('eligible') is True and
                verdict.get('status') == 'qualified' and
                verdict.get('representation') in {'source_meshes','source_frame_nodes'}):
            self._collision.pop(key,None)
            try:
                pins = {}
                for identity in (verdict.get('identity') or {},
                                 (verdict.get('cache_identity') or {}).get('identity') or {}):
                    declared = identity.get('source_dependency_sha256', {})
                    if not isinstance(declared,dict):return False
                    for path, expected in declared.items():
                        if (not isinstance(path,str) or not os.path.isabs(path) or
                                path in pins and pins[path] != expected):return False
                        pins[path] = expected
                snapshot = _snapshot(pins)
                if any(len(stamp)==2 for _,stamp in snapshot):return False
                # Some native dependencies are discovered by the producer and
                # absent from the candidate. Bind their current stat to the SHA
                # actually qualified, closing the worker-result -> cache-put gap.
                if not _dependencies_match(pins,snapshot):return False
                self._collision[key] = (copy.deepcopy(verdict), snapshot, pins)
                return True
            except (OSError, ValueError, TypeError, AttributeError):
                return False
        return False
