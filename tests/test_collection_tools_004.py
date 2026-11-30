import json
import os
import importlib.util
import subprocess
import sys
import time
from pathlib import Path

import pytest


ROOT = (Path(__file__).resolve().parents[1] / 'src')
COLLECTION = ROOT.parent / "tools" / "collection"
COLLECT = COLLECTION / "collect_one.py"
QUEUE = COLLECTION / "collection_queue.py"


def load_collection_queue(name="collection_queue_004"):
    spec = importlib.util.spec_from_file_location(name, QUEUE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_config(tmp_path, **overrides):
    values = {
        "blender": str(tmp_path / "blender"),
        "rootfs": str(tmp_path / "rootfs"),
        "runtime_template": str(tmp_path / "runtime.json"),
        "collision_frame_mappings": str(tmp_path / "collision.json"),
        "prepared_asset_pool": str(tmp_path / "prepared.sqlite3"),
        "supplemental_prepared_pool": str(tmp_path / "supplemental.sqlite3"),
        "prepared_cache": str(tmp_path / "prepared-cache.sqlite3"),
        "retrieval_index": str(tmp_path / "retrieval.sqlite3"),
        "appearance_index": str(tmp_path / "appearance.sqlite3"),
        "attribute_release": str(tmp_path / "attributes.json"),
        "mdl_sdk_root": str(tmp_path / "mdl-sdk"),
        "mdl_sdk_python": str(tmp_path / "sdk-python"),
        "material_artifact_index": str(tmp_path / "materials.json"),
        "artifact_cache_root": str(tmp_path / "artifacts"),
        "library": str(tmp_path / "library.json"),
        "digest_cache": str(tmp_path / "digest"),
        "rplan_seeds": str(tmp_path / "library.json"),
        "presentation_samples": 32,
        "environment": {},
        "min_free_gb": 0,   # 030 disk guard: these tests must not depend on the developer machine's free space
    }
    values.update(overrides)
    for key in ("library", "rplan_seeds"):
        path_value = Path(values[key])
        path_value.parent.mkdir(parents=True, exist_ok=True)
        if not path_value.exists():
            path_value.write_text(json.dumps({"plans": [{"plan_id": "plan"}]}), encoding="utf-8")
    path = tmp_path / "host_config.json"
    path.write_text(json.dumps(values), encoding="utf-8")
    return path


def run_collect(config, tmp_path, *extra):
    return subprocess.run(
        [sys.executable, str(COLLECT), "--config", str(config), "--case-id", "case-001",
         "--seed", "7", "--dataset", str(tmp_path / "dataset"), "--log-root",
         str(tmp_path / "logs"), *extra],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )


def test_help_is_available():
    result = subprocess.run([sys.executable, str(COLLECT), "--help"], text=True, capture_output=True)
    assert result.returncode == 0
    assert "--config" in result.stdout


def test_dry_run_expands_config_and_uses_workflow_render_without_profile(tmp_path):
    config = write_config(tmp_path, **{
        "blender": "${RHG_TEST_BLENDER}",
        "rootfs": "${RHG_TEST_ROOTFS}",
        "residential_profile": "",
    })
    env = os.environ.copy()
    env.update(RHG_TEST_BLENDER=str(tmp_path / "expanded-blender"), RHG_TEST_ROOTFS=str(tmp_path / "expanded-rootfs"))
    result = subprocess.run(
        [sys.executable, str(COLLECT), "--config", str(config), "--case-id", "case-001",
         "--seed", "7", "--dataset", str(tmp_path / "dataset"), "--log-root",
         str(tmp_path / "logs"), "--dry-run"],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    commands = (tmp_path / "logs" / "case-001" / "dry_run_commands.txt").read_text()
    assert "scene_workflow.py" in commands and "render" in commands
    assert "--residential-profile" not in commands
    assert str(tmp_path / "expanded-rootfs") in commands
    assert str(tmp_path / "expanded-blender") in commands
    assert not (ROOT / "engine" / "runs" / "case-001").exists()


def test_dry_run_default_build_shell_description_has_no_room_requirements(tmp_path):
    config = write_config(tmp_path)
    result = run_collect(config, tmp_path, "--dry-run")
    assert result.returncode == 0, result.stderr
    commands = (tmp_path / "logs" / "case-001" / "dry_run_commands.txt").read_text()
    build_command = next(line for line in commands.splitlines() if "build-shell" in line)
    assert "--description '生成完整住宅场景。'" in build_command
    assert all(room not in build_command for room in ("客厅", "餐厅", "厨房", "卫生间", "卧室", "阳台"))


def test_default_description_parses_without_explicit_room_requirements():
    spec = importlib.util.spec_from_file_location("collect_one_004_default_description", COLLECT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from scene_input import parse_text_requirements

    requirements = parse_text_requirements(module.DEFAULT_DESCRIPTION)
    assert module.DEFAULT_DESCRIPTION == "生成完整住宅场景。"
    assert requirements["required_room_types"] == []
    assert requirements["bedroom_count"] is None
    assert requirements["room_counts"] == {}


@pytest.mark.parametrize("extra,expected_audit", [((), "1800.0"), (("--gpu", "0"), "900.0")])
def test_dry_run_uses_device_render_budget_defaults(tmp_path, extra, expected_audit):
    config = write_config(tmp_path)
    result = run_collect(config, tmp_path, "--dry-run", *extra)
    assert result.returncode == 0, result.stderr
    commands = (tmp_path / "logs" / "case-001" / "dry_run_commands.txt").read_text()
    assert f"--time-budget-s {expected_audit}" in commands
    assert "--deadline-s 900.0" in commands


def test_dry_run_uses_configured_render_budgets(tmp_path):
    config = write_config(tmp_path, audit_time_budget_s=321.5, presentation_deadline_s=654.25)
    result = run_collect(config, tmp_path, "--dry-run", "--gpu", "0")
    assert result.returncode == 0, result.stderr
    commands = (tmp_path / "logs" / "case-001" / "dry_run_commands.txt").read_text()
    assert "--time-budget-s 321.5" in commands
    assert "--deadline-s 654.25" in commands


def test_library_override_sets_rplan_env_without_asset_library_root(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("collect_one_004_library_env", COLLECT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = json.loads(write_config(tmp_path).read_text())
    monkeypatch.delenv("RHG_LIBRARY_ROOT", raising=False)
    monkeypatch.delenv("RHG_ASSET_LIBRARY_ROOT", raising=False)
    override = tmp_path / "override.json"
    override.write_text(json.dumps({"plans": [{"plan_id": "override"}]}), encoding="utf-8")
    env = module._env(
        config, case_id="case-001", case=tmp_path / "case", log=tmp_path / "log",
        gpu=None, library=str(override), cache=tmp_path / "digest",
    )
    assert env["RHG_RPLAN_SEEDS"] == str(override)
    assert "RHG_LIBRARY_ROOT" not in env
    assert "RHG_ASSET_LIBRARY_ROOT" not in env


def test_asset_library_root_is_exported_only_when_configured(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("collect_one_004_asset_root", COLLECT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = json.loads(write_config(tmp_path, asset_library_root=str(tmp_path / "assets")).read_text())
    monkeypatch.delenv("RHG_LIBRARY_ROOT", raising=False)
    monkeypatch.delenv("RHG_ASSET_LIBRARY_ROOT", raising=False)
    env = module._env(
        config, case_id="case-001", case=tmp_path / "case", log=tmp_path / "log",
        gpu=None, library=config["library"], cache=tmp_path / "digest",
    )
    assert env["RHG_LIBRARY_ROOT"] == str((tmp_path / "assets").resolve())
    assert "RHG_ASSET_LIBRARY_ROOT" not in env


def test_library_and_rplan_seeds_conflict_is_rejected(tmp_path):
    library = tmp_path / "library.json"
    seeds = tmp_path / "rplan.json"
    config = write_config(tmp_path, library=str(library), rplan_seeds=str(seeds))
    result = run_collect(config, tmp_path, "--dry-run")
    assert result.returncode != 0
    assert "library" in result.stderr and "rplan_seeds" in result.stderr


def test_profile_adds_profile_and_prepare_budgets(tmp_path):
    config = write_config(tmp_path, residential_profile="balanced_visual_v1")
    env = os.environ.copy()
    result = subprocess.run(
        [sys.executable, str(COLLECT), "--config", str(config), "--case-id", "case-profile",
         "--seed", "7", "--dataset", str(tmp_path / "dataset"), "--log-root",
         str(tmp_path / "logs"), "--dry-run"],
        cwd=ROOT, env=env, text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    commands = (tmp_path / "logs" / "case-profile" / "dry_run_commands.txt").read_text()
    assert "--residential-profile balanced_visual_v1" in commands
    assert "--retrieval-rounds 8" in commands
    assert "--preparation-budget 64" in commands


def test_missing_required_config_field_is_clear(tmp_path):
    config = write_config(tmp_path)
    data = json.loads(config.read_text())
    data.pop("runtime_template")
    config.write_text(json.dumps(data))
    result = run_collect(config, tmp_path, "--dry-run")
    assert result.returncode != 0
    assert "runtime_template" in result.stderr


def test_package_scene_prefers_execution_summary_directory(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("package_scene_004", COLLECTION / "package_scene.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    output = tmp_path / "native-output"
    scene = output / "generated" / "fullhome_asset_v16_000"
    scene.mkdir(parents=True)
    manifest = scene / "composition_manifest.runtime.json"
    manifest.write_text(json.dumps({
        "floor_plan": {"plan_id": "plan", "rplan_conversion": {"target_area_m2": 80}, "rooms": []}
    }))
    (scene / "scene.blend").write_bytes(b"blend")
    (tmp_path / "execution_summary.json").write_text(json.dumps({
        "final_output": str(output), "geometry_passed": True, "output_contract_passed": True
    }))
    assert module.find_scene(tmp_path)[1] == manifest


def _write_final_output_with_multiple_manifests(tmp_path):
    output = tmp_path / "layout_recovery/attempt_002/execution"
    summary_manifest = _write_scene_manifest(
        output / "generated/fullhome_asset_v16_000", scene_id="summary"
    )
    chain_manifest = _write_scene_manifest(
        output / "chain/round_01/attempt_01/generated/fullhome_asset_v16_000",
        scene_id="chain",
    )
    (output / "chain/result.json").write_text(json.dumps({
        "generated_manifest": str(chain_manifest),
        "full_geometry_passed": None,
        "geometry_passed": True,
        "output_contract_passed": True,
    }))
    (tmp_path / "execution_summary.json").write_text(json.dumps({
        "final_output": str(output),
        "geometry_passed": True,
        "output_contract_passed": True,
    }))
    return output, summary_manifest, chain_manifest


def test_package_scene_prefers_final_output_chain_result_over_summary_glob(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("package_scene_004_chain", COLLECTION / "package_scene.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _, summary_manifest, chain_manifest = _write_final_output_with_multiple_manifests(tmp_path)
    assert summary_manifest != chain_manifest
    assert module.find_scene(tmp_path)[1] == chain_manifest


def _write_scene_manifest(directory, *, scene_id="scene-001"):
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory / "composition_manifest.runtime.json"
    manifest.write_text(json.dumps({
        "scene_id": scene_id,
        "floor_plan": {"plan_id": "plan", "rplan_conversion": {"target_area_m2": 80}, "rooms": []},
    }))
    (directory / f"{scene_id}.blend").write_bytes(b"blend")
    return manifest


def test_package_scene_manifest_arg_and_recovery_attempt_selection(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("package_scene_004b", COLLECTION / "package_scene.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    explicit = _write_scene_manifest(tmp_path / "explicit")
    (explicit.parent / "original_template.blend").write_bytes(b"template")
    selected = module.find_scene(tmp_path, manifest=explicit)
    assert selected[1] == explicit and selected[3] == "manifest_arg"
    failed = tmp_path / "layout_recovery/attempt_001/execution/chain"
    successful = tmp_path / "layout_recovery/attempt_002/execution/chain"
    failed_manifest = _write_scene_manifest(failed / "generated/fullhome_asset_v16_000", scene_id="failed")
    successful_manifest = _write_scene_manifest(successful / "generated/fullhome_asset_v16_000", scene_id="successful")
    (failed / "result.json").write_text(json.dumps({
        "generated_manifest": str(failed_manifest), "geometry_passed": True, "output_contract_passed": False
    }))
    (successful / "result.json").write_text(json.dumps({
        "generated_manifest": str(successful_manifest), "geometry_passed": True, "output_contract_passed": True
    }))
    assert module.find_scene(tmp_path)[1] == successful_manifest


def test_package_scene_failed_summary_does_not_reenter_via_glob(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("package_scene_004c", COLLECTION / "package_scene.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    output = tmp_path / "execution"
    manifest = _write_scene_manifest(output / "chain/generated/fullhome_asset_v16_000")
    (output / "chain/result.json").write_text(json.dumps({
        "generated_manifest": str(manifest), "geometry_passed": True, "output_contract_passed": True
    }))
    (tmp_path / "execution_summary.json").write_text(json.dumps({
        "final_output": str(output), "geometry_passed": False, "output_contract_passed": False
    }))
    with pytest.raises(FileNotFoundError):
        module.find_scene(tmp_path)


def test_select_scene_manifest_uses_summary_final_output(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("select_scene_004", COLLECTION / "select_scene_manifest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    output = tmp_path / "execution"
    manifest = _write_scene_manifest(output / "generated/fullhome_asset_v16_000")
    (tmp_path / "execution_summary.json").write_text(json.dumps({
        "final_output": str(output), "geometry_passed": True, "output_contract_passed": True
    }))
    assert module.select(tmp_path)[3] == manifest


def test_select_scene_manifest_prefers_final_output_chain_result_over_multiple_manifests(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("select_scene_004_chain", COLLECTION / "select_scene_manifest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _, summary_manifest, chain_manifest = _write_final_output_with_multiple_manifests(tmp_path)
    assert summary_manifest != chain_manifest
    assert module.select(tmp_path)[3] == chain_manifest


def test_select_scene_manifest_excludes_summary_failed_final_output(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("select_scene_004_rejected", COLLECTION / "select_scene_manifest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    output = tmp_path / "layout_recovery/attempt_002/execution"
    manifest = _write_scene_manifest(
        output / "chain/round_01/attempt_01/generated/fullhome_asset_v16_000",
        scene_id="rejected",
    )
    (output / "chain/result.json").write_text(json.dumps({
        "generated_manifest": str(manifest),
        "geometry_passed": True,
        "output_contract_passed": True,
    }))
    (tmp_path / "execution_summary.json").write_text(json.dumps({
        "final_output": str(output),
        "geometry_passed": False,
        "output_contract_passed": True,
    }))
    assert module.select(tmp_path) is None


def test_package_scene_cli_accepts_manifest(tmp_path):
    manifest = _write_scene_manifest(tmp_path / "scene")
    worker = tmp_path / "worker_meta.json"
    worker.write_text(json.dumps({
        "floorplan_library": {"path": "test-output/floorplans.json", "sha256": "abc"},
    }))
    result = subprocess.run([
        sys.executable, str(COLLECTION / "package_scene.py"), "--case", str(tmp_path / "case"),
        "--dataset", str(tmp_path / "dataset"), "--manifest", str(manifest),
        "--worker-meta", str(worker),
    ], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["selected_by"] == "manifest_arg"
    info = json.loads((Path(receipt["dest"]) / "rp1_scene_info.json").read_text())
    assert info["floorplan_library"]["sha256"] == "abc"


def fake_collector(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("collect_one_004", COLLECT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    tree = tmp_path / "fake-tree"
    workflow = tree / "scene_workflow.py"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        """import json, os, sys
import time
from pathlib import Path
stage = sys.argv[1]
case = Path(sys.argv[sys.argv.index('--case') + 1])
if os.environ.get('RHG_COLLECTION_MOCK_FAIL_STAGE') == stage:
    raise SystemExit(7)
if stage == 'build-shell':
    scene = case / 'layout/fullhome_asset_v16_000'
    scene.mkdir(parents=True, exist_ok=True)
    (scene / 'composition_manifest.runtime.json').write_text(json.dumps({'floor_plan': {'plan_id': os.environ.get('RHG_COLLECTION_MOCK_BUILD_PLAN_ID', 'plan'), 'rooms': []}}))
    (scene / 'shell.blend').write_bytes(b'shell')
    (case / 'scene_input.json').write_text(json.dumps({'description': 'fixture'}))
elif stage == 'execute':
    scene = case / 'execution/chain/generated/fullhome_asset_v16_000'
    scene.mkdir(parents=True, exist_ok=True)
    (scene / 'composition_manifest.runtime.json').write_text(json.dumps({'scene_id': 'scene', 'floor_plan': {'plan_id': 'plan', 'rplan_conversion': {'target_area_m2': 80}, 'rooms': []}}))
    (scene / 'scene.blend').write_bytes(b'blend')
    (case / 'execution/chain/result.json').write_text(json.dumps({'generated_manifest': str(scene / 'composition_manifest.runtime.json'), 'geometry_passed': True, 'output_contract_passed': True}))
elif stage == 'render':
    output = Path(sys.argv[sys.argv.index('--output') + 1])
    output.mkdir(parents=True, exist_ok=True)
    (output / 'render_summary.json').write_text('{}')
    (output / 'view.png').write_bytes(b'image')
    role = output.name.upper()
    marker_dir = os.environ.get('RHG_COLLECTION_MOCK_RENDER_MARKER_DIR')
    if marker_dir:
        marker = Path(marker_dir)
        marker.mkdir(parents=True, exist_ok=True)
        (marker / f'{role}.started').write_text(str(time.time()))
    time.sleep(float(os.environ.get(f'RHG_COLLECTION_MOCK_{role}_SLEEP_S', '0')))
    if marker_dir:
        (Path(marker_dir) / f'{role}.finished').write_text(str(time.time()))
    rc = os.environ.get(f'RHG_COLLECTION_MOCK_{role}_RC',
                        os.environ.get('RHG_COLLECTION_MOCK_RENDER_RC', '0'))
    raise SystemExit(int(rc))
""",
        encoding="utf-8",
    )
    blender = tmp_path / "blender"
    blender.write_text(
        """#!/usr/bin/env python3
import os, sys
import time
from pathlib import Path
output = Path(sys.argv[sys.argv.index('--output') + 1])
output.mkdir(parents=True, exist_ok=True)
role = output.name.upper()
marker_dir = os.environ.get('RHG_COLLECTION_MOCK_RENDER_MARKER_DIR')
if marker_dir:
    marker = Path(marker_dir)
    marker.mkdir(parents=True, exist_ok=True)
    (marker / f'{role}.started').write_text(str(time.time()))
time.sleep(float(os.environ.get(f'RHG_COLLECTION_MOCK_{role}_SLEEP_S', '0')))
if marker_dir:
    (Path(marker_dir) / f'{role}.finished').write_text(str(time.time()))
rc = os.environ.get(f'RHG_COLLECTION_MOCK_{role}_RC',
                    os.environ.get('RHG_COLLECTION_MOCK_RENDER_RC', '0'))
raise SystemExit(int(rc))
""",
        encoding="utf-8",
    )
    blender.chmod(0o755)
    config = write_config(tmp_path, blender=str(blender))
    module.CODE_ROOT = tree
    module.WORKFLOW = workflow
    module.AUDIT_RENDERER = tree / "render_wholehouse.py"
    module.AUDIT_RENDERER.write_text("# mock", encoding="utf-8")
    module.shutil.which = lambda _name: None
    return module, config


def record_render_stage_calls(module, monkeypatch):
    timeline = {}
    original = module._run_stage

    def timed(name, command, *, log, env, cwd):
        if name in {"render_audit", "render_presentation"}:
            timeline[f"{name}.started"] = time.monotonic()
        rc = original(name, command, log=log, env=env, cwd=cwd)
        if name in {"render_audit", "render_presentation"}:
            timeline[f"{name}.finished"] = time.monotonic()
        return rc

    monkeypatch.setattr(module, "_run_stage", timed)
    return timeline


@pytest.mark.parametrize("stage,expected", [("build-shell", 1), ("prepare", 2), ("execute", 3)])
def test_stage_failure_writes_failed_and_returns_stage_code(tmp_path, monkeypatch, stage, expected):
    module, config = fake_collector(tmp_path, monkeypatch)
    config_data = json.loads(config.read_text())
    config_data["environment"] = {"RHG_COLLECTION_MOCK_FAIL_STAGE": stage}
    config.write_text(json.dumps(config_data))
    args = module.parser().parse_args(["--config", str(config), "--case-id", "case-001", "--seed", "7",
                                       "--dataset", str(tmp_path / "dataset"), "--log-root", str(tmp_path / "logs")])
    result = module.collect(args)
    assert result == expected
    log = tmp_path / "logs" / "case-001"
    assert (log / "FAILED").is_file()
    assert (log / f"{stage.replace('-', '_')}.rc").read_text().strip() != "0"


def test_render_failure_returns_six_and_writes_render_failed(tmp_path, monkeypatch):
    module, config = fake_collector(tmp_path, monkeypatch)
    config_data = json.loads(config.read_text())
    config_data["environment"] = {"RHG_COLLECTION_MOCK_RENDER_RC": "9"}
    config.write_text(json.dumps(config_data))
    args = module.parser().parse_args(["--config", str(config), "--case-id", "case-001", "--seed", "7",
                                       "--dataset", str(tmp_path / "dataset"), "--log-root", str(tmp_path / "logs")])
    result = module.collect(args)
    assert result == 6
    log = tmp_path / "logs" / "case-001"
    assert (log / "FAILED").is_file()
    assert (log / "RENDER_FAILED.json").is_file()


def test_render_stages_run_in_parallel(tmp_path, monkeypatch):
    module, config = fake_collector(tmp_path, monkeypatch)
    timeline = record_render_stage_calls(module, monkeypatch)
    config_data = json.loads(config.read_text())
    config_data.update(audit_render=True)
    config_data["environment"] = {
        "RHG_COLLECTION_MOCK_AUDIT_SLEEP_S": "0.45",
        "RHG_COLLECTION_MOCK_PRESENTATION_SLEEP_S": "0.15",
    }
    config.write_text(json.dumps(config_data))
    args = module.parser().parse_args(["--config", str(config), "--case-id", "case-001", "--seed", "7",
                                       "--dataset", str(tmp_path / "dataset"), "--log-root", str(tmp_path / "logs")])
    assert module.collect(args) == 0
    audit_started = timeline["render_audit.started"]
    audit_finished = timeline["render_audit.finished"]
    presentation_started = timeline["render_presentation.started"]
    presentation_finished = timeline["render_presentation.finished"]
    assert presentation_started < audit_finished
    audit_duration = audit_finished - audit_started
    presentation_duration = presentation_finished - presentation_started
    render_span = max(audit_finished, presentation_finished) - min(audit_started, presentation_started)
    assert abs(audit_started - presentation_started) < 0.1
    assert render_span < max(audit_duration, presentation_duration) + 0.1


def test_render_parallel_can_be_disabled(tmp_path, monkeypatch):
    module, config = fake_collector(tmp_path, monkeypatch)
    timeline = record_render_stage_calls(module, monkeypatch)
    config_data = json.loads(config.read_text())
    config_data.update(audit_render=True, render_parallel=False)
    config_data["environment"] = {
        "RHG_COLLECTION_MOCK_AUDIT_SLEEP_S": "0.15",
        "RHG_COLLECTION_MOCK_PRESENTATION_SLEEP_S": "0.05",
    }
    config.write_text(json.dumps(config_data))
    args = module.parser().parse_args(["--config", str(config), "--case-id", "case-001", "--seed", "7",
                                       "--dataset", str(tmp_path / "dataset"), "--log-root", str(tmp_path / "logs")])
    assert module.collect(args) == 0
    audit_finished = timeline["render_audit.finished"]
    presentation_started = timeline["render_presentation.started"]
    assert presentation_started >= audit_finished


def test_audit_render_can_be_skipped(tmp_path, monkeypatch):
    module, config = fake_collector(tmp_path, monkeypatch)
    config_data = json.loads(config.read_text())
    config_data.update(audit_render=False)
    config_data["environment"] = {
        "RHG_COLLECTION_MOCK_AUDIT_RC": "9",
        "RHG_COLLECTION_MOCK_RENDER_MARKER_DIR": str(tmp_path / "render-events"),
    }
    config.write_text(json.dumps(config_data))
    args = module.parser().parse_args(["--config", str(config), "--case-id", "case-001", "--seed", "7",
                                       "--dataset", str(tmp_path / "dataset"), "--log-root", str(tmp_path / "logs")])
    assert module.collect(args) == 0
    log = tmp_path / "logs" / "case-001"
    status = json.loads((log / "SUCCESS.json").read_text())
    assert status["render_audit_rc"] is None
    assert status["render_presentation_rc"] == 0
    assert (log / "render_audit.rc").read_text().strip() == "skipped"
    assert not (tmp_path / "render-events" / "AUDIT.started").exists()


def test_audit_render_failure_returns_six(tmp_path, monkeypatch):
    module, config = fake_collector(tmp_path, monkeypatch)
    config_data = json.loads(config.read_text())
    config_data["audit_render"] = True
    config_data["environment"] = {"RHG_COLLECTION_MOCK_AUDIT_RC": "9"}
    config.write_text(json.dumps(config_data))
    args = module.parser().parse_args(["--config", str(config), "--case-id", "case-001", "--seed", "7",
                                       "--dataset", str(tmp_path / "dataset"), "--log-root", str(tmp_path / "logs")])
    assert module.collect(args) == 6
    status = json.loads((tmp_path / "logs" / "case-001" / "RENDER_FAILED.json").read_text())
    assert status["render_audit_rc"] == 9
    assert status["render_presentation_rc"] == 0


def test_dry_run_reflects_render_configuration(tmp_path):
    config = write_config(tmp_path, audit_render=False, render_parallel=False)
    result = run_collect(config, tmp_path, "--dry-run")
    assert result.returncode == 0, result.stderr
    commands = (tmp_path / "logs" / "case-001" / "dry_run_commands.txt").read_text()
    assert "audit_render=false" in commands
    assert "render_parallel=false" in commands
    assert "render_audit: skipped" in commands


def test_dry_run_defaults_to_two_presentation_views_and_no_audit_command(tmp_path):
    config = write_config(tmp_path)
    result = run_collect(config, tmp_path, "--dry-run")
    assert result.returncode == 0, result.stderr
    commands = (tmp_path / "logs" / "case-001" / "dry_run_commands.txt").read_text()
    assert "--views diagnostic_top,diagnostic_living_human_view" in commands
    assert "# render_audit: skipped" in commands
    assert "render_wholehouse.py" not in commands


def test_single_plan_mismatch_fails_after_build_shell(tmp_path, monkeypatch):
    module, config = fake_collector(tmp_path, monkeypatch)
    config_data = json.loads(config.read_text())
    config_data["library"] = str(tmp_path / "single-plan.json")
    Path(config_data["library"]).write_text(
        json.dumps({"plans": [{"plan_id": "expected-plan"}]}), encoding="utf-8"
    )
    config_data["rplan_seeds"] = config_data["library"]
    config_data["environment"] = {"RHG_COLLECTION_MOCK_BUILD_PLAN_ID": "actual-plan"}
    config.write_text(json.dumps(config_data))
    args = module.parser().parse_args([
        "--config", str(config), "--case-id", "case-001", "--seed", "7",
        "--dataset", str(tmp_path / "dataset"), "--log-root", str(tmp_path / "logs"),
    ])
    assert module.collect(args) == 1
    log = tmp_path / "logs" / "case-001"
    assert (log / "FAILED").read_text() == "floorplan_mismatch\n"
    assert (log / "prepare.started").exists() is False


def test_success_writes_receipt_and_worker_metadata(tmp_path, monkeypatch):
    module, config = fake_collector(tmp_path, monkeypatch)
    args = module.parser().parse_args(["--config", str(config), "--case-id", "case-001", "--seed", "7",
                                       "--dataset", str(tmp_path / "dataset"), "--log-root", str(tmp_path / "logs")])
    assert module.collect(args) == 0
    log = tmp_path / "logs" / "case-001"
    status = json.loads((log / "SUCCESS.json").read_text())
    assert status["render_audit_rc"] is None
    assert status["render_presentation_rc"] == 0
    meta = json.loads((log / "worker_meta.json").read_text())
    assert meta["code_root"] == str(tmp_path / "fake-tree")
    assert meta["config_sha256"]
    assert meta["floorplan_library"]["path"] == str((tmp_path / "library.json").resolve())
    assert meta["floorplan_library"]["sha256"]
    assert meta["selected_plan_id"] == "plan"
    assert meta["asset_library_root"] is None
    assert meta["audit_time_budget_s"] == 1800.0
    assert meta["presentation_deadline_s"] == 900.0
    assert meta["audit_render"] is False
    assert meta["render_parallel"] is True
    assert meta["audit_render_sampled"] is False
    assert meta["presentation_views"] == ["diagnostic_top", "diagnostic_living_human_view"]
    assert "--views diagnostic_top,diagnostic_living_human_view" in " ".join(meta["commands"]["render_presentation"])
    assert "render" in " ".join(meta["commands"]["render_presentation"])
    assert (Path(status["dataset_dir"]) / "renders" / "presentation" / "render_summary.json").is_file()


def test_worker_metadata_records_configured_render_budgets(tmp_path, monkeypatch):
    module, config = fake_collector(tmp_path, monkeypatch)
    config_data = json.loads(config.read_text())
    config_data.update(audit_time_budget_s=321.5, presentation_deadline_s=654.25)
    config.write_text(json.dumps(config_data))
    args = module.parser().parse_args(["--config", str(config), "--case-id", "case-001", "--seed", "7",
                                       "--dataset", str(tmp_path / "dataset"), "--log-root", str(tmp_path / "logs")])
    assert module.collect(args) == 0
    meta = json.loads((tmp_path / "logs" / "case-001" / "worker_meta.json").read_text())
    assert meta["audit_time_budget_s"] == 321.5
    assert meta["presentation_deadline_s"] == 654.25


def test_audit_sampling_is_stable_and_audit_flag_overrides_rate(tmp_path, monkeypatch):
    module, config = fake_collector(tmp_path, monkeypatch)
    assert module._audit_render_sampled("case-001", False, 0.0) is False
    assert module._audit_render_sampled("case-001", False, 1.0) is True
    assert module._audit_render_sampled("case-001", False, 0.37) == \
        module._audit_render_sampled("case-001", False, 0.37)
    assert module._audit_render_sampled("case-001", True, 0.0) is True


def test_queue_slots_accept_empty_and_idle_placeholders():
    queue = load_collection_queue("collection_queue_004_slots")

    slots = queue.parse_slots("cpu:0-3::;gpu:4-7:0:idle;spare:::none;other::-:-")

    assert [slot["case"] for slot in slots] == ["", "", "", ""]


def test_queue_status_for_scans_restarted_cases_and_marks_orphans(tmp_path, monkeypatch):
    queue = load_collection_queue("collection_queue_004_status")
    logs = tmp_path / "logs"
    (logs / "done" / "SUCCESS.json").parent.mkdir(parents=True)
    (logs / "done" / "SUCCESS.json").write_text("{}")
    (logs / "failed").mkdir(parents=True)
    (logs / "failed" / "FAILED").write_text("execute\n")
    monkeypatch.setattr(queue, "_case_process_running", lambda case: case == "running")

    assert queue.status_for(logs, "done", None) == ("success", None)
    assert queue.status_for(logs, "failed", None) == ("failed", None)
    assert queue.status_for(logs, "running", None) == ("running", None)
    assert queue.status_for(logs, "orphan", None) == ("orphaned", None)
    orphan = json.loads((logs / "orphan" / "ORPHANED.json").read_text())
    assert orphan["case_id"] == "orphan"
    assert orphan["status"] == "orphaned"


def test_queue_process_scan_matches_collect_one_case_argument(monkeypatch):
    queue = load_collection_queue("collection_queue_004_scan")
    monkeypatch.setattr(queue, "_iter_process_argv", lambda: iter([
        ["python3", "/worker/collect_one.py", "--case-id", "running"],
        ["python3", "/worker/other.py", "--case-id", "running"],
    ]))

    assert queue._case_process_running("running") is True
    assert queue._case_process_running("missing") is False


class _QueueFakeProcess:
    def __init__(self, returncode=0):
        self.returncode = returncode

    def poll(self):
        return self.returncode


def _run_queue_with_fake_workers(queue, tmp_path, monkeypatch, *, slots, max_new, state=None):
    config = tmp_path / "host_config.json"
    config.write_text("{}")
    logs = tmp_path / "logs"
    if state is not None:
        logs.mkdir(parents=True)
        (logs / "queue_state.json").write_text(json.dumps(state))

    def fake_popen(command, **kwargs):
        case = command[command.index("--case-id") + 1]
        case_log = logs / case
        case_log.mkdir(parents=True, exist_ok=True)
        (case_log / "SUCCESS.json").write_text("{}")
        return _QueueFakeProcess()

    monkeypatch.setattr(queue.subprocess, "Popen", fake_popen)
    result = queue.main([
        "--config", str(config), "--dataset", str(tmp_path / "dataset"),
        "--log-root", str(logs), "--seed-base", "1000", "--slots", slots,
        "--max-new", str(max_new), "--interval", "0", "--min-free-gb", "0",
    ])
    assert result == 0
    return json.loads((logs / "queue_state.json").read_text())


@pytest.mark.parametrize("placeholder", ["", "idle"])
def test_queue_starts_from_empty_slot_placeholders(tmp_path, monkeypatch, placeholder):
    queue = load_collection_queue("collection_queue_004_start")

    state = _run_queue_with_fake_workers(
        queue, tmp_path, monkeypatch, slots=f"cpu:0-3::{placeholder}", max_new=1,
    )

    assert state["launched"] == 1
    assert state["slots"][0]["case"] == ""


def test_queue_restart_reconciles_completed_running_and_orphaned_slots(tmp_path, monkeypatch):
    queue = load_collection_queue("collection_queue_004_restart")
    logs = tmp_path / "logs"
    (logs / "completed").mkdir(parents=True)
    (logs / "completed" / "SUCCESS.json").write_text("{}")
    state = {
        "next_index": 8,
        "launched": 7,
        "completed": [],
        "slots": [
            {"slot": "done", "cpus": "0", "gpu": "", "case": "completed"},
            {"slot": "live", "cpus": "1", "gpu": "", "case": "running"},
            {"slot": "lost", "cpus": "2", "gpu": "", "case": "orphan"},
        ],
    }
    (logs / "queue_state.json").parent.mkdir(parents=True, exist_ok=True)
    (logs / "queue_state.json").write_text(json.dumps(state))
    (tmp_path / "config.json").write_text("{}")
    monkeypatch.setattr(queue, "_case_process_running", lambda case: case == "running")

    class _StopAfterFirstPoll(Exception):
        pass

    monkeypatch.setattr(queue.time, "sleep", lambda _: (_ for _ in ()).throw(_StopAfterFirstPoll()))
    with pytest.raises(_StopAfterFirstPoll):
        queue.main([
            "--config", str(tmp_path / "config.json"), "--dataset", str(tmp_path / "dataset"),
            "--log-root", str(logs), "--seed-base", "1000",
            "--slots", "done:10::;live:11::;lost:12::", "--max-new", "7", "--interval", "0", "--min-free-gb", "0",
        ])

    rebuilt = json.loads((logs / "queue_state.json").read_text())
    cases = {slot["slot"]: slot["case"] for slot in rebuilt["slots"]}
    assert cases == {"done": "", "live": "running", "lost": ""}
    assert [entry["status"] for entry in rebuilt["completed"]] == ["success", "orphaned"]
    assert (logs / "orphan" / "ORPHANED.json").is_file()


def test_queue_restart_expands_slots_from_command_line(tmp_path, monkeypatch):
    queue = load_collection_queue("collection_queue_004_expand")
    state = {
        "next_index": 2,
        "launched": 1,
        "completed": [],
        "slots": [{"slot": "old", "cpus": "0", "gpu": "", "case": ""}],
    }

    rebuilt = _run_queue_with_fake_workers(
        queue, tmp_path, monkeypatch, slots="old:0::;new:1::", max_new=2, state=state,
    )

    assert [slot["slot"] for slot in rebuilt["slots"]] == ["old", "new"]
    assert rebuilt["launched"] == 2
    assert rebuilt["next_index"] == 3

