#!/usr/bin/env python3
"""Relay one complete packed native scene through the local machine over SSH.

Default is a dry run. No assets are downloaded locally, no textures are remapped,
and no GPU work is launched. Transfers refuse existing target scenes and receipts.
--verify-only --execute checks an existing staged scene without remote writes;
it requires a fresh receipt and does not claim a transfer in this invocation.
Example (run locally; replace scene/key/receipt paths):
  python3 -B real_test/stage_packed_scene.py --source-host source-host \
    --source-scene generated/fullhome_asset_v16_000 \
    --source-control-path source.sock \
    --target-host user@target-host --target-port 22222 --target-key key \
    --target-control-path target.sock \
    --target-root cases/scene01 \
    --receipt local/scene01.transfer.json --execute
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import remote_gpu_render as verifier
else:
    spec = importlib.util.spec_from_file_location('packed_scene_native_verifier',
        Path(__file__).resolve().with_name('remote_gpu_render.py'))
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)

TIMEOUT_S = 900.
MAX_METADATA_BYTES = 512 * 1024 * 1024
METADATA = ('composition_manifest.runtime.json', 'real_asset_import_audit.json',
            'saved_blend_verification.json')
digest = verifier.digest

# These stdlib-only probes require no staged helper or Blender on either host.
REMOTE_INSPECT = r'''
import hashlib,json,os,stat,sys
from pathlib import Path
metadata_limit=512*1024*1024
metadata_names=('composition_manifest.runtime.json','real_asset_import_audit.json','saved_blend_verification.json')
scene=Path(sys.argv[1])
if not scene.is_absolute() or not stat.S_ISDIR(scene.lstat().st_mode):
    raise ValueError('Scene must be a real absolute directory, not a symlink')
files,sizes,dirs={},{},[]
for current,directories,names in os.walk(scene,followlinks=False):
    directories.sort()
    for name in directories:
        path=Path(current)/name
        if not stat.S_ISDIR(path.lstat().st_mode):
            raise ValueError('Scene contains a symlink or non-directory: '+str(path))
        dirs.append(path.relative_to(scene).as_posix())
    for name in sorted(names):
        path=Path(current)/name
        first=path.lstat()
        if not stat.S_ISREG(first.st_mode):
            raise ValueError('Scene contains a symlink or nonregular file: '+str(path))
        relative=path.relative_to(scene).as_posix()
        if relative in metadata_names and first.st_size>metadata_limit:
            raise ValueError('Native metadata exceeds 512 MiB: '+relative+' size='+str(first.st_size))
        value=hashlib.sha256()
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb') as stream:
            opened=os.fstat(stream.fileno())
            if (first.st_dev,first.st_ino)!=(opened.st_dev,opened.st_ino):
                raise ValueError('Scene changed while opening: '+str(path))
            for block in iter(lambda:stream.read(1024*1024),b''):
                value.update(block)
            last=os.fstat(stream.fileno())
        final=path.lstat()
        identity=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        if identity(first)!=identity(last) or identity(first)!=identity(final):
            raise ValueError('Scene changed while hashing: '+str(path))
        relative=path.relative_to(scene).as_posix()
        files[relative]=value.hexdigest()
        sizes[relative]=first.st_size
metadata={}
for name in metadata_names:
    if name not in files or sizes[name]>metadata_limit:
        raise ValueError('Missing or oversized native metadata: '+name)
    with os.fdopen(os.open(scene/name,os.O_RDONLY|os.O_NOFOLLOW),'rb') as stream:
        raw=stream.read(sizes[name]+1)
    if len(raw)!=sizes[name] or hashlib.sha256(raw).hexdigest()!=files[name]:
        raise ValueError('Native metadata changed while reading: '+name)
    metadata[name]=raw.decode('utf-8')
print(json.dumps(dict(path=str(scene),files=files,sizes=sizes,directories=sorted(dirs),metadata=metadata),allow_nan=False))
'''

REMOTE_DESTINATION = r'''
import json,os,sys
from pathlib import Path
root=Path(sys.argv[1])
name=sys.argv[2]
if not root.is_absolute() or name in ('','.','..') or Path(name).name!=name:
    raise ValueError('Require absolute target root and a simple scene directory name')
for part in [root,*root.parents]:
    if part.is_symlink() or (part.exists() and not part.is_dir()):
        raise ValueError('Target root must contain only real directories: '+str(part))
scene=root/name
if os.path.lexists(scene):
    raise FileExistsError('Refusing existing target scene: '+str(scene))
print(json.dumps(dict(target_scene=str(scene),fresh=True)))
'''

REMOTE_EXTRACT = r'''
import json,os,shutil,sys,tarfile
from pathlib import Path,PurePosixPath
root=Path(sys.argv[1])
name=sys.argv[2]
if not root.is_absolute() or name in ('','.','..') or Path(name).name!=name:
    raise ValueError('Require absolute root and a simple scene directory name')
for part in [root,*root.parents]:
    if part.is_symlink() or (part.exists() and not part.is_dir()):
        raise ValueError('Target root must contain only real directories: '+str(part))
root.mkdir(parents=True,exist_ok=True)
scene=root/name
scene.mkdir(mode=0o700,exist_ok=False)
count,total=0,0
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as archive:
    for member in archive:
        path=PurePosixPath(member.name)
        if path.is_absolute() or '..' in path.parts or not (member.isdir() or member.isfile()):
            raise ValueError('Refusing unsafe or nonregular archive member: '+member.name)
        if path==PurePosixPath('.'):
            if not member.isdir():
                raise ValueError('Archive root must be a directory')
            continue
        destination=scene.joinpath(*path.parts)
        # This directory was created exclusively and only regular files and
        # directories can enter it. Exclusive file creation rejects duplicates.
        destination.parent.mkdir(parents=True,exist_ok=True)
        if member.isdir():
            destination.mkdir(exist_ok=True)
            continue
        stream=archive.extractfile(member)
        with stream, destination.open('xb') as output:
            shutil.copyfileobj(stream,output,1024*1024)
        if destination.stat().st_size!=member.size:
            raise ValueError('Incomplete archive member: '+member.name)
        os.chmod(destination,member.mode & 0o777)
        os.utime(destination,(member.mtime,member.mtime))
        count+=1
        total+=member.size
# Drain tar padding so the producer can finish without a spurious SIGPIPE.
while sys.stdin.buffer.read(1024*1024):
    pass
print(json.dumps(dict(target_scene=str(scene),file_count=count,bytes_written=total)))
'''


def absolute_remote(value, label):
    path = PurePosixPath(str(value))
    if not path.is_absolute() or '..' in path.parts or '\x00' in str(value):
        raise ValueError(label + ' must be an absolute path without parent traversal')
    return path


def ssh_command(host, remote_argv, *, port=None, key=None, control_path=None, known_hosts=None):
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.@:-]*', host):
        raise ValueError('Invalid SSH host or endpoint alias')
    command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
        '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=2',
        '-o', 'StrictHostKeyChecking=yes', '-o', 'ControlMaster=no', '-o', 'ControlPersist=no']
    if port is not None:
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('SSH port must be in 1..65535')
        command.extend(['-p', str(port)])
    if key is not None:
        command.extend(['-i', str(key), '-o', 'IdentitiesOnly=yes'])
    if control_path is not None:
        command.extend(['-S', str(control_path)])
    if known_hosts is not None:
        value = str(known_hosts)
        if any(char in value for char in ('\n', '\r', '\x00')):
            raise ValueError('Known-hosts path contains an invalid control character')
        value = value.replace('\\', '\\\\').replace('"', '\\"')
        command.extend(['-o', 'UserKnownHostsFile="' + value + '"'])
    # SSH passes the final argument through the remote login shell.
    return command + [host, ' '.join(shlex.quote(str(arg)) for arg in remote_argv)]


def endpoint_command(args, side, remote_argv):
    return ssh_command(getattr(args, side + '_host'), remote_argv,
        port=args.target_port if side == 'target' else None,
        key=args.target_key if side == 'target' else None,
        control_path=getattr(args, side + '_control_path'), known_hosts=args.known_hosts)


def verify_snapshot(snapshot):
    files = snapshot.get('files')
    if not isinstance(files, dict) or not files:
        raise ValueError('Remote inventory must contain regular file hashes')
    for name, sha in files.items():
        path = PurePosixPath(name)
        if (path.is_absolute() or '..' in path.parts or path == PurePosixPath('.')
                or not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha)):
            raise ValueError('Invalid remote inventory entry: ' + str(name))
    metadata = snapshot.get('metadata')
    if not isinstance(metadata, dict) or set(metadata) != set(METADATA):
        raise ValueError('Remote inventory requires all three native metadata files')
    # verify_source reads the complete bounded JSON files and the inventory's blend
    # hash; the actual blend remains remote and is hashed by REMOTE_INSPECT.
    with tempfile.TemporaryDirectory(prefix='packed-scene-metadata-') as temporary:
        scene = Path(temporary)
        for name in METADATA:
            raw = metadata[name]
            if not isinstance(raw, str):
                raise ValueError('Remote metadata must contain complete UTF-8 text: ' + name)
            encoded = raw.encode('utf-8')
            size = snapshot.get('sizes', {}).get(name)
            if type(size) is not int or size != len(encoded) or size > MAX_METADATA_BYTES:
                raise ValueError('Remote metadata size proof mismatch or exceeds 512 MiB: ' + name)
            if hashlib.sha256(encoded).hexdigest() != files.get(name):
                raise ValueError('Remote metadata does not match inventory: ' + name)
            (scene / name).write_bytes(encoded)
        verified = verifier.verify_source(scene, files)
    return dict(scene_id=verified['manifest']['scene_id'], blend_sha256=verified['blend_sha256'],
        manifest_sha256=verified['manifest_sha256'], **verified['packing'])


def require_identical(before, after, label):
    if (before['files'] != after['files']
            or before.get('directories') != after.get('directories')
            or before.get('sizes') != after.get('sizes')):
        raise ValueError(label + ' full scene inventory differs from source before transfer')


def save(path, receipt):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(receipt, indent=2, sort_keys=True, allow_nan=False) + '\n')
    temporary.replace(path)


def timeout_seconds(value):
    seconds = float(value)
    if isinstance(value, bool) or not math.isfinite(seconds) or not 0 < seconds <= 3600:
        raise ValueError('timeout-s must be finite, positive and at most 3600 seconds')
    return seconds


def remaining(deadline, timeout_s=TIMEOUT_S):
    budget = deadline - time.monotonic()
    if budget <= 0:
        raise TimeoutError('Packed scene staging exceeded its %g-second deadline' % timeout_s)
    return budget


def probe(command, name, receipt, receipt_path, deadline, timeout_s=TIMEOUT_S):
    log = receipt_path.with_name(receipt_path.name + '.' + name + '.stderr.log')
    entry = dict(name=name, command=command, stderr=str(log), passed=False)
    receipt['probes'].append(entry)
    save(receipt_path, receipt)
    try:
        with log.open('xb') as stderr:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=stderr, timeout=remaining(deadline, timeout_s), check=False)
        entry['exit_code'] = result.returncode
        if result.returncode:
            raise RuntimeError(name + ' SSH probe failed; inspect ' + str(log))
        value = json.loads(result.stdout)
        if not isinstance(value, dict):
            raise ValueError(name + ' probe must return a JSON object')
        entry['passed'] = True
        return value
    except (subprocess.TimeoutExpired, TimeoutError) as error:
        entry['timed_out'] = True
        raise TimeoutError('Packed scene staging exceeded its %g-second deadline during %s'
                           % (timeout_s, name)) from error
    finally:
        save(receipt_path, receipt)


def cleanup_connections(processes):
    cleanup = []
    for process in processes:
        record = dict(pid=process.pid, terminated=False, killed=False)
        try:
            if process.poll() is None:
                process.terminate()
                record['terminated'] = True
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                record['killed'] = True
                process.wait(timeout=1)
            record.update(exit_code=process.returncode, reaped=True)
        except (OSError, subprocess.TimeoutExpired) as error:
            record.update(reaped=False, error=str(error))
        cleanup.append(record)
    return cleanup


def stream_scene(source_command, target_command, receipt, receipt_path, deadline, timeout_s=TIMEOUT_S):
    source_log = receipt_path.with_name(receipt_path.name + '.source_tar.stderr.log')
    target_log = receipt_path.with_name(receipt_path.name + '.target_extract.stderr.log')
    target_stdout = receipt_path.with_name(receipt_path.name + '.target_extract.stdout.log')
    record = dict(source_command=source_command, target_command=target_command,
        source_stderr=str(source_log), target_stderr=str(target_log), target_stdout=str(target_stdout),
        passed=False, timed_out=False, cleanup=[])
    receipt['stream'] = record
    save(receipt_path, receipt)
    processes = []
    try:
        remaining(deadline, timeout_s)
        with source_log.open('xb') as source_stderr, target_log.open('xb') as target_stderr, target_stdout.open('xb') as target_output:
            source = subprocess.Popen(source_command, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=source_stderr)
            processes.append(source)
            try:
                target = subprocess.Popen(target_command, stdin=source.stdout,
                    stdout=target_output, stderr=target_stderr)
                processes.append(target)
            finally:
                # Only the target retains the reading end; its exit propagates
                # backpressure/SIGPIPE to this invocation's source connection.
                source.stdout.close()
            while True:
                states = [process.poll() for process in processes]
                if any(state is not None and state != 0 for state in states):
                    raise RuntimeError('Tar relay failed; independent SSH stderr retained')
                if all(state is not None for state in states):
                    break
                time.sleep(min(.05, remaining(deadline, timeout_s)))
            remaining(deadline, timeout_s)
            record.update(source_exit_code=source.returncode, target_exit_code=target.returncode, passed=True)
    except (subprocess.TimeoutExpired, TimeoutError):
        record['timed_out'] = True
        raise
    finally:
        record['cleanup'] = cleanup_connections(processes)
        if not all(row['reaped'] for row in record['cleanup']):
            record['passed'] = False
        save(receipt_path, receipt)
    if not record['passed']:
        raise RuntimeError('Owned SSH connection cleanup did not complete')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--source-host', default=os.environ.get('RHG_SOURCE_HOST', 'source-host'))
    parser.add_argument('--source-scene', required=True)
    parser.add_argument('--target-host', required=True)
    parser.add_argument('--target-port', type=int, default=22222)
    parser.add_argument('--target-key', type=Path, required=True)
    parser.add_argument('--target-root', required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--source-control-path')
    parser.add_argument('--target-control-path')
    parser.add_argument('--known-hosts', type=Path)
    parser.add_argument('--timeout-s', type=timeout_seconds, default=TIMEOUT_S,
                        help='Total deadline in seconds, finite and in (0, 3600]; default 900')
    parser.add_argument('--verify-only', action='store_true',
                        help='Verify existing staged scene without remote writes; requires --execute to run')
    parser.add_argument('--execute', action='store_true')
    return parser.parse_args(argv)


def run(args):
    timeout_s = timeout_seconds(args.timeout_s)
    verification_only = bool(args.verify_only)
    source = absolute_remote(args.source_scene, '--source-scene')
    root = absolute_remote(args.target_root, '--target-root')
    if not source.name:
        raise ValueError('Source scene cannot be the filesystem root')
    target = root / source.name
    source_probe = endpoint_command(args, 'source', ['python3', '-B', '-c', REMOTE_INSPECT, str(source)])
    target_probe = endpoint_command(args, 'target', ['python3', '-B', '-c', REMOTE_INSPECT, str(target)])
    destination_probe = endpoint_command(args, 'target', ['python3', '-B', '-c', REMOTE_DESTINATION, str(root), source.name])
    # GNU tar transmits hard-linked regular files as complete
    # regular files; symbolic links are rejected by inventory and extraction.
    source_tar = endpoint_command(args, 'source', ['tar', '--hard-dereference', '-C', str(source), '-cf', '-', '.'])
    target_extract = endpoint_command(args, 'target', ['python3', '-B', '-c', REMOTE_EXTRACT, str(root), source.name])
    receipt_path = args.receipt.expanduser().absolute()
    plan = dict(source_host=args.source_host, source_scene=str(source), target_host=args.target_host,
        target_scene=str(target), receipt=str(receipt_path), timeout_s=timeout_s,
        verification_only=verification_only, execute=bool(args.execute),
        bulk_local_asset_staging=False, texture_remapping=False, gpu_launch=False)
    if not verification_only:
        plan.update(source_tar=source_tar, target_extract=target_extract)
    if not args.execute:
        print(json.dumps(plan, indent=2), flush=True)
        return 0
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt = dict(schema=('rhg.packed-scene-ssh-verification.v1' if verification_only
                           else 'rhg.packed-scene-ssh-transfer.v1'), plan=plan, passed=False,
        verification_only=verification_only, transfer_performed=False,
        helper_sha256=digest(Path(__file__)),
        source_unchanged=False, target_matches_source=False, probes=[],
        physical_qualified=False, whole_task_acceptance=False,
        started_at_utc=datetime.now(timezone.utc).isoformat())
    # Exclusive reservation makes repeated/concurrent transfers fail locally.
    with receipt_path.open('x') as stream:
        json.dump(receipt, stream)
    started = time.monotonic()
    deadline = started + timeout_s
    before = None
    try:
        before = probe(source_probe, 'source_before', receipt, receipt_path, deadline, timeout_s)
        receipt['source_verification'] = verify_snapshot(before)
        receipt['source_before'] = {key: value for key, value in before.items() if key != 'metadata'}
        if not verification_only:
            destination = probe(destination_probe, 'destination', receipt, receipt_path, deadline, timeout_s)
            if destination.get('fresh') is not True or destination.get('target_scene') != str(target):
                raise ValueError('Target freshness probe does not bind this destination')
            stream_scene(source_tar, target_extract, receipt, receipt_path, deadline, timeout_s)
            receipt['transfer_performed'] = True
        after = probe(target_probe, 'target_after', receipt, receipt_path, deadline, timeout_s)
        receipt['target_after'] = {key: value for key, value in after.items() if key != 'metadata'}
        receipt['target_verification'] = verify_snapshot(after)
        require_identical(before, after, 'Target')
        if receipt['source_verification'] != receipt['target_verification']:
            raise ValueError('Target native packing/readback metadata changed')
        receipt['target_matches_source'] = True
    except Exception as error:
        receipt.update(error_type=type(error).__name__, error=str(error))
    finally:
        if before is not None:
            try:
                after = probe(source_probe, 'source_after', receipt, receipt_path, deadline, timeout_s)
                receipt['source_after'] = {key: value for key, value in after.items() if key != 'metadata'}
                require_identical(before, after, 'Source after transfer')
                if verify_snapshot(after) != receipt.get('source_verification'):
                    raise ValueError('Source native packing/readback metadata changed')
                receipt['source_unchanged'] = True
            except Exception as error:
                receipt.update(source_unchanged=False, source_after_error_type=type(error).__name__,
                               source_after_error=str(error))
        receipt['passed'] = (receipt['source_unchanged'] and receipt['target_matches_source']
                             and not receipt.get('error_type'))
        receipt['elapsed_s'] = round(time.monotonic() - started, 3)
        receipt['completed_at_utc'] = datetime.now(timezone.utc).isoformat()
        save(receipt_path, receipt)
    print(json.dumps(receipt, indent=2), flush=True)
    return 0 if receipt['passed'] else 1


def main(argv=None):
    return run(parse_args(argv))


if __name__ == '__main__':
    raise SystemExit(main())
