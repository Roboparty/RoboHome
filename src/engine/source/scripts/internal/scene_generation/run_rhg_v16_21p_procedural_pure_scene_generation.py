#!/usr/bin/env python3
from __future__ import annotations

import tempfile

import json
from pathlib import Path
import subprocess
import time
from typing import Any

import run_rhg_v16_4_scene_generation_only as base
from rhg_asset_library_v1 import asset_library_environment
from real_assets.runtime_configuration import production_door_width


GENERATOR_SCRIPT_NAME = "rhg_task_contract_generate_v16_1p_procedural_pure.py"
BLENDER_SCRIPT_NAME = "build_native_shell_blender_v16_1g.py"
VISUAL_REVIEW_SCRIPT_NAME = "rhg_visual_review_score_v16_13_generation_only.py"
DEFAULT_BLENDER_RUNTIME_LIBS = base.DEFAULT_RUNTIME_LIBS


def render_import_failure_fallback_enabled_v16_98(env: dict[str, str]) -> bool:
    return str(env.get("RHG_RENDER_IMPORT_FAILURE_FALLBACK", "1")).strip() == "1"


def blender_safe_asset_filter_enabled_v16_98(env: dict[str, str]) -> bool:
    return str(env.get("RHG_DISABLE_HSSD_GLB_ASSETS", "1")).strip() == "1"


def ensure_build_env_defaults(args) -> None:
    defaults = {
        "env_file": base.DEFAULT_ENV_FILE,
        "out_root": Path(str(Path(tempfile.gettempdir()) / 'rhg_v16_21p_procedural_pure_unit')),
        "blender": Path(base.os.environ.get("BLENDER", str(base.DEFAULT_BLENDER))),
        "scene_count": 1,
        "rplan_index": 0,
        "astra_model": "gpt-4o-mini",
        "no_astra_cache": False,
        "fast": False,
        "astra_timeout_s": None,
        "render_x": None,
        "render_y": None,
        "render_samples": None,
        "diagnostic_view_set": None,
        "skip_render": False,
        "skip_blender": False,
        "layout_shell": False,
    }
    for name, value in defaults.items():
        if not hasattr(args, name):
            setattr(args, name, value)
    if args.layout_shell:
        args.skip_render = True


def parse_args(argv: list[str] | None = None):
    shell_parser = base.argparse.ArgumentParser(add_help=False)
    shell_parser.add_argument('--layout-shell', action='store_true')
    shell_options, remaining = shell_parser.parse_known_args(base.sys.argv[1:] if argv is None else argv)
    args = base.parse_args(remaining)
    args.layout_shell = shell_options.layout_shell
    if args.layout_shell:
        args.skip_render = True
    args.generator_script_name = GENERATOR_SCRIPT_NAME
    args.visual_review_script_name = VISUAL_REVIEW_SCRIPT_NAME
    return args


def build_step_plan(args) -> list[tuple[str, list[str]]]:
    ensure_build_env_defaults(args)
    args.generator_script_name = GENERATOR_SCRIPT_NAME
    args.visual_review_script_name = VISUAL_REVIEW_SCRIPT_NAME
    plan = base.build_step_plan(args)
    plan = [
        (
            name,
            [
                str(base.SCRIPT_DIR / BLENDER_SCRIPT_NAME)
                if part.endswith("rhg_task_contract_blender_v16_1e.py")
                else part
                for part in cmd
            ],
        )
        for name, cmd in plan
    ]
    if args.skip_blender:
        plan = [
            (name, cmd)
            for name, cmd in plan
            if name in {"01_generate", "03_geometry_audit"}
        ]
    return plan


