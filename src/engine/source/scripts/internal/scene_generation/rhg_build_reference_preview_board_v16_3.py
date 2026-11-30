#!/usr/bin/env python3
from __future__ import annotations

import argparse
from collections import deque
import json
import shutil
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps, ImageStat


BG = (238, 240, 239)
TEXT = (30, 39, 41)
MUTED = (116, 126, 128)
PLACEHOLDER_BG = (222, 226, 225)
PLACEHOLDER_STROKE = (196, 202, 201)
REQUIRED_PANEL_ROLES = ["whole_home", "floor_plan", "living_dining", "primary_bedroom", "kitchen", "bathroom"]


def load_font(size: int) -> ImageFont.ImageFont:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/Library/Fonts/Arial.ttf",
    ):
        font_path = Path(path)
        if font_path.exists():
            return ImageFont.truetype(str(font_path), size=size)
    return ImageFont.load_default()


def discover_scene_dirs(root: Path) -> list[Path]:
    if root.name.startswith("fullhome_asset_") and root.is_dir():
        return [root]
    return sorted(path for path in root.glob("fullhome_asset_*") if path.is_dir())


def first_existing(scene_dir: Path, names: list[str]) -> Path | None:
    for name in names:
        path = scene_dir / name
        if path.exists():
            return path
    return None


def label_from_diagnostic_name(scene_id: str, path: Path) -> str:
    stem = path.stem
    prefix = f"{scene_id}_diagnostic_"
    if stem.startswith(prefix):
        stem = stem[len(prefix):]
    if stem.endswith("_closeup"):
        stem = stem[: -len("_closeup")]
    if stem.endswith("_human_view"):
        stem = stem[: -len("_human_view")]
    return stem.replace("_", " ").upper()


def required_panel_roles() -> list[str]:
    return list(REQUIRED_PANEL_ROLES)


def panel_completeness(panels: list[dict[str, Any]]) -> dict[str, Any]:
    generated = {str(panel.get("role")) for panel in panels if panel.get("generated")}
    missing = [role for role in REQUIRED_PANEL_ROLES if role not in generated]
    return {
        "required_roles": required_panel_roles(),
        "generated_required_roles": [role for role in REQUIRED_PANEL_ROLES if role in generated],
        "missing_required_roles": missing,
        "required_panel_passed": not missing,
    }


