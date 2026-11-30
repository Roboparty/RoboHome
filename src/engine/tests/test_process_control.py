"""Local fixture jobs only; no native stages, GPUs, or remote execution."""
import importlib
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock


MODULE = 'engine.process_control'

# Every fixture registers its own immutable identity before doing any work.
REGISTER = """
import dataclasses, json, os, pathlib, sys, time
sys.path.insert(0, sys.argv[2])
from engine.process_control import _ProcessTable
table = _ProcessTable()
row = table.read(os.getpid())
with pathlib.Path(sys.argv[1]).open('a') as registry:
    registry.write(json.dumps(dataclasses.asdict(row)) + '\\n')
    registry.flush()
"""


class ProcessControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.registry = self.root / 'fixture_pids.jsonl'
        self.log = self.root / 'command.log'
        self.package_parent = str(Path(__file__).resolve().parents[2])
        self.addCleanup(self.cleanup_fixture_jobs)

    def controller(self):
        self.assertTrue((Path(__file__).resolve().parents[1] / 'process_control.py').is_file(),
                        'Missing bounded subprocess ownership sidecar')
        return importlib.import_module(MODULE)

    def rows(self):
        if not self.registry.exists():
            return []
        return [json.loads(line) for line in self.registry.read_text().splitlines()]

    def cleanup_fixture_jobs(self):
        if not self.registry.exists():
            return
        module = importlib.import_module(MODULE)
        table = module._ProcessTable()
        jobs = []
        for data in reversed(self.rows()):
            row = module._Process(data['pid'], data['ppid'], tuple(data['birth']),
                                  data['state'], data.get('version', 0))
            jobs.append(row)
            current = table.read(row.pid)
            if current and current.birth == row.birth and current.state != 'Z':
                try:
                    table.send_signal(row, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        deadline = time.monotonic() + 3
        while jobs:
            jobs = [row for row in jobs
                    if (current := table.read(row.pid)) is not None
                    and current.birth == row.birth and current.state != 'Z']
            if not jobs:
                break
            self.assertLess(time.monotonic(), deadline, f'Fixture cleanup failed: {jobs}')
            time.sleep(.01)

    def command(self, body):
        return [sys.executable, '-B', '-u', '-c', REGISTER + body,
                str(self.registry), self.package_parent]

    def detached_launcher(self, exit_code=None, ignore_term=False):
        child_body = REGISTER + (
            'import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
            if ignore_term else '') + 'print("child ready", flush=True)\ntime.sleep(60)\n'
        body = f"""
import subprocess
child = subprocess.Popen([sys.executable, '-B', '-u', '-c', {child_body!r},
                          sys.argv[1], sys.argv[2]], start_new_session=True)
deadline = time.monotonic() + 5
while len(pathlib.Path(sys.argv[1]).read_text().splitlines()) < 2:
    if time.monotonic() >= deadline:
        raise RuntimeError('Child failed to register')
    time.sleep(.01)
print('launcher ready', flush=True)
time.sleep({.3 if exit_code is not None else 60})
"""
        if exit_code is not None:
            body += f'raise SystemExit({exit_code})\n'
        return self.command(body)

    def assert_fixture_jobs_stopped(self, receipt, count):
        module = self.controller()
        table = module._ProcessTable()
        jobs = self.rows()
        self.assertEqual(len(jobs), count)
        for data in jobs:
            current = table.read(data['pid'])
            self.assertFalse(current and current.birth == tuple(data['birth'])
                             and current.state != 'Z', f'Fixture still running: {data}')
        cleanup = receipt['cleanup']
        self.assertTrue(receipt['cleanup_passed'], cleanup)
        self.assertTrue(cleanup['complete'], cleanup)
        self.assertEqual(cleanup['remaining'], [])
        owned = {row['pid']: row for row in cleanup['owned_processes']}
        for data in jobs:
            self.assertEqual(owned[data['pid']]['birth'], data['birth'])
        self.assertFalse(cleanup['full_containment'])
        self.assertIn('double-fork', cleanup['containment_limit'])
        json.dumps(receipt, allow_nan=False)

    def test_timeout_stops_child_in_a_separate_session_and_keeps_log(self):
        command = self.detached_launcher()
        started = time.monotonic()
        receipt = self.controller().execute_command(command, self.root, self.log, 1.)
        self.assertTrue(receipt['timed_out'])
        self.assertLess(receipt['exit_code'], 0)
        self.assertLess(time.monotonic() - started, 4.)
        self.assertEqual(receipt['command'], command)
        self.assertEqual(receipt['cwd'], str(self.root))
        self.assertEqual(receipt['pid'], self.rows()[0]['pid'])
        self.assertGreaterEqual(receipt['elapsed_s'], 1.)
        self.assertIn('launcher ready', self.log.read_text())
        self.assertIn('child ready', self.log.read_text())
        self.assert_fixture_jobs_stopped(receipt, 2)

    def test_normal_parent_exit_cleans_detached_child(self):
        receipt = self.controller().execute_command(
            self.detached_launcher(exit_code=0), self.root, self.log, 5.)
        self.assertFalse(receipt['timed_out'])
        self.assertEqual(receipt['exit_code'], 0)
        self.assert_fixture_jobs_stopped(receipt, 2)

    def test_nonzero_parent_exit_cleans_detached_child_and_keeps_log(self):
        receipt = self.controller().execute_command(
            self.detached_launcher(exit_code=7), self.root, self.log, 5.)
        self.assertFalse(receipt['timed_out'])
        self.assertEqual(receipt['exit_code'], 7)
        self.assertIn('launcher ready', self.log.read_text())
        self.assert_fixture_jobs_stopped(receipt, 2)

    def test_term_resistant_child_is_killed_after_parent_exits(self):
        receipt = self.controller().execute_command(
            self.detached_launcher(exit_code=0, ignore_term=True),
            self.root, self.log, 5.)
        self.assert_fixture_jobs_stopped(receipt, 2)
        child_pid = self.rows()[1]['pid']
        self.assertIn(child_pid, receipt['cleanup']['kill_sent'])

    def test_unrelated_process_is_untouched(self):
        unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                                     start_new_session=True)
        def stop_unrelated():
            if unrelated.poll() is None:
                unrelated.kill()
            unrelated.wait(timeout=3)
        self.addCleanup(stop_unrelated)
        receipt = self.controller().execute_command(
            self.detached_launcher(), self.root, self.log, 1.)
        self.assertIsNone(unrelated.poll())
        self.assertNotIn(unrelated.pid,
                         [row['pid'] for row in receipt['cleanup']['owned_processes']])
        self.assert_fixture_jobs_stopped(receipt, 2)

    def test_tracked_grandchild_survives_reparenting_until_cleanup(self):
        leaf = REGISTER + 'time.sleep(60)\n'
        middle = REGISTER + f"""
import subprocess
subprocess.Popen([sys.executable, '-B', '-u', '-c', {leaf!r}, sys.argv[1], sys.argv[2]],
                 start_new_session=True)
time.sleep(.35)
"""
        body = f"""
import subprocess
child = subprocess.Popen([sys.executable, '-B', '-u', '-c', {middle!r},
                          sys.argv[1], sys.argv[2]], start_new_session=True)
child.wait(timeout=5)
print('middle reaped', flush=True)
time.sleep(60)
"""
        receipt = self.controller().execute_command(self.command(body), self.root, self.log, 1.5)
        self.assertIn('middle reaped', self.log.read_text())
        self.assert_fixture_jobs_stopped(receipt, 3)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux worker-thread fork fixture')
    def test_timeout_tracks_child_forked_by_a_live_worker_thread(self):
        child = REGISTER + 'time.sleep(60)\n'
        body = f"""
import threading
def worker():
    child = os.fork()
    if child == 0:
        os.setsid()
        os.execv(sys.executable, [sys.executable, '-B', '-u', '-c', {child!r},
                                 sys.argv[1], sys.argv[2]])
    print('worker child launched', flush=True)
    os.waitpid(child, 0)
threading.Thread(target=worker).start()
time.sleep(60)
"""
        receipt = self.controller().execute_command(self.command(body), self.root, self.log, 1.)
        self.assertIn('worker child launched', self.log.read_text())
        self.assertTrue(receipt['timed_out'])
        self.assert_fixture_jobs_stopped(receipt, 2)

    def test_stdout_stderr_and_cwd_are_captured_on_failure(self):
        command = [sys.executable, '-u', '-c',
                   'import os,sys; print(os.getcwd()); print("stderr marker", file=sys.stderr); sys.exit(9)']
        receipt = self.controller().execute_command(command, self.root, self.log, 3.)
        self.assertEqual(receipt['exit_code'], 9)
        self.assertIn(str(self.root), self.log.read_text())
        self.assertIn('stderr marker', self.log.read_text())
        self.assertTrue(receipt['cleanup']['complete'])

    def test_existing_log_is_never_overwritten(self):
        self.log.write_text('previous attempt')
        with self.assertRaises(FileExistsError):
            self.controller().execute_command([sys.executable, '-c', 'pass'],
                                              self.root, self.log, 3.)
        self.assertEqual(self.log.read_text(), 'previous attempt')

    def test_invalid_timeout_is_rejected_before_launch(self):
        module = self.controller()
        for timeout in (0, -1, float('inf'), float('nan'), True):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                module.execute_command([sys.executable, '-c', 'pass'],
                                       self.root, self.log, timeout)
        self.assertFalse(self.log.exists())

    def test_reused_pid_never_replaces_owned_birth_identity(self):
        module = self.controller()
        root = module._Process(100, 50, (10,), 'S')
        child = module._Process(101, 100, (11,), 'S')
        reused = module._Process(101, 50, (99,), 'S')
        unrelated_child = module._Process(102, 101, (100,), 'S')
        table = mock.Mock()
        table.read.side_effect = lambda pid: table.snapshot.return_value.get(pid)
        tracker = module._Ownership(table, root)
        table.snapshot.return_value = {100: root, 101: child}
        tracker.collect()
        table.snapshot.return_value = {100: root, 101: reused, 102: unrelated_child}
        tracker.collect()
        self.assertEqual(tracker.owned[101].birth, (11,))
        self.assertNotIn(102, tracker.owned)
        tracker.signal(signal.SIGKILL)
        self.assertEqual([call.args[0].pid for call in table.send_signal.call_args_list], [100])

    def test_final_sample_finds_child_created_at_timeout_boundary(self):
        module = self.controller()
        root = module._Process(100, 50, (10,), 'S')
        child = module._Process(101, 100, (11,), 'S')
        table = mock.Mock()
        table.backend = 'fixture'
        table.snapshot.return_value = {100: root}
        table.read.side_effect = lambda pid: table.snapshot.return_value.get(pid)
        tracker = module._Ownership(table, root)
        tracker.collect()
        self.assertNotIn(101, tracker.owned)
        table.snapshot.return_value = {100: root, 101: child}
        table.send_signal.side_effect = lambda row, sig: table.snapshot.return_value.pop(row.pid)
        process = mock.Mock(pid=100, returncode=None)
        def poll():
            if 100 not in table.snapshot.return_value:
                process.returncode = -15
            return process.returncode
        process.poll.side_effect = poll
        cleanup = tracker.cleanup(process)
        self.assertTrue(cleanup['complete'])
        self.assertEqual({call.args[0].pid for call in table.send_signal.call_args_list}, {100, 101})

    def test_snapshot_failure_returns_a_failed_cleanup_receipt(self):
        module = self.controller()
        with mock.patch.object(module._ProcessTable, 'snapshot',
                               side_effect=OSError('fixture snapshot failure')):
            receipt = module.execute_command(self.command('time.sleep(60)\n'),
                                             self.root, self.log, 3.)
        self.assertFalse(receipt['cleanup_passed'])
        self.assertFalse(receipt['cleanup']['complete'])
        self.assertTrue(receipt['cleanup']['errors'])
        self.assertIn('snapshot failure', str(receipt['cleanup']['errors']))
        self.assertIsNotNone(receipt['exit_code'])
        current = module._ProcessTable().read(receipt['pid'])
        self.assertTrue(current is None or current.state == 'Z')

    def test_known_survivor_blocks_cleanup_gate(self):
        module = self.controller()
        with mock.patch.object(module._ProcessTable, 'send_signal', return_value=None), \
                mock.patch.object(module, '_TERM_GRACE_S', .03), \
                mock.patch.object(module, '_KILL_GRACE_S', .03):
            receipt = module.execute_command(self.detached_launcher(exit_code=0),
                                             self.root, self.log, 3.)
        self.assertEqual(receipt['exit_code'], 0)
        self.assertFalse(receipt['cleanup_passed'])
        self.assertEqual([row['pid'] for row in receipt['cleanup']['remaining']],
                         [self.rows()[1]['pid']])

    def test_cleanup_snapshot_failure_is_not_certified_when_all_jobs_exit(self):
        module = self.controller()
        root = module._Process(100, 50, (10,), 'S')
        table = mock.Mock(backend='fixture')
        table.snapshot.side_effect = OSError('lost process table')
        table.read.return_value = None
        tracker = module._Ownership(table, root)
        cleanup = tracker.cleanup(mock.Mock(pid=100, returncode=0))
        self.assertEqual(cleanup['remaining'], [])
        self.assertFalse(cleanup['complete'])
        self.assertTrue(cleanup['errors'])

    def test_snapshot_omitting_a_known_live_process_is_not_certified(self):
        module = self.controller()
        root = module._Process(100, 50, (10,), 'S')
        table = mock.Mock(backend='fixture')
        table.snapshot.return_value = {}
        table.read.return_value = root
        tracker = module._Ownership(table, root)
        tracker.collect()
        self.assertTrue(tracker.errors)

    def test_timeout_stops_term_resistant_launcher_within_cleanup_budget(self):
        module = self.controller()
        command = self.command(
            'import signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
            'print("resisting TERM", flush=True)\ntime.sleep(60)\n')
        receipt = module.execute_command(command, self.root, self.log, .8)
        self.assertTrue(receipt['timed_out'])
        self.assertEqual(receipt['exit_code'], -signal.SIGKILL)
        self.assertIn(receipt['pid'], receipt['cleanup']['kill_sent'])
        self.assertLess(receipt['elapsed_s'], 3.)
        self.assert_fixture_jobs_stopped(receipt, 1)

    def test_permission_error_is_not_treated_as_process_disappearance(self):
        module = self.controller()
        root = module._Process(100, 50, (10,), 'S')
        table = mock.Mock(backend='fixture')
        table.snapshot.return_value = {100: root}
        table.read.side_effect = PermissionError('fixture inspection denied')
        tracker = module._Ownership(table, root)
        with mock.patch.object(module, '_TERM_GRACE_S', 0), \
                mock.patch.object(module, '_KILL_GRACE_S', 0):
            cleanup = tracker.cleanup(mock.Mock(pid=100, returncode=0))
        self.assertFalse(cleanup['complete'])
        self.assertEqual(cleanup['remaining'][0]['pid'], 100)

    def test_linux_stat_parser_preserves_birth_with_parentheses_in_comm(self):
        module = self.controller()
        table = object.__new__(module._ProcessTable)
        table.backend = 'linux'
        fields = ['S', '50'] + ['0'] * 17 + ['123456']
        payload = ('100 (worker ) name) ' + ' '.join(fields)).encode()
        with mock.patch.object(Path, 'read_text', return_value=payload.decode()), \
                mock.patch('builtins.open', mock.mock_open(read_data=payload)):
            row = table.read(100)
        self.assertEqual((row.pid, row.ppid, row.birth, row.state), (100, 50, (123456,), 'S'))

    def test_linux_stat_parser_accepts_non_utf8_process_names(self):
        module = self.controller()
        table = object.__new__(module._ProcessTable)
        table.backend = 'linux'
        fields = [b'Z', b'50'] + [b'0'] * 17 + [b'123456']
        payload = b'100 (worker \xff ) name) ' + b' '.join(fields)
        with mock.patch.object(Path, 'read_text', side_effect=lambda: payload.decode()), \
                mock.patch('builtins.open', mock.mock_open(read_data=payload)):
            try:
                row = table.read(100)
            except UnicodeError as error:
                self.fail('Opaque process comm bytes must not break ownership: '+str(error))
        self.assertEqual((row.pid, row.ppid, row.birth, row.state), (100, 50, (123456,), 'Z'))

    def test_linux_stat_io_preserves_disappearance_and_permission_semantics(self):
        module = self.controller()
        table = object.__new__(module._ProcessTable)
        table.backend = 'linux'
        for error in (FileNotFoundError(), ProcessLookupError(), PermissionError('denied'), OSError('I/O error')):
            with self.subTest(error=type(error).__name__), \
                    mock.patch.object(Path, 'read_text', side_effect=error), \
                    mock.patch('builtins.open', side_effect=error):
                if isinstance(error, (FileNotFoundError, ProcessLookupError)):
                    self.assertIsNone(table.read(100))
                else:
                    with self.assertRaises(type(error)):
                        table.read(100)

    def test_first_seen_child_is_retained_when_parent_exits_during_snapshot(self):
        module = self.controller()
        table = object.__new__(module._ProcessTable)
        table.backend = 'linux'
        root = module._Process(100, 50, (10,), 'S')
        child = module._Process(101, 100, (11,), 'S')
        rows = {100: root, 101: child}
        def read(pid):
            row = rows.get(pid)
            if pid == 101:
                rows[100] = module._Process(100, 50, (10,), 'Z')
                rows[101] = module._Process(101, 1, (11,), 'S')
            return row
        tracker = module._Ownership(table, root)
        with mock.patch.object(module.os, 'listdir', return_value=['100', '101']), \
                mock.patch.object(Path, 'iterdir', return_value=iter([Path('/proc/100'), Path('/proc/101')])), \
                mock.patch.object(table, 'read', side_effect=read):
            tracker.collect()
            self.assertEqual(set(tracker.owned), {100, 101})
            self.assertEqual({row.pid for row in tracker.live()}, {101})
            self.assertFalse(tracker.errors)

    def test_linux_pidfd_never_signals_reused_identity_and_always_closes(self):
        module = self.controller()
        table = object.__new__(module._ProcessTable)
        table.backend = 'linux'
        owned = module._Process(100, 50, (10,), 'S')
        with mock.patch.object(module.os, 'pidfd_open', return_value=42, create=True), \
                mock.patch.object(table, 'read', return_value=module._Process(100, 50, (99,), 'S')), \
                mock.patch.object(module.signal, 'pidfd_send_signal', create=True) as send, \
                mock.patch.object(module.os, 'close') as close:
            with self.assertRaises(ProcessLookupError):
                table.send_signal(owned, signal.SIGKILL)
            send.assert_not_called()
            close.assert_called_once_with(42)

    def test_linux_pidfd_sends_to_bound_identity_and_closes_on_failure(self):
        module = self.controller()
        table = object.__new__(module._ProcessTable)
        table.backend = 'linux'
        owned = module._Process(100, 50, (10,), 'S')
        with mock.patch.object(module.os, 'pidfd_open', return_value=42, create=True), \
                mock.patch.object(table, 'read', return_value=owned), \
                mock.patch.object(module.signal, 'pidfd_send_signal', create=True,
                                  side_effect=PermissionError('denied')) as send, \
                mock.patch.object(module.os, 'close') as close:
            with self.assertRaises(PermissionError):
                table.send_signal(owned, signal.SIGTERM)
            send.assert_called_once_with(42, signal.SIGTERM, None, 0)
            close.assert_called_once_with(42)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS native audit token check')
    def test_native_audit_signal_refuses_stale_pidversion(self):
        module = self.controller()
        process = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(60)'])
        def stop():
            if process.poll() is None:
                process.kill()
            process.wait(timeout=3)
        self.addCleanup(stop)
        table = module._ProcessTable()
        row = table.read(process.pid)
        token = (module.ctypes.c_uint32 * 8)()
        token[5], token[7] = row.pid, row.version + 1
        error = table.lib.proc_signal_with_audittoken(token, signal.SIGKILL)
        self.assertEqual(error, module.errno.ESRCH)
        self.assertIsNone(process.poll())


if __name__ == '__main__':
    unittest.main()