def build_env(args) -> dict[str, str]:
    ensure_build_env_defaults(args)
    env = asset_library_environment(base.build_env(args))
    env['RHG_BUILD_LAYOUT_SHELL'] = '1' if args.layout_shell else '0'
    env["RHG_RPLAN_TOPOLOGY_FILTER"] = "1"
    env["RHG_USE_CONSTRAINT_FIRST_LAYOUT"] = "1"
    env["RHG_USE_ROOMWISE_STRONG_OPT"] = "1"
    env["RHG_USE_SINGLE_LAYOUT_GLOBAL_OPT"] = "0"
    env["RHG_HOUSE_LEVEL_CHECKER"] = "1"
    env["RHG_PUBLIC_GROUP_OPT"] = "1"
    env["RHG_PUBLIC_GROUP_OPT_MAX_PASSES"] = "3"
    env["RHG_PUBLIC_GROUP_OPT_STEP_M"] = "0.25"
    env["RHG_ENABLE_VLM_REVIEW"] = "1"
    env["RHG_REQUIRE_VLM_REVIEW"] = env.get(
        "RHG_REQUIRE_VLM_REVIEW",
        base.os.environ.get("RHG_REQUIRE_VLM_REVIEW", "0"),
    )
    real_asset_preview = env.get("RHG_MANUAL_PREVIEW_REAL_ASSETS", "0") == "1"
    if real_asset_preview:
        env["RHG_PROCEDURAL_ALGORITHM_ONLY"] = "0"
        env["RHG_MANUAL_PREVIEW_REAL_ASSETS"] = "1"
        env["RHG_ALLOW_PROCEDURAL_ASSET_FALLBACK"] = env.get(
            "RHG_ALLOW_PROCEDURAL_ASSET_FALLBACK",
            "0",
        )
        env["RHG_STRICT_REAL_ASSET_COVERAGE"] = env.get("RHG_STRICT_REAL_ASSET_COVERAGE", "1")
        env["RHG_SLOT_DRIVEN_ASSET_CONTRACT"] = env.get("RHG_SLOT_DRIVEN_ASSET_CONTRACT", "1")
        env["RHG_ROOM_CONDITIONED_ASSET_RETRIEVAL"] = env.get("RHG_ROOM_CONDITIONED_ASSET_RETRIEVAL", "0")
        env["RHG_ROOM_CONDITIONED_RETRIEVAL_TRACE"] = env.get("RHG_ROOM_CONDITIONED_RETRIEVAL_TRACE", "")
        env["RHG_DISABLE_HSSD_GLB_ASSETS"] = env.get("RHG_DISABLE_HSSD_GLB_ASSETS", "1")
        env["RHG_RENDER_IMPORT_FAILURE_FALLBACK"] = env.get("RHG_RENDER_IMPORT_FAILURE_FALLBACK", "0")
    else:
        env["RHG_PROCEDURAL_ALGORITHM_ONLY"] = "1"
        env["RHG_MANUAL_PREVIEW_REAL_ASSETS"] = "0"
        env["RHG_ALLOW_PROCEDURAL_ASSET_FALLBACK"] = "1"
        env["RHG_STRICT_REAL_ASSET_COVERAGE"] = "0"
        env["RHG_SLOT_DRIVEN_ASSET_CONTRACT"] = "0"
        env["RHG_ROOM_CONDITIONED_ASSET_RETRIEVAL"] = "0"
        env["RHG_ROOM_CONDITIONED_RETRIEVAL_TRACE"] = ""
        env["RHG_DISABLE_HSSD_GLB_ASSETS"] = "1"
        env["RHG_RENDER_IMPORT_FAILURE_FALLBACK"] = "1"
    env.setdefault("RHG_WALL_HEIGHT_M", "3.0")
    env.setdefault("RHG_DOOR_WIDTH_M", "1.0")
    if args.layout_shell or env.get('RHG_ASSET_SELECTION_POLICY') == 'content_diverse_v1':
        env['RHG_DOOR_WIDTH_M'] = str(production_door_width(env))
    env.setdefault("RHG_DOOR_HEIGHT_M", "2.4")
    env.setdefault("RHG_WINDOW_SILL_HEIGHT_M", "0.9")
    env.setdefault("RHG_WINDOW_HEIGHT_M", "1.5")
    env.setdefault("RHG_WINDOW_HEAD_HEIGHT_M", "2.4")
    env.setdefault("RHG_BEDROOM_WINDOW_WIDTH_M", "1.5")
    env.setdefault("RHG_TOP_PLATE_ENABLED", "1")
    env.setdefault("RHG_TOP_PLATE_THICKNESS_M", "0.12")
    env.setdefault("RHG_TOP_PLATE_VIEWPORT", "1")
    env.setdefault("RHG_TOP_PLATE_RENDER", "0")
    env.setdefault("RHG_TOP_PLATE_COLLISION", "0")
    env.setdefault("RHG_WALL_TRIM_ENABLED", "0")
    env.setdefault("RHG_WORLD_COLOR", "0.92,0.93,0.92")
    env.setdefault("RHG_RENDER_EXPOSURE", "0.18")
    env.setdefault("RHG_STUDIO_LIGHT_SCALE", "1.65")
    env.setdefault("RHG_CLOSEUP_LIGHT_ENERGY", "220")
    env.setdefault("RHG_BATHROOM_CLOSEUP_LIGHT_FACTOR", "0.45")
    env.setdefault("RHG_BLENDER_PER_SCENE_PROCESS", "1")
    ensure_blender_runtime_libs(env)
    return env


