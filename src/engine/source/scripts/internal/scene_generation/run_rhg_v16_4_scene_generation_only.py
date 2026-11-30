#!/usr/bin/env python3
from __future__ import annotations

import tempfile

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_CACHE = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "robohomegen"
SERVER_DATA_ROOT = Path(os.environ.get("RHG_DATA_ROOT", str(PROJECT_CACHE)))
GENERATOR_SCRIPT_NAME = "rhg_task_contract_generate_v16_1e.py"
VISUAL_REVIEW_SCRIPT_NAME = "rhg_visual_review_score_v16_9.py"
DEFAULT_BLENDER = Path(os.environ.get("RHG_BLENDER", "blender"))
DEFAULT_RUNTIME_LIBS = Path(os.environ.get("RHG_RUNTIME_LIBS", str(PROJECT_CACHE / "runtime-libs")))
DEFAULT_ENV_FILE = Path.home() / ".config" / "robohousegen" / "openai.env"
DEFAULT_TMP_ROOT = SERVER_DATA_ROOT / "tmp/rhg_v16_4_scene_only" if SERVER_DATA_ROOT.exists() else Path(str(Path(tempfile.gettempdir()) / 'rhg_v16_4_scene_only'))
DEFAULT_RUNTIME_ROOT = SERVER_DATA_ROOT / "rhg_runtime_derivatives_shared_v16_4" if SERVER_DATA_ROOT.exists() else Path(str(Path(tempfile.gettempdir()) / 'rhg_runtime_derivatives_shared_v16_4'))


def default_out_root() -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    root = SERVER_DATA_ROOT if SERVER_DATA_ROOT.exists() else Path(tempfile.gettempdir())
    return root / f"rhg_v16_4_scene_generation_batch_{stamp}"


def parse_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if (value.startswith("'") and value.endswith("'")) or (value.startswith('"') and value.endswith('"')):
            value = value[1:-1]
        if key.strip():
            out[key.strip()] = value
    return out


def tmp_value_needs_override(value: str | None) -> bool:
    if not value:
        return True
    path = Path(value)
    parts = path.parts
    return path.is_absolute() and (parts[1:2] == ("tmp",) or parts[1:3] == ("var", "tmp"))


