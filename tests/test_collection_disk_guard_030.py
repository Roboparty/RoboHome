import importlib.util
import json
from pathlib import Path
import tarfile
from types import SimpleNamespace

import pytest


ROOT = (Path(__file__).resolve().parents[1] / 'src')
GB = 1024 ** 3


def load_tool(name):
    spec = importlib.util.spec_from_file_location(
        name + "_030", ROOT.parent / "tools" / "collection" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def disk_usage(free_gb):
    return SimpleNamespace(total=1000 * GB, used=(1000 - free_gb) * GB, free=free_gb * GB)


@pytest.fixture
def worker(tmp_path, monkeypatch):
    module = load_tool("collect_one")
    config = {key: str(tmp_path / key) for key in module.REQUIRED_CONFIG}
    config["library"] = str(tmp_path / "library.json")
    Path(config["library"]).write_text('{"plans": []}')
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    monkeypatch.setattr(module, "CODE_ROOT", tmp_path / "tree")
    monkeypatch.setattr(module, "_write_meta", lambda *a, **kw: None)
    monkeypatch.setattr(module.shutil, "disk_usage", lambda path: disk_usage(100))
    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    args = module.parser().parse_args([
        "--config", str(path), "--case-id", "case_030", "--seed", "30",
        "--dataset", str(tmp_path / "dataset"), "--log-root", str(tmp_path / "logs")])
    case = module.CODE_ROOT / "src/engine/runs" / args.case_id
    log = args.log_root / args.case_id
    stages = []

    def stage(name, command, **kwargs):
        stages.append(name)
        if name == "render_presentation":
            assert case.is_dir()
            output = args.dataset / "scene/renders/presentation"
            output.mkdir(parents=True)
            (output / "render_summary.json").write_text("{}")
            (output / "view.png").write_bytes(b"image")
        return 0

    def capture(name, command, **kwargs):
        stages.append(name)
        if name == "select":
            manifest = case / "manifest.json"
            manifest.write_text("{}")
            return 0, str(manifest)
        return 0, json.dumps({"dest": str(args.dataset / "scene"), "scene_dir": str(case)})

    monkeypatch.setattr(module, "_run_stage", stage)
    monkeypatch.setattr(module, "_run_capture", capture)
    return SimpleNamespace(module=module, config=config, path=path, args=args,
                           case=case, log=log, stages=stages)


def fake_archiver(module, monkeypatch, case, *, valid=True, tar_rc=0):
    calls = []
    archive = case.parent / (case.name + ".tar.zst")
    previous_archive = archive.read_bytes() if archive.exists() else None
    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/" + name)

    def run(command, **kwargs):
        calls.append(command)
        assert case.is_dir()
        if command[0] == "tar":
            temporary = Path(command[command.index("-cf") + 1])
            # Simulate the system tar/zstd boundary using only Python.
            with tarfile.open(temporary, "w") as packed:
                packed.add(case, arcname=case.name)
            rc = tar_rc
        else:
            assert "-t" in command
            temporary = Path(command[-1])
            assert temporary.is_file()
            if previous_archive is None:
                assert not archive.exists()
            else:
                assert archive.read_bytes() == previous_archive
            rc = 0 if valid else 1
        return SimpleNamespace(returncode=rc)

    monkeypatch.setattr(module.subprocess, "run", run)
    return calls


@pytest.mark.parametrize("success", [True, False])
def test_compress_validates_before_publish_and_removes_directory(tmp_path, monkeypatch, success):
    module = load_tool("collect_one")
    case = tmp_path / "runs/case_030"
    case.mkdir(parents=True)
    (case / "data.json").write_text('{"value": 30}')
    log = tmp_path / "logs"
    log.mkdir()
    calls = fake_archiver(module, monkeypatch, case)
    module._retain_run_dir(case, log, "compress", success=success)
    archive = case.with_suffix(".tar.zst")
    assert archive.is_file()
    assert not case.exists()
    assert len(calls) == 2
    with tarfile.open(archive) as packed:
        assert packed.extractfile("case_030/data.json").read() == b'{"value": 30}'
    assert list(case.parent.glob("*.tmp")) == []


@pytest.mark.parametrize("valid,tar_rc", [(False, 0), (True, 2)])
def test_compression_failure_preserves_original(tmp_path, monkeypatch, valid, tar_rc):
    module = load_tool("collect_one")
    case = tmp_path / "case_030"
    case.mkdir()
    (case / "data").write_text("keep")
    calls = fake_archiver(module, monkeypatch, case, valid=valid, tar_rc=tar_rc)
    module._retain_run_dir(case, tmp_path, "compress", success=True)
    assert (case / "data").read_text() == "keep"
    assert not case.with_suffix(".tar.zst").exists()
    assert list(tmp_path.glob("*.tmp")) == []
    assert len(calls) == (2 if tar_rc == 0 else 1)
    assert "failed" in (tmp_path / "run_dir_retention.log").read_text()


def test_no_zstd_keeps_directory_and_warns_once(tmp_path, monkeypatch):
    module = load_tool("collect_one")
    case = tmp_path / "case_030"
    case.mkdir()
    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    for _ in range(2):
        module._retain_run_dir(case, tmp_path, "compress", success=False)
    assert case.is_dir()
    assert (tmp_path / "run_dir_retention.log").read_text().count("zstd unavailable") == 1


def test_failed_validation_preserves_previous_archive(tmp_path, monkeypatch):
    module = load_tool("collect_one")
    case = tmp_path / "case_030"
    case.mkdir()
    archive = tmp_path / "case_030.tar.zst"
    archive.write_bytes(b"previous archive")
    fake_archiver(module, monkeypatch, case, valid=False)
    module._retain_run_dir(case, tmp_path, "compress", success=False)
    assert archive.read_bytes() == b"previous archive"
    assert case.is_dir()


@pytest.mark.parametrize("log_full", [False, True])
def test_compressor_or_log_io_failure_does_not_change_success(worker, monkeypatch, log_full):
    monkeypatch.setattr(worker.module.shutil, "which", lambda name: "/usr/bin/" + name)

    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    original_open = Path.open

    def opened(path, *args, **kwargs):
        if log_full and path.name == "run_dir_retention.log":
            return fail()
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", opened)
    monkeypatch.setattr(worker.module.subprocess, "run", fail)
    assert worker.module.collect(worker.args) == 0
    assert worker.case.is_dir()
    assert list(worker.case.parent.glob("*.tmp")) == []


@pytest.mark.parametrize("policy,success,exists", [
    ("keep", True, True), ("keep", False, True), ("delete_on_success", True, False)])
def test_retention_policies_without_compression(tmp_path, monkeypatch, policy, success, exists):
    module = load_tool("collect_one")
    case = tmp_path / "case_030"
    case.mkdir()
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **kw: pytest.fail("compression invoked"))
    module._retain_run_dir(case, tmp_path, policy, success=success)
    assert case.exists() == exists


