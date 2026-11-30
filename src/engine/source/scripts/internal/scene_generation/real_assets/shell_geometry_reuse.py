"""Reuse a frozen-shell geometry readback across layout-recovery attempts of one case.

Every layout-recovery attempt projects a new furniture request onto the same frozen
shell and then launches Blender to run ``probe_shell_geometry.py``. The probe reads
only the source ``.blend`` (walls, floors, doors, windows) plus ``scene_id`` and
``floor_plan`` from the manifest, so its geometry fields are identical across
attempts; only ``source_blend`` (path) and ``source_manifest_sha256`` change.

This module stores a fresh readback under a key derived from exactly those inputs
and, on a later attempt with the same key, writes the readback the probe would
have written (same JSON payload and formatting, with the two per-attempt fields
refreshed for the current baseline) instead of starting Blender. A sidecar
``<out>.reuse.json`` records that the file was reused and from where.

The cache directory is ``<config['cache_root']>/shell_geometry_reuse``. Entries are
carried between attempts of one generation case by the native runtime adapter
(``run_server_house.seed_shell_geometry_reuse``), mirroring
``same_case_material_cache``.
"""
from __future__ import annotations

import json

from pathlib import Path

from stage_checkpoint import HashMemo, atomic_json, fingerprint

SCHEMA = 'rhg.shell_geometry_reuse.v1'
REUSE_DIR_NAME = 'shell_geometry_reuse'
# Fields of probe_shell_geometry.py output that depend on the attempt, not the shell.
PER_ATTEMPT_FIELDS = ('source_blend', 'source_manifest_sha256')


def reuse_key(baseline: Path, memo: HashMemo, *, code_identity, policies: dict, blender: dict) -> str:
    """Return the reuse key for reading back ``baseline``'s frozen shell.

    The key is ``fingerprint`` over: the sha256 of ``<baseline>/<scene_id>.blend``,
    ``scene_id``, ``fingerprint(manifest['floor_plan'])``, ``code_identity`` (the
    probe code hashes already used as the stage input), ``policies`` (door design
    and door leaf fallback policy) and ``blender`` (binary and version). Furniture
    entities in the manifest must not influence the key.
    """
    manifest = json.loads((baseline / 'composition_manifest.runtime.json').read_text())
    return fingerprint(dict(
        source_blend_sha256=memo.digest(baseline / (manifest['scene_id'] + '.blend')),
        scene_id=manifest['scene_id'], floor_plan_sha256=fingerprint(manifest['floor_plan']),
        code_identity=code_identity, policies=policies, blender=blender))


def store(cache_dir: Path, key: str, shell_geometry: Path) -> Path:
    """Record a freshly probed readback for ``key``; return the entry path.

    The entry ``<cache_dir>/<key>.json`` holds ``{'schema': SCHEMA, 'key': key,
    'source_readback': str(shell_geometry), 'payload': <readback JSON>}`` and is
    written atomically. An existing entry whose payload equals the new one once
    ``PER_ATTEMPT_FIELDS`` are ignored is left as is; any other existing payload
    raises ``ValueError`` (the shell readback was not reproducible).
    """
    entry = cache_dir / (key + '.json')
    payload = json.loads(shell_geometry.read_text())
    if entry.exists():
        try:
            previous = json.loads(entry.read_text())['payload']
            def invariant(value):
                return {k: v for k, v in value.items() if k not in PER_ATTEMPT_FIELDS}
            equal = invariant(previous) == invariant(payload)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise ValueError('Shell readback not reproducible: invalid entry ' + str(entry)) from error
        if not equal:
            raise ValueError('Shell readback not reproducible: conflicting payload for ' + str(entry))
        return entry
    atomic_json(entry, dict(schema=SCHEMA, key=key, source_readback=str(shell_geometry), payload=payload))
    return entry


def materialize(cache_dir: Path, key: str, baseline: Path, memo: HashMemo, out: Path):
    """Write the readback for ``baseline`` from a cached entry; return a receipt or None.

    Returns None (and writes nothing) when the entry is missing, unreadable, has
    another schema or key, or does not match the current baseline: its payload
    ``source_blend_sha256`` must equal the current blend digest and its
    ``floor_plan_sha256`` must equal ``fingerprint(manifest['floor_plan'])``.

    On a hit, ``out`` is written with ``atomic_json`` from the cached payload with
    ``source_blend`` set to the current ``str(<baseline>/<scene_id>.blend)`` and
    ``source_manifest_sha256`` set to ``memo.digest(<baseline>/composition_manifest.runtime.json)``,
    keeping key order, so the bytes equal a fresh probe run on this baseline. The
    sidecar ``out.with_name(out.name + '.reuse.json')`` and the return value are
    ``{'schema': SCHEMA, 'key': key, 'entry': str(entry), 'source_readback': ...,
    'reused': True}``.
    """
    entry = cache_dir / (key + '.json')
    try:
        cached = json.loads(entry.read_text())
        if cached['schema'] != SCHEMA or cached['key'] != key:
            return None
        payload = cached['payload'].copy()
        manifest_path = baseline / 'composition_manifest.runtime.json'
        manifest = json.loads(manifest_path.read_text())
        blend = baseline / (manifest['scene_id'] + '.blend')
        if (payload['source_blend_sha256'] != memo.digest(blend)
                or payload['floor_plan_sha256'] != fingerprint(manifest['floor_plan'])):
            return None
        payload['source_blend'] = str(blend)
        payload['source_manifest_sha256'] = memo.digest(manifest_path)
        receipt = dict(schema=SCHEMA, key=key, entry=str(entry),
                       source_readback=cached['source_readback'], reused=True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    atomic_json(out, payload)
    atomic_json(out.with_name(out.name + '.reuse.json'), receipt)
    return receipt