def ensure_blender_runtime_libs(env: dict[str, str]) -> None:
    configured = base.os.environ.get("RHG_BLENDER_RUNTIME_LIBS", "").strip()
    candidates = [configured, str(DEFAULT_BLENDER_RUNTIME_LIBS)]
    for raw_path in candidates:
        if not raw_path:
            continue
        runtime_path = Path(raw_path)
        if not configured and not runtime_path.exists():
            continue
        existing = env.get("LD_LIBRARY_PATH", "")
        parts = [part for part in existing.split(base.os.pathsep) if part]
        if raw_path not in parts:
            parts.insert(0, raw_path)
        env["LD_LIBRARY_PATH"] = base.os.pathsep.join(parts)
        env["RHG_BLENDER_RUNTIME_LIBS"] = raw_path
        return


def build_report(out_root, steps: list[dict[str, Any]], env: dict[str, str]) -> dict[str, Any]:
    report = base.build_report(out_root, steps, env)
    selection = base.load_json(out_root / "selection_report.json")
    blender = base.load_json(out_root / "blender_batch_report.json") or {}
    visual_review = base.load_json(out_root / "visual_review_score_v16_13_generation_only.json") or {}
    scene_reports = (selection or {}).get("scene_reports", []) if isinstance(selection, dict) else []
    public_reports = [
        scene.get("public_function_group_v16_13") or {}
        for scene in scene_reports
        if isinstance(scene, dict)
    ]
    posterior_reports = [
        scene.get("asset_posterior_validation_v16_13") or {}
        for scene in scene_reports
        if isinstance(scene, dict)
    ]
    unified_reports = [
        scene.get("v16_13_layout_quality") or {}
        for scene in scene_reports
        if isinstance(scene, dict)
    ]
    house_reports = [
        scene.get("house_level_checker_v16_14") or {}
        for scene in scene_reports
        if isinstance(scene, dict)
    ]
    roomwise_reports = [
        scene.get("roomwise_strong_optimization_v16_14") or {}
        for scene in scene_reports
        if isinstance(scene, dict)
    ]
    real_asset_coverage_reports = [
        scene.get("real_asset_coverage_v16_15") or {}
        for scene in scene_reports
        if isinstance(scene, dict)
    ]
    slot_contract_reports = [
        scene.get("slot_driven_asset_contract_report_v16_17") or {}
        for scene in scene_reports
        if isinstance(scene, dict)
    ]
    richness_reports = [
        scene.get("functional_room_richness_v16_21p") or {}
        for scene in scene_reports
        if isinstance(scene, dict)
    ]
    missing_required_modules = sorted({
        f"{str(item.get('room_id') or '')}:{str(item.get('module') or '')}"
        for richness in richness_reports
        for item in (richness.get("missing_required") or [])
        if isinstance(item, dict)
    })
    report["schema"] = "robohousegen.v16_21p_procedural_pure_scene_generation_report"
    report["chain_version"] = "v16_21p_procedural_pure"
    report["procedural_algorithm_only"] = env.get("RHG_PROCEDURAL_ALGORITHM_ONLY") == "1"
    report["real_asset_replacement_enabled"] = env.get("RHG_MANUAL_PREVIEW_REAL_ASSETS") == "1"
    retrieval_reports = [
        scene.get("room_conditioned_asset_retrieval_v16_19") or {}
        for scene in scene_reports
        if isinstance(scene, dict)
    ]
    render_unsafe_by_key: dict[tuple[str, str, str, str, str], dict[str, str]] = {}
    for item in retrieval_reports:
        for raw_detail in item.get("render_unsafe_assets") or []:
            if not isinstance(raw_detail, dict):
                continue
            detail = {
                "source_slot_id": str(raw_detail.get("source_slot_id") or ""),
                "asset_id": str(raw_detail.get("asset_id") or ""),
                "role": str(raw_detail.get("role") or ""),
                "suffix": str(raw_detail.get("suffix") or ""),
                "reason": str(raw_detail.get("reason") or ""),
            }
            key = (
                detail["source_slot_id"],
                detail["asset_id"],
                detail["role"],
                detail["suffix"],
                detail["reason"],
            )
            render_unsafe_by_key[key] = detail
    render_unsafe_assets = sorted(
        render_unsafe_by_key.values(),
        key=lambda detail: (detail["source_slot_id"], detail["asset_id"]),
    )
    render_unsafe_reported_count = max(
        [int(item.get("render_unsafe_count", 0) or 0) for item in retrieval_reports]
        or [0]
    )
    report["room_conditioned_asset_retrieval_v16_19"] = {
        "enabled": env.get("RHG_ROOM_CONDITIONED_ASSET_RETRIEVAL") == "1",
        "trace_path": env.get("RHG_ROOM_CONDITIONED_RETRIEVAL_TRACE") or None,
        "scene_count": len(retrieval_reports),
        "selected_count": max(
            [int(item.get("selected_count", 0) or 0) for item in retrieval_reports]
            or [0]
        ),
        "mapped_count": max(
            [int(item.get("mapped_count", 0) or 0) for item in retrieval_reports]
            or [0]
        ),
        "injected_count": max(
            [int(item.get("injected_count", 0) or 0) for item in retrieval_reports]
            or [0]
        ),
        "injected_asset_ids": sorted({
            asset_id
            for item in retrieval_reports
            for asset_id in (item.get("injected_asset_ids") or [])
        }),
        "injected_by_role": (
            retrieval_reports[0].get("injected_by_role", {})
            if retrieval_reports
            else {}
        ),
        "unmapped_source_slots": sorted({
            slot_id
            for item in retrieval_reports
            for slot_id in (item.get("unmapped_source_slots") or [])
        }),
        "invalid_source_slots": sorted({
            slot_id
            for item in retrieval_reports
            for slot_id in (item.get("invalid_source_slots") or [])
        }),
        "render_unsafe_count": max(render_unsafe_reported_count, len(render_unsafe_assets)),
        "render_unsafe_source_slots": sorted({
            slot_id
            for item in retrieval_reports
            for slot_id in (item.get("render_unsafe_source_slots") or [])
        }),
        "render_unsafe_asset_ids": sorted({
            asset_id
            for item in retrieval_reports
            for asset_id in (item.get("render_unsafe_asset_ids") or [])
        }),
        "render_unsafe_assets": render_unsafe_assets,
    }
    report["visual_review"] = {
        "passed": visual_review.get("passed"),
        "objective_passed": visual_review.get("objective_passed"),
        "failed_image_count": visual_review.get("failed_image_count"),
        "vlm_status": (visual_review.get("vlm_review") or {}).get("status"),
        "vlm_score": (visual_review.get("vlm_review") or {}).get("overall_score"),
        "vlm_dimension_scores": (visual_review.get("vlm_review") or {}).get("dimension_scores"),
        "repair_signals": visual_review.get("repair_signals") or [],
    }
    report["functional_room_richness_v16_21p"] = {
        "scene_count": len(richness_reports),
        "passed_count": sum(1 for item in richness_reports if item.get("passed")),
        "missing_required_total": sum(len(item.get("missing_required") or []) for item in richness_reports),
        "missing_enrichment_total": sum(len(item.get("missing_enrichment") or []) for item in richness_reports),
        "avg_scene_score": round(
            sum(float(item.get("scene_score", 0.0) or 0.0) for item in richness_reports)
            / max(1, len(richness_reports)),
            4,
        ),
        "missing_required_modules": missing_required_modules,
    }
    report["public_function_group"] = {
        "scene_count": len(public_reports),
        "passed_count": sum(1 for item in public_reports if item.get("passed")),
        "avg_weighted_total": round(
            sum(float(item.get("weighted_total", 0.0) or 0.0) for item in public_reports)
            / max(1, len(public_reports)),
            5,
        ),
        "issue_ids": sorted({
            issue_id
            for item in public_reports
            for issue_id in (item.get("issue_ids") or [])
        }),
    }
    report["asset_posterior_validation"] = {
        "scene_count": len(posterior_reports),
        "passed_count": sum(1 for item in posterior_reports if item.get("passed")),
        "avg_weighted_total": round(
            sum(float(item.get("weighted_total", 0.0) or 0.0) for item in posterior_reports)
            / max(1, len(posterior_reports)),
            5,
        ),
        "issue_ids": sorted({
            issue_id
            for item in posterior_reports
            for issue_id in (item.get("issue_ids") or [])
        }),
    }
    report["real_asset_coverage_v16_15"] = {
        "enabled": env.get("RHG_STRICT_REAL_ASSET_COVERAGE") == "1",
        "scene_count": len(real_asset_coverage_reports),
        "passed_count": sum(1 for item in real_asset_coverage_reports if item.get("passed")),
        "avg_real_required_ratio": round(
            sum(float(item.get("real_required_ratio", 0.0) or 0.0) for item in real_asset_coverage_reports)
            / max(1, len(real_asset_coverage_reports)),
            5,
        ),
        "missing_critical_roles": sorted({
            role
            for item in real_asset_coverage_reports
            for role in (item.get("missing_critical_roles") or [])
        }),
        "procedural_critical_roles": sorted({
            role
            for item in real_asset_coverage_reports
            for role in (item.get("procedural_critical_role_counts") or {}).keys()
        }),
    }
    report["slot_driven_asset_contract_v16_17"] = {
        "enabled": env.get("RHG_SLOT_DRIVEN_ASSET_CONTRACT") == "1",
        "scene_count": len(slot_contract_reports),
        "passed_count": sum(1 for item in slot_contract_reports if item.get("passed")),
        "critical_slots_total": sum(int(item.get("critical_slots_total", 0) or 0) for item in slot_contract_reports),
        "critical_slots_certified_real": sum(int(item.get("critical_slots_certified_real", 0) or 0) for item in slot_contract_reports),
        "critical_slots_procedural_fallback": sum(int(item.get("critical_slots_procedural_fallback", 0) or 0) for item in slot_contract_reports),
        "forbidden_role_violation_count": sum(len(item.get("forbidden_role_violations") or []) for item in slot_contract_reports),
        "critical_slot_failures": sorted({
            failure
            for item in slot_contract_reports
            for failure in (item.get("critical_slot_failures") or [])
        }),
    }
    report["unified_layout_quality"] = {
        "scene_count": len(unified_reports),
        "passed_count": sum(1 for item in unified_reports if item.get("passed")),
        "avg_weighted_total": round(
            sum(float(item.get("weighted_total", 0.0) or 0.0) for item in unified_reports)
            / max(1, len(unified_reports)),
            5,
        ),
        "hard_failures": sorted({
            failure
            for item in unified_reports
            for failure in (item.get("hard_failures") or [])
        }),
    }
    report["roomwise_strong_optimization"] = {
        "scene_count": len(roomwise_reports),
        "enabled": env.get("RHG_USE_ROOMWISE_STRONG_OPT") == "1",
        "repair_total": sum(len(item.get("repairs") or []) for item in roomwise_reports),
        "changed_slot_total": sum(int(item.get("changed_slot_count", 0) or 0) for item in roomwise_reports),
    }
    report["house_level_checker"] = {
        "scene_count": len(house_reports),
        "enabled": env.get("RHG_HOUSE_LEVEL_CHECKER") == "1",
        "passed_count": sum(1 for item in house_reports if item.get("passed")),
        "hard_failures": sorted({
            failure
            for item in house_reports
            for failure in (item.get("hard_failures") or [])
        }),
    }
    report["scene_envelope_v16_21p"] = {
        "wall_height_m": (selection or {}).get("wall_height_m") if isinstance(selection, dict) else None,
        "default_door_width_m": (
            (selection or {}).get("default_door_width_m")
            if isinstance(selection, dict)
            else None
        ),
        "default_door_height_m": (
            (selection or {}).get("default_door_height_m")
            if isinstance(selection, dict)
            else None
        ),
        "ceiling_contract_v16_21p": (
            (selection or {}).get("ceiling_contract_v16_21p")
            if isinstance(selection, dict)
            else None
        ),
        "top_plate_totals": (
            blender.get("top_plate_totals", {})
            if isinstance(blender, dict)
            else {}
        ),
        "runtime_env": {
            "RHG_WALL_HEIGHT_M": env.get("RHG_WALL_HEIGHT_M"),
            "RHG_DOOR_WIDTH_M": env.get("RHG_DOOR_WIDTH_M"),
            "RHG_DOOR_HEIGHT_M": env.get("RHG_DOOR_HEIGHT_M"),
            "RHG_WINDOW_SILL_HEIGHT_M": env.get("RHG_WINDOW_SILL_HEIGHT_M"),
            "RHG_WINDOW_HEIGHT_M": env.get("RHG_WINDOW_HEIGHT_M"),
            "RHG_WINDOW_HEAD_HEIGHT_M": env.get("RHG_WINDOW_HEAD_HEIGHT_M"),
            "RHG_BEDROOM_WINDOW_WIDTH_M": env.get("RHG_BEDROOM_WINDOW_WIDTH_M"),
            "RHG_TOP_PLATE_ENABLED": env.get("RHG_TOP_PLATE_ENABLED"),
            "RHG_TOP_PLATE_RENDER": env.get("RHG_TOP_PLATE_RENDER"),
            "RHG_TOP_PLATE_COLLISION": env.get("RHG_TOP_PLATE_COLLISION"),
            "RHG_WALL_TRIM_ENABLED": env.get("RHG_WALL_TRIM_ENABLED"),
        },
    }
    report["repair_signals"] = visual_review.get("repair_signals") or []
    report["rplan_topology_filter_enabled"] = True
    report["public_group_optimization_enabled"] = True
    report["blender_safe_asset_filter_enabled"] = blender_safe_asset_filter_enabled_v16_98(env)
    report["render_import_failure_fallback_enabled"] = render_import_failure_fallback_enabled_v16_98(env)
    report["uses_joint_global_furniture_optimization"] = False
    report["note"] = (
        "v16.21p procedural-pure is an algorithm-only scene-generation path: "
        "no real-asset replacement, no room-conditioned asset retrieval, and no "
        "strict real-asset coverage gate. It keeps RPLAN topology-filtered "
        "roomwise constraint-first generation with room-level "
        "strong repairs, house-level constraint checking, bounded public functional-group "
        "local search, procedural layout validation, unified layout quality, "
        "and structured VLM repair signals, while restoring v16.16 procedural bed yaw purity; "
        "generation-only, no physics, no robot, no task route planning."
    )
    return report


