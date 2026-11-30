#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from statistics import mean
from typing import Any

from PIL import Image, ImageEnhance, ImageOps, ImageStat


REVIEW_THRESHOLDS = {
    "preview": {
        "min_mean_luma": 70.0,
        "max_dark_pixel_ratio_lt50": 0.14,
        "max_clipped_bright_ratio_gt245": 0.08,
        "min_visible_pixel_ratio_20_245": 0.85,
    },
    "diagnostic_oblique": {
        "min_mean_luma": 70.0,
        "max_dark_pixel_ratio_lt50": 0.14,
        "max_clipped_bright_ratio_gt245": 0.08,
        "min_visible_pixel_ratio_20_245": 0.85,
    },
    "diagnostic_top": {
        "min_mean_luma": 55.0,
        "max_dark_pixel_ratio_lt50": 0.35,
        "max_clipped_bright_ratio_gt245": 0.08,
        "min_visible_pixel_ratio_20_245": 0.80,
    },
    "room_closeup": {
        "min_mean_luma": 62.0,
        "max_dark_pixel_ratio_lt50": 0.18,
        "max_clipped_bright_ratio_gt245": 0.12,
        "min_visible_pixel_ratio_20_245": 0.82,
    },
}


def infer_review_role(path: Path) -> str | None:
    name = path.name
    if name.endswith("_diagnostic_top.png"):
        return "diagnostic_top"
    if name.endswith("_diagnostic_oblique.png"):
        return "diagnostic_oblique"
    if name.endswith("_preview.png") and "reference_preview_board" not in name:
        return "preview"
    if (
        name.endswith("_human_view.png")
        or name.endswith("_cutaway_closeup.png")
        or name.endswith("_closeup.png")
    ):
        return "room_closeup"
    return None


def mean_luma(image: Image.Image) -> float:
    return float(ImageStat.Stat(image.convert("RGB").convert("L")).mean[0])


