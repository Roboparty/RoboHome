"""Offline fixtures for the read-only collection dashboard."""
import base64
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "collection" / "dashboard.py"
NOW = datetime(2026, 11, 24, 12, tzinfo=timezone.utc)
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aD1sAAAAASUVORK5CYII="
)


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def stamp(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value.isoformat().replace("+00:00", "Z"), encoding="utf-8")


def load_dashboard():
    assert SCRIPT.is_file(), "collection dashboard has not been implemented"
    spec = importlib.util.spec_from_file_location("dashboard_027", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def success(logs, dataset, case_id, *, finish=NOW - timedelta(minutes=10),
            seconds=600, plan="plan_A", view="living", pointer=True):
    case = logs / case_id
    scene = dataset / "80-100" / (plan + "__" + case_id)
    dump(case / "worker_meta.json", {"selected_plan_id": plan, "seed": 7})
    dump(case / "SUCCESS.json", {"dataset_dir": str(scene)} if pointer else {})
    dump(scene / "rp1_scene_info.json", {"area_m2": 88.5, "source_plan_id": plan,
                                          "area_bin": "80-100"})
    stamp(case / "build_shell.started", finish - timedelta(seconds=seconds))
    stamp(case / "render.finished", finish)
    for stage in ("build_shell", "prepare", "execute", "package", "render_presentation"):
        if stage != "build_shell":
            stamp(case / (stage + ".started"), finish - timedelta(seconds=60))
        stamp(case / (stage + ".finished"), finish - timedelta(seconds=10))
    images = scene / "renders" / "presentation"
    images.mkdir(parents=True)
    (images / "scene_diagnostic_top.png").write_bytes(PNG)
    if view:
        (images / ("scene_diagnostic_" + view + "_human_view.png")).write_bytes(PNG)
    dump(images / "render_summary.json", {})
    return case, scene


def failure(logs, case_id, error, *, reason="execute_failed", finish=NOW - timedelta(minutes=20)):
    case = logs / case_id
    case.mkdir(parents=True, exist_ok=True)
    (case / "FAILED").write_text(reason + "\n", encoding="utf-8")
    stamp(case / "execute.finished", finish)
    (case / "execute.log").write_text("noise\n" + error + "\n", encoding="utf-8")
    return case


@pytest.fixture
def sample(tmp_path):
    a, b, dataset, out = (tmp_path / n for n in ("h1", "h2", "dataset", "out"))
    success(a, dataset, "queue_000001")
    success(b, dataset, "queue_000001", seconds=1200, plan="plan_B", view=None,
            finish=NOW - timedelta(minutes=5), pointer=False)
    failure(a, "queue_000002", json.dumps({"error": "missing /nas/jobs/123/asset_456.blend at index 42"}))
    failure(b, "queue_000002", json.dumps({"error": "missing /nas/jobs/999/asset_789.blend at index 73"}))
    dump(a / "queue_000003" / "worker_meta.json", {"seed": 11})
    stamp(a / "queue_000003" / "prepare.started", NOW)
    dump(b / "queue_000004" / "ORPHANED.json", {"recorded_at": NOW.isoformat()})
    dump(a / "queue_state.json", {
        "launched": 3, "next_index": 4,
        "completed": [{"case_id": "queue_000001", "status": "success", "time": NOW.isoformat()}],
        "slots": [{"slot": "gpu0", "case": "queue_000003"},
                  {"slot": "gpu1", "case": "queue_000001"}, {"slot": "gpu2", "case": "idle"}],
    })
    b.mkdir(exist_ok=True)
    (b / "queue_state.json").write_text('{"slots": [', encoding="utf-8")
    dump(b / "queue_000005" / "worker_meta.json", [])
    (b / "queue_000005" / "SUCCESS.json").write_text('{"dataset_dir":', encoding="utf-8")
    return a, b, dataset, out


def test_statistics_html_and_images(sample):
    module = load_dashboard()
    a, b, dataset, out = sample
    dash = module.Dashboard({"node-1": a, "node-2": b}, dataset, out, target=10,
                            title="采集 <实时> 看板", thumb_width=480)
    status = dash.refresh(now=NOW)
    saved = json.loads((out / "status.json").read_text())
    assert saved == status
    totals = status["totals"]
    assert [totals[k] for k in ("success", "failed", "running", "orphaned")] == [2, 2, 1, 1]
    assert totals["success_rate"] == 0.5
    assert totals["progress_percent"] == 20
    assert totals["throughput_per_hour"] == 2
    assert totals["eta"] == (NOW + timedelta(hours=4)).isoformat()
    machines = {m["name"]: m for m in status["machines"]}
    assert machines["node-1"]["busy_slots"] == 1
    assert machines["node-1"]["completed_last_hour"] == 2
    assert machines["node-2"]["duration_median_seconds"] == 1200
    assert machines["node-2"]["duration_p90_seconds"] == 1200
    assert status["stage_duration_medians_seconds"]["prepare"] == 50
    assert sum(h["success"] for h in status["hourly"]) == 2
    assert sum(h["failed"] for h in status["hourly"]) == 2
    reasons = status["failure_reasons"]
    assert len(reasons) == 1 and reasons[0]["reason"] == "execute_failed"
    assert reasons[0]["count"] == 2
    assert reasons[0]["errors"][0]["count"] == 2
    assert reasons[0]["errors"][0]["example"]["case_id"] == "queue_000002"
    gallery = status["recent_successes"]
    assert len(gallery) == 2 and gallery[0]["machine"] == "node-2"
    assert gallery[0]["plan_id"] == "plan_B"
    assert gallery[0]["area_m2"] == 88.5
    assert "diagnostic_top" in gallery[0]["image_source"]
    assert "living_human_view" in gallery[1]["image_source"]
    for item in gallery:
        assert (out / item["image"]).read_bytes() == PNG
        assert (out / item["thumbnail"]).is_file()
        assert item["case_id"] in item["image"]
    assert gallery[0]["image"] != gallery[1]["image"]
    html = (out / "index.html").read_text()
    for label in ("总进度", "成功率", "最近 1 小时", "预计完成", "页面生成时间", "孤儿",
                  "P90", "忙碌槽位", "按小时趋势", "失败原因", "阶段耗时", "最近成功场景"):
        assert label in html
    assert '<meta http-equiv="refresh" content="60">' in html
    assert "<svg" in html and "采集 &lt;实时&gt; 看板" in html
    assert "https://" not in html and "<script src=" not in html


def test_cache_invalidates_completed_cases_and_handles_partial_queue(sample, monkeypatch):
    module = load_dashboard()
    a, b, dataset, out = sample
    dash = module.Dashboard({"a": a, "b": b}, dataset, out)
    dash.refresh(now=NOW)
    original = module.read_json
    reads = []

    def track(path):
        reads.append(Path(path))
        return original(path)

    monkeypatch.setattr(module, "read_json", track)
    status = dash.refresh(now=NOW)
    assert not any(p.name == "SUCCESS.json" and p.parent.name == "queue_000001" for p in reads)
    before = (out / status["recent_successes"][0]["image"]).stat().st_mtime_ns
    (a / "queue_state.json").write_text('{"completed":', encoding="utf-8")
    failure(b, "queue_000002", "RuntimeError: replacement error 99")
    stamp(a / "queue_000001" / "render.finished", NOW - timedelta(minutes=1))
    status = dash.refresh(now=NOW)
    assert status["machines"][0]["busy_slots"] == 1
    assert status["recent_successes"][0]["machine"] == "a"
    assert status["machines"][0]["duration_median_seconds"] == 1140
    assert len(status["failure_reasons"][0]["errors"]) == 2
    previous_image = next(i for i in status["recent_successes"] if i["machine"] == "b")
    assert (out / previous_image["image"]).stat().st_mtime_ns == before


def test_retains_only_images_for_latest_fifty_and_gallery_twelve(tmp_path, monkeypatch):
    module = load_dashboard()
    monkeypatch.setattr(module, "Image", None)
    logs, dataset, out = (tmp_path / n for n in ("logs", "dataset", "out"))
    for i in range(52):
        _, scene = success(logs, dataset, "queue_%06d" % i,
                           finish=NOW - timedelta(minutes=52 - i), view="bedroom")
        (scene / "renders" / "presentation" / "scene_diagnostic_top.png").unlink()
    dash = module.Dashboard({"host": logs}, dataset, out)
    first = dash.refresh(now=NOW)
    assert len(first["recent_successes"]) == 50
    assert "bedroom_human_view" in first["recent_successes"][0]["image_source"]
    images = list((out / "img").iterdir())
    assert len(images) == 100
    assert not any("queue_000000" in p.name or "queue_000001" in p.name for p in images)
    assert (out / "index.html").read_text().count('class="gallery-item"') == 12
    old_image = out / first["recent_successes"][-1]["image"]
    success(logs, dataset, "queue_999999", finish=NOW)
    second = dash.refresh(now=NOW)
    assert second["totals"]["success"] == 53
    assert len(list((out / "img").iterdir())) == 100
    assert not old_image.exists()
    assert not list(out.rglob("*.tmp"))


def test_cli_interval_zero_exits_and_invalid_options_are_rejected(sample):
    a, b, dataset, out = sample
    args = [sys.executable, str(SCRIPT), "--log-root", "h1=" + str(a),
            "--log-root", "h2=" + str(b), "--dataset", str(dataset), "--out", str(out),
            "--interval", "0", "--target", "1000", "--title", "批量采集"]
    result = subprocess.run(args, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert (out / "index.html").is_file() and (out / "status.json").is_file()
    for extra in (["--interval", "-1"], ["--thumb-width", "0"], ["--target", "0"],
                  ["--log-root", "invalid"], ["--interval", "nan"]):
        result = subprocess.run(args + extra, capture_output=True, text=True, timeout=20)
        assert result.returncode == 2


def test_missing_inputs_queue_only_records_and_zero_throughput(tmp_path):
    module = load_dashboard()
    logs, dataset, out = (tmp_path / n for n in ("logs", "dataset", "out"))
    dash = module.Dashboard({"host": logs}, dataset, out)
    status = dash.refresh(now=NOW)
    assert status["totals"]["success"] == status["totals"]["running"] == 0
    assert status["totals"]["eta"] is None
    dump(logs / "queue_state.json", {
        "completed": [{"case_id": "queue_1", "status": "success", "time": "2026-11-24T09:00:00Z"},
                      {"case_id": "queue_1", "status": "success", "time": "2026-11-24T09:00:00Z"},
                      {"case_id": "queue_2", "status": "failed", "time": "invalid"},
                      {"case_id": "bad", "status": []}, {"case_id": "bad2", "status": {}}, None],
        "slots": [None, {"slot": "gpu0", "case": "queue_3"}, {"case": "-"}],
    })
    status = dash.refresh(now=NOW)
    assert status["totals"]["success"] == 1
    assert status["totals"]["failed"] == 1
    assert status["totals"]["running"] == 1
    assert status["totals"]["throughput_per_hour"] == 0
    assert status["totals"]["eta"] is None


def test_thumbnail_width_and_partial_image_retry(tmp_path):
    module = load_dashboard()
    if module.Image is None:
        pytest.skip("Pillow unavailable")
    logs, dataset, out = (tmp_path / n for n in ("logs", "dataset", "out"))
    _, scene = success(logs, dataset, "queue_000001")
    source = scene / "renders" / "presentation" / "scene_diagnostic_living_human_view.png"
    module.Image.new("RGB", (1200, 800), "red").save(source)
    dash = module.Dashboard({"host": logs}, dataset, out, thumb_width=480)
    status = dash.refresh(now=NOW)
    with module.Image.open(out / status["recent_successes"][0]["thumbnail"]) as image:
        assert image.size == (480, 320)
    # Originals stay byte-for-byte intact; partial sources must be retried later.
    assert (out / status["recent_successes"][0]["image"]).read_bytes() == source.read_bytes()
    complete = source.read_bytes()
    (scene / "renders" / "presentation" / "scene_diagnostic_top.png").unlink()
    source.write_bytes(b"partial png")
    for image in (out / "img").iterdir():
        image.unlink()
    dash.refresh(now=NOW)
    assert len(list((out / "img").iterdir())) == 0
    source.write_bytes(complete)
    dash.refresh(now=NOW)
    assert len(list((out / "img").iterdir())) == 2


def test_terminal_time_prefers_queue_over_marker_mtime_and_recovers_partial_success(tmp_path):
    module = load_dashboard()
    logs, dataset, out = (tmp_path / n for n in ("logs", "dataset", "out"))
    case = logs / "queue_000001"
    dump(case / "SUCCESS.json", {"dataset_dir": "missing"})
    dump(logs / "queue_state.json", {
        "completed": [{"case_id": case.name, "status": "success", "time": "2026-11-24T09:00:00Z"}],
        "slots": [],
    })
    dash = module.Dashboard({"host": logs}, dataset, out)
    status = dash.refresh(now=NOW)
    assert status["totals"]["throughput_per_hour"] == 0
    assert status["cases"][0]["completed_at"] == "2026-11-24T09:00:00+00:00"
    # The queue can lag behind markers; completing a half-written marker must be noticed.
    dump(logs / "queue_state.json", {"completed": [], "slots": []})
    case2 = logs / "queue_000002"
    case2.mkdir()
    (case2 / "SUCCESS.json").write_text('{"dataset_dir":', encoding="utf-8")
    assert dash.refresh(now=NOW)["totals"]["success"] == 1
    dump(case2 / "SUCCESS.json", {})
    assert dash.refresh(now=NOW)["totals"]["success"] == 2


def test_copied_images_survive_temporarily_missing_dataset(sample):
    module = load_dashboard()
    a, b, dataset, out = sample
    dash = module.Dashboard({"a": a, "b": b}, dataset, out)
    before = dash.refresh(now=NOW)["recent_successes"]
    dataset.rename(dataset.with_name("dataset-unavailable"))
    after = dash.refresh(now=NOW)["recent_successes"]
    assert [c["image"] for c in before] == [c["image"] for c in after]
    assert all((out / c["image"]).is_file() for c in after)


def test_percentiles_top_three_errors_and_atomic_replacement(tmp_path, monkeypatch):
    module = load_dashboard()
    logs, dataset, out = (tmp_path / n for n in ("logs", "dataset", "out"))
    for i, seconds in enumerate((100, 200, 300, 400)):
        success(logs, dataset, "queue_%06d" % i, seconds=seconds)
    for i, error in enumerate(("alpha", "alpha", "beta", "gamma", "delta")):
        failure(logs, "queue_%06d" % (i + 10), "ValueError: " + error)
    original_replace = module.os.replace
    replaced = []

    def replace(source, destination):
        source, destination = Path(source), Path(destination)
        assert source.parent == destination.parent
        assert source.suffix == ".tmp"
        if destination.name == "status.json":
            assert json.loads(source.read_text())["totals"]["success"] == 4
        replaced.append(destination.name)
        original_replace(source, destination)

    monkeypatch.setattr(module.os, "replace", replace)
    status = module.Dashboard({"host": logs}, dataset, out, target=4).refresh(now=NOW)
    assert status["machines"][0]["duration_median_seconds"] == 250
    assert status["machines"][0]["duration_p90_seconds"] == 370
    assert len(status["failure_reasons"][0]["errors"]) == 3
    assert status["failure_reasons"][0]["errors"][0]["count"] == 2
    assert status["totals"]["eta"] == NOW.isoformat()
    assert "status.json" in replaced and "index.html" in replaced
    assert len([p for p in replaced if p.endswith(".png")]) == 8


def test_higher_priority_view_arriving_later_replaces_cached_top_image(tmp_path):
    module = load_dashboard()
    if module.Image is None:
        pytest.skip("Pillow unavailable")
    logs, dataset, out = (tmp_path / n for n in ("logs", "dataset", "out"))
    _, scene = success(logs, dataset, "queue_000001", view=None)
    dash = module.Dashboard({"host": logs}, dataset, out)
    first = dash.refresh(now=NOW)["recent_successes"][0]
    old = (out / first["image"]).read_bytes()
    living = scene / "renders" / "presentation" / "scene_diagnostic_living_human_view.png"
    living.write_bytes(b"partial png")
    assert dash.refresh(now=NOW)["recent_successes"][0]["image"] == first["image"]
    module.Image.new("RGB", (800, 600), "blue").save(living)
    # This must work across a restart as well as within one refresh loop.
    dash = module.Dashboard({"host": logs}, dataset, out)
    second = dash.refresh(now=NOW)["recent_successes"][0]
    assert "living_human_view" in second["image_source"]
    assert (out / second["image"]).read_bytes() != old
    assert (out / second["image"]).read_bytes() == living.read_bytes()
    with module.Image.open(out / second["thumbnail"]) as image:
        assert image.getpixel((0, 0)) == (0, 0, 255)


def test_long_hourly_history_keeps_svg_labels_readable():
    module = load_dashboard()
    hourly = [{"hour": (NOW - timedelta(hours=i)).isoformat(), "success": 1,
               "failed": 1, "success_rate": 0.5} for i in range(168)]
    svg = module.trend_svg(hourly)
    assert 'style="min-width:5466px"' in svg