def select_panels(scene_dir: Path) -> list[dict[str, Any]]:
    scene_id = scene_dir.name
    used: set[Path] = set()

    def take(label: str, names: list[str], role: str) -> dict[str, Any]:
        path = first_existing(scene_dir, names)
        if path is not None:
            used.add(path)
        return {
            "label": label,
            "role": role,
            "generated": path is not None,
            "image": str(path) if path is not None else None,
        }

    top_panels = [
        take("WHOLE HOME", [f"{scene_id}_preview.png"], "whole_home"),
        take("FLOOR PLAN", [f"{scene_id}_diagnostic_top.png"], "floor_plan"),
    ]
    bottom_panels: list[dict[str, Any]] = []
    room_candidates = [
        (
            "LIVING + DINING",
            [
                f"{scene_id}_diagnostic_living_human_view.png",
                f"{scene_id}_diagnostic_dining_human_view.png",
                f"{scene_id}_diagnostic_living_closeup.png",
                f"{scene_id}_diagnostic_living_cutaway_closeup.png",
            ],
            "living_dining",
        ),
        (
            "PRIMARY BEDROOM",
            [
                f"{scene_id}_diagnostic_primary_bedroom_human_view.png",
                f"{scene_id}_diagnostic_bedroom_human_view.png",
                f"{scene_id}_diagnostic_master_bedroom_human_view.png",
                f"{scene_id}_diagnostic_primary_bedroom_closeup.png",
                f"{scene_id}_diagnostic_bedroom_closeup.png",
                f"{scene_id}_diagnostic_master_bedroom_closeup.png",
                f"{scene_id}_diagnostic_primary_bedroom_cutaway_closeup.png",
                f"{scene_id}_diagnostic_bedroom_cutaway_closeup.png",
                f"{scene_id}_diagnostic_master_bedroom_cutaway_closeup.png",
            ],
            "primary_bedroom",
        ),
        (
            "KITCHEN",
            [
                f"{scene_id}_diagnostic_kitchen_human_view.png",
                f"{scene_id}_diagnostic_kitchen_closeup.png",
                f"{scene_id}_diagnostic_kitchen_cutaway_closeup.png",
            ],
            "kitchen",
        ),
        (
            "BATHROOM",
            [
                f"{scene_id}_diagnostic_bathroom_human_view.png",
                f"{scene_id}_diagnostic_bathroom_closeup.png",
                f"{scene_id}_diagnostic_bathroom_cutaway_closeup.png",
            ],
            "bathroom",
        ),
    ]
    for label, names, role in room_candidates:
        panel = take(label, names, role)
        if panel["generated"]:
            bottom_panels.append(panel)

    optional_panels: list[dict[str, Any]] = []
    door_header = take(
        "DOOR HEADER",
        [f"{scene_id}_diagnostic_door_header_closeup.png"],
        "door_header_validation",
    )
    if door_header["generated"]:
        optional_panels.append(door_header)

    fallback_names = [
        (f"{scene_id}_diagnostic_oblique.png", "OBLIQUE", "oblique"),
        (f"{scene_id}_diagnostic_dining_closeup.png", "DINING CLOSEUP", "dining_closeup"),
        (f"{scene_id}_diagnostic_door_hinge_closeup.png", "DOOR / HINGE CLOSEUP", "door_hinge_closeup"),
    ]
    for name, label, role in fallback_names:
        path = scene_dir / name
        if len(bottom_panels) >= 4:
            break
        if path.exists() and path not in used:
            used.add(path)
            bottom_panels.append({"label": label, "role": role, "generated": True, "image": str(path)})

    for path in sorted(scene_dir.glob(f"{scene_id}_diagnostic_*.png")):
        if len(bottom_panels) >= 4:
            break
        if path in used:
            continue
        used.add(path)
        bottom_panels.append(
            {
                "label": label_from_diagnostic_name(scene_id, path),
                "role": "diagnostic_extra",
                "generated": True,
                "image": str(path),
            }
        )

    placeholder_labels = [
        ("LIVING + DINING", "living_dining"),
        ("PRIMARY BEDROOM", "primary_bedroom"),
        ("KITCHEN", "kitchen"),
        ("BATHROOM", "bathroom"),
    ]
    for label, role in placeholder_labels:
        if len(bottom_panels) >= 4:
            break
        bottom_panels.append({"label": label, "role": role, "generated": False, "image": None})

    # Keep the public review board to the reference-style six core panels.
    # Validation closeups such as door-header checks are still rendered and kept
    # next to the scene, but they are too specialized/noisy for the main board.
    panels = top_panels + bottom_panels[:4]
    for index, panel in enumerate(panels, start=1):
        panel["index"] = index
    return panels


def enhance_image(image: Image.Image) -> Image.Image:
    out = image.convert("RGB")
    out = replace_connected_near_black_background(out)
    out = ImageOps.autocontrast(out, cutoff=0.5)
    metrics = image_luma_metrics(out)
    if metrics["clipped_bright_ratio_gt245"] > 0.18 or metrics["mean_luma"] > 200:
        out = compress_highlights(out)
        metrics = image_luma_metrics(out)
    mean_luma = metrics["mean_luma"]
    if metrics["dark_pixel_ratio_lt50"] > 0.18:
        gamma, brightness, contrast = 0.55, 1.00, 0.95
    elif mean_luma < 75:
        gamma, brightness, contrast = 0.48, 1.16, 1.03
    elif mean_luma < 125:
        gamma, brightness, contrast = 0.62, 1.10, 1.02
    elif mean_luma > 180:
        gamma, brightness, contrast = 1.02, 0.96, 0.96
    else:
        gamma, brightness, contrast = 0.78, 1.04, 1.00
    lut = [min(255, int(((value / 255.0) ** gamma) * 255 + 0.5)) for value in range(256)]
    out = out.point(lut * 3)
    out = ImageEnhance.Brightness(out).enhance(brightness)
    out = ImageEnhance.Contrast(out).enhance(contrast)
    if image_luma_metrics(out)["clipped_bright_ratio_gt245"] > 0.18:
        out = compress_highlights(out, knee=220, slope=0.35, brightness=0.96)
    out = replace_connected_near_black_background(out, threshold=55)
    return out


