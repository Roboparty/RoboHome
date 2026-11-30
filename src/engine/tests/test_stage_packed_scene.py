"""Packed-scene transfer contracts; no SSH or server commands are launched."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engine.real_test import stage_packed_scene as transfer


class PackedSceneTransferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.scene = self.root / "fresh scene ' $(touch bad)"
        self.scene.mkdir()
        (self.scene / 'house.blend').write_bytes(b'fixture packed blend')
        self.write('composition_manifest.runtime.json', dict(scene_id='house', entities=[dict(entity_id='chair')]))
        audit = dict(scene_id='house', passed=True, packed_image_count=1,
            packed_image_resources=[dict(image_name='fabric', packed_sha256='a' * 64, packed_bytes=123)])
        self.write('real_asset_import_audit.json', audit)
        self.write('saved_blend_verification.json', dict(scene_id='house', passed=True,
            failures=[], entity_count=1, blend_sha256=transfer.digest(self.scene / 'house.blend'),
            import_audit_sha256=transfer.digest(self.scene / 'real_asset_import_audit.json'),
            active_resources=[dict(image_name='fabric', packed=True, packed_sha256='a' * 64, size=[32, 32])]))
        self.args = transfer.parse_args(['--source-host', 'source-host', '--source-scene', str(self.scene),
            '--target-host', 'user@target-host', '--target-port', '22222',
            '--target-key', str(self.root / "key ' $file"), '--target-root', '/dev/shm/closedloop/cases/seed01',
            '--receipt', str(self.root / 'receipt.json')])

    def write(self, name, value):
        path = self.scene / name
        path.write_text(json.dumps(value))

    def inspect_local(self):
        value = subprocess.run([sys.executable, '-B', '-c', transfer.REMOTE_INSPECT, str(self.scene)],
                               capture_output=True, text=True, timeout=10, check=True)
        return json.loads(value.stdout)

    def test_ssh_argv_quotes_remote_paths_and_uses_bounded_connection_options(self):
        remote = ['tar', '-C', str(self.scene), '-cf', '-', '.']
        command = transfer.ssh_command('source-host', remote,
            control_path=_fixture_path('tmp/source socket'), known_hosts=self.root / 'known hosts')
        self.assertEqual(shlex.split(command[-1]), remote)
        self.assertEqual(command[-2], 'source-host')
        self.assertEqual(command[command.index('-S') + 1], _fixture_path('tmp/source socket'))
        self.assertIn('UserKnownHostsFile="' + str(self.root / 'known hosts') + '"', command)
        for option in ('ConnectTimeout=8', 'ServerAliveInterval=10', 'ServerAliveCountMax=2',
                       'BatchMode=yes', 'ControlMaster=no', 'StrictHostKeyChecking=yes'):
            self.assertIn(option, command)
        target = transfer.ssh_command(self.args.target_host, ['true'],
            port=22222, key=self.args.target_key, control_path=_fixture_path('tmp/target.sock'))
        self.assertEqual(target[target.index('-p') + 1], '22222')
        self.assertEqual(target[target.index('-i') + 1], str(self.args.target_key))

    def test_source_metadata_verification_requires_blend_audit_and_packed_readback(self):
        snapshot = self.inspect_local()
        verified = transfer.verify_snapshot(snapshot)
        self.assertEqual(verified['scene_id'], 'house')
        self.assertEqual(verified['packed_image_count'], 1)
        self.assertEqual(verified['blend_sha256'], transfer.digest(self.scene / 'house.blend'))
        for mutate in (
            lambda v: v.update(blend_sha256='b' * 64),
            lambda v: v.update(import_audit_sha256='b' * 64),
            lambda v: v['active_resources'][0].update(packed_sha256='b' * 64),
            lambda v: v.update(passed=False),
        ):
            with self.subTest(mutate=mutate):
                changed = copy.deepcopy(snapshot)
                value = json.loads(changed['metadata']['saved_blend_verification.json'])
                mutate(value)
                raw = json.dumps(value)
                changed['metadata']['saved_blend_verification.json'] = raw
                changed['files']['saved_blend_verification.json'] = hashlib.sha256(raw.encode()).hexdigest()
                with self.assertRaises(ValueError):
                    transfer.verify_snapshot(changed)

    def test_remote_inventory_rejects_symlink_and_special_file(self):
        (self.scene / 'link').symlink_to(self.scene / 'house.blend')
        with self.assertRaises(subprocess.CalledProcessError):
            self.inspect_local()
        (self.scene / 'link').unlink()
        import os
        os.mkfifo(self.scene / 'fifo')
        with self.assertRaises(subprocess.CalledProcessError):
            self.inspect_local()

    def test_native_manifest_over_32_mib_is_preserved_completely(self):
        name = 'composition_manifest.runtime.json'
        manifest = json.loads((self.scene / name).read_text())
        manifest['native_payload'] = 'x' * (33 * 1024 * 1024)
        self.write(name, manifest)
        snapshot = self.inspect_local()
        raw = (self.scene / name).read_bytes()
        self.assertEqual(snapshot['sizes'][name], len(raw))
        self.assertEqual(snapshot['metadata'][name].encode(), raw)
        self.assertEqual(snapshot['files'][name], hashlib.sha256(raw).hexdigest())
        self.assertEqual(transfer.verify_snapshot(snapshot)['scene_id'], 'house')

    def test_metadata_above_512_mib_is_rejected_before_reading(self):
        path = self.scene / 'composition_manifest.runtime.json'
        with path.open('r+b') as stream:
            stream.truncate(512 * 1024 * 1024 + 1)
        result = subprocess.run([sys.executable, '-B', '-c', transfer.REMOTE_INSPECT,
            str(self.scene)], capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('512 MiB', result.stderr)

    def test_metadata_size_proof_must_match_full_bytes(self):
        snapshot = self.inspect_local()
        snapshot['sizes']['composition_manifest.runtime.json'] += 1
        with self.assertRaisesRegex(ValueError, 'size'):
            transfer.verify_snapshot(snapshot)

    def test_inventory_detects_added_deleted_and_tampered_files(self):
        before = self.inspect_local()
        for change in ('add', 'delete', 'tamper'):
            with self.subTest(change=change):
                after = copy.deepcopy(before)
                if change == 'add':
                    after['files']['new.txt'] = '0' * 64
                elif change == 'delete':
                    after['files'].pop('house.blend')
                else:
                    after['files']['house.blend'] = '0' * 64
                with self.assertRaises(ValueError):
                    transfer.require_identical(before, after, 'target')

    def test_dry_run_never_opens_ssh_or_creates_receipt(self):
        with patch.object(transfer.subprocess, 'Popen', side_effect=AssertionError('SSH forbidden')), patch.object(
                transfer.subprocess, 'run', side_effect=AssertionError('SSH forbidden')), redirect_stdout(io.StringIO()):
            self.assertEqual(transfer.run(self.args), 0)
        self.assertFalse(self.args.receipt.exists())

    def test_direct_script_cli_help_loads_verifier_without_package_context(self):
        result = subprocess.run([sys.executable, '-B', transfer.__file__, '--help'],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--source-control-path', result.stdout)

    def test_target_extractor_refuses_existing_scene_and_unsafe_archive_members(self):
        output_root = self.root / 'target'
        output_root.mkdir()
        destination = output_root / 'scene'
        destination.mkdir()
        result = subprocess.run([sys.executable, '-B', '-c', transfer.REMOTE_EXTRACT,
            str(output_root), 'scene'], input=b'', capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(destination.is_dir())
        for index, (name, member_type) in enumerate((('../escaped', tarfile.REGTYPE),
                                                     ('link', tarfile.SYMTYPE))):
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode='w') as stream:
                info = tarfile.TarInfo(name)
                info.type = member_type
                info.linkname = _fixture_path('outside')
                stream.addfile(info)
            result = subprocess.run([sys.executable, '-B', '-c', transfer.REMOTE_EXTRACT,
                str(output_root), 'unsafe' + str(index)], input=archive.getvalue(),
                capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
        self.assertFalse((output_root / 'escaped').exists())

    def test_extractor_preserves_full_scene_bytes_without_overwriting_sibling(self):
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode='w') as stream:
            stream.add(self.scene, arcname='.')
        output_root = self.root / 'target'
        output_root.mkdir()
        (output_root / 'sibling').write_bytes(b'preserve')
        result = subprocess.run([sys.executable, '-B', '-c', transfer.REMOTE_EXTRACT,
            str(output_root), 'scene'], input=archive.getvalue(), capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        for path in self.scene.iterdir():
            self.assertEqual(path.read_bytes(), (output_root / 'scene' / path.name).read_bytes())
        self.assertEqual((output_root / 'sibling').read_bytes(), b'preserve')

    def fake_probe(self, snapshot, *, tamper_source=False, tamper_target=False, occupied=False):
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            remote = shlex.split(command[-1])
            program = remote[remote.index('-c') + 1]
            if program == transfer.REMOTE_DESTINATION:
                if occupied:
                    kwargs['stderr'].write(b'FileExistsError: target preserved\n')
                    return SimpleNamespace(returncode=1, stdout=b'')
                payload = dict(fresh=True, target_scene=str(
                    Path(self.args.target_root) / self.scene.name))
            else:
                payload = copy.deepcopy(snapshot)
                target = command[-2] == self.args.target_host
                if (target and tamper_target) or (not target and len(calls) > 1 and tamper_source):
                    payload['files']['house.blend'] = '0' * 64
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload).encode())
        return run, calls

    def fake_process(self, pid, code=0):
        class Process:
            def __init__(self):
                self.pid = pid
                self.returncode = code
                self.stdout = io.BytesIO(b'tar fixture')
                self.terminated = False
                self.killed = False
            def poll(self):
                return self.returncode
            def wait(self, timeout=None):
                if self.returncode is None:
                    raise subprocess.TimeoutExpired('owned ssh fixture', timeout)
                return self.returncode
            def terminate(self):
                self.terminated = True
                self.returncode = -15
            def kill(self):
                self.killed = True
                self.returncode = -9
        return Process()

    def test_mocked_ssh_workflow_matches_inventories_and_records_packing(self):
        snapshot = self.inspect_local()
        mocked, calls = self.fake_probe(snapshot)
        source, target = self.fake_process(101), self.fake_process(102)
        self.args.execute = True
        with patch.object(transfer.subprocess, 'run', side_effect=mocked), patch.object(
                transfer.subprocess, 'Popen', side_effect=[source, target]) as popen, redirect_stdout(io.StringIO()):
            self.assertEqual(transfer.run(self.args), 0)
        receipt = json.loads(self.args.receipt.read_text())
        self.assertEqual(len(calls), 4)
        self.assertEqual(popen.call_count, 2)
        self.assertTrue(receipt['source_unchanged'])
        self.assertTrue(receipt['target_matches_source'])
        self.assertEqual(receipt['source_verification']['packed_image_count'], 1)
        self.assertEqual(receipt['source_before']['files'], receipt['target_after']['files'])
        self.assertFalse(receipt['plan']['gpu_launch'])
        self.assertTrue(source.stdout.closed)
        self.assertTrue(all(row['reaped'] for row in receipt['stream']['cleanup']))

    def test_source_tamper_after_stream_fails_even_if_target_bytes_match(self):
        mocked, _ = self.fake_probe(self.inspect_local(), tamper_source=True)
        self.args.execute = True
        with patch.object(transfer.subprocess, 'run', side_effect=mocked), patch.object(
                transfer.subprocess, 'Popen', side_effect=[self.fake_process(101), self.fake_process(102)]), redirect_stdout(io.StringIO()):
            self.assertEqual(transfer.run(self.args), 1)
        receipt = json.loads(self.args.receipt.read_text())
        self.assertTrue(receipt['target_matches_source'])
        self.assertFalse(receipt['source_unchanged'])
        self.assertIn('differs', receipt['source_after_error'])

    def test_target_tamper_blocks_receipt_and_source_after_is_still_checked(self):
        mocked, calls = self.fake_probe(self.inspect_local(), tamper_target=True)
        self.args.execute = True
        with patch.object(transfer.subprocess, 'run', side_effect=mocked), patch.object(
                transfer.subprocess, 'Popen', side_effect=[self.fake_process(101), self.fake_process(102)]), redirect_stdout(io.StringIO()):
            self.assertEqual(transfer.run(self.args), 1)
        receipt = json.loads(self.args.receipt.read_text())
        self.assertEqual(len(calls), 4)
        self.assertTrue(receipt['source_unchanged'])
        self.assertFalse(receipt['target_matches_source'])
        self.assertFalse(receipt['passed'])

    def test_existing_target_refuses_stream_and_preserves_stderr(self):
        mocked, _ = self.fake_probe(self.inspect_local(), occupied=True)
        self.args.execute = True
        with patch.object(transfer.subprocess, 'run', side_effect=mocked), patch.object(
                transfer.subprocess, 'Popen', side_effect=AssertionError('Must not stream')) as popen, redirect_stdout(io.StringIO()):
            self.assertEqual(transfer.run(self.args), 1)
        popen.assert_not_called()
        receipt = json.loads(self.args.receipt.read_text())
        self.assertTrue(receipt['source_unchanged'])
        log = next(row['stderr'] for row in receipt['probes'] if row['name'] == 'destination')
        self.assertIn('target preserved', Path(log).read_text())

    def test_existing_local_receipt_refuses_every_connection(self):
        self.args.receipt.write_text('original receipt')
        self.args.execute = True
        with patch.object(transfer.subprocess, 'run', side_effect=AssertionError('No SSH')), self.assertRaises(FileExistsError):
            transfer.run(self.args)
        self.assertEqual(self.args.receipt.read_text(), 'original receipt')

    def test_timeout_default_and_invalid_values(self):
        self.assertEqual(self.args.timeout_s, 900.)
        for value in (0, -1, float('nan'), float('inf'), -float('inf'), 3601):
            args = copy.copy(self.args)
            args.timeout_s = value
            with self.subTest(value=value), patch.object(transfer.subprocess, 'run',
                    side_effect=AssertionError('No SSH')), self.assertRaises(ValueError):
                transfer.run(args)
        with patch.object(transfer.time, 'monotonic', return_value=2.), self.assertRaisesRegex(
                TimeoutError, '1234-second'):
            transfer.remaining(1., 1234.)

    def test_timeout_cli_validation_and_verify_only_flag(self):
        arguments = ['--source-scene', str(self.scene), '--target-host', 'target',
            '--target-key', str(self.root / 'key'), '--target-root', _fixture_path('target'),
            '--receipt', str(self.args.receipt), '--verify-only', '--execute']
        for value in ('0', '-1', 'nan', 'inf', '-inf', '3600.1', 'bad'):
            with self.subTest(value=value), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                transfer.parse_args(arguments + ['--timeout-s=' + value])
        for value in ('0.5', '3600'):
            args = transfer.parse_args(arguments + ['--timeout-s=' + value])
            self.assertEqual(args.timeout_s, float(value))
            self.assertTrue(args.verify_only)
            self.assertTrue(args.execute)

    def test_custom_timeout_is_shared_by_all_three_verification_probes(self):
        snapshot = self.inspect_local()
        self.args.execute = True
        self.args.verify_only = True
        self.args.timeout_s = 1234.
        calls = []
        def probe(command, name, receipt, receipt_path, deadline, timeout_s):
            calls.append((name, deadline, timeout_s))
            return copy.deepcopy(snapshot)
        with patch.object(transfer, 'probe', side_effect=probe), patch.object(
                transfer.time, 'monotonic', return_value=10.), redirect_stdout(io.StringIO()):
            self.assertEqual(transfer.run(self.args), 0)
        self.assertEqual(calls, [(name, 1244., 1234.)
            for name in ('source_before', 'target_after', 'source_after')])

    def test_verify_only_allows_existing_target_and_never_streams_or_probes_freshness(self):
        self.args.execute = True
        self.args.verify_only = True
        mocked, calls = self.fake_probe(self.inspect_local(), occupied=True)
        with patch.object(transfer.subprocess, 'run', side_effect=mocked), patch.object(
                transfer, 'stream_scene', side_effect=AssertionError('No stream')), patch.object(
                transfer.subprocess, 'Popen', side_effect=AssertionError('No writers')), redirect_stdout(io.StringIO()):
            self.assertEqual(transfer.run(self.args), 0)
        receipt = json.loads(self.args.receipt.read_text())
        self.assertEqual(len(calls), 3)
        self.assertEqual([row['name'] for row in receipt['probes']],
                         ['source_before', 'target_after', 'source_after'])
        self.assertEqual(receipt['schema'], 'rhg.packed-scene-ssh-verification.v1')
        self.assertTrue(receipt['plan']['verification_only'])
        self.assertTrue(receipt['verification_only'])
        self.assertFalse(receipt['transfer_performed'])
        self.assertNotIn('stream', receipt)
        self.assertNotIn('target_extract', receipt['plan'])
        self.assertEqual(receipt['helper_sha256'], transfer.digest(Path(transfer.__file__)))

    def test_verify_only_target_bytes_mismatch_fails_and_still_checks_source_after(self):
        self.args.execute = True
        self.args.verify_only = True
        mocked, calls = self.fake_probe(self.inspect_local(), tamper_target=True)
        with patch.object(transfer.subprocess, 'run', side_effect=mocked), patch.object(
                transfer, 'stream_scene', side_effect=AssertionError('No stream')), redirect_stdout(io.StringIO()):
            self.assertEqual(transfer.run(self.args), 1)
        receipt = json.loads(self.args.receipt.read_text())
        self.assertEqual(len(calls), 3)
        self.assertFalse(receipt['passed'])
        self.assertFalse(receipt['target_matches_source'])
        self.assertTrue(receipt['source_unchanged'])
        self.assertFalse(receipt['transfer_performed'])

    def test_verify_only_dry_run_cannot_connect_or_create_receipt(self):
        self.args.verify_only = True
        output = io.StringIO()
        with patch.object(transfer.subprocess, 'run', side_effect=AssertionError('No SSH')), redirect_stdout(output):
            self.assertEqual(transfer.run(self.args), 0)
        self.assertTrue(json.loads(output.getvalue())['verification_only'])
        self.assertFalse(self.args.receipt.exists())

    def test_stream_timeout_terminates_only_owned_ssh_processes(self):
        source, target = self.fake_process(101, None), self.fake_process(102, None)
        receipt = {}
        with patch.object(transfer.subprocess, 'Popen', side_effect=[source, target]), patch.object(
                transfer.time, 'monotonic', side_effect=[0., 2.]), self.assertRaises(TimeoutError):
            transfer.stream_scene(['ssh', 'source'], ['ssh', 'target'], receipt,
                self.root / 'stream.json', deadline=1.)
        self.assertTrue(source.terminated)
        self.assertTrue(target.terminated)
        self.assertFalse(source.killed)
        self.assertTrue(receipt['stream']['timed_out'])
        self.assertEqual([row['pid'] for row in receipt['stream']['cleanup']], [101, 102])

    def test_target_spawn_failure_cleans_source_connection(self):
        source = self.fake_process(101, None)
        receipt = {}
        with patch.object(transfer.subprocess, 'Popen', side_effect=[source, OSError('target launch failed')]), self.assertRaises(OSError):
            transfer.stream_scene(['ssh', 'source'], ['ssh', 'target'], receipt,
                self.root / 'stream.json', deadline=time.monotonic() + 5)
        self.assertTrue(source.terminated)
        self.assertTrue(source.stdout.closed)
        self.assertFalse(receipt['stream']['passed'])

    def test_bad_host_and_relative_paths_are_rejected_before_launch(self):
        for host in ('-oProxyCommand=bad', 'user@host;touch bad', 'host name'):
            with self.subTest(host=host), self.assertRaises(ValueError):
                transfer.ssh_command(host, ['true'])
        for path in ('relative/scene', str(self.root / 'abs' / '..' / 'scene')):
            with self.subTest(path=path), self.assertRaises(ValueError):
                transfer.absolute_remote(path, 'scene')


if __name__ == '__main__':
    unittest.main()