def configure_default_tmp_env(env: dict[str, str]) -> None:
    tmp_root = Path(env.get("RHG_TMP_ROOT", str(DEFAULT_TMP_ROOT))).expanduser()
    defaults = {
        "TMPDIR": tmp_root / "tmp",
        "TEMP": tmp_root / "tmp",
        "TMP": tmp_root / "tmp",
        "SQLITE_TMPDIR": tmp_root / "sqlite",
        "PYTHONPYCACHEPREFIX": tmp_root / "pycache",
    }
    for path in set(defaults.values()):
        path.mkdir(parents=True, exist_ok=True)
    for key, path in defaults.items():
        if tmp_value_needs_override(env.get(key)):
            env[key] = str(path)
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run RoboHouseGen V16.4 scene generation only.")
    parser.add_argument("--out-root", type=Path, default=default_out_root())
    parser.add_argument("--scene-count", type=int, default=int(os.environ.get("RHG_TEST_SCENE_COUNT", "5")))
    parser.add_argument("--rplan-index", type=int, default=int(os.environ.get("RHG_RPLAN_INDEX", "0")))
    parser.add_argument("--astra-model", default=os.environ.get("RHG_ASTRA_MODEL", "gpt-6-astra"))
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument("--blender", type=Path, default=Path(os.environ.get("BLENDER", str(DEFAULT_BLENDER))))
    parser.add_argument("--fast", action="store_true")
    parser.add_argument("--skip-render", action="store_true")
    parser.add_argument("--diagnostic-view-set", choices=["full", "minimal", "none"], default=None)
    parser.add_argument("--render-x", type=int, default=None)
    parser.add_argument("--render-y", type=int, default=None)
    parser.add_argument("--render-samples", type=int, default=None)
    parser.add_argument("--astra-timeout-s", type=float, default=None)
    parser.add_argument("--no-astra-cache", action="store_true")
    parser.add_argument("--skip-blender", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Print planned scene-generation steps without running them.")
    return parser.parse_args(argv)


def build_step_plan(args: argparse.Namespace) -> list[tuple[str, list[str]]]:
    generator_script_name = getattr(args, "generator_script_name", GENERATOR_SCRIPT_NAME)
    visual_review_script_name = getattr(args, "visual_review_script_name", VISUAL_REVIEW_SCRIPT_NAME)
    scripts = {
        "generate": SCRIPT_DIR / generator_script_name,
        "blender": SCRIPT_DIR / "rhg_task_contract_blender_v16_1e.py",
        "render_normalize": SCRIPT_DIR / "rhg_render_review_normalize_v16_5.py",
        "preview_board": SCRIPT_DIR / "rhg_build_reference_preview_board_v16_3.py",
        "visual_review": SCRIPT_DIR / visual_review_script_name,
        "geometry": SCRIPT_DIR / "rhg_fullhome_geometry_audit_v14.py",
        "semantic": SCRIPT_DIR / "rhg_fullhome_semantic_audit_v14.py",
        "quality_summary": SCRIPT_DIR / "rhg_scene_generation_quality_summary_v16_5.py",
    }
    steps: list[tuple[str, list[str]]] = [("01_generate", [sys.executable, str(scripts["generate"])])]
    if not args.skip_blender:
        steps.append(("02_blender", [str(args.blender), "-b", "--python", str(scripts["blender"]), "--", str(args.out_root.resolve())]))
    if not args.skip_blender and not args.skip_render:
        steps.append(("02b_render_normalize", [sys.executable, str(scripts["render_normalize"]), str(args.out_root.resolve())]))
        steps.append(("02c_preview_board", [sys.executable, str(scripts["preview_board"]), str(args.out_root.resolve())]))
        steps.append(("02d_visual_review_score", [sys.executable, str(scripts["visual_review"]), str(args.out_root.resolve())]))
    steps.append(("03_geometry_audit", [sys.executable, str(scripts["geometry"])]))
    steps.append(("04_semantic_audit", [sys.executable, str(scripts["semantic"])]))
    if not args.skip_blender and not args.skip_render:
        steps.append(("05_quality_summary", [sys.executable, str(scripts["quality_summary"]), str(args.out_root.resolve())]))
    return steps


def run_step(name: str, cmd: list[str], *, env: dict[str, str], cwd: Path, log_dir: Path) -> dict[str, Any]:
    started = time.perf_counter()
    stdout_path = log_dir / f"{name}.stdout.log"
    stderr_path = log_dir / f"{name}.stderr.log"
    print(f"[{name}] start: {' '.join(cmd)}", flush=True)
    with stdout_path.open("w", encoding="utf-8") as stdout, stderr_path.open("w", encoding="utf-8") as stderr:
        proc = subprocess.run(cmd, cwd=str(cwd), env=env, stdout=stdout, stderr=stderr, text=True)
    elapsed = round(time.perf_counter() - started, 3)
    result = {
        "name": name,
        "cmd": cmd,
        "returncode": proc.returncode,
        "elapsed_s": elapsed,
        "stdout_log": str(stdout_path),
        "stderr_log": str(stderr_path),
        "passed": proc.returncode == 0,
    }
    print(f"[{name}] done: returncode={proc.returncode}, elapsed_s={elapsed}", flush=True)
    return result


def load_json(path: Path) -> Any:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def build_report(out_root: Path, steps: list[dict[str, Any]], env: dict[str, str]) -> dict[str, Any]:
    selection = load_json(out_root / "selection_report.json")
    blender = load_json(out_root / "blender_batch_report.json")
    render_normalize = load_json(out_root / "render_review_normalize_report_v16_5.json")
    preview = load_json(out_root / "preview_board_v16_3.json")
    visual_review = load_json(out_root / "visual_review_score_v16_10_generation_only.json") or load_json(out_root / "visual_review_score_v16_9.json") or load_json(out_root / "visual_review_score_v16_8.json")
    geometry = load_json(out_root / "geometry_audit_summary.json")
    semantic = load_json(out_root / "semantic_audit_summary_v14.json")
    quality_summary = load_json(out_root / "scene_generation_quality_summary_v16_5.json")
    scene_reports = (selection or {}).get("scene_reports", []) if isinstance(selection, dict) else []
    return {
        "schema": "robohousegen.scene_generation_only_report.v16_4",
        "output_root": str(out_root),
        "note": "Scene-generation-only run: no physics_precheck, no collision_contract, no Isaac probe/settle, no task route planning.",
        "runtime_root": env.get("RHG_RUNTIME_ROOT"),
        "steps": steps,
        "selection": {
            "chain_version": (selection or {}).get("chain_version") if isinstance(selection, dict) else None,
            "scene_count": (selection or {}).get("scene_count") if isinstance(selection, dict) else None,
            "elapsed_s": (selection or {}).get("elapsed_s") if isinstance(selection, dict) else None,
            "passed_layout_validation": sum(1 for s in scene_reports if s.get("layout_validation_passed")),
            "passed_structured_contract": sum(1 for s in scene_reports if s.get("structured_contract_passed")),
            "selection_missing_total": sum(len(s.get("selection_missing", [])) for s in scene_reports),
        },
        "blender": {
            "passed_count": (blender or {}).get("passed_count") if isinstance(blender, dict) else None,
            "failed_count": (blender or {}).get("failed_count") if isinstance(blender, dict) else None,
            "elapsed_s": (blender or {}).get("elapsed_s") if isinstance(blender, dict) else None,
        },
        "preview_board": {
            "built_count": (preview or {}).get("built_count") if isinstance(preview, dict) else None,
            "root_board_path": (preview or {}).get("root_board_path") if isinstance(preview, dict) else None,
        },
        "render_normalize": {
            "image_count": (render_normalize or {}).get("image_count") if isinstance(render_normalize, dict) else None,
            "normalized_count": (render_normalize or {}).get("normalized_count") if isinstance(render_normalize, dict) else None,
            "mean_luma_after_avg": (render_normalize or {}).get("mean_luma_after_avg") if isinstance(render_normalize, dict) else None,
        },
        "visual_review": {
            "passed": (visual_review or {}).get("passed") if isinstance(visual_review, dict) else None,
            "objective_passed": (visual_review or {}).get("objective_passed") if isinstance(visual_review, dict) else None,
            "failed_image_count": (visual_review or {}).get("failed_image_count") if isinstance(visual_review, dict) else None,
            "vlm_status": ((visual_review or {}).get("vlm_review") or {}).get("status") if isinstance(visual_review, dict) else None,
            "vlm_score": ((visual_review or {}).get("vlm_review") or {}).get("overall_score") if isinstance(visual_review, dict) else None,
            "vlm_dimension_scores": ((visual_review or {}).get("vlm_review") or {}).get("dimension_scores") if isinstance(visual_review, dict) else None,
        },
        "geometry": (geometry or {}).get("totals") if isinstance(geometry, dict) else None,
        "semantic": {
            "passed_count": (semantic or {}).get("passed_count") if isinstance(semantic, dict) else None,
            "failed_count": (semantic or {}).get("failed_count") if isinstance(semantic, dict) else None,
            "orientation_failed_total": (semantic or {}).get("orientation_failed_total") if isinstance(semantic, dict) else None,
            "category_failed_total": (semantic or {}).get("category_failed_total") if isinstance(semantic, dict) else None,
            "relation_failed_total": (semantic or {}).get("relation_failed_total") if isinstance(semantic, dict) else None,
        },
        "quality_summary": {
            "overall_scene_generation_passed": (quality_summary or {}).get("overall_scene_generation_passed") if isinstance(quality_summary, dict) else None,
            "visual_review_passed": (quality_summary or {}).get("visual_review_passed") if isinstance(quality_summary, dict) else None,
        },
        "physics_precheck": {"skipped": True},
        "collision_contract": {"skipped": True},
        "isaac_collision_probe": {"skipped": True},
        "isaac_physics_settle": {"skipped": True},
        "task_route_planning": {"skipped": True},
    }


def build_env(args: argparse.Namespace) -> dict[str, str]:
    env = os.environ.copy()
    env.update(parse_env_file(args.env_file))
    configure_default_tmp_env(env)
    env["RHG_OUT_ROOT"] = str(args.out_root.resolve())
    env["RHG_TEST_SCENE_COUNT"] = str(args.scene_count)
    env["RHG_RPLAN_INDEX"] = str(args.rplan_index)
    env["RHG_ASTRA_MODEL"] = args.astra_model
    env["RHG_ASTRA_VLM_MODEL"] = env.get("RHG_ASTRA_VLM_MODEL", args.astra_model)
    env["RHG_USE_ASTRA_TASK_PLAN"] = env.get("RHG_USE_ASTRA_TASK_PLAN", "0")
    env["RHG_USE_ASTRA_LAYOUT_BRIEF"] = env.get("RHG_USE_ASTRA_LAYOUT_BRIEF", "0")
    env["RHG_ASTRA_CACHE"] = "0" if args.no_astra_cache else env.get("RHG_ASTRA_CACHE", "1")
    env.setdefault("RHG_RUNTIME_ROOT", str(DEFAULT_RUNTIME_ROOT))
    if args.fast:
        env["RHG_ASTRA_CACHE"] = "1"
        env["RHG_ASTRA_TIMEOUT_S"] = str(args.astra_timeout_s if args.astra_timeout_s is not None else env.get("RHG_ASTRA_TIMEOUT_S", "8"))
        env["RHG_RENDER_X"] = str(args.render_x or 960)
        env["RHG_RENDER_Y"] = str(args.render_y or 675)
        env["RHG_RENDER_SAMPLES"] = str(args.render_samples or 32)
        env["RHG_DIAGNOSTIC_VIEW_SET"] = args.diagnostic_view_set or "minimal"
    else:
        if args.astra_timeout_s is not None:
            env["RHG_ASTRA_TIMEOUT_S"] = str(args.astra_timeout_s)
        if args.render_x is not None:
            env["RHG_RENDER_X"] = str(args.render_x)
        if args.render_y is not None:
            env["RHG_RENDER_Y"] = str(args.render_y)
        if args.render_samples is not None:
            env["RHG_RENDER_SAMPLES"] = str(args.render_samples)
        if args.diagnostic_view_set is not None:
            env["RHG_DIAGNOSTIC_VIEW_SET"] = args.diagnostic_view_set
    if args.skip_render:
        env["RHG_SKIP_RENDER"] = "1"
    if DEFAULT_RUNTIME_LIBS.exists():
        old_ld = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = str(DEFAULT_RUNTIME_LIBS) + ((os.pathsep + old_ld) if old_ld else "")
    return env


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    args.out_root = args.out_root.resolve()
    planned = build_step_plan(args)
    if args.dry_run:
        print(json.dumps({"schema": "robohousegen.scene_generation_only_plan.v16_4", "steps": [{"name": name, "cmd": cmd} for name, cmd in planned]}, ensure_ascii=False, indent=2), flush=True)
        return 0
    args.out_root.mkdir(parents=True, exist_ok=True)
    log_dir = args.out_root / "pipeline_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    if not args.skip_blender and not args.blender.exists():
        raise SystemExit(f"Blender executable not found: {args.blender}")
    env = build_env(args)
    steps: list[dict[str, Any]] = []
    for name, cmd in planned:
        result = run_step(name, cmd, env=env, cwd=SCRIPT_DIR, log_dir=log_dir)
        steps.append(result)
        if name in {"01_generate", "02_blender"} and not result["passed"]:
            break
    report = build_report(args.out_root, steps, env)
    report_path = args.out_root / "scene_generation_only_report_v16_4.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    print(f"scene_generation_only_report={report_path}", flush=True)
    return 0 if all(step.get("passed") for step in steps) else 1


if __name__ == "__main__":
    raise SystemExit(main())