def image_luma_metrics(image: Image.Image) -> dict[str, float]:
    luma = image.convert("RGB").convert("L")
    hist = luma.histogram()
    total = max(1, int(sum(hist)))
    return {
        "mean_luma": float(ImageStat.Stat(luma).mean[0]),
        "dark_pixel_ratio_lt50": float(sum(hist[:50])) / float(total),
        "clipped_bright_ratio_gt245": float(sum(hist[246:])) / float(total),
    }


def compress_highlights(
    image: Image.Image,
    *,
    knee: int = 215,
    slope: float = 0.45,
    brightness: float = 0.97,
) -> Image.Image:
    lut = []
    for value in range(256):
        adjusted = value if value <= knee else knee + (value - knee) * slope
        lut.append(min(255, int(adjusted + 0.5)))
    out = image.convert("RGB").point(lut * 3)
    return ImageEnhance.Brightness(out).enhance(brightness)


def board_level_review_tone_map_v16_21p(image: Image.Image) -> Image.Image:
    """Lift board-level dark backgrounds after panel composition.

    Per-panel enhancement happens before the board is assembled, but a full board
    can still fail the objective review threshold when one large panel contains a
    dark exterior/background. Keep the drawing intact and only raise low luma
    values enough for human review readability.
    """
    out = image.convert("RGB")
    metrics = image_luma_metrics(out)
    if metrics["dark_pixel_ratio_lt50"] <= 0.16:
        return out
    lut = []
    for value in range(256):
        if value < 88:
            adjusted = max(value, 54 + value * 0.52)
        else:
            adjusted = value
        lut.append(min(255, int(adjusted + 0.5)))
    out = out.point(lut * 3)
    if image_luma_metrics(out)["dark_pixel_ratio_lt50"] > 0.16:
        out = ImageEnhance.Brightness(out).enhance(1.04)
    return out


def replace_connected_near_black_background(
    image: Image.Image,
    *,
    fill: tuple[int, int, int] = BG,
    threshold: int = 14,
) -> Image.Image:
    out = image.convert("RGB")
    width, height = out.size
    if width <= 0 or height <= 0:
        return out
    pixels = out.load()
    visited = bytearray(width * height)
    queue: deque[tuple[int, int]] = deque()

    def is_near_black(x: int, y: int) -> bool:
        r, g, b = pixels[x, y]
        return max(r, g, b) <= threshold

    def add_seed(x: int, y: int) -> None:
        idx = y * width + x
        if not visited[idx] and is_near_black(x, y):
            visited[idx] = 1
            queue.append((x, y))

    for x in range(width):
        add_seed(x, 0)
        add_seed(x, height - 1)
    for y in range(height):
        add_seed(0, y)
        add_seed(width - 1, y)

    while queue:
        x, y = queue.popleft()
        pixels[x, y] = fill
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if nx < 0 or ny < 0 or nx >= width or ny >= height:
                continue
            idx = ny * width + nx
            if visited[idx] or not is_near_black(nx, ny):
                continue
            visited[idx] = 1
            queue.append((nx, ny))
    return out