@pytest.mark.parametrize("low_fs", ["runs", "logs"])
def test_worker_low_disk_returns_seven_without_stages(worker, monkeypatch, low_fs):
    worker.case.parent.mkdir(parents=True)
    worker.args.log_root.mkdir(parents=True)
    seen = []

    def usage(path):
        seen.append(Path(path))
        low = worker.case.parent if low_fs == "runs" else worker.args.log_root
        return disk_usage(29 if Path(path) == low else 100)

    monkeypatch.setattr(worker.module.shutil, "disk_usage", usage)
    assert worker.module.main(vars_to_argv(worker.args)) == 7
    assert (worker.log / "FAILED").read_text().strip() == "insufficient_disk"
    assert worker.stages == []
    assert not worker.case.exists()
    assert (worker.case.parent if low_fs == "runs" else worker.args.log_root) in seen


def vars_to_argv(args):
    return ["--config", str(args.config), "--case-id", args.case_id, "--seed", str(args.seed),
            "--dataset", str(args.dataset), "--log-root", str(args.log_root)]


@pytest.mark.parametrize("failure,expected", [
    (None, 0), ("build_shell", 1), ("prepare", 2), ("execute", 3),
    ("select", 4), ("package", 5), ("render_presentation", 6)])
def test_every_terminal_result_runs_retention(worker, monkeypatch, failure, expected):
    stage = worker.module._run_stage
    capture = worker.module._run_capture
    monkeypatch.setattr(worker.module, "_run_stage", lambda name, *a, **kw:
                        1 if name == failure else stage(name, *a, **kw))
    monkeypatch.setattr(worker.module, "_run_capture", lambda name, *a, **kw:
                        (1, "") if name == failure else capture(name, *a, **kw))
    calls = fake_archiver(worker.module, monkeypatch, worker.case)
    assert worker.module.collect(worker.args) == expected
    assert not worker.case.exists()
    assert worker.case.with_suffix(".tar.zst").is_file()
    assert len(calls) == 2
    assert (worker.log / ("SUCCESS.json" if expected == 0 else "FAILED")).exists()


