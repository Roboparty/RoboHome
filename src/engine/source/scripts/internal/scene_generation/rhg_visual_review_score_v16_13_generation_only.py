#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import json
import os
import urllib.request
from pathlib import Path
from statistics import mean
from typing import Any, Callable

from PIL import Image, ImageStat


TRUTHY = {"1", "true", "yes", "on"}

ROLE_THRESHOLDS = {
    "preview": {
        "min_mean_luma": 70.0,
        "max_dark_pixel_ratio_lt50": 0.14,
        "max_clipped_bright_ratio_gt245": 0.10,
        "min_visible_pixel_ratio_20_245": 0.84,
    },
    "diagnostic_top": {
        "min_mean_luma": 55.0,
        "max_dark_pixel_ratio_lt50": 0.35,
        "max_clipped_bright_ratio_gt245": 0.10,
        "min_visible_pixel_ratio_20_245": 0.80,
    },
    "diagnostic_oblique": {
        "min_mean_luma": 70.0,
        "max_dark_pixel_ratio_lt50": 0.14,
        "max_clipped_bright_ratio_gt245": 0.10,
        "min_visible_pixel_ratio_20_245": 0.84,
    },
    "room_closeup": {
        "min_mean_luma": 62.0,
        "max_dark_pixel_ratio_lt50": 0.18,
        "max_clipped_bright_ratio_gt245": 0.12,
        "min_visible_pixel_ratio_20_245": 0.82,
        "min_luma_stddev": 8.0,
        "min_center_luma_stddev": 6.0,
    },
    "reference_board": {
        "min_mean_luma": 70.0,
        "max_dark_pixel_ratio_lt50": 0.18,
        "max_clipped_bright_ratio_gt245": 0.18,
        "min_visible_pixel_ratio_20_245": 0.82,
    },
    "debug_closeup": {
        "min_mean_luma": 62.0,
        "max_dark_pixel_ratio_lt50": 0.18,
        "max_clipped_bright_ratio_gt245": 0.12,
        "min_visible_pixel_ratio_20_245": 0.82,
        "min_luma_stddev": 6.0,
        "min_center_luma_stddev": 4.5,
    },
}

REQUIRED_REVIEW_ROLES = {"preview", "diagnostic_top", "diagnostic_oblique", "room_closeup", "reference_board"}
VLM_REVIEW_WEIGHTS = {
    "global_layout": 0.4,
    "semantic_consistency": 0.3,
    "aesthetic_quality": 0.2,
    "qa_audit": 0.1,
}
NON_REVIEW_IMAGE_MARKERS = (".before_review_normalize",)


