"""Portable, bounded native CPU navigation with independent raw verification."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

if __package__:
    from .verify_attempt import sha, verify
else:
    from verify_attempt import sha, verify


def checked_script(script):
    script = Path(script).resolve()
    if script.parent != Path(__file__).resolve().parent or script.name != 'run_navigation.py':
        raise ValueError('Only the packaged native navigation harness may execute')
    return script


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    for name in ('python', 'sdk-root', 'assets', 'out', 'task', 'collision-dir', 'rug-contact-contract'):
        result.add_argument('--' + name, required=True, type=Path)
    result.add_argument('--source-blend-sha256', required=True)
    result.add_argument('--timeout', type=float, default=480.)
    result.add_argument('--duration', type=float, default=180.)
    result.add_argument('--pythonpath', action='append', type=Path, default=[])
    return result


def runtime_environment(root, sdk_root, pythonpaths=()):
    env = os.environ.copy()
    paths = [Path(path).resolve() for path in pythonpaths]
    if any(not path.is_dir() or os.pathsep in str(path) for path in paths):
        raise ValueError('Explicit Python dependency paths must be existing directories without path separators')
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=False) if not root.exists() else None
    folders = dict(TMPDIR='tmp', XDG_CACHE_HOME='cache', XDG_CONFIG_HOME='config',
        XDG_DATA_HOME='data', CUDA_CACHE_PATH='cuda', TORCH_HOME='torch',
        TORCH_EXTENSIONS_DIR='torch-extensions', NUMBA_CACHE_DIR='numba', MPLCONFIGDIR='matplotlib')
    for key, folder in folders.items():
        path = root / folder
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    env.update(RHG_ISAAC_INVOCATION_ROOT=str(root), CUDA_VISIBLE_DEVICES='',
        PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', OMNI_KIT_ACCEPT_EULA='YES',
        ACCEPT_EULA='Y', PRIVACY_CONSENT='Y', OMP_NUM_THREADS='4', OPENBLAS_NUM_THREADS='1')
    # The selected interpreter owns SDK dependencies; only explicit supplemental paths are allowed.
    env.pop('PYTHONPATH', None)
    if paths:
        env['PYTHONPATH'] = os.pathsep.join(str(path) for path in paths)
    return env


def effective_status(child_code, result):
    return 0 if child_code == 0 and result.get('passed') is True else 2


def main(argv=None):
    args = parser().parse_args(argv)
    # A venv interpreter symlink must retain its path so Python finds pyvenv.cfg.
    args.python = Path(os.path.abspath(args.python))
    for name in ('sdk_root', 'assets', 'out', 'task', 'collision_dir', 'rug_contact_contract'):
        setattr(args, name, getattr(args, name).resolve())
    if (args.out.exists() or not math.isfinite(args.timeout) or args.timeout <= 0
            or not math.isfinite(args.duration) or args.duration <= 0):
        raise ValueError('Output must be new and timeout/duration finite and positive')
    if not re.fullmatch('[a-fA-F0-9]{64}', args.source_blend_sha256):
        raise ValueError('Source Blend SHA256 must be explicit')
    for path in (args.python, args.task, args.rug_contact_contract,
            args.collision_dir/'manifest.json', args.collision_dir/'house.usdc'):
        if not path.is_file():
            raise ValueError('Missing runtime input: ' + str(path))
    if not args.sdk_root.is_dir() or not args.assets.is_dir():
        raise ValueError('SDK and frozen assets directories must exist')
    manifest_path = args.collision_dir/'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    if (manifest['source_blend_sha256'] != args.source_blend_sha256
            or manifest['usd_sha256'] != sha(args.collision_dir/'house.usdc')):
        raise ValueError('Collision evidence is not bound to requested scene')
    bindings = {str(path): sha(path) for path in (
        args.task, args.rug_contact_contract, manifest_path, args.collision_dir/'house.usdc')}
    root = Path(__file__).resolve().parent
    args.out.parent.mkdir(parents=True, exist_ok=True)
    runtime = args.out.with_name(args.out.name + '_runtime')
    env = runtime_environment(runtime, args.sdk_root, args.pythonpath)
    # Independent rug verification also needs the explicitly supplied geometry dependencies.
    sys.path[:0] = [str(path.resolve()) for path in args.pythonpath]
    command = [str(args.python), str(root/'cpu_bootstrap.py'), str(checked_script(root/'run_navigation.py')),
        '--assets', str(args.assets), '--out', str(args.out), '--task', str(args.task),
        '--collision-dir', str(args.collision_dir), '--source-blend-sha256', args.source_blend_sha256,
        '--rug-contact-contract', str(args.rug_contact_contract), '--duration', str(args.duration),
        '--device', 'cpu', '--headless']
    started = time.monotonic()
    timed_out = False
    with args.out.with_name(args.out.name + '.log').open('x') as stream:
        child = subprocess.Popen(command, cwd=args.sdk_root, env=env, stdout=stream,
            stderr=subprocess.STDOUT, start_new_session=True)
        try:
            child_code = child.wait(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
            child_code = child.returncode
    try:
        if any(sha(Path(path)) != digest for path, digest in bindings.items()):
            raise ValueError('Input evidence changed during native execution')
        result = verify(args.out, args.task, expected_contract_sha=sha(args.rug_contact_contract))
        config = json.loads((args.out/'protocol.json').read_text())
        if (config['source_blend_sha256'] != args.source_blend_sha256
                or config['house_usd_sha256'] != manifest['usd_sha256']
                or config['collision_manifest_sha256'] != bindings[str(manifest_path)]):
            raise ValueError('Native output does not match requested geometry')
    except (ValueError, KeyError, TypeError, OSError, StopIteration, IndexError) as error:
        result = dict(passed=False, whole_task_acceptance=False, error=str(error))
    effective = 2 if timed_out else effective_status(child_code, result)
    receipt = dict(command=command, child_exit_code=child_code, effective_exit_code=effective,
        requested_contract_sha256=bindings[str(args.rug_contact_contract)], input_sha256=bindings,
        wall_elapsed_s=time.monotonic()-started, timed_out=timed_out,
        independent_verification=result, whole_task_acceptance=False)
    args.out.with_name(args.out.name+'_checked.json').write_text(
        json.dumps(receipt, indent=2, allow_nan=False)+'\n')
    print(json.dumps(receipt), flush=True)
    return effective


if __name__ == '__main__':
    sys.exit(main())
