#!/usr/bin/env python3
from __future__ import annotations

import tempfile

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
from typing import Any

import run_rhg_v16_21p_procedural_pure_scene_generation as pipeline


REPORT_NAME = "manual_acceptance_preview_report_v16_21p.json"
INDEX_NAME = "manual_acceptance_preview_index_v16_21p.md"
MANUAL_BOARD_NAME = "manual_acceptance_preview_v16_21p.png"


def default_out_root() -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Path(tempfile.gettempdir()) / f"rhg_v16_21p_manual_acceptance_preview_{stamp}"


def default_blender() -> Path:
    candidates = [
        os.environ.get("BLENDER", ""),
        str(pipeline.base.DEFAULT_BLENDER),
    ]
    for raw_path in candidates:
        if raw_path and Path(raw_path).exists():
            return Path(raw_path)
    return Path(candidates[0] or str(pipeline.base.DEFAULT_BLENDER))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate v16.21p render preview boards for manual scene-envelope acceptance review."
    )
    parser.add_argument("--out-root", type=Path, default=default_out_root())
    parser.add_argument("--scene-count", type=int, default=1)
    parser.add_argument("--rplan-index", type=int, default=0)
    parser.add_argument("--env-file", type=Path, default=pipeline.base.DEFAULT_ENV_FILE)
    parser.add_argument("--blender", type=Path, default=default_blender())
    parser.add_argument("--astra-model", default="gpt-4o-mini")
    parser.add_argument("--render-x", type=int, default=1280)
    parser.add_argument("--render-y", type=int, default=900)
    parser.add_argument("--render-samples", type=int, default=64)
    parser.add_argument("--diagnostic-view-set", choices=["full", "minimal", "none"], default="full")
    parser.add_argument("--fast", action="store_true")
    parser.add_argument("--no-astra-cache", action="store_true")
    parser.add_argument(
        "--no-cutaway-closeups",
        action="store_true",
        help="Disable review-only cutaway room closeups in the preview board.",
    )
    parser.add_argument(
        "--allow-procedural-fallback",
        action="store_true",
        help="Deprecated compatibility flag. Procedural algorithm acceptance is the default.",
    )
    parser.add_argument(
        "--real-assets",
        action="store_true",
        help="Explicitly enable strict real-asset preview mode after the separate real-asset replacement chain is ready.",
    )
    parser.add_argument(
        "--cutaway-wall-height-m",
        type=float,
        default=1.5,
        help="Temporary wall height used only while rendering cutaway closeup previews.",
    )
    parser.add_argument(
        "--strict-pipeline",
        action="store_true",
        help="Return the underlying pipeline exit code even if manual preview images were generated.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print the wrapped runner argv without executing it.")
    return parser.parse_args(argv)


def acceptance_env_defaults(args: argparse.Namespace) -> dict[str, str]:
    real_assets = bool(args.real_assets)
    return {
        "RHG_REVIEW_CUTAWAY_CLOSEUPS": "0" if args.no_cutaway_closeups else "1",
        "RHG_REVIEW_HUMAN_ROOM_VIEWS": "1",
        "RHG_REVIEW_CUTAWAY_WALL_HEIGHT_M": f"{float(args.cutaway_wall_height_m):g}",
        "RHG_MANUAL_PREVIEW_REAL_ASSETS": "1" if real_assets else "0",
        "RHG_ALLOW_PROCEDURAL_ASSET_FALLBACK": "0" if real_assets else "1",
        "RHG_STRICT_REAL_ASSET_COVERAGE": "1" if real_assets else "0",
    }


def apply_acceptance_env_defaults(args: argparse.Namespace) -> dict[str, str | None]:
    previous: dict[str, str | None] = {}
    for key, value in acceptance_env_defaults(args).items():
        previous[key] = os.environ.get(key)
        os.environ[key] = value
    return previous


