"""Prepare registered source assets into a durable, verified library cache."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare_gso_source_assets import ASSETS, read_record, sha256, validate_derivative
from prepare_usd_counter_component import SOURCE_ID, validate_provenance, attach_aperture_evidence

CODE = Path(__file__).resolve().parent
EXPECTED_IDS = {'gso:' + name for name in ASSETS} | {SOURCE_ID + ':cabinet_worktop_component'}
WRAPPER_SHA256 = '54cb9e726301972d2cbb45b2cb887abccda7503cd42c765c2f5d959b833c8bcd'


def write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    os.replace(temporary, path)


def validate_registered_file(path, registered):
    path = Path(path)
    if not isinstance(registered.get('size_bytes'), int) or not registered.get('md5'):
        raise ValueError('Registered source must declare size and MD5')
    if path.stat().st_size != registered['size_bytes']:
        raise ValueError('Registered source size mismatch: ' + str(path))
    digest = hashlib.md5()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != registered['md5']:
        raise ValueError('Registered source MD5 mismatch: ' + str(path))


def registered_local_paths(library_root, registered):
    relative = Path(registered['relative_path'])
    paths = [relative, library_root / relative]
    marker = '/assets/'
    if marker in str(relative):
        suffix = str(relative).split(marker, 1)[1]
        paths.append(library_root / 'models/robohousegen' / suffix)
    supplemental = library_root / 'registry/supplemental_files.jsonl'
    if supplemental.is_file():
        for line in supplemental.open():
            row = json.loads(line)
            if any(row.get(key) == str(relative) for key in ('source_path', 'source_locator', 'relative_path')):
                if row.get('library_path'):
                    paths.append(Path(row['library_path']))
    return paths


def ensure_archive(library_root, registered, target, timeout_s):
    library_root, target = Path(library_root), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        validate_registered_file(target, registered)
        return {'path': str(target), 'sha256': sha256(target), 'method': 'validated_cache',
                'registered_source_file': registered}
    local = next((path for path in registered_local_paths(library_root, registered) if path.is_file()), None)
    temporary = target.with_name(target.name + '.part')
    try:
        if local:
            validate_registered_file(local, registered)
            shutil.copyfile(local, temporary)
            method = 'registered_local_copy'
        else:
            url = registered.get('source_url')
            if not isinstance(url, str) or not url.startswith('https://'):
                raise ValueError('Missing registered HTTPS source URL')
            started = time.monotonic()
            with urllib.request.urlopen(url, timeout=timeout_s) as source, temporary.open('wb') as output:
                received = 0
                while True:
                    block = source.read(1024 * 1024)
                    if not block:
                        break
                    received += len(block)
                    if received > registered['size_bytes'] or time.monotonic() - started > timeout_s:
                        raise ValueError('Source download exceeds registered size or deadline')
                    output.write(block)
            method = 'registered_url_download'
        validate_registered_file(temporary, registered)
        os.replace(temporary, target)
        return {'path': str(target), 'sha256': sha256(target), 'method': method,
                'local_source_path': str(local) if local else None, 'registered_source_file': registered}
    finally:
        if temporary.exists():
            temporary.unlink()


def validate_candidates(candidates):
    ids = [candidate['asset_id'] for candidate in candidates]
    if len(ids) != 4 or set(ids) != EXPECTED_IDS:
        raise ValueError('Prepared inputs require exactly three GSO assets and the counter component')
    for candidate in candidates:
        for path_key, hash_key in (('canonical_path', 'asset_sha256'), ('runtime_path', 'runtime_sha256')):
            path = Path(candidate[path_key])
            if not path.is_file() or sha256(path) != candidate[hash_key]:
                raise ValueError('Prepared candidate hash mismatch: ' + candidate['asset_id'])
        if candidate.get('source_derivation_provenance'):
            validate_derivative(candidate['source_derivation_provenance'])
        elif candidate.get('source_component_provenance'):
            provenance = candidate['source_component_provenance']
            validate_provenance(provenance)
            if (provenance['wrapper_sha256'] != WRAPPER_SHA256
                    or not provenance.get('original_geometry_preserved')
                    or not provenance.get('original_material_bindings_preserved')
                    or provenance.get('source_aperture_measurement_evidence', {}).get('source_sha256') != WRAPPER_SHA256):
                raise ValueError('Counter component lacks pinned geometry, material or aperture evidence')
            evidence_path = Path(provenance['source_aperture_measurement_evidence_path'])
            if sha256(evidence_path) != provenance['source_aperture_measurement_evidence_sha256']:
                raise ValueError('Counter aperture evidence content changed')
        else:
            raise ValueError('Prepared candidate lacks original-source provenance')


def counter_source(library_root, record):
    manifest = json.loads((library_root / 'registry/manifest.json').read_text())
    catalog = library_root / 'registry/assets.jsonl'
    if sha256(catalog) != manifest['registry_sha256']['assets.jsonl']:
        raise ValueError('Library asset catalog hash mismatch')
    for line in catalog.open():
        row = json.loads(line)
        if row.get('asset_id') != SOURCE_ID:
            continue
        locator = Path(row['canonical_library_locator'])
        declared = Path(manifest['library_root'])
        path = library_root / locator.relative_to(declared)
        if not path.is_file():
            raise FileNotFoundError('Counter original source or NAS alias unavailable: ' + str(path))
        registered = next(file for file in record['files'] if file['relative_path'].endswith('.usd'))
        validate_registered_file(path, registered)
        return path.resolve()
    raise ValueError('Counter asset absent from library catalog')


def execute(command, log, timeout_s):
    started = time.monotonic()
    with Path(log).open('w') as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout_s)
    receipt = {'command': command, 'log_path': str(log), 'exit_code': result.returncode,
               'elapsed_s': time.monotonic() - started}
    if result.returncode:
        raise RuntimeError('Asset preparation failed; inspect ' + str(log))
    return receipt


def prepare(args):
    library = Path(args.library_root).resolve()
    cache = Path(args.cache_root).resolve() if args.cache_root else library / 'runtime_derivatives/stable_real_assets_v1'
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / '.preparation.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return prepare_locked(args, library, cache)


def prepare_locked(args, library, cache):
    started = time.monotonic()
    records = {asset_id: read_record(library, asset_id) for asset_id in
               sorted({'gso:' + name for name in ASSETS} | {SOURCE_ID})}
    registered_hash = hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()
    version = subprocess.run([args.blender, '--version'], check=True, capture_output=True,
                             text=True, timeout=30).stdout.splitlines()[0]
    aperture_evidence = Path(args.aperture_evidence).expanduser().resolve()
    code_hashes = {name: sha256(CODE / name) for name in
                   ('prepare_library_inputs.py', 'prepare_gso_source_assets.py', 'prepare_usd_counter_component.py',
                    'asset_import.py', 'usd_material_compat.py')}
    identity = {'schema': 'stable_library_preparation.v1', 'registered_records_sha256': registered_hash,
                'implementation_sha256': code_hashes, 'blender_version': version,
                'aperture_evidence_sha256': sha256(aperture_evidence),
                'library_root': str(library), 'cache_root': str(cache)}
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    manifest_path = cache / 'prepared_source_candidates.json'
    report_path = cache / 'library_preparation_report.json'
    archives = []
    for name in ASSETS:
        record = records['gso:' + name]
        registered = next(file for file in record['files'] if file['relative_path'].endswith('.zip'))
        archives.append(ensure_archive(library, registered, cache / 'archives' / (name + '.zip'), args.download_timeout_s))
    source = counter_source(library, records[SOURCE_ID])
    if manifest_path.exists():
        candidates = json.loads(manifest_path.read_text())
        validate_candidates(candidates)
        if report_path.is_file() and json.loads(report_path.read_text()).get('input_fingerprint') == fingerprint:
            if json.loads(report_path.read_text()).get('candidate_sha256') != sha256(manifest_path):
                raise ValueError('Prepared candidate manifest content changed')
            report = {'passed': True, 'cache_hit': True, 'input_fingerprint': fingerprint, 'input_identity': identity,
                      'candidate_path': str(manifest_path), 'candidate_sha256': sha256(manifest_path),
                      'asset_count': 4, 'archive_receipts': archives, 'command': sys.argv,
                      'elapsed_s': time.monotonic() - started, 'blender_commands': []}
            write_json(cache / 'library_preparation_reuse_report.json', report)
            return report
    receipts = []
    receipts.append(execute([args.blender, '--background', '--threads', '8', '--python',
                             str(CODE / 'prepare_gso_source_assets.py'), '--', '--library-root', str(library),
                             '--output-root', str(cache), '--no-preview'],
                            cache / 'prepare_gso.log', args.preparation_timeout_s))
    counter_dir = cache / 'counter_component'
    receipts.append(execute([args.blender, '--background', '--threads', '8', '--python',
                             str(CODE / 'prepare_usd_counter_component.py'), '--', '--source', str(source),
                             '--output-root', str(counter_dir), '--code-dir', str(CODE),
                             '--preview-module', str(CODE / 'prepare_gso_source_assets.py'), '--no-preview'],
                            cache / 'prepare_counter.log', args.preparation_timeout_s))
    attach_aperture_evidence(counter_dir, aperture_evidence)
    candidates = json.loads((cache / 'gso_source_candidates.json').read_text())
    candidates += json.loads((counter_dir / 'counter_component_candidates.json').read_text())
    validate_candidates(candidates)
    write_json(manifest_path, candidates)
    report = {'passed': True, 'cache_hit': False, 'input_fingerprint': fingerprint, 'input_identity': identity,
              'candidate_path': str(manifest_path), 'candidate_sha256': sha256(manifest_path),
              'asset_count': len(candidates), 'archive_receipts': archives, 'command': sys.argv,
              'elapsed_s': time.monotonic() - started, 'blender_commands': receipts,
              'source_previews': 'skipped', 'scene_generation_acceptance': 'not_evaluated'}
    write_json(report_path, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library-root', required=True)
    parser.add_argument('--cache-root')
    parser.add_argument('--blender', required=True)
    parser.add_argument('--download-timeout-s', type=float, default=120)
    parser.add_argument('--preparation-timeout-s', type=float, default=900)
    parser.add_argument('--aperture-evidence', default=os.environ.get(
        'RHG_WORKTOP_APERTURE_EVIDENCE',
        str(CODE / 'evidence/worktop_aperture_boundaries.json')))
    args = parser.parse_args()
    if args.download_timeout_s <= 0 or args.preparation_timeout_s <= 0:
        parser.error('Timeouts must be positive')
    print(json.dumps(prepare(args), indent=2))


if __name__ == '__main__':
    main()
