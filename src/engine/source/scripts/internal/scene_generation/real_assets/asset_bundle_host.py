"""Host-only runtime adaptation; sealed source assets are never modified."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from asset_bundle_runtime import digest

SYSTEM_PACKAGES = {'libxkbcommon.so.0': 'libxkbcommon0', 'libXfixes.so.3': 'libxfixes3'}


def file_inventory(manifest_path, manifest):
    path = Path(manifest_path).parent / manifest['files_manifest']
    if digest(path) != manifest['files_manifest_sha256']:
        raise ValueError('Runtime inventory digest mismatch')
    return json.loads(path.read_text())


def cache_blender(manifest_path, manifest, nas_root, cache_root):
    inventory = file_inventory(manifest_path, manifest)
    logical = Path(manifest['configuration']['blender']).parent
    prefix = str(logical) + '/'
    files = {name[len(prefix):]: record for name, record in inventory['files'].items() if name.startswith(prefix)}
    identity = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    cache_root = Path(cache_root)
    created = not cache_root.exists()
    cache_root.mkdir(parents=True, exist_ok=True)
    if created:
        cache_root.chmod(0o755)
    target = cache_root / identity
    with (cache_root / (identity + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        receipt = target / 'runtime_receipt.json'
        if receipt.is_file():
            saved = json.loads(receipt.read_text())
            if saved.get('component_sha256') == identity and all(
                    (target / name).is_file() and digest(target / name) == info['sha256'] for name, info in files.items()):
                return str(target / Path(manifest['configuration']['blender']).name), saved
            raise ValueError('Existing local Blender cache changed; preserve it and select a new runtime cache directory')
        stage = cache_root / (identity + '.partial')
        stage.mkdir(exist_ok=True)
        alias_root = os.environ.get('RHG_ASSET_ALIAS_ROOT', '/assets').rstrip('/')
        if not str(logical).startswith(alias_root + '/'):
            raise ValueError('Blender runtime path is outside the configured asset alias root')
        source = Path(nas_root) / str(logical)[len(alias_root) + 1:]
        fd, list_path = tempfile.mkstemp(prefix='.runtime-files-', dir=cache_root)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(b''.join(os.fsencode(name) + b'\0' for name in sorted(files)))
            subprocess.run(['rsync', '-rlt', '--partial', '--from0', '--files-from=' + list_path,
                            str(source) + '/', str(stage) + '/'], check=True)
        finally:
            Path(list_path).unlink(missing_ok=True)
        for name, info in files.items():
            path = stage / name
            if digest(path) != info['sha256']:
                raise ValueError('Local Blender copy differs: ' + name)
            path.chmod(0o755 if path.stat().st_mode & 0o111 else 0o644)
        aliases = {name: value for name, value in inventory['symlinks'].items() if name.startswith(prefix)}
        for name, value in aliases.items():
            original = Path(value) if Path(value).is_absolute() else Path(name).parent / value
            original = Path(os.path.normpath(original))
            if not original.is_relative_to(logical):
                raise ValueError('Blender alias leaves its runtime component')
            link = stage / name[len(prefix):]
            relative = os.path.relpath(stage / original.relative_to(logical), link.parent)
            if link.is_symlink():
                if os.readlink(link) != relative:
                    raise ValueError('Existing runtime alias differs: ' + str(link))
            elif link.exists():
                raise ValueError('Runtime file conflicts with an alias: ' + str(link))
            else:
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(relative)
        for name in aliases:
            if not (stage / name[len(prefix):]).exists():
                raise FileNotFoundError('Runtime alias is incomplete: ' + name)
        for folder, names, _ in os.walk(stage, followlinks=False):
            Path(folder).chmod(0o755)
        saved = {'component_sha256': identity, 'files': len(files), 'source': str(logical),
                 'source_manifest_sha256': manifest['files_manifest_sha256'], 'verified_at': time.time()}
        (stage / 'runtime_receipt.json').write_text(json.dumps(saved, indent=2))
        (stage / 'runtime_receipt.json').chmod(0o644)
        if target.exists():
            raise ValueError('Unsealed runtime cache already occupies the destination')
        stage.rename(target)
        return str(target / Path(manifest['configuration']['blender']).name), saved


def check_blender(binary, install_system_deps=False):
    result = subprocess.run(['ldd', str(binary)], capture_output=True, text=True, timeout=60)
    missing = [line.strip().split()[0] for line in result.stdout.splitlines() if 'not found' in line]
    packages = []
    if missing:
        unknown = set(missing) - set(SYSTEM_PACKAGES)
        if unknown or not install_system_deps:
            raise RuntimeError('Missing host libraries: ' + ', '.join(missing) +
                               '. Use --install-system-deps for supported missing packages.')
        packages = sorted({SYSTEM_PACKAGES[name] for name in missing})
        subprocess.run(['sudo', '-n', 'env', 'DEBIAN_FRONTEND=noninteractive', 'NEEDRESTART_MODE=l',
                        'apt-get', '-y', '--no-install-recommends', '--no-upgrade', 'install', *packages], check=True)
    version = subprocess.run([str(binary), '--version'], capture_output=True, text=True, timeout=30)
    if version.returncode:
        raise RuntimeError('Blender cannot start: ' + version.stderr.strip())
    return {'passed': True, 'version': version.stdout.splitlines()[0], 'installed_packages': packages}