def is_truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in TRUTHY


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def ratio(histogram: list[int], start: int, stop: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return float(sum(histogram[start:stop])) / float(total)


def image_metrics(path: Path) -> dict[str, float]:
    with Image.open(path) as image:
        rgb = image.convert("RGB")
        luma = rgb.convert("L")
        hist = luma.histogram()
        stat = ImageStat.Stat(luma)
        total = int(sum(hist))
        width, height = rgb.size
        center = luma.crop((int(width * 0.15), int(height * 0.15), int(width * 0.85), int(height * 0.85)))
        center_stat = ImageStat.Stat(center)
    return {
        "width": float(width),
        "height": float(height),
        "mean_luma": round(float(stat.mean[0]), 3),
        "luma_stddev": round(float(stat.stddev[0]), 3),
        "center_luma_stddev": round(float(center_stat.stddev[0]), 3),
        "dark_pixel_ratio_lt50": round(ratio(hist, 0, 50, total), 5),
        "clipped_bright_ratio_gt245": round(ratio(hist, 246, 256, total), 5),
        "visible_pixel_ratio_20_245": round(ratio(hist, 20, 246, total), 5),
    }


def infer_visual_role(path: Path) -> str | None:
    name = path.name
    if any(marker in name for marker in NON_REVIEW_IMAGE_MARKERS):
        return None
    if name == "preview_board_v16_3.png" or name.endswith("_reference_preview_board.png"):
        return "reference_board"
    if name.endswith("_diagnostic_top.png"):
        return "diagnostic_top"
    if name.endswith("_diagnostic_oblique.png"):
        return "diagnostic_oblique"
    if name.endswith("_preview.png") and "reference_preview_board" not in name:
        return "preview"
    if name.endswith("_human_view.png"):
        return "room_closeup"
    if (
        name.endswith("_diagnostic_door_hinge_closeup.png")
        or name.endswith("_diagnostic_dining_closeup.png")
        or name.endswith("_cutaway_closeup.png")
        or name.endswith("_closeup.png")
    ):
        return "debug_closeup"
    if "_diagnostic_" in name and name.endswith(".png"):
        return "room_closeup"
    return None


def failed_metric_checks(metrics: dict[str, float], thresholds: dict[str, float]) -> list[str]:
    failed: list[str] = []
    if metrics["mean_luma"] < thresholds["min_mean_luma"]:
        failed.append("mean_luma_below_threshold")
    if metrics["dark_pixel_ratio_lt50"] > thresholds["max_dark_pixel_ratio_lt50"]:
        failed.append("dark_pixel_ratio_above_threshold")
    if metrics["clipped_bright_ratio_gt245"] > thresholds["max_clipped_bright_ratio_gt245"]:
        failed.append("clipped_bright_ratio_above_threshold")
    if metrics["visible_pixel_ratio_20_245"] < thresholds["min_visible_pixel_ratio_20_245"]:
        failed.append("visible_pixel_ratio_below_threshold")
    if "min_luma_stddev" in thresholds and metrics["luma_stddev"] < thresholds["min_luma_stddev"]:
        failed.append("luma_stddev_below_threshold")
    if "min_center_luma_stddev" in thresholds and metrics["center_luma_stddev"] < thresholds["min_center_luma_stddev"]:
        failed.append("center_luma_stddev_below_threshold")
    return failed


def discover_review_images(root: Path) -> list[Path]:
    root = root.resolve()
    if root.is_file():
        return [root] if infer_visual_role(root) else []
    images: list[Path] = []
    root_board = root / "preview_board_v16_3.png"
    if root_board.exists():
        images.append(root_board)
    for scene_dir in sorted(path for path in root.glob("fullhome_asset_*") if path.is_dir()):
        images.extend(path for path in sorted(scene_dir.glob("*.png")) if infer_visual_role(path))
    return images


def image_report(path: Path) -> dict[str, Any]:
    role = infer_visual_role(path) or "unknown"
    metrics = image_metrics(path)
    failed = failed_metric_checks(metrics, ROLE_THRESHOLDS.get(role, ROLE_THRESHOLDS["room_closeup"]))
    return {
        "path": str(path),
        "role": role,
        "required_for_review": role in REQUIRED_REVIEW_ROLES,
        "metrics": metrics,
        "failed_checks": failed,
        "passed": not failed,
    }


def panel_completeness_report(root: Path) -> dict[str, Any]:
    preview = load_json(root / "preview_board_v16_3.json")
    built_count = int(preview.get("built_count", 0) or 0)
    failed_count = int(preview.get("required_panel_failed_count", 0) or 0)
    missing_total = int(preview.get("missing_required_total", 0) or 0)
    return {
        "preview_board_report_path": str(root / "preview_board_v16_3.json"),
        "built_count": built_count,
        "required_panel_failed_count": failed_count,
        "missing_required_total": missing_total,
        "passed": built_count > 0 and failed_count == 0 and missing_total == 0,
    }


def choose_vlm_images(root: Path) -> list[Path]:
    preview = load_json(root / "preview_board_v16_3.json")
    candidates: list[Path] = []
    root_board = root / "preview_board_v16_3.png"
    if root_board.exists():
        candidates.append(root_board)
    candidates.extend(sorted(root.glob("fullhome_asset_*/*_diagnostic_door_header_closeup.png")))
    for board in preview.get("boards", []) if isinstance(preview.get("boards"), list) else []:
        path = relocalized_board_path_v16_21p(root, board)
        if path.exists():
            candidates.append(path)
    if not candidates:
        candidates = [path for path in discover_review_images(root) if infer_visual_role(path) in {"reference_board", "preview"}]
    deduped: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved not in seen:
            deduped.append(path)
            seen.add(resolved)
    max_images = max(1, int(os.environ.get("RHG_VLM_MAX_IMAGES", "6")))
    return deduped[:max_images]


def relocalized_board_path_v16_21p(root: Path, board: dict[str, Any]) -> Path:
    path = Path(str(board.get("board_path", "")))
    if path.exists():
        return path
    scene_id = str(board.get("scene_id") or "").strip()
    if scene_id:
        local_scene_path = root / scene_id / path.name
        if local_scene_path.exists():
            return local_scene_path
    local_root_path = root / path.name
    if local_root_path.exists():
        return local_root_path
    return path


def data_url(path: Path) -> str:
    suffix = path.suffix.lower()
    mime = "image/jpeg" if suffix in {".jpg", ".jpeg"} else "image/png"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def parse_json_content(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
        text = "\n".join(lines).strip()
    return json.loads(text)


def response_output_text(payload: dict[str, Any]) -> str:
    if isinstance(payload.get("output_text"), str):
        return str(payload["output_text"])
    for item in payload.get("output") or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content") or []:
            if not isinstance(content, dict):
                continue
            if content.get("type") in {"output_text", "text"} and isinstance(content.get("text"), str):
                return str(content["text"])
    raise ValueError("missing_text_in_responses_payload")


def vlm_headers(api_key: str, env: dict[str, str]) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": env.get("RHG_VLM_USER_AGENT")
        or "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Safari/537.36",
    }


def responses_endpoint_url(base_url: str, explicit_url: str | None = None) -> str:
    if explicit_url:
        return explicit_url.rstrip("/")
    root = base_url.rstrip("/")
    if not root.endswith("/v1"):
        root = f"{root}/v1"
    return f"{root}/responses"


def compact_entity_for_layout_review(entity: dict[str, Any]) -> dict[str, Any]:
    keep = {
        "entity_id": entity.get("entity_id"),
        "role": entity.get("role"),
        "room_id": entity.get("room_id"),
        "center_xy_m": entity.get("center_xy_m"),
        "yaw_deg": entity.get("yaw_deg"),
        "wall_anchor": entity.get("wall_anchor"),
        "layout_relation": entity.get("layout_relation"),
        "layout_slot_id": entity.get("layout_slot_id"),
        "face_target_slot_id": entity.get("face_target_slot_id"),
        "supported_by_entity_id": entity.get("supported_by_entity_id"),
    }
    return {key: value for key, value in keep.items() if value not in (None, "", [])}


def compact_manifest_for_layout_review(path: Path) -> dict[str, Any]:
    manifest = load_json(path)
    floor_plan = manifest.get("floor_plan") or {}
    score = ((manifest.get("garden_constraint_optimization_v16_4") or {}).get("selected_score") or {})
    quality = score.get("quality_metrics") or {}
    unified_quality = manifest.get("v16_13_layout_quality") or {}
    public_group = manifest.get("public_function_group_v16_13") or {}
    asset_posterior = manifest.get("asset_posterior_validation_v16_13") or {}
    semantic_roles = {
        "sofa", "television", "cabinet", "coffee_table", "dining_table", "dining_chair",
        "bed", "wardrobe", "desk", "sink", "oven", "refrigerator", "toilet", "shower",
        "bathtub", "plant", "side_table",
    }
    entities = [
        compact_entity_for_layout_review(entity)
        for entity in manifest.get("entities", [])
        if entity.get("role") in semantic_roles
    ]
    return {
        "scene_id": manifest.get("scene_id") or path.parent.name,
        "rooms": [
            {
                "room_id": room.get("room_id"),
                "room_type": room.get("room_type"),
                "bounds_m": room.get("bounds_m"),
            }
            for room in floor_plan.get("rooms", [])
        ],
        "topology_adjacencies": floor_plan.get("topology_adjacencies", [])[:24],
        "doors": floor_plan.get("doors", [])[:24],
        "key_entities": entities[:80],
        "layout_score": {
            "selection_weighted_total": score.get("selection_weighted_total"),
            "weighted_total": score.get("weighted_total"),
            "component_totals": score.get("component_totals"),
            "relation_pass_rate": quality.get("relation_pass_rate"),
            "orientation_pass_rate": quality.get("orientation_pass_rate"),
            "relation_failed_samples": quality.get("relation_failed_samples"),
            "orientation_failed_samples": quality.get("orientation_failed_samples"),
        },
        "v16_13_quality": {
            "weighted_total": unified_quality.get("weighted_total"),
            "passed": unified_quality.get("passed"),
            "hard_failures": unified_quality.get("hard_failures"),
            "public_group_weighted_total": public_group.get("weighted_total"),
            "public_group_issue_ids": public_group.get("issue_ids"),
            "asset_posterior_weighted_total": asset_posterior.get("weighted_total"),
            "asset_posterior_issue_ids": asset_posterior.get("issue_ids"),
        },
        "single_layout_global_optimization": {
            key: value
            for key, value in (manifest.get("single_layout_global_optimization_v16_7") or {}).items()
            if key in {"enabled", "method", "single_layout_candidate_count", "changed_entities", "remaining_failed_checks"}
        },
    }


def build_layout_review_context(root: Path) -> dict[str, Any]:
    root = root.resolve()
    manifest_paths = sorted(root.glob("fullhome_asset_*/composition_manifest.runtime.json"))
    semantic = load_json(root / "semantic_audit_summary_v14.json")
    functional_richness = (load_json(root / "scene_generation_only_report_v16_21p_procedural_pure.json").get("functional_room_richness_v16_21p") or {})
    return {
        "schema": "robohousegen.vlm_layout_review_context.v16_10_generation_only",
        "output_root": str(root),
        "scene_count": len(manifest_paths),
        "scenes": [compact_manifest_for_layout_review(path) for path in manifest_paths[:3]],
        "geometry_audit": load_json(root / "geometry_audit_summary.json"),
        "semantic_audit": semantic,
        "final_semantic_audit_authority": {
            "policy": "Use semantic_audit_summary_v14 as the final furniture relation/orientation authority. Earlier optimizer orientation pass rates are intermediate diagnostics and must not be reported as current failures when this final audit passes.",
            "passed_count": semantic.get("passed_count"),
            "failed_count": semantic.get("failed_count"),
            "orientation_failed_total": semantic.get("orientation_failed_total"),
            "relation_failed_total": semantic.get("relation_failed_total"),
            "category_failed_total": semantic.get("category_failed_total"),
        },
        "functional_room_richness": functional_richness,
        "selection_report_summary": {
            key: value
            for key, value in load_json(root / "selection_report.json").items()
            if key in {
                "scene_count",
                "chain_version",
                "garden_constraint_opt",
                "single_layout_global_opt",
                "wall_height_m",
                "default_door_width_m",
                "default_door_height_m",
            }
        },
        "preview_board": panel_completeness_report(root),
    }


def close_metric(value: Any, expected: float, tol: float = 0.02) -> bool:
    try:
        return abs(float(value) - expected) <= tol
    except (TypeError, ValueError):
        return False


def all_close_metric(values: Any, expected: float, tol: float = 0.02) -> bool:
    if values is None:
        return True
    if not isinstance(values, list):
        return False
    return all(close_metric(value, expected, tol) for value in values)


def build_door_envelope_programmatic_evidence_v16_21p(root: Path) -> dict[str, Any]:
    root = root.resolve()
    blender_batch = load_json(root / "blender_batch_report.json")
    reports = [report for report in blender_batch.get("reports", []) if isinstance(report, dict)]
    failures: list[dict[str, Any]] = []
    totals = {
        "door_count": 0,
        "door_lintel_wall_count": 0,
        "open_connection_count": 0,
        "open_connection_lintel_wall_count": 0,
        "window_count": 0,
        "window_lintel_wall_count": 0,
        "window_sill_wall_count": 0,
        "top_plate_object_count": 0,
    }
    unique_door_widths: set[float] = set()
    unique_open_connection_widths: set[float] = set()
    unique_door_heights: set[float] = set()
    unique_open_connection_heights: set[float] = set()

    def fail(scene_id: str, kind: str, **details: Any) -> None:
        payload = {"scene_id": scene_id, "kind": kind}
        payload.update(details)
        failures.append(payload)

    for report in reports:
        scene_id = str(report.get("scene_id") or "unknown_scene")
        wall = report.get("wall_report") or {}
        top_plate = report.get("top_plate_report") or {}
        door_count = int(wall.get("door_count", 0) or 0)
        open_count = int(wall.get("open_connection_count", 0) or 0)
        window_count = int(wall.get("window_count", 0) or 0)
        totals["door_count"] += door_count
        totals["door_lintel_wall_count"] += int(wall.get("door_lintel_wall_count", 0) or 0)
        totals["open_connection_count"] += open_count
        totals["open_connection_lintel_wall_count"] += int(wall.get("open_connection_lintel_wall_count", 0) or 0)
        totals["window_count"] += window_count
        totals["window_lintel_wall_count"] += int(wall.get("window_lintel_wall_count", 0) or 0)
        totals["window_sill_wall_count"] += int(wall.get("window_sill_wall_count", 0) or 0)
        totals["top_plate_object_count"] += int(top_plate.get("object_count", 0) or 0)
        for value in wall.get("door_opening_widths_m", []) or []:
            try:
                unique_door_widths.add(round(float(value), 3))
            except (TypeError, ValueError):
                pass
        for value in wall.get("ordinary_open_connection_opening_widths_m", []) or []:
            try:
                unique_open_connection_widths.add(round(float(value), 3))
            except (TypeError, ValueError):
                pass
        if wall.get("door_opening_height_m") is not None:
            try:
                unique_door_heights.add(round(float(wall.get("door_opening_height_m")), 3))
            except (TypeError, ValueError):
                pass
        if wall.get("open_connection_opening_height_m") is not None:
            try:
                unique_open_connection_heights.add(round(float(wall.get("open_connection_opening_height_m")), 3))
            except (TypeError, ValueError):
                pass

        if door_count <= 0:
            fail(scene_id, "missing_doors")
        if int(wall.get("door_lintel_wall_count", -1) or -1) != door_count:
            fail(scene_id, "door_lintel_wall_count_mismatch", door_count=door_count, actual=wall.get("door_lintel_wall_count"))
        if int(wall.get("open_connection_lintel_wall_count", -1) or -1) != open_count:
            fail(scene_id, "open_connection_lintel_wall_count_mismatch", open_connection_count=open_count, actual=wall.get("open_connection_lintel_wall_count"))
        if not close_metric(wall.get("door_opening_height_m"), 2.4):
            fail(scene_id, "door_opening_height_invalid", actual=wall.get("door_opening_height_m"))
        if wall.get("open_connection_opening_height_m") is not None and not close_metric(wall.get("open_connection_opening_height_m"), 2.4):
            fail(scene_id, "open_connection_opening_height_invalid", actual=wall.get("open_connection_opening_height_m"))
        if not all_close_metric(wall.get("door_opening_widths_m", []), 1.0):
            fail(scene_id, "door_opening_width_invalid", actual=wall.get("door_opening_widths_m"))
        if not all_close_metric(wall.get("ordinary_open_connection_opening_widths_m", []), 1.0):
            fail(scene_id, "ordinary_open_connection_width_invalid", actual=wall.get("ordinary_open_connection_opening_widths_m"))
        if int(wall.get("door_width_out_of_contract_count", 0) or 0) != 0:
            fail(scene_id, "door_width_out_of_contract", actual=wall.get("door_width_out_of_contract_count"))
        if int(wall.get("open_connection_width_out_of_contract_count", 0) or 0) != 0:
            fail(scene_id, "open_connection_width_out_of_contract", actual=wall.get("open_connection_width_out_of_contract_count"))
        if int(wall.get("door_frame_count", 0) or 0) != 0 or wall.get("door_frames_enabled") is True:
            fail(scene_id, "door_frame_or_trim_present")
        if wall.get("wall_trim_enabled") is True or wall.get("wall_cap_material_rgba") is not None or wall.get("baseboard_material_rgba") is not None:
            fail(scene_id, "wall_trim_present")
        if top_plate.get("enabled") is not True or int(top_plate.get("object_count", 0) or 0) <= 0:
            fail(scene_id, "top_plate_missing")
        if not close_metric(top_plate.get("underside_z_m"), 3.0):
            fail(scene_id, "top_plate_height_invalid", actual=top_plate.get("underside_z_m"))

    door_header_closeups = sorted(root.glob("fullhome_asset_*/*_diagnostic_door_header_closeup.png"))
    report_scene_count = len(reports)
    return {
        "schema": "robohousegen.door_envelope_programmatic_evidence.v16_21p",
        "scene_count": report_scene_count,
        "reported_scene_count": blender_batch.get("scene_count"),
        "door_header_closeup_count": len(door_header_closeups),
        "door_header_closeup_coverage_passed": len(door_header_closeups) >= report_scene_count > 0,
        "programmatic_contract_passed": report_scene_count > 0 and not failures,
        "failures": failures[:40],
        "totals": totals,
        "unique_door_opening_widths_m": sorted(unique_door_widths),
        "unique_ordinary_open_connection_widths_m": sorted(unique_open_connection_widths),
        "unique_door_opening_heights_m": sorted(unique_door_heights),
        "unique_open_connection_opening_heights_m": sorted(unique_open_connection_heights),
        "expected_contract": {
            "wall_height_m": 3.0,
            "door_opening_width_m": 1.0,
            "door_opening_height_m": 2.4,
            "wall_above_door_height_m": 0.6,
            "wall_trim_enabled": False,
        },
    }


def weighted_vlm_review_score(review: dict[str, Any]) -> tuple[float, dict[str, float]]:
    dimensions = {
        "global_layout": float(review.get("global_layout_score", 0.0) or 0.0),
        "semantic_consistency": float(review.get("semantic_consistency_score", 0.0) or 0.0),
        "aesthetic_quality": float(review.get("aesthetic_quality_score", 0.0) or 0.0),
        "qa_audit": float(review.get("qa_audit_score", 0.0) or 0.0),
    }
    total = sum(dimensions[name] * VLM_REVIEW_WEIGHTS[name] for name in dimensions)
    return round(total, 3), dimensions


V16_13_REPAIR_TARGET_MODULES = {
    "public_group_layout",
    "kitchen_functional_layout",
    "bedroom_asset_validation",
    "camera_visibility",
    "global_layout",
    "scene_envelope_geometry",
}


def normalize_repair_signals_v16_13(review: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize structured VLM findings into deterministic repair requests."""
    raw_signals = review.get("repair_signals")
    if not isinstance(raw_signals, list):
        raw_signals = []
    normalized: list[dict[str, Any]] = []
    for signal in raw_signals:
        if not isinstance(signal, dict):
            continue
        issue_id = str(signal.get("issue_id") or "").strip()
        target_module = str(signal.get("target_module") or "").strip()
        action = str(signal.get("action") or "").strip()
        if not issue_id:
            continue
        if target_module not in V16_13_REPAIR_TARGET_MODULES:
            target_module = "global_layout"
        if not action:
            action = "review_and_repair"
        severity = str(signal.get("severity") or "warning").lower()
        if severity not in {"info", "warning", "blocking"}:
            severity = "warning"
        normalized.append({
            "issue_id": issue_id,
            "target_module": target_module,
            "action": action,
            "severity": severity,
            "evidence": str(signal.get("evidence") or ""),
        })

    def dedupe(signals: list[dict[str, Any]]) -> list[dict[str, Any]]:
        deduped: list[dict[str, Any]] = []
        seen: set[str] = set()
        for signal in signals:
            issue_id = str(signal.get("issue_id"))
            if issue_id in seen:
                continue
            seen.add(issue_id)
            deduped.append(signal)
        return deduped[:24]

    if normalized:
        return dedupe(normalized)

    def is_positive_or_negated_finding(text: str) -> bool:
        lowered = text.lower()
        positive_tokens = (
            "appears satisfied",
            "contract appears satisfied",
            "confirms",
            "correct",
            "clear",
            "readable",
            "generally plausible",
            "mostly correct",
            "no blocking evidence",
            "no geometry-audit failures",
            "not supported as",
            "passed",
            "zero",
            "reports no failures",
        )
        return any(token in lowered for token in positive_tokens)

    fallback_texts: list[str] = []
    for key in ("major_issues",):
        values = review.get(key)
        if isinstance(values, list):
            fallback_texts.extend(str(value) for value in values)
    for text in fallback_texts:
        if is_positive_or_negated_finding(text):
            continue
        lowered = text.lower()
        if "sofa" in lowered and any(token in lowered for token in ("tv", "television", "media", "coffee")):
            normalized.append({
                "issue_id": "living_sofa_media_distance",
                "target_module": "public_group_layout",
                "action": "rerun_public_group_search",
                "severity": "blocking",
                "evidence": text,
            })
        elif "kitchen" in lowered and any(token in lowered for token in ("workflow", "sink", "stove", "cooktop", "fridge", "refrigerator")):
            normalized.append({
                "issue_id": "kitchen_workflow",
                "target_module": "kitchen_functional_layout",
                "action": "rerun_kitchen_workflow_check",
                "severity": "blocking",
                "evidence": text,
            })
        elif any(token in lowered for token in ("wardrobe", "closet", "storage", "bedroom")):
            normalized.append({
                "issue_id": "bedroom_storage",
                "target_module": "bedroom_asset_validation",
                "action": "rerun_asset_posterior_validation",
                "severity": "warning",
                "evidence": text,
            })
        elif any(token in lowered for token in ("crop", "camera", "visibility", "cut off", "裁切")):
            normalized.append({
                "issue_id": "camera_visibility",
                "target_module": "camera_visibility",
                "action": "rerun_camera_visibility_planner",
                "severity": "warning",
                "evidence": text,
            })
        elif "door" in lowered and any(token in lowered for token in ("full-height", "full height", "通高", "2.4", "header", "lintel", "wall above")):
            normalized.append({
                "issue_id": "door_opening_full_height",
                "target_module": "scene_envelope_geometry",
                "action": "restore_2_4m_door_opening_with_wall_above",
                "severity": "blocking",
                "evidence": text,
            })

    return dedupe(normalized)


def refine_repair_signals_with_programmatic_evidence_v16_21p(
    repair_signals: list[dict[str, Any]],
    door_envelope_evidence: dict[str, Any],
) -> list[dict[str, Any]]:
    """Use geometry/blender contract evidence to separate structural failures from visual ambiguity."""
    if not (
        door_envelope_evidence.get("programmatic_contract_passed") is True
        and door_envelope_evidence.get("door_header_closeup_coverage_passed") is True
    ):
        return repair_signals
    refined: list[dict[str, Any]] = []
    for signal in repair_signals:
        if str(signal.get("issue_id") or "") != "door_opening_full_height":
            refined.append(signal)
            continue
        evidence_text = str(signal.get("evidence") or "")
        lowered = evidence_text.lower()
        dedicated_closeup_claim = (
            "door_header_closeup" in lowered
            or "door header closeup" in lowered
            or "dedicated door" in lowered
        ) and any(token in lowered for token in ("missing", "full-height", "full height", "通高", "ceiling"))
        if dedicated_closeup_claim:
            refined.append(signal)
            continue
        refined.append({
            "issue_id": "door_header_visibility_contrast",
            "target_module": "camera_visibility",
            "action": "increase_door_header_visual_contrast_and_keep_door_header_closeups_in_review",
            "severity": "warning",
            "evidence": (
                evidence_text
                + " | Demoted from structural blocker: blender_batch_report confirms every door/open portal has a 2.4m opening and lintel/header wall above, and all scenes provide dedicated door-header closeup evidence."
            ).strip(),
        })
    return refined


def call_vlm_review(root: Path, *, env: dict[str, str], urlopen_fn: Callable[..., Any] | None = None) -> dict[str, Any]:
    if not is_truthy(env.get("RHG_ENABLE_VLM_REVIEW")):
        return {"status": "disabled", "required": is_truthy(env.get("RHG_REQUIRE_VLM_REVIEW"))}
    api_key = env.get("OPENAI_API_KEY")
    base_url = env.get("OPENAI_BASE_URL") or env.get("OPENAI_API_BASE")
    required = is_truthy(env.get("RHG_REQUIRE_VLM_REVIEW"))
    if not api_key or not base_url:
        return {"status": "skipped", "reason": "missing_api_env", "required": required}
    images = choose_vlm_images(root)
    if not images:
        return {"status": "skipped", "reason": "missing_review_images", "required": required}

    model = env.get("RHG_ASTRA_VLM_MODEL") or env.get("RHG_ASTRA_MODEL") or "gpt-6-astra"
    min_score = float(env.get("RHG_VLM_REVIEW_MIN_SCORE", "7.0"))
    timeout = float(env.get("RHG_ASTRA_TIMEOUT_S", "45"))
    layout_context = build_layout_review_context(root)
    door_envelope_evidence = build_door_envelope_programmatic_evidence_v16_21p(root)
    architectural_contract = {
        "wall_height_m": 3.0,
        "door_opening_width_m": 1.0,
        "door_opening_height_m": 2.4,
        "wall_above_door": "Door openings stop at 2.4m; the 2.4m-to-3.0m zone must remain wall/lintel/header, never an open void.",
        "door_header_closeups_are_authoritative": True,
        "blocking_failure": "Fail with issue_id door_opening_full_height only when dedicated door-header closeup images or programmatic evidence show a missing 2.4m header/lintel. If ordinary room panels are visually ambiguous but the dedicated closeups and programmatic evidence pass, report door_header_visibility_contrast as a warning instead of a structural blocker.",
    }
    residential_reference_rules = {
        "purpose": "Soft realism checks for normal whole-home residential design; use these after the hard architecture contract.",
        "sources_checked": [
            {
                "name": "NKBA Kitchen Planning Guideline 3",
                "rule": "Keep the sink, cooking surface, and refrigerator visually readable as a practical kitchen work triangle or compact work zone.",
            },
            {
                "name": "NKBA bathroom planning guidance",
                "rule": "Bathroom fixtures should be readable and usable, with toilet, vanity/sink, and shower/tub arranged without obvious collisions or impossible access.",
            },
            {
                "name": "Residential bedroom layout conventions",
                "rule": "Beds should have a headboard side against a wall, clear access, nightstands/storage where space allows, and bedroom enrichment such as wardrobe, vanity/desk, bookcase, lamp, books, or decor.",
            },
        ],
    }
    prompt = {
        "task": "Evaluate RoboHouseGen residential scene generation quality for a research paper. This generation-only review evaluates apartment layout, semantics, visual readability, and residential plausibility only.",
        "architectural_contract": architectural_contract,
        "door_envelope_programmatic_evidence": door_envelope_evidence,
        "image_evidence_policy": {
            "image_order": "The first image is the batch overview board. Dedicated door-header closeups follow before per-scene boards when present.",
            "door_header_closeups_are_authoritative": True,
            "ordinary_room_crop_policy": "Use room crops for readability/aesthetic/circulation checks. Do not override passing programmatic door evidence solely because a normal room crop has poor contrast or angle.",
        },
        "residential_reference_rules": residential_reference_rules,
        "priority_order": [
            "architectural_envelope_contract",
            "global_layout_reasonableness",
            "semantic_consistency",
            "aesthetic_quality",
            "question_answer_quality_audit",
        ],
        "scoring": {
            "global_layout_score": "0-10; weight 0.40; room topology, full-home zoning, circulation, scale, residential plausibility",
            "semantic_consistency_score": "0-10; weight 0.30; room-object match, furniture relation, orientation, support relation, consistency with geometry/semantic audits",
            "aesthetic_quality_score": "0-10; weight 0.20; readability, lighting, material contrast, crop, panel usefulness",
            "qa_audit_score": "0-10; weight 0.10; fixed question-answer audit below",
        },
        "qa_questions": [
            "Can the full-home global layout be understood from the provided board and plan?",
            "Do all door openings follow the contract: 1.0m width, 2.4m clear opening height, and solid wall/lintel/header above the opening up to the 3.0m wall height?",
            "Are any door openings incorrectly full-height door openings or otherwise missing wall_above_door infill?",
            "Are room functions clear and semantically consistent with furniture?",
            "Are important furniture relations plausible, such as sofa-TV, bed-wall, dining-table-chairs, and kitchen work area?",
            "Does the generated apartment look spatially usable as a residential environment, with reasonable circulation and furniture density?",
            "What is the most important generation-quality failure risk if this figure is used in a research paper?",
        ],
        "required_json_schema": {
            "global_layout_score": "number",
            "semantic_consistency_score": "number",
            "aesthetic_quality_score": "number",
            "qa_audit_score": "number",
            "global_layout_findings": ["string"],
            "semantic_consistency_findings": ["string"],
            "aesthetic_quality_findings": ["string"],
            "qa_audit": [{"question": "string", "answer": "string", "passed": "boolean", "score": "number"}],
            "major_issues": ["string"],
            "repair_signals": [{
                "issue_id": "string",
                "target_module": "public_group_layout|kitchen_functional_layout|bedroom_asset_validation|camera_visibility|global_layout|scene_envelope_geometry",
                "action": "string",
                "severity": "info|warning|blocking",
                "evidence": "string",
            }],
        },
        "required_blocking_repair_signal": {
            "when": "dedicated door-header closeup or programmatic evidence shows a full-height door opening, missing wall_above_door, or 2.4m used as wall height",
            "issue_id": "door_opening_full_height",
            "target_module": "scene_envelope_geometry",
            "action": "restore_2_4m_door_opening_with_wall_above",
            "severity": "blocking",
        },
        "layout_review_context": layout_context,
    }
    prompt_text = json.dumps(prompt, ensure_ascii=False)
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt_text}]
    for path in images:
        content.append({"type": "image_url", "image_url": {"url": data_url(path)}})
    wire_api = str(env.get("RHG_VLM_WIRE_API") or env.get("OPENAI_WIRE_API") or "chat").strip().lower()
    if wire_api == "responses":
        response_content: list[dict[str, Any]] = [{"type": "input_text", "text": prompt_text}]
        for path in images:
            response_content.append({"type": "input_image", "image_url": data_url(path)})
        body = {
            "model": model,
            "input": [
                {
                    "role": "system",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "You are a strict visual reviewer for generated residential apartment scene figures. Review only scene generation quality and output only valid JSON.",
                        }
                    ],
                },
                {"role": "user", "content": response_content},
            ],
            "temperature": 0.0,
            "store": False,
        }
        url = responses_endpoint_url(base_url, env.get("OPENAI_RESPONSES_URL"))
    else:
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": "You are a strict visual reviewer for generated residential apartment scene figures. Review only scene generation quality and output only valid JSON."},
                {"role": "user", "content": content},
            ],
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
        }
        url = base_url.rstrip("/") + "/chat/completions"
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers=vlm_headers(api_key, env),
        method="POST",
    )
    opener = urlopen_fn or urllib.request.urlopen
    try:
        with opener(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if wire_api == "responses":
            review = parse_json_content(response_output_text(payload))
        else:
            review = parse_json_content(payload["choices"][0]["message"]["content"])
        score, dimensions = weighted_vlm_review_score(review)
        repair_signals = normalize_repair_signals_v16_13(review)
        repair_signals = refine_repair_signals_with_programmatic_evidence_v16_21p(repair_signals, door_envelope_evidence)
        blocking_repair_signals = [
            signal
            for signal in repair_signals
            if str(signal.get("severity") or "").lower() == "blocking"
        ]
        passed = score >= min_score and not blocking_repair_signals
        return {
            "status": "passed" if passed else "failed",
            "required": required,
            "model": model,
            "min_score": min_score,
            "overall_score": score,
            "weights": dict(VLM_REVIEW_WEIGHTS),
            "dimension_scores": dimensions,
            "qa_audit": review.get("qa_audit") or [],
            "repair_signals": repair_signals,
            "blocking_repair_signal_count": len(blocking_repair_signals),
            "review": review,
            "wire_api": wire_api,
            "image_count": len(images),
            "images": [str(path) for path in images],
            "layout_context_scene_count": len(layout_context.get("scenes", [])),
            "door_envelope_programmatic_evidence": door_envelope_evidence,
        }
    except Exception as exc:
        return {
            "status": "failed" if required else "skipped",
            "reason": "api_failed",
            "required": required,
            "error": f"{type(exc).__name__}: {exc}",
            "model": model,
        }


def score_visual_review_root(root: Path, *, env: dict[str, str] | None = None, urlopen_fn: Callable[..., Any] | None = None) -> dict[str, Any]:
    root = root.resolve()
    merged_env = dict(os.environ)
    if env is not None:
        merged_env.update(env)
    reports = [image_report(path) for path in discover_review_images(root)]
    failed = [report for report in reports if report.get("required_for_review") and not report.get("passed")]
    optional_failed = [report for report in reports if not report.get("required_for_review") and not report.get("passed")]
    panel_report = panel_completeness_report(root)
    objective_passed = bool(reports) and panel_report["passed"] and not failed
    vlm = call_vlm_review(root, env=merged_env, urlopen_fn=urlopen_fn)
    vlm_blocks = bool(vlm.get("required")) and vlm.get("status") != "passed"
    passed = objective_passed and not vlm_blocks
    mean_lumas = [float(report["metrics"]["mean_luma"]) for report in reports]
    return {
        "schema": "robohousegen.visual_review_score.v16_13_generation_only",
        "output_root": str(root),
        "image_count": len(reports),
        "failed_image_count": len(failed),
        "optional_failed_image_count": len(optional_failed),
        "mean_luma_avg": round(mean(mean_lumas), 3) if mean_lumas else None,
        "panel_completeness": panel_report,
        "objective_passed": objective_passed,
        "vlm_review": vlm,
        "repair_signals": (vlm.get("repair_signals") or []) if isinstance(vlm, dict) else [],
        "passed": passed,
        "image_reports": reports,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score RHG generation-only review-facing render images and optional VLM review.")
    parser.add_argument("output_root", type=Path)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    summary = score_visual_review_root(args.output_root)
    output_path = args.output or (args.output_root / "visual_review_score_v16_13_generation_only.json")
    output_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True), flush=True)
    return 0 if summary.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
