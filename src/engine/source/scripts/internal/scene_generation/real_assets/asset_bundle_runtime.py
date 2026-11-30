"""Resolve a pinned deployment bundle without rewriting asset identities."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import stat

ROOT = Path(__file__).resolve().parents[4]
REGISTRATION = Path.home() / '.config/rhg/asset_bundle.json'


def host_settings():
    personal = Path(os.environ.get('RHG_BUNDLE_REGISTRATION', REGISTRATION))
    path = personal if personal.is_file() else Path('/etc/rhg/asset_bundle.json')
    return json.loads(path.read_text()) if path.is_file() else {}


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def release(root=ROOT):
    return json.loads((Path(root) / 'configs/asset_bundle.release.json').read_text())


def locate(root=ROOT):
    pinned = release(root)
    settings = host_settings()
    if settings and settings.get('bundle_id') != pinned['bundle_id']:
        raise ValueError('Installed asset bundle is a different release; run scripts/setup_asset_bundle.py')
    candidates = []
    explicit = os.environ.get('RHG_BUNDLE_MANIFEST')
    if explicit:
        candidates.append(Path(explicit))
    if settings.get('manifest'):
        candidates.append(Path(settings['manifest']))
    candidates.append(Path(pinned['manifest_path']))
    for path in candidates:
        if not path.is_file():
            continue
        if digest(path) != pinned['manifest_sha256']:
            raise ValueError('Asset bundle manifest differs from the code release: ' + str(path))
        manifest = json.loads(path.read_text())
        if manifest.get('schema') != 'rhg.asset_bundle.v1' or manifest.get('bundle_id') != pinned['bundle_id']:
            raise ValueError('Unsupported asset bundle manifest')
        return pinned, manifest, settings, path
    raise FileNotFoundError('Matching asset bundle is not installed. Run python3 scripts/setup_asset_bundle.py; '
                            'on a host without shared storage, use its --sync option with an authorized source.')


def adapt_configuration(supplied, defaults, root):
    if supplied.get('asset_bundle') != 'auto':
        return {**defaults, **supplied}
    pinned, manifest, settings, path = locate(root)
    state = Path(settings.get('state_root', Path.home() / '.local/state/rhg')) / pinned['bundle_id']
    resolved = dict(manifest['configuration'])
    if os.environ.get('RHG_JOINT_RUNTIME_PYTHON'):
        resolved['python']=os.environ['RHG_JOINT_RUNTIME_PYTHON']
    # Floorplans ship with the code release; older asset bundles retain their
    # frozen inputs for historical runs without overriding production defaults.
    resolved['rplan_seeds'] = defaults['rplan_seeds']
    resolved['attribute_release'] = defaults['attribute_release']
    resolved['candidate_selection_policy'] = defaults['candidate_selection_policy']
    if (supplied.get('generation_mode',defaults.get('generation_mode'))=='joint'
            and supplied.get('attribute_release',defaults.get('attribute_release'))=='auto'
            and 'prepared_asset_pool' not in supplied):
        from default_attribute_release import preparation_configuration
        resolved.update(preparation_configuration(root))
    local_blender = settings.get('runtime_paths', {}).get('blender')
    if local_blender:
        inventory = path.parent / manifest['files_manifest']
        if digest(inventory) != manifest['files_manifest_sha256']:
            raise ValueError('Bundle runtime inventory changed')
        expected = json.loads(inventory.read_text())['files'][manifest['configuration']['blender']]['sha256']
        if digest(local_blender) != expected:
            raise ValueError('Local Blender differs from the pinned bundle')
        resolved['blender'] = local_blender
    resolved.update(jobs_root=str(state / 'jobs'), cache_root=str(state / 'cache'),
                    usage_ledger=str(state / 'shared/committed_scene_usage.json'))
    return {**defaults, **resolved, **supplied}


def entry_options(argv, root=ROOT):
    args = list(argv)
    config = Path(root) / 'configs/stable_real_assets.example.json'
    for i, arg in enumerate(args):
        if arg == '--config' and i + 1 < len(args):
            config = Path(args[i + 1])
        elif arg.startswith('--config='):
            config = Path(arg.split('=', 1)[1])
    value = json.loads(config.read_text()) if config.is_file() else {}
    for i, arg in enumerate(args):
        if arg == '--asset-bundle' and i + 1 < len(args):
            value['asset_bundle'] = args[i + 1]
        elif arg.startswith('--asset-bundle='):
            value['asset_bundle'] = arg.split('=', 1)[1]
        for key in ('generation-mode','joint-request'):
            if arg=='--'+key and i+1<len(args):value[key.replace('-','_')]=args[i+1]
            elif arg.startswith('--'+key+'='):value[key.replace('-','_')]=arg.split('=',1)[1]
    return value


def requested(argv, root=ROOT):
    if any(arg in argv for arg in ('--manual-diagnostic', '--help', '-h')):
        return False
    value=entry_options(argv,root)
    return value.get('asset_bundle') == 'auto'


def enter_bundle(argv=None, script=None):
    """Re-enter with the bundled interpreter and private read-only path aliases."""
    argv = list(sys.argv[1:] if argv is None else argv)
    script = Path(script or sys.argv[0]).resolve()
    if not requested(argv):
        return
    if os.environ.get('RHG_BUNDLE_ACTIVE'):
        options = entry_options(argv)
        if (options.get('generation_mode', 'joint') == 'joint'
                and options.get('joint_request') and not options.get('python')
                and not os.environ.get('RHG_JOINT_RUNTIME_PYTHON')):
            from joint_runtime import ensure_joint_python
            pinned, manifest, settings, path = locate()
            state = Path(settings.get('state_root', Path.home() / '.local/state/rhg')) / pinned['bundle_id']
            python = ensure_joint_python(manifest['configuration']['python'], state)
            environment = dict(os.environ, RHG_JOINT_RUNTIME_PYTHON=python)
            os.execve(python, [python, str(script), *argv], environment)
        return
    pinned, manifest, settings, path = locate()
    state = Path(settings.get('state_root', Path.home() / '.local/state/rhg')) / pinned['bundle_id']
    state.mkdir(parents=True, exist_ok=True)
    temporary = state / 'tmp'
    temporary.mkdir(exist_ok=True)
    mounts = []
    alias_root = os.environ.get('RHG_ASSET_ALIAS_ROOT', '/assets')
    source_prefix = settings.get('asset_root', settings.get(
        'nas_root', os.environ.get('RHG_ASSET_ROOT', alias_root)))
    if os.path.realpath(source_prefix) != os.path.realpath(alias_root):
        mounts.append({'source': source_prefix, 'target': alias_root})
    for alias in manifest['aliases']:
        source = alias['source']
        if source.startswith(alias_root.rstrip('/') + '/'):
            source = str(Path(source_prefix) / source[len(alias_root.rstrip('/')) + 1:])
        mounts.append({'source': source, 'target': alias['target']})
    environment = dict(os.environ)
    environment.update(RHG_BUNDLE_ACTIVE=pinned['bundle_id'], RHG_BUNDLE_MANIFEST=pinned['manifest_path'],
                       PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1', TMPDIR=str(temporary))
    for key, name in [('XDG_CACHE_HOME', 'user'), ('CUDA_CACHE_PATH', 'cuda')]:
        cache = state / 'cache' / name
        cache.mkdir(parents=True, exist_ok=True)
        environment.setdefault(key, str(cache))
    options = entry_options(argv)
    python = options.get('python') or manifest['configuration']['python']
    command = [python, str(script), *argv]
    if (os.path.realpath(source_prefix) == os.path.realpath(alias_root)
            and not os.environ.get('RHG_BUNDLE_FORCE_NAMESPACE')
            and all(Path(alias['target']).is_dir() for alias in manifest['aliases'])):
        inventory_path = path.parent / manifest['files_manifest']
        if digest(inventory_path) != manifest['files_manifest_sha256']:
            raise ValueError('Bundle payload inventory changed')
        files = json.loads(inventory_path.read_text())['files']
        match = True
        for alias in manifest['aliases']:
            prefix = alias['source'] + '/'
            for name, record in files.items():
                if name.startswith(prefix):
                    target = Path(alias['target']) / name[len(prefix):]
                    if not target.is_file() or digest(target) != record['sha256']:
                        match = False
                        break
            if not match:
                break
        if match:
            os.execve(command[0], command, environment)
    request = {'uid': os.getuid(), 'gid': os.getgid(), 'groups': os.getgroups(),
               'mounts': mounts, 'command': command, 'environment': environment,
               'manifest_sha256': pinned['manifest_sha256']}
    # The environment may contain credentials. Keep it private and never put it in a receipt.
    # NAS mounts may remap ownership or expose a requested 0600 file as 0777.
    # Verify a local private file before writing the credential-bearing environment.
    fd=name=None
    for directory in (tempfile.gettempdir(),'/dev/shm'):
        candidate_fd=candidate_name=None
        try:
            candidate_fd,candidate_name=tempfile.mkstemp(prefix='.rhg-namespace-',suffix='.json',dir=directory)
            metadata=os.fstat(candidate_fd)
            if metadata.st_uid!=os.getuid() or stat.S_IMODE(metadata.st_mode)!=0o600:
                os.close(candidate_fd);Path(candidate_name).unlink()
                continue
            # Creating an empty file can succeed on a full filesystem. Finish
            # writing privately before selecting it, then try the next local
            # directory if allocation fails. Never print the environment.
            with os.fdopen(candidate_fd, 'w') as stream:
                json.dump(request, stream)
            fd,name=candidate_fd,candidate_name
            break
        except OSError:
            if candidate_fd is not None:
                try:os.close(candidate_fd)
                except OSError:pass
            if candidate_name:Path(candidate_name).unlink(missing_ok=True)
            continue
    if fd is None:raise PermissionError('No local private namespace request location is available')
    try:
        helper = ROOT / 'scripts/setup_asset_bundle.py'
        result = subprocess.run(['sudo', '-n', 'unshare', '--mount', '--propagation', 'private',
                                 sys.executable, str(helper), '--namespace-request', name])
    finally:
        Path(name).unlink(missing_ok=True)
    raise SystemExit(result.returncode)