def restore_env(previous: dict[str, str | None]) -> None:
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def build_runner_argv(args: argparse.Namespace) -> list[str]:
    argv = [
        "--out-root",
        str(args.out_root),
        "--scene-count",
        str(args.scene_count),
        "--rplan-index",
        str(args.rplan_index),
        "--env-file",
        str(args.env_file),
        "--blender",
        str(args.blender),
        "--astra-model",
        str(args.astra_model),
        "--render-x",
        str(args.render_x),
        "--render-y",
        str(args.render_y),
        "--render-samples",
        str(args.render_samples),
        "--diagnostic-view-set",
        str(args.diagnostic_view_set),
    ]
    if args.fast:
        argv.append("--fast")
    if args.no_astra_cache:
        argv.append("--no-astra-cache")
    return argv


def load_json(path: Path) -> Any:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def copy_manual_board(out_root: Path, preview_summary: dict[str, Any]) -> str | None:
    root_board = preview_summary.get("root_board_path")
    if not root_board:
        return None
    src = Path(str(root_board))
    if not src.exists():
        return None
    dst = out_root / MANUAL_BOARD_NAME
    if src.resolve() != dst.resolve():
        shutil.copyfile(src, dst)
    return str(dst)


def collect_board_reports(preview_summary: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for board in preview_summary.get("boards") or []:
        if not isinstance(board, dict):
            continue
        preview_images = []
        for panel in board.get("panels") or []:
            if not isinstance(panel, dict):
                continue
            image = panel.get("image")
            if not image:
                continue
            preview_images.append({
                "role": panel.get("role"),
                "label": panel.get("label"),
                "path": image,
                "exists": Path(str(image)).exists(),
            })
        board_path = board.get("board_path")
        out.append({
            "scene_id": board.get("scene_id"),
            "board_path": board_path,
            "board_exists": Path(str(board_path)).exists() if board_path else False,
            "required_panel_passed": bool(board.get("required_panel_passed")),
            "missing_required_roles": board.get("missing_required_roles") or [],
            "preview_images": preview_images,
        })
    return out


def build_acceptance_report(out_root: Path, *, pipeline_returncode: int) -> dict[str, Any]:
    out_root = out_root.resolve()
    preview_summary = load_json(out_root / "preview_board_v16_3.json") or {}
    render_summary = load_json(out_root / "render_review_normalize_report_v16_5.json") or {}
    scene_report = load_json(out_root / "scene_generation_only_report_v16_21p_procedural_pure.json") or {}
    blender_report = load_json(out_root / "blender_batch_report.json") or {}
    visual_review = load_json(out_root / "visual_review_score_v16_13_generation_only.json") or {}
    manual_board_path = copy_manual_board(out_root, preview_summary if isinstance(preview_summary, dict) else {})
    boards = collect_board_reports(preview_summary if isinstance(preview_summary, dict) else {})
    strict_real_asset_imports = (
        os.environ.get("RHG_MANUAL_PREVIEW_REAL_ASSETS", "0") == "1"
        and os.environ.get("RHG_ALLOW_PROCEDURAL_ASSET_FALLBACK", "0") != "1"
    )
    manual_preview_passed = (
        bool(manual_board_path)
        and int((preview_summary or {}).get("built_count", 0) or 0) > 0
        and int((preview_summary or {}).get("required_panel_failed_count", 0) or 0) == 0
        and (
            not strict_real_asset_imports
            or int((blender_report or {}).get("total_import_fallbacks", 0) or 0) == 0
        )
        and all(board["board_exists"] for board in boards)
        and all(image["exists"] for board in boards for image in board["preview_images"])
    )
    return {
        "schema": "robohousegen.v16_21p.manual_acceptance_preview",
        "chain_version": "v16_21p_procedural_pure",
        "output_root": str(out_root),
        "pipeline_returncode": int(pipeline_returncode),
        "manual_preview_passed": manual_preview_passed,
        "cutaway_closeups_enabled": os.environ.get("RHG_REVIEW_CUTAWAY_CLOSEUPS") == "1",
        "root_board_path": (preview_summary or {}).get("root_board_path"),
        "manual_board_path": manual_board_path,
        "preview_board_report_path": str(out_root / "preview_board_v16_3.json"),
        "render_normalize_report_path": str(out_root / "render_review_normalize_report_v16_5.json"),
        "scene_generation_report_path": str(out_root / "scene_generation_only_report_v16_21p_procedural_pure.json"),
        "preview_board": {
            "built_count": (preview_summary or {}).get("built_count"),
            "required_roles": (preview_summary or {}).get("required_roles"),
            "required_panel_passed_count": (preview_summary or {}).get("required_panel_passed_count"),
            "required_panel_failed_count": (preview_summary or {}).get("required_panel_failed_count"),
            "missing_required_total": (preview_summary or {}).get("missing_required_total"),
        },
        "render_normalize": {
            "image_count": render_summary.get("image_count"),
            "normalized_count": render_summary.get("normalized_count"),
            "mean_luma_after_avg": render_summary.get("mean_luma_after_avg"),
        },
        "blender": {
            "passed_count": blender_report.get("passed_count"),
            "failed_count": blender_report.get("failed_count"),
            "total_import_fallbacks": blender_report.get("total_import_fallbacks"),
            "total_failed_imports": blender_report.get("total_failed_imports"),
            "strict_real_asset_imports": strict_real_asset_imports,
            "top_plate_totals": blender_report.get("top_plate_totals", {}),
        },
        "visual_review": {
            "passed": visual_review.get("passed"),
            "objective_passed": visual_review.get("objective_passed"),
            "failed_image_count": visual_review.get("failed_image_count"),
            "vlm_status": (visual_review.get("vlm_review") or {}).get("status"),
            "vlm_score": (visual_review.get("vlm_review") or {}).get("overall_score"),
        },
        "scene_envelope_v16_21p": scene_report.get("scene_envelope_v16_21p"),
        "pipeline_steps": scene_report.get("steps", []),
        "boards": boards,
        "manual_review_checklist": [
            "open manual_board_path first",
            "check wall height and top plate readability in whole-home and floor-plan panels",
            "check doors are visually about 1m wide and not blocked",
            "check room closeups for bed, kitchen, bathroom, living/dining orientation issues",
            "use pipeline_steps and visual_review fields as diagnostics, not as the manual acceptance decision",
        ],
    }


def write_acceptance_index(report: dict[str, Any], path: Path) -> None:
    lines = [
        "# v16.21p Manual Acceptance Preview",
        "",
        f"- Output root: `{report.get('output_root')}`",
        f"- Manual preview passed: `{report.get('manual_preview_passed')}`",
        f"- Pipeline return code: `{report.get('pipeline_returncode')}`",
        f"- Root board: `{report.get('root_board_path')}`",
        f"- Manual board copy: `{report.get('manual_board_path')}`",
        "",
        "## Boards",
        "",
    ]
    for board in report.get("boards") or []:
        lines.append(f"- `{board.get('scene_id')}`: `{board.get('board_path')}`")
        if board.get("missing_required_roles"):
            lines.append(f"  - Missing required roles: `{', '.join(board['missing_required_roles'])}`")
    lines.extend(["", "## Checklist", ""])
    for item in report.get("manual_review_checklist") or []:
        lines.append(f"- {item}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_acceptance_report(out_root: Path, report: dict[str, Any]) -> Path:
    out_root.mkdir(parents=True, exist_ok=True)
    report_path = out_root / REPORT_NAME
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    index_path = out_root / INDEX_NAME
    write_acceptance_index(report, index_path)
    report["index_path"] = str(index_path)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report_path


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    args.out_root = args.out_root.resolve()
    runner_argv = build_runner_argv(args)
    if args.dry_run:
        print(json.dumps({
            "schema": "robohousegen.v16_21p.manual_acceptance_preview_plan",
            "runner_argv": runner_argv,
            "env_defaults": acceptance_env_defaults(args),
        }, ensure_ascii=False, indent=2), flush=True)
        return 0
    previous_env = apply_acceptance_env_defaults(args)
    try:
        pipeline_returncode = pipeline.main(runner_argv)
        report = build_acceptance_report(args.out_root, pipeline_returncode=pipeline_returncode)
    finally:
        restore_env(previous_env)
    report_path = write_acceptance_report(args.out_root, report)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    print(f"manual_acceptance_preview_report={report_path}", flush=True)
    if report.get("manual_board_path"):
        print(f"manual_acceptance_preview_board={report['manual_board_path']}", flush=True)
    if args.strict_pipeline and pipeline_returncode != 0:
        return int(pipeline_returncode)
    return 0 if report.get("manual_preview_passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