def fit_image(path: Path, size: tuple[int, int], auto_enhance: bool) -> Image.Image:
    with Image.open(path) as image:
        working = enhance_image(image) if auto_enhance else image.convert("RGB")
        fitted = ImageOps.fit(working, size, method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        return replace_connected_near_black_background(fitted)


def draw_panel(
    board: Image.Image,
    panel: dict[str, Any],
    box: tuple[int, int, int, int],
    font: ImageFont.ImageFont,
    auto_enhance: bool,
) -> None:
    draw = ImageDraw.Draw(board)
    x, label_y, width, image_height = box
    label = f"{panel['index']:02d}  {panel['label']}"
    draw.text((x, label_y), label, fill=TEXT, font=font)
    image_y = label_y + int(font.size * 1.45)
    if panel.get("generated") and panel.get("image"):
        image = fit_image(Path(panel["image"]), (width, image_height), auto_enhance=auto_enhance)
        board.paste(image, (x, image_y))
        return

    draw.rectangle((x, image_y, x + width, image_y + image_height), fill=PLACEHOLDER_BG, outline=PLACEHOLDER_STROKE, width=2)
    missing = "NOT GENERATED"
    bbox = draw.textbbox((0, 0), missing, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    draw.text(
        (x + (width - text_w) / 2, image_y + (image_height - text_h) / 2),
        missing,
        fill=MUTED,
        font=font,
    )


def build_board(scene_dir: Path, *, width: int, height: int, auto_enhance: bool) -> dict[str, Any]:
    panels = select_panels(scene_dir)
    completeness = panel_completeness(panels)
    margin = max(12, round(width * 0.0125))
    gap = max(12, round(width * 0.0125))
    font_size = max(12, round(width / 96))
    font = load_font(font_size)
    label_band = int(font_size * 1.45)
    usable_h = height - (margin * 2) - gap - (label_band * 2)
    top_image_h = max(120, int(usable_h * 0.68))
    bottom_image_h = max(90, usable_h - top_image_h)
    top_w = (width - (margin * 2) - gap) // 2
    bottom_count = max(4, len(panels) - 2)
    bottom_w = (width - (margin * 2) - (gap * (bottom_count - 1))) // bottom_count

    board = Image.new("RGB", (width, height), BG)
    top_y = margin
    bottom_y = margin + label_band + top_image_h + gap
    boxes = [
        (margin, top_y, top_w, top_image_h),
        (margin + top_w + gap, top_y, top_w, top_image_h),
    ]
    for idx in range(bottom_count):
        boxes.append((margin + idx * (bottom_w + gap), bottom_y, bottom_w, bottom_image_h))

    for panel, box in zip(panels, boxes):
        draw_panel(board, panel, box, font, auto_enhance=auto_enhance)

    board = board_level_review_tone_map_v16_21p(board)
    output_path = scene_dir / f"{scene_dir.name}_reference_preview_board.png"
    board.save(output_path, quality=95)
    return {
        "scene_id": scene_dir.name,
        "board_path": str(output_path),
        "width": width,
        "height": height,
        "auto_enhance": auto_enhance,
        "panels": panels,
        **completeness,
    }


def build_preview_boards(root: Path, *, width: int = 1920, height: int = 1100, auto_enhance: bool = True) -> dict[str, Any]:
    root = root.resolve()
    scene_dirs = discover_scene_dirs(root)
    boards = [build_board(scene_dir, width=width, height=height, auto_enhance=auto_enhance) for scene_dir in scene_dirs]
    if boards:
        shutil.copyfile(boards[0]["board_path"], root / "preview_board_v16_3.png")
    summary = {
        "schema": "robohousegen.preview_board.v16_3",
        "output_root": str(root),
        "built_count": len(boards),
        "required_roles": required_panel_roles(),
        "required_panel_passed_count": sum(1 for board in boards if board.get("required_panel_passed")),
        "required_panel_failed_count": sum(1 for board in boards if not board.get("required_panel_passed")),
        "missing_required_total": sum(len(board.get("missing_required_roles", [])) for board in boards),
        "boards": boards,
        "root_board_path": str(root / "preview_board_v16_3.png") if boards else None,
    }
    (root / "preview_board_v16_3.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Build reference-style preview boards from RoboHouseGen Blender render outputs.")
    parser.add_argument("output_root", type=Path, help="Pipeline output root or a single fullhome_asset_* scene directory.")
    parser.add_argument("--width", type=int, default=int(1920))
    parser.add_argument("--height", type=int, default=int(1100))
    parser.add_argument("--no-auto-enhance", action="store_true", help="Keep original render brightness and contrast.")
    args = parser.parse_args()

    summary = build_preview_boards(args.output_root, width=args.width, height=args.height, auto_enhance=not args.no_auto_enhance)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 0 if summary["built_count"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