def test_compression_error_does_not_change_success(worker, monkeypatch):
    fake_archiver(worker.module, monkeypatch, worker.case, valid=False)
    assert worker.module.collect(worker.args) == 0
    assert (worker.log / "SUCCESS.json").is_file()
    assert worker.case.is_dir()


def test_delete_on_success_compresses_failed_worker(worker, monkeypatch):
    worker.config["run_dir_retention"] = "delete_on_success"
    worker.path.write_text(json.dumps(worker.config))
    monkeypatch.setattr(worker.module, "_run_stage", lambda *a, **kw: 1)
    fake_archiver(worker.module, monkeypatch, worker.case)
    assert worker.module.collect(worker.args) == 1
    assert worker.case.with_suffix(".tar.zst").is_file()


def test_worker_setup_io_failure_is_terminal_and_compressed(worker, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(worker.module, "_write_meta", fail)
    fake_archiver(worker.module, monkeypatch, worker.case)
    assert worker.module.main(vars_to_argv(worker.args)) == 2
    assert "collector_error" in (worker.log / "FAILED").read_text()
    assert worker.case.with_suffix(".tar.zst").is_file()


def test_worker_preflight_returns_seven_even_if_failed_marker_cannot_be_written(worker, monkeypatch):
    monkeypatch.setattr(worker.module.shutil, "disk_usage", lambda path: disk_usage(0))

    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(worker.module, "_write_marker", fail)
    assert worker.module.collect(worker.args) == 7
    assert worker.stages == []


def test_disk_check_uses_existing_ancestor_and_accepts_exact_threshold(tmp_path, monkeypatch):
    module = load_tool("collect_one")
    seen = []

    def usage(path):
        seen.append(path)
        return disk_usage(30)

    monkeypatch.setattr(module.shutil, "disk_usage", usage)
    assert module.disk_space_problem([tmp_path / "missing/runs"], 30) is None
    assert seen == [tmp_path]


class StopQueue(Exception):
    pass


@pytest.fixture
def queue_setup(tmp_path, monkeypatch):
    queue = load_tool("collection_queue")
    config = tmp_path / "config.json"
    config.write_text("{}")
    logs = tmp_path / "logs"
    logs.mkdir()
    runs = tmp_path / "tree/src/engine/runs"
    runs.mkdir(parents=True)
    clock = [0.0]
    launches = []
    monkeypatch.setattr(queue.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(queue.time, "time", lambda: 1_700_000_000 + clock[0])
    monkeypatch.setattr(queue.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(queue.shutil, "disk_usage", lambda path: disk_usage(100))

    def popen(command, **kwargs):
        case = command[command.index("--case-id") + 1]
        launches.append((case, clock[0]))
        return SimpleNamespace(poll=lambda: 2)

    monkeypatch.setattr(queue.subprocess, "Popen", popen)
    argv = ["--config", str(config), "--tree", str(runs.parents[2]),
            "--dataset", str(tmp_path / "dataset"), "--log-root", str(logs),
            "--seed-base", "1000", "--slots", "a:0::;b:1::", "--interval", "30",
            "--max-new", "600"]
    return SimpleNamespace(module=queue, config=config, logs=logs, runs=runs, clock=clock,
                           launches=launches, argv=argv,
                           state=lambda: json.loads((logs / "queue_state.json").read_text()))


@pytest.mark.parametrize("low_fs", ["runs", "logs"])
def test_queue_waits_without_consuming_ids_and_resumes_old_state(queue_setup, monkeypatch, capsys, low_fs):
    q = queue_setup
    old = {"next_index": 42, "launched": 10, "completed": [],
           "slots": [{"slot": "a", "cpus": "0", "gpu": "", "case": ""}]}
    (q.logs / "queue_state.json").write_text(json.dumps(old))
    low = q.runs if low_fs == "runs" else q.logs
    monkeypatch.setattr(q.module.shutil, "disk_usage", lambda path:
                        disk_usage(5 if Path(path) == low and q.clock[0] < 90 else 100))

    def sleep(seconds):
        if q.clock[0] < 90:
            assert q.state()["next_index"] == 42
            assert q.state()["launched"] == 10
            assert q.launches == []
        elif q.launches:
            raise StopQueue
        q.clock[0] += seconds

    monkeypatch.setattr(q.module.time, "sleep", sleep)
    with pytest.raises(StopQueue):
        q.module.main(q.argv)
    assert q.launches[0] == ("queue_000042", 90)
    assert capsys.readouterr().out.count("insufficient_disk") == 1


def test_queue_quick_failure_breaker_stops_all_refills_and_resumes(queue_setup, monkeypatch, capsys):
    q = queue_setup

    def sleep(seconds):
        if q.clock[0] >= 120 and q.clock[0] < 720:
            assert len(q.launches) == 8
            assert q.state()["next_index"] == 9
            assert q.state()["launched"] == 8
        if q.clock[0] >= 720:
            raise StopQueue
        q.clock[0] += seconds

    monkeypatch.setattr(q.module.time, "sleep", sleep)
    with pytest.raises(StopQueue):
        q.module.main(q.argv)
    assert len(q.launches) == 10
    assert q.launches[-1][1] == 720
    assert "launch failure circuit open" in capsys.readouterr().out


def test_queue_insufficient_disk_marker_trips_even_after_120_seconds(queue_setup, monkeypatch):
    q = queue_setup

    def popen(command, **kwargs):
        case = command[command.index("--case-id") + 1]
        q.launches.append((case, q.clock[0]))
        (q.logs / case / "FAILED").write_text("insufficient_disk\n")
        return SimpleNamespace(poll=lambda: 7)

    monkeypatch.setattr(q.module.subprocess, "Popen", popen)

    def sleep(seconds):
        if q.clock[0] >= 150:
            assert len(q.launches) == 2
            raise StopQueue
        q.clock[0] += 150

    monkeypatch.setattr(q.module.time, "sleep", sleep)
    with pytest.raises(StopQueue):
        q.module.main(q.argv + ["--launch-failure-streak", "2", "--launch-failure-cooldown-s", "300"])
    assert q.state()["next_index"] == 3


@pytest.mark.parametrize("source", ["cli", "config_env"])
def test_queue_threshold_override_and_expansion_reaches_worker(queue_setup, monkeypatch, source):
    q = queue_setup
    monkeypatch.setenv("RHG_MIN_FREE_GB_030", "5")
    q.config.write_text(json.dumps({"min_free_gb": 90 if source == "cli" else "${RHG_MIN_FREE_GB_030}"}))
    monkeypatch.setattr(q.module.shutil, "disk_usage", lambda path: disk_usage(10))

    def popen(command, **kwargs):
        assert command[command.index("--min-free-gb") + 1] == "5.0"
        q.launches.append(command)
        case = command[command.index("--case-id") + 1]
        (q.logs / case / "SUCCESS.json").write_text("{}")
        return SimpleNamespace(poll=lambda: 0)

    monkeypatch.setattr(q.module.subprocess, "Popen", popen)
    override = ["--min-free-gb", "5"] if source == "cli" else []
    assert q.module.main(q.argv + override + ["--max-new", "1"]) == 0
    assert len(q.launches) == 1


def test_queue_success_resets_consecutive_failure_streak(queue_setup, monkeypatch, capsys):
    q = queue_setup

    def popen(command, **kwargs):
        case = command[command.index("--case-id") + 1]
        q.launches.append(case)
        rc = 0 if len(q.launches) % 2 == 0 else 2
        if rc == 0:
            (q.logs / case / "SUCCESS.json").write_text("{}")
        return SimpleNamespace(poll=lambda: rc)

    monkeypatch.setattr(q.module.subprocess, "Popen", popen)
    assert q.module.main(q.argv + ["--slots", "a:0::", "--max-new", "4",
                                  "--launch-failure-streak", "2"]) == 0
    assert len(q.launches) == 4
    assert "circuit open" not in capsys.readouterr().out


@pytest.mark.parametrize("elapsed,expected", [(120, True), (121, False)])
def test_queue_fast_failure_window(queue_setup, elapsed, expected):
    q = queue_setup
    q.clock[0] = elapsed
    assert q.module._launch_failure(q.logs, "missing", "failed", 0) is expected
    assert q.module._launch_failure(q.logs, "missing", "success", 0) is False


def test_queue_popen_failure_pauses_without_consuming_an_id(queue_setup, monkeypatch):
    q = queue_setup
    attempts = []

    def popen(command, **kwargs):
        attempts.append(q.clock[0])
        if len(attempts) == 1:
            raise OSError(28, "No space left on device")
        case = command[command.index("--case-id") + 1]
        (q.logs / case / "SUCCESS.json").write_text("{}")
        return SimpleNamespace(poll=lambda: 0)

    def sleep(seconds):
        if q.clock[0] < 600:
            assert q.state()["launched"] == 0
            assert q.state()["next_index"] == 1
        q.clock[0] += seconds

    monkeypatch.setattr(q.module.subprocess, "Popen", popen)
    monkeypatch.setattr(q.module.time, "sleep", sleep)
    assert q.module.main(q.argv + ["--max-new", "1"]) == 0
    assert attempts == [0, 600]


def test_queue_state_write_failure_still_waits_on_low_disk(queue_setup, monkeypatch):
    q = queue_setup
    original = {"next_index": 42, "launched": 10, "completed": [], "slots": []}
    (q.logs / "queue_state.json").write_text(json.dumps(original))

    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(q.module, "save", fail)
    monkeypatch.setattr(q.module.shutil, "disk_usage", lambda path: disk_usage(0))
    monkeypatch.setattr(q.module.time, "sleep", lambda seconds: (_ for _ in ()).throw(StopQueue()))
    with pytest.raises(StopQueue):
        q.module.main(q.argv)
    assert q.state() == original
    assert q.launches == []


def test_atomic_queue_save_keeps_previous_state_on_publish_failure(tmp_path, monkeypatch):
    queue = load_tool("collection_queue")
    path = tmp_path / "queue_state.json"
    path.write_text('{"next_index": 42}')

    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError):
        queue.save(path, {"next_index": 43})
    assert json.loads(path.read_text()) == {"next_index": 42}
    assert list(tmp_path.iterdir()) == [path]


def test_queue_retest_log_full_does_not_prevent_circuit_breaker(queue_setup, monkeypatch):
    q = queue_setup
    original_open = Path.open

    def opened(path, *args, **kwargs):
        if path.name == "queue_heavy_retest.jsonl":
            raise OSError(28, "No space left on device")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", opened)

    def sleep(seconds):
        if q.clock[0] >= 30:
            assert len(q.launches) == 2
            raise StopQueue
        q.clock[0] += seconds

    monkeypatch.setattr(q.module.time, "sleep", sleep)
    with pytest.raises(StopQueue):
        q.module.main(q.argv + ["--launch-failure-streak", "2"])
    assert q.state()["launched"] == 2
