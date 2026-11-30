#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import mean
from typing import Any


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def avg(values: list[float]) -> float | None:
    if not values:
        return None
    return round(mean(values), 5)


def layout_scene_score(scene: dict[str, Any]) -> dict[str, Any]:
    score = scene.get("selected_score") or {}
    if not score:
        score = (scene.get("garden_constraint_optimization_v16_4") or {}).get("selected_score") or {}
    return score


def summarize_scene_generation_quality(root: Path) -> dict[str, Any]:
    root = root.resolve()
    preview = load_json(root / "preview_board_v16_3.json")
    layout = load_json(root / "layout_optimizer_report.json")
    geometry = load_json(root / "geometry_audit_summary.json")
    semantic = load_json(root / "semantic_audit_summary_v14.json")
    visual_review = (
        load_json(root / "visual_review_score_v16_13_generation_only.json")
        or load_json(root / "visual_review_score_v16_10_generation_only.json")
        or load_json(root / "visual_review_score_v16_9.json")
        or load_json(root / "visual_review_score_v16_8.json")
    )
    render_quality = load_json(root / "render_quality_summary_v16_4.json")

    panel_built_count = int(preview.get("built_count", 0) or 0)
    panel_failed_count = int(preview.get("required_panel_failed_count", 0) or 0)
    panel_missing_total = int(preview.get("missing_required_total", 0) or 0)
    panel_required_passed = panel_built_count > 0 and panel_failed_count == 0 and panel_missing_total == 0

    layout_scores = [layout_scene_score(scene) for scene in layout.get("scenes", [])]
    weighted_totals = [float(score["weighted_total"]) for score in layout_scores if "weighted_total" in score]
    relation_rates = [
        float((score.get("quality_metrics") or {}).get("relation_pass_rate"))
        for score in layout_scores
        if (score.get("quality_metrics") or {}).get("relation_pass_rate") is not None
    ]
    orientation_rates = [
        float((score.get("quality_metrics") or {}).get("orientation_pass_rate"))
        for score in layout_scores
        if (score.get("quality_metrics") or {}).get("orientation_pass_rate") is not None
    ]

    geometry_fail_keys = [
        "center_out",
        "footprint_out",
        "blocking_overlap",
        "door_blockers",
        "wall_face_failures",
        "desk_front_clearance_warnings",
        "door_hinge_warnings",
    ]
    geometry_passed = bool(geometry) and all(int(geometry.get(key, 0) or 0) == 0 for key in geometry_fail_keys)
    semantic_passed = bool(semantic) and int(semantic.get("failed_count", 0) or 0) == 0 and int(semantic.get("passed_count", 0) or 0) > 0
    render_quality_passed = None
    if render_quality:
        render_quality_passed = bool(render_quality.get("passed"))
    visual_review_passed = None
    visual_review_objective_passed = None
    visual_review_failed_image_count = None
    visual_review_vlm_status = None
    visual_review_vlm_score = None
    visual_review_vlm_dimension_scores = None
    if visual_review:
        visual_review_passed = bool(visual_review.get("passed"))
        visual_review_objective_passed = bool(visual_review.get("objective_passed"))
        visual_review_failed_image_count = int(visual_review.get("failed_image_count", 0) or 0)
        vlm_review = visual_review.get("vlm_review") or {}
        visual_review_vlm_status = vlm_review.get("status")
        visual_review_vlm_score = vlm_review.get("overall_score")
        visual_review_vlm_dimension_scores = vlm_review.get("dimension_scores")
    elif render_quality_passed is not None:
        visual_review_passed = render_quality_passed
        visual_review_objective_passed = render_quality_passed

    hard_checks = [panel_required_passed, geometry_passed, semantic_passed]
    if visual_review_passed is not None:
        hard_checks.append(visual_review_passed)

    summary = {
        "schema": "robohousegen.scene_generation_quality_summary.v16_5",
        "output_root": str(root),
        "panel_required_passed": panel_required_passed,
        "panel_built_count": panel_built_count,
        "panel_required_failed_count": panel_failed_count,
        "panel_missing_required_total": panel_missing_total,
        "layout_optimizer_enabled": bool(layout.get("enabled")),
        "layout_candidate_count": int(layout.get("candidate_count", 0) or 0),
        "layout_avg_weighted_total": avg(weighted_totals),
        "layout_relation_pass_rate_avg": avg(relation_rates),
        "layout_orientation_pass_rate_avg": avg(orientation_rates),
        "geometry_passed": geometry_passed,
        "semantic_passed": semantic_passed,
        "render_quality_passed": render_quality_passed,
        "visual_review_passed": visual_review_passed,
        "visual_review_objective_passed": visual_review_objective_passed,
        "visual_review_failed_image_count": visual_review_failed_image_count,
        "visual_review_vlm_status": visual_review_vlm_status,
        "visual_review_vlm_score": visual_review_vlm_score,
        "visual_review_vlm_dimension_scores": visual_review_vlm_dimension_scores,
        "overall_scene_generation_passed": all(hard_checks),
    }
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize RHG scene-only visual/layout/semantic quality.")
    parser.add_argument("output_root", type=Path)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    summary = summarize_scene_generation_quality(args.output_root)
    output_path = args.output or (args.output_root / "scene_generation_quality_summary_v16_5.json")
    output_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True), flush=True)
    return 0 if summary["overall_scene_generation_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