def _ratio(histogram: list[int], start: int, stop: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return float(sum(histogram[start:stop])) / float(total)


def image_quality_metrics(image: Image.Image) -> dict[str, float]:
    luma = image.convert("RGB").convert("L")
    hist = luma.histogram()
    total = int(sum(hist))
    return {
        "mean_luma": mean_luma(image),
        "dark_pixel_ratio_lt50": _ratio(hist, 0, 50, total),
        "clipped_bright_ratio_gt245": _ratio(hist, 246, 256, total),
        "visible_pixel_ratio_20_245": _ratio(hist, 20, 246, total),
    }


def failed_quality_checks(metrics: dict[str, float], thresholds: dict[str, float]) -> list[str]:
    failed = []
    if metrics["mean_luma"] < thresholds["min_mean_luma"]:
        failed.append("mean_luma_below_threshold")
    if metrics["dark_pixel_ratio_lt50"] > thresholds["max_dark_pixel_ratio_lt50"]:
        failed.append("dark_pixel_ratio_above_threshold")
    if metrics["clipped_bright_ratio_gt245"] > thresholds["max_clipped_bright_ratio_gt245"]:
        failed.append("clipped_bright_ratio_above_threshold")
    if metrics["visible_pixel_ratio_20_245"] < thresholds["min_visible_pixel_ratio_20_245"]:
        failed.append("visible_pixel_ratio_below_threshold")
    return failed


def _enhance_for_review(image: Image.Image, target_luma: float) -> Image.Image:
    out = image.convert("RGB")
    before_metrics = image_quality_metrics(out)
    if (
        before_metrics["clipped_bright_ratio_gt245"] > 0.12
        or before_metrics["visible_pixel_ratio_20_245"] < 0.82
        or before_metrics["mean_luma"] > 190.0
    ):
        lut = []
        knee = 210
        slope = 0.45
        for value in range(256):
            adjusted = value if value <= knee else knee + (value - knee) * slope
            lut.append(min(255, int(adjusted + 0.5)))
        out = out.point(lut * 3)
        out = ImageEnhance.Brightness(out).enhance(0.92)
    base_mean = mean_luma(out)
    if base_mean < 75.0:
        gamma, brightness, contrast = 0.48, 1.16, 1.03
    elif base_mean < 125.0:
        gamma, brightness, contrast = 0.62, 1.10, 1.02
    else:
        gamma, brightness, contrast = 0.78, 1.04, 1.00
    lut = [min(255, int(((value / 255.0) ** gamma) * 255 + 0.5)) for value in range(256)]
    out = out.point(lut * 3)
    out = ImageEnhance.Brightness(out).enhance(brightness)
    out = ImageEnhance.Contrast(out).enhance(contrast)
    after_mean = mean_luma(out)
    if after_mean < target_luma:
        factor = min(2.0, max(1.0, (target_luma + 3.0) / max(1.0, after_mean)))
        out = ImageEnhance.Brightness(out).enhance(factor)
    return out


def normalize_review_image(path: Path, *, backup: bool = True) -> dict[str, Any]:
    role = infer_review_role(path)
    if role is None:
        return {
            "path": str(path),
            "role": None,
            "normalized": False,
            "reason": "not_review_overview_image",
        }
    thresholds = REVIEW_THRESHOLDS[role]
    target_luma = thresholds["min_mean_luma"]
    with Image.open(path) as image:
        before_metrics = image_quality_metrics(image)
        before_failed = failed_quality_checks(before_metrics, thresholds)
        if not before_failed:
            return {
                "path": str(path),
                "role": role,
                "normalized": False,
                "mean_luma_before": round(before_metrics["mean_luma"], 3),
                "mean_luma_after": round(before_metrics["mean_luma"], 3),
                "failed_checks_before": [],
                "failed_checks_after": [],
            }
        out = _enhance_for_review(image, target_luma)
        after_metrics = image_quality_metrics(out)
        after_failed = failed_quality_checks(after_metrics, thresholds)
    if backup:
        backup_path = path.with_suffix(".before_review_normalize.png")
        if not backup_path.exists():
            shutil.copyfile(path, backup_path)
    out.save(path)
    return {
        "path": str(path),
        "role": role,
        "normalized": True,
        "mean_luma_before": round(before_metrics["mean_luma"], 3),
        "mean_luma_after": round(after_metrics["mean_luma"], 3),
        "dark_pixel_ratio_before": round(before_metrics["dark_pixel_ratio_lt50"], 5),
        "dark_pixel_ratio_after": round(after_metrics["dark_pixel_ratio_lt50"], 5),
        "failed_checks_before": before_failed,
        "failed_checks_after": after_failed,
        "target_min_mean_luma": target_luma,
    }


def discover_review_images(root: Path) -> list[Path]:
    if root.is_file():
        return [root] if infer_review_role(root) else []
    scene_dirs = sorted(path for path in root.glob("fullhome_asset_*") if path.is_dir())
    images: list[Path] = []
    for scene_dir in scene_dirs:
        images.extend(path for path in sorted(scene_dir.glob("*.png")) if infer_review_role(path))
    return images


def normalize_render_root(root: Path, *, backup: bool = True, write_report: bool = True) -> dict[str, Any]:
    root = root.resolve()
    images = discover_review_images(root)
    results = [normalize_review_image(path, backup=backup) for path in images]
    normalized = [item for item in results if item.get("normalized")]
    summary = {
        "schema": "robohousegen.render_review_normalize.v16_5",
        "output_root": str(root),
        "image_count": len(results),
        "normalized_count": len(normalized),
        "skipped_count": len(results) - len(normalized),
        "mean_luma_before_avg": round(mean(item["mean_luma_before"] for item in results), 3) if results else None,
        "mean_luma_after_avg": round(mean(item["mean_luma_after"] for item in results), 3) if results else None,
        "results": results,
    }
    if write_report and root.is_dir():
        (root / "render_review_normalize_report_v16_5.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalize review-facing RHG overview renders for readable preview metrics.")
    parser.add_argument("output_root", type=Path, help="Pipeline output root or one PNG.")
    parser.add_argument("--no-backup", action="store_true", help="Overwrite images without writing *.before_review_normalize.png backups.")
    args = parser.parse_args()
    summary = normalize_render_root(args.output_root, backup=not args.no_backup)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
