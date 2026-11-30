"""Read-only, inexpensive completeness gate for the installed generation package.

Call before preparation/execution. This gate checks code/configuration presence;
existing native source signatures, asset qualification and saved-scene checks
remain responsible for content and runtime acceptance.
"""
from __future__ import annotations
import rhg_paths

import hashlib
import json
import re
from pathlib import Path

_MANIFEST = Path(__file__).with_name('dependency_restore_manifest.json')


def validate_generation_dependencies(engine: Path) -> dict:
    """Return package evidence or report every absent required path at once.

    No native/Blender modules are imported and no case/cache directories are
    created. The inventory is relative to ENGINE so installation is relocatable.
    The explicit source audit verifies the package's recorded content hashes.
    """
    engine = Path(engine).resolve()
    manifest = json.loads(_MANIFEST.read_text(encoding='utf-8'))
    paths = manifest.get('required_paths')
    if (manifest.get('schema') != 'rhg.generation_dependencies.v1'
            or not isinstance(paths, list) or not paths
            or any(not isinstance(item, str) or not item
                   or Path(item).is_absolute() or '..' in Path(item).parts for item in paths)):
        raise ValueError('Invalid generation dependency manifest: ' + str(_MANIFEST))
    missing = [str(engine / relative) for relative in paths
               if not (engine / relative).is_file()]
    if missing:
        raise FileNotFoundError(
            'Generation package is incomplete before preparation/execution; '
            'restore required dependencies from the verified release:\n' + '\n'.join(missing))
    return {'schema': 'rhg.generation_dependency_preflight.v1', 'passed': True,
            'engine': str(engine), 'checked_count': len(paths),
            'required_paths': paths, 'scope': manifest['scope']}


def validate_restoration_provenance(root: Path, manifest: dict | None = None) -> dict:
    """Verify package hashes, or an explicitly supplied legacy provenance record.

    The shipped inventory is self-contained. Legacy callers may supply a separate
    baseline and exact patch receipts for a two-version provenance audit.
    """
    root = Path(root).resolve()
    if manifest is None:
        manifest = json.loads(_MANIFEST.read_text(encoding='utf-8'))
    if 'source_sha256' in manifest:
        recorded = manifest['source_sha256']
        if not isinstance(recorded, dict) or not recorded:
            raise ValueError('Invalid package source inventory')
        evidence = []
        for name, expected in sorted(recorded.items()):
            relative = Path(name)
            path = (root / relative).resolve()
            if relative.is_absolute() or '..' in relative.parts or not path.is_relative_to(root):
                raise ValueError('Package source path escapes declared root: ' + name)
            if not isinstance(expected, str) or re.fullmatch(r'[0-9a-f]{64}', expected) is None:
                raise ValueError('Invalid package source hash: ' + name)
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError('Package source content mismatch: ' + name)
            evidence.append({'path': name, 'current_sha256': expected})
        return {'schema': 'rhg.package_source_audit.v1', 'passed': True,
                'checked_count': len(evidence), 'files': evidence}
    manifest = rhg_paths.resolve(manifest)
    rows = manifest.get('restored_files')
    baseline = Path(manifest.get('baseline_root', ''))
    if (manifest.get('schema') != 'rhg.generation_dependencies.v1'
            or not baseline.is_absolute() or not isinstance(rows, list) or not rows):
        raise ValueError('Invalid restoration provenance manifest')
    baseline = baseline.resolve()
    seen = set()
    evidence = []

    def check_file(path, expected_hash, expected_size, label):
        if (not isinstance(expected_hash, str)
                or re.fullmatch(r'[0-9a-f]{64}', expected_hash) is None
                or type(expected_size) is not int or expected_size < 0):
            raise ValueError('Invalid ' + label + ' hash/size')
        if not path.is_file():
            raise FileNotFoundError(label + ' file is missing: ' + str(path))
        data = path.read_bytes()
        if len(data) != expected_size or hashlib.sha256(data).hexdigest() != expected_hash:
            raise ValueError(label + ' content mismatch: ' + str(path))

    updates_path = root / 'tools/release/source_updates.json'
    updates = {}
    if updates_path.is_file():
        receipt = json.loads(updates_path.read_text(encoding='utf-8'))
        patch = receipt.get('patch', {})
        relative_patch = Path(patch.get('path', ''))
        patch_path = (root / relative_patch).resolve()
        if (receipt.get('schema') != 'rhg.paths_029_restoration_updates.v1'
                or not isinstance(receipt.get('files'), dict)
                or not patch.get('path') or relative_patch.is_absolute()
                or not patch_path.is_relative_to(root)):
            raise ValueError('Invalid task 029 migration receipt')
        check_file(patch_path, patch.get('sha256'), patch.get('size_bytes'), 'migration patch')
        updates = receipt['files']

    for row in rows:
        relative = row.get('path')
        if (not isinstance(relative, str) or not relative
                or Path(relative).is_absolute() or '..' in Path(relative).parts
                or relative in seen):
            raise ValueError('Invalid or duplicate restoration path')
        seen.add(relative)
        current = (root / relative).resolve()
        origin = Path(row.get('origin_path', ''))
        if (not current.is_relative_to(root) or not origin.is_absolute()
                or not origin.resolve().is_relative_to(baseline)):
            raise ValueError('Restoration path escapes declared roots: ' + relative)
        check_file(origin, row.get('origin_sha256'), row.get('size_bytes'), 'origin')
        update_fields = ('current_sha256', 'current_size_bytes', 'superseding_patch')
        updated = any(key in row for key in update_fields)
        if updated:
            if not all(key in row for key in update_fields):
                raise ValueError('Incomplete approved update receipt: ' + relative)
            patch = row['superseding_patch']
            if (not isinstance(patch, dict)
                    or not isinstance(patch.get('path'), str)
                    or not Path(patch['path']).is_absolute()
                    or not isinstance(patch.get('reason'), str) or not patch['reason'].strip()):
                raise ValueError('Invalid approved update patch receipt: ' + relative)
            check_file(Path(patch['path']), patch.get('sha256'), patch.get('size_bytes'),
                       'superseding patch')
            current_hash, current_size = row['current_sha256'], row['current_size_bytes']
        else:
            current_hash, current_size = row['origin_sha256'], row['size_bytes']
        migration = updates.get(relative)
        if migration is not None:
            if (not isinstance(migration, dict)
                    or migration.get('before_sha256') != current_hash
                    or migration.get('before_size_bytes') != current_size):
                raise ValueError('Migration does not match restoration baseline: ' + relative)
            current_hash, current_size = migration.get('sha256'), migration.get('size_bytes')
            updated = True
        check_file(current, current_hash, current_size, 'current')
        evidence.append({'path': relative, 'origin_sha256': row['origin_sha256'],
                         'current_sha256': current_hash, 'approved_update': updated})
    return {'schema': 'rhg.restoration_provenance_audit.v1', 'passed': True,
            'checked_count': len(evidence), 'files': evidence}