def blender_manifest_paths_v16_21p(out_root: Path) -> list[Path]:
    manifest_paths = sorted(out_root.glob("fullhome_asset_v14_*/composition_manifest.runtime.json"))
    if not manifest_paths:
        manifest_paths = sorted(out_root.glob("fullhome_asset_*/composition_manifest.runtime.json"))
    return manifest_paths


def failed_blender_scene_report_v16_21p(manifest_path: Path, *, reason: str) -> dict[str, Any]:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        scene_id = str(manifest.get("scene_id") or manifest_path.parent.name)
    except Exception:
        scene_id = manifest_path.parent.name
    return {
        "schema": "robohousegen.fullhome_asset_diversity_test.blender_report.v14",
        "scene_id": scene_id,
        "manifest": str(manifest_path),
        "blend_path": str(manifest_path.parent / f"{scene_id}.blend"),
        "preview_path": None,
        "render_error": None,
        "input_entity_count": 0,
        "imported_count": 0,
        "import_fallback_count": 0,
        "failed_count": 1,
        "passed": False,
        "wall_report": {},
        "top_plate_report": {},
        "measurements": [],
        "failures": [{"error": reason}],
        "elapsed_s": 0,
    }


def aggregate_blender_batch_report_v16_21p(out_root: Path) -> dict[str, Any]:
    reports: list[dict[str, Any]] = []
    for manifest_path in blender_manifest_paths_v16_21p(out_root):
        report_path = manifest_path.parent / "blender_report.json"
        if report_path.exists():
            try:
                reports.append(json.loads(report_path.read_text(encoding="utf-8")))
                continue
            except Exception as exc:
                reports.append(
                    failed_blender_scene_report_v16_21p(
                        manifest_path,
                        reason=f"invalid_blender_report:{type(exc).__name__}: {exc}",
                    )
                )
                continue
        reports.append(
            failed_blender_scene_report_v16_21p(
                manifest_path,
                reason="missing_blender_report_after_per_scene_process",
            )
        )
    summary = {
        "schema": "robohousegen.fullhome_asset_diversity_test.blender_batch_report.v14",
        "output_root": str(out_root),
        "scene_count": len(reports),
        "passed_count": sum(1 for item in reports if item.get("passed")),
        "failed_count": sum(1 for item in reports if not item.get("passed")),
        "total_imported": sum(int(item.get("imported_count", 0) or 0) for item in reports),
        "total_import_fallbacks": sum(int(item.get("import_fallback_count", 0) or 0) for item in reports),
        "total_failed_imports": sum(int(item.get("failed_count", 0) or 0) for item in reports),
        "elapsed_s": round(sum(float(item.get("elapsed_s", 0.0) or 0.0) for item in reports), 3),
        "per_scene_process_v16_21p": True,
        "wall_totals": {
            "doors": sum(int((item.get("wall_report") or {}).get("door_count", 0) or 0) for item in reports),
            "door_thresholds": sum(int((item.get("wall_report") or {}).get("door_threshold_count", 0) or 0) for item in reports),
            "windows": sum(int((item.get("wall_report") or {}).get("window_count", 0) or 0) for item in reports),
            "window_openings": sum(int((item.get("wall_report") or {}).get("window_opening_count", 0) or 0) for item in reports),
            "open_connections": sum(int((item.get("wall_report") or {}).get("open_connection_count", 0) or 0) for item in reports),
            "interior_wall_segments": sum(int((item.get("wall_report") or {}).get("interior_wall_segment_count", 0) or 0) for item in reports),
            "exterior_wall_segments": sum(int((item.get("wall_report") or {}).get("exterior_wall_segment_count", 0) or 0) for item in reports),
        },
        "top_plate_totals": {
            "enabled_scenes": sum(1 for item in reports if bool((item.get("top_plate_report") or {}).get("enabled"))),
            "object_count": sum(int((item.get("top_plate_report") or {}).get("object_count", 0) or 0) for item in reports),
        },
        "reports": [
            {
                "scene_id": item.get("scene_id"),
                "passed": bool(item.get("passed")),
                "blend_path": item.get("blend_path"),
                "preview_path": item.get("preview_path"),
                "imported_count": int(item.get("imported_count", 0) or 0),
                "import_fallback_count": int(item.get("import_fallback_count", 0) or 0),
                "failed_count": int(item.get("failed_count", 0) or 0),
                "wall_report": item.get("wall_report") or {},
                "top_plate_report": item.get("top_plate_report") or {},
                "elapsed_s": item.get("elapsed_s"),
            }
            for item in reports
        ],
    }
    (out_root / "blender_batch_report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return summary


def run_blender_per_scene_step_v16_21p(
    name: str,
    cmd: list[str],
    *,
    env: dict[str, str],
    cwd: Path,
    log_dir: Path,
    out_root: Path,
) -> dict[str, Any]:
    started = time.perf_counter()
    manifest_paths = blender_manifest_paths_v16_21p(out_root)
    stdout_path = log_dir / f"{name}.stdout.log"
    stderr_path = log_dir / f"{name}.stderr.log"
    per_scene_results: list[dict[str, Any]] = []
    with stdout_path.open("w", encoding="utf-8") as stdout, stderr_path.open("w", encoding="utf-8") as stderr:
        print(f"[{name}] per-scene start: {len(manifest_paths)} scene(s)", flush=True)
        stdout.write(json.dumps({"event": "per_scene_blender_start_v16_21p", "scene_count": len(manifest_paths)}, ensure_ascii=False) + "\n")
        for manifest_path in manifest_paths:
            scene_id = manifest_path.parent.name
            scene_stdout = log_dir / f"{name}.{scene_id}.stdout.log"
            scene_stderr = log_dir / f"{name}.{scene_id}.stderr.log"
            scene_env = dict(env)
            scene_env["RHG_BLENDER_SCENE_ID_FILTER"] = scene_id
            scene_started = time.perf_counter()
            print(f"[{name}] scene start: {scene_id}", flush=True)
            with scene_stdout.open("w", encoding="utf-8") as scene_out, scene_stderr.open("w", encoding="utf-8") as scene_err:
                proc = subprocess.run(cmd, cwd=str(cwd), env=scene_env, stdout=scene_out, stderr=scene_err, text=True)
            scene_result = {
                "scene_id": scene_id,
                "returncode": proc.returncode,
                "elapsed_s": round(time.perf_counter() - scene_started, 3),
                "stdout_log": str(scene_stdout),
                "stderr_log": str(scene_stderr),
                "passed": proc.returncode == 0,
            }
            per_scene_results.append(scene_result)
            stdout.write(json.dumps({"event": "per_scene_blender_scene_done_v16_21p", **scene_result}, ensure_ascii=False) + "\n")
            stdout.flush()
            if proc.returncode != 0 and not (manifest_path.parent / "blender_report.json").exists():
                failed = failed_blender_scene_report_v16_21p(
                    manifest_path,
                    reason=f"blender_process_returncode:{proc.returncode}",
                )
                (manifest_path.parent / "blender_report.json").write_text(
                    json.dumps(failed, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8",
                )
        batch_report = aggregate_blender_batch_report_v16_21p(out_root)
        stdout.write(json.dumps({"event": "per_scene_blender_done_v16_21p", "batch_report": batch_report}, ensure_ascii=False) + "\n")
        strict_real_asset_imports = env.get("RHG_MANUAL_PREVIEW_REAL_ASSETS", "0") == "1" and env.get("RHG_ALLOW_PROCEDURAL_ASSET_FALLBACK", "0") != "1"
        if batch_report["failed_count"] or batch_report["total_failed_imports"] or (strict_real_asset_imports and batch_report["total_import_fallbacks"]):
            stderr.write(json.dumps({"event": "per_scene_blender_failed_v16_21p", "batch_report": batch_report}, ensure_ascii=False) + "\n")
    elapsed = round(time.perf_counter() - started, 3)
    strict_real_asset_imports = env.get("RHG_MANUAL_PREVIEW_REAL_ASSETS", "0") == "1" and env.get("RHG_ALLOW_PROCEDURAL_ASSET_FALLBACK", "0") != "1"
    passed = (
        bool(manifest_paths)
        and all(item["passed"] for item in per_scene_results)
        and batch_report["failed_count"] == 0
        and batch_report["total_failed_imports"] == 0
        and (not strict_real_asset_imports or batch_report["total_import_fallbacks"] == 0)
    )
    return {
        "name": name,
        "cmd": cmd,
        "returncode": 0 if passed else 1,
        "elapsed_s": elapsed,
        "stdout_log": str(stdout_path),
        "stderr_log": str(stderr_path),
        "passed": passed,
        "per_scene_process_v16_21p": True,
        "per_scene_results": per_scene_results,
    }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    args.out_root = args.out_root.resolve()
    planned = build_step_plan(args)
    if args.dry_run:
        print(json.dumps({
            "schema": "robohousegen.v16_21p_procedural_pure_scene_generation_plan",
            "generator": GENERATOR_SCRIPT_NAME,
            "blender": BLENDER_SCRIPT_NAME,
            "visual_review": VISUAL_REVIEW_SCRIPT_NAME,
            "rplan_topology_filter_enabled": True,
            "roomwise_strong_optimization_enabled": True,
            "house_level_checker_enabled": True,
            "procedural_algorithm_only": True,
            "real_asset_replacement_enabled": False,
            "slot_driven_asset_contract_enabled": False,
            "public_group_optimization_enabled": True,
            "uses_joint_global_furniture_optimization": False,
            "steps": [{"name": name, "cmd": cmd} for name, cmd in planned],
        }, ensure_ascii=False, indent=2), flush=True)
        return 0
    args.out_root.mkdir(parents=True, exist_ok=True)
    log_dir = args.out_root / "pipeline_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    if not args.skip_blender and not args.blender.exists():
        raise SystemExit(f"Blender executable not found: {args.blender}")
    env = build_env(args)
    steps: list[dict[str, Any]] = []
    for name, cmd in planned:
        if name == "02_blender" and env.get("RHG_BLENDER_PER_SCENE_PROCESS", "1") == "1":
            result = run_blender_per_scene_step_v16_21p(
                name,
                cmd,
                env=env,
                cwd=base.SCRIPT_DIR,
                log_dir=log_dir,
                out_root=args.out_root,
            )
        else:
            result = base.run_step(name, cmd, env=env, cwd=base.SCRIPT_DIR, log_dir=log_dir)
        steps.append(result)
        if name in {"01_generate", "02_blender"} and not result["passed"]:
            break
    report = build_report(args.out_root, steps, env)
    report_path = args.out_root / "scene_generation_only_report_v16_21p_procedural_pure.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    print(f"scene_generation_only_report={report_path}", flush=True)
    return 0 if all(step.get("passed") for step in steps) else 1


if __name__ == "__main__":
    raise SystemExit(main())
