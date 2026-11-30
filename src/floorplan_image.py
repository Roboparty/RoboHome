"""Offline JPG/PNG floorplan extraction using local Qwen3-VL and OpenCV."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from statistics import median
from pathlib import Path
from typing import Any


_ROOM_TYPES = {
    "bedroom": "bedroom",
    "master bedroom": "bedroom",
    "guest bedroom": "bedroom",
    "卧室": "bedroom",
    "主卧": "bedroom",
    "次卧": "bedroom",
    "living_room": "living_room",
    "living room": "living_room",
    "living": "living_room",
    "客厅": "living_room",
    "起居室": "living_room",
    "dining_room": "dining_room",
    "dining room": "dining_room",
    "dining": "dining_room",
    "餐厅": "dining_room",
    "kitchen": "kitchen",
    "厨房": "kitchen",
    "bathroom": "bathroom",
    "bath": "bathroom",
    "卫生间": "bathroom",
    "洗手间": "bathroom",
    "厕所": "bathroom",
    "浴室": "bathroom",
    "study": "study",
    "office": "study",
    "书房": "study",
    "balcony": "balcony",
    "阳台": "balcony",
    "hallway": "hallway",
    "corridor": "hallway",
    "走廊": "hallway",
    "过道": "hallway",
}

_PROMPT = """Inspect this residential floorplan image. Return JSON only with this schema:
{
  "rooms":[{"label":"visible label or short semantic name","room_type":"bedroom|living_room|dining_room|kitchen|bathroom|study|balcony|hallway","bbox_1000":[left,top,right,bottom],"confidence":0.0,"area_text":"optional exact printed room area, e.g. 22.6 m², 22.6㎡, 22.6平方米"}],
  "doors":[{"bbox_1000":[left,top,right,bottom],"confidence":0.0}],
  "windows":[{"bbox_1000":[left,top,right,bottom],"confidence":0.0}],
  "dimension_labels":[{"text":"exact printed dimension including unit","line_1000":[[x1,y1],[x2,y2]],"confidence":0.0}],
  "notes":[]
}
Coordinates are normalized to the whole original image from 0 to 1000, with origin at top left.
Include a room only when its interior boundary can be located. Do not invent missing dimensions,
doors, windows, or labels. Report dimension text exactly as printed, including units printed
in a shared dimension legend. Omit area_text unless an area is printed inside that room;
copy the area and its unit verbatim, never calculate or guess it. A room bounding box is a
geometric outline, not the label position. Ignore furniture symbols when estimating room extents."""


class FloorplanImageError(ValueError):
    """Raised when an image cannot safely become a floorplan draft."""


class FloorplanScaleConfirmationRequired(FloorplanImageError):
    def __init__(self, message: str, draft: dict[str, Any]) -> None:
        super().__init__(message)
        self.draft = draft


def _json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError as error:
        raise FloorplanImageError(f"Qwen3-VL returned invalid JSON: {error}") from error
    if not isinstance(result, dict):
        raise FloorplanImageError("Qwen3-VL response must be a JSON object")
    return result


def _box(value: Any, name: str) -> list[float]:
    if isinstance(value, dict):
        value = [value.get(key) for key in ("left", "top", "right", "bottom")]
    if not isinstance(value, list) or len(value) != 4:
        raise FloorplanImageError(f"{name} must be [left, top, right, bottom]")
    coords = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
            raise FloorplanImageError(f"{name} coordinates must be finite numbers")
        if item < 0 or item > 1000:
            raise FloorplanImageError(f"{name} coordinates must be between 0 and 1000")
        coords.append(float(item))
    if coords[2] <= coords[0] or coords[3] <= coords[1]:
        raise FloorplanImageError(f"{name} has non-positive area")
    return coords


def _point(value: Any, name: str) -> list[float]:
    if not isinstance(value, list) or len(value) != 2:
        raise FloorplanImageError(f"{name} must be [x, y]")
    point = []
    for item in value:
        if (isinstance(item, bool) or not isinstance(item, (int, float))
                or not math.isfinite(item) or item < 0 or item > 1000):
            raise FloorplanImageError(f"{name} coordinates must be between 0 and 1000")
        point.append(float(item))
    return point


def _wall_lines(rgb_image: Any) -> tuple[int, int, list[float], list[float], dict[str, Any]]:
    try:
        import cv2
        import numpy as np
    except ImportError as error:
        raise FloorplanImageError(
            "OpenCV is required for floorplan wall-line extraction; install requirements-floorplan.txt"
        ) from error

    # Decode once with PIL in the caller: EXIF orientation and PNG modes cannot
    # make OpenCV's coordinates differ from the image passed to Qwen.
    image = cv2.cvtColor(np.asarray(rgb_image), cv2.COLOR_RGB2GRAY)
    height, width = image.shape
    if width < 128 or height < 128:
        raise FloorplanImageError("Floorplan image must be at least 128 by 128 pixels")
    block_size = min(51, min(width, height) // 2 * 2 - 1)
    block_size = max(15, block_size if block_size % 2 else block_size - 1)
    binary = cv2.adaptiveThreshold(
        image, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV,
        block_size, 9,
    )
    horizontal_kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT, (max(12, width // 40), 1)
    )
    vertical_kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT, (1, max(12, height // 40))
    )
    horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN, horizontal_kernel)
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, vertical_kernel)

    def line_centers(mask, *, horizontal_axis: bool) -> list[float]:
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        centers = []
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            length = w if horizontal_axis else h
            minimum = max(24, int((width if horizontal_axis else height) * 0.035))
            if length >= minimum:
                centers.append(float(y + h / 2 if horizontal_axis else x + w / 2))
        return sorted(centers)

    horizontal_lines = line_centers(horizontal, horizontal_axis=True)
    vertical_lines = line_centers(vertical, horizontal_axis=False)
    evidence = {
        "threshold": "adaptive_gaussian_inverse",
        "horizontal_line_count": len(horizontal_lines),
        "vertical_line_count": len(vertical_lines),
        "opencv": cv2.__version__,
    }
    return width, height, horizontal_lines, vertical_lines, evidence


def _snap(value: float, candidates: list[float], tolerance: float) -> tuple[float, float | None]:
    if not candidates:
        return value, None
    nearest = min(candidates, key=lambda candidate: abs(candidate - value))
    if abs(nearest - value) > tolerance:
        return value, None
    return nearest, nearest


def _canonical_room_type(label: Any, room_type: Any) -> str:
    for value in (room_type, label):
        if isinstance(value, str):
            normalized = value.strip().casefold()
            if normalized in _ROOM_TYPES:
                return _ROOM_TYPES[normalized]
    raise FloorplanImageError(
        f"Unsupported or ambiguous room label/type: {label!r}/{room_type!r}"
    )


def _mm_legend(value: Any) -> bool:
    if isinstance(value, list):
        return any(_mm_legend(item) for item in value)
    if isinstance(value, dict):
        return any(_mm_legend(f"{key}: {item}") if isinstance(item, str)
                   else _mm_legend(item) for key, item in value.items())
    if not isinstance(value, str):
        return False
    return bool(re.search(
        r"(?:units?\s*(?:[:=：]|are\b|is\b|in\b)?\s*|单位\s*[:：=为是]?\s*|"
        r"dimensions?\b\s*(?:(?:are|is)\s+)?(?:in\s+|[:=：]\s*)?)(?:mm|毫米)(?![a-z\d²㎡^])",
        value, re.I,
    ))


def _normalize_observation(observation: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate containers strictly; normalize or reject individual evidence rows."""
    if not isinstance(observation, dict):
        raise FloorplanImageError("Qwen3-VL response must be a JSON object")
    if not isinstance(observation.get("rooms"), list) or not observation["rooms"]:
        raise FloorplanImageError("Qwen3-VL found no rooms with usable boundaries")
    normalized = dict(observation)
    rejected = []

    def reject(kind: str, index: int, row: Any, reason: str) -> None:
        rejected.append({
            "type": kind, "index": index, "reason": reason,
            "raw_fragment": json.dumps(row, ensure_ascii=False)[:1000],
        })

    for kind in ("rooms", "doors", "windows", "dimension_labels"):
        rows = observation.get(kind, [])
        if not isinstance(rows, list):
            raise FloorplanImageError(f"{kind} must be a list")
        normalized[kind] = []
        for index, row in enumerate(rows):
            name = f"{kind}[{index}]"
            try:
                if not isinstance(row, dict):
                    raise FloorplanImageError(f"{name} must be an object")
                confidence = row.get("confidence", .5)
                if isinstance(confidence, str):
                    try:
                        confidence = float(confidence)
                    except ValueError as error:
                        raise FloorplanImageError(f"{name}.confidence must be numeric") from error
                if (isinstance(confidence, bool) or not isinstance(confidence, (int, float))
                        or not math.isfinite(confidence) or not 0 <= confidence <= 1):
                    raise FloorplanImageError(f"{name}.confidence must be between 0 and 1")
                item = {**row, "confidence": float(confidence),
                        "confidence_defaulted": "confidence" not in row}
                if kind == "dimension_labels":
                    # This flag is derived locally, never trusted from model JSON.
                    item.pop("unit_assumed_mm", None)
                    if not isinstance(row.get("text"), str):
                        raise FloorplanImageError(f"{name} requires exact text")
                    line = row.get("line_1000")
                    singleton_coordinates = isinstance(line, list) and len(line) == 1
                    if singleton_coordinates:
                        line = line[0]
                    packed_coordinates = isinstance(line, list) and len(line) == 4
                    if packed_coordinates:
                        line = [line[:2], line[2:]]
                    if not isinstance(line, list) or len(line) != 2:
                        raise FloorplanImageError(f"{name}.line_1000 must have two points")
                    item["line_1000"] = [_point(point, f"{name}.line_1000[{point_index}]")
                                         for point_index, point in enumerate(line)]
                    # Singleton four-coordinate rows are the observed text-box
                    # form. Preserve legacy flat/pair endpoints, including skew.
                    # Never trust a model-supplied geometry flag.
                    first, second = item["line_1000"]
                    item["geometry_kind"] = (
                        "text_box" if singleton_coordinates and packed_coordinates
                        and first[0] != second[0]
                        and first[1] != second[1] else "line_endpoints"
                    )
                else:
                    item["bbox_1000"] = _box(row.get("bbox_1000"), f"{name}.bbox_1000")
                    if kind == "rooms":
                        item["room_type"] = _canonical_room_type(row.get("label"), row.get("room_type"))
                normalized[kind].append((index, item))
            except FloorplanImageError as error:
                reject(kind, index, row, str(error))
    if not normalized["rooms"]:
        raise FloorplanImageError("Qwen3-VL found no rooms with usable boundaries; all rooms are invalid")

    # Inspect all well-formed labels first so a shared unit can appear later.
    mm_context = any(re.search(r"(?<![a-z])(?:mm|毫米)(?![a-z\d²㎡^])", row["text"], re.I)
                     for _, row in normalized["dimension_labels"])
    mm_context = mm_context or _mm_legend(observation.get("notes")) or _mm_legend(observation.get("legend"))
    dimensions = []
    for index, row in normalized["dimension_labels"]:
        if re.fullmatch(r"\s*\d+\s*", row["text"]):
            if not mm_context:
                reject("dimension_labels", index, observation["dimension_labels"][index],
                       "Unitless dimension requires another mm label or explicit mm units in notes/legend")
                continue
            row["unit_assumed_mm"] = True
        dimensions.append((index, row))
    normalized["dimension_labels"] = dimensions
    for kind in ("rooms", "doors", "windows", "dimension_labels"):
        normalized[kind] = [row for _, row in normalized[kind]]
    return normalized, rejected


def _native_window_candidates(
    windows: list[dict[str, Any]],
    pixel_boxes: list[tuple[str, list[float], str]],
    *,
    image_size: tuple[int, int],
    scale_m_per_pixel: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    width, height = image_size
    min_x = min(box[0] for _, box, _ in pixel_boxes)
    max_y = max(box[3] for _, box, _ in pixel_boxes)
    usable = []
    audit = []
    for index, row in enumerate(windows):
        confidence = float(row["confidence"])
        if confidence < 0.75:
            audit.append({"candidate_index": index, "status": "rejected",
                          "reason": "confidence_below_0.75"})
            continue
        left, top, right, bottom = [
            value * extent / 1000
            for value, extent in zip(row["bbox_1000"], (width, height, width, height))
        ]
        cx, cy = (left + right) / 2, (top + bottom) / 2
        candidates = []
        for room_id, (x0, y0, x1, y1), room_type in pixel_boxes:
            candidates.extend([
                (abs(cx - x0), "W", "V", x0, y0, y1, bottom - top, room_id, room_type),
                (abs(cx - x1), "E", "V", x1, y0, y1, bottom - top, room_id, room_type),
                (abs(cy - y0), "N", "H", y0, x0, x1, right - left, room_id, room_type),
                (abs(cy - y1), "S", "H", y1, x0, x1, right - left, room_id, room_type),
            ])
        distance, side, orientation, edge, along0, along1, span_px, room_id, room_type = min(
            candidates, key=lambda item: item[0]
        )
        tolerance = max(8.0, min(width, height) * 0.025)
        if distance > tolerance:
            audit.append({"candidate_index": index, "status": "rejected",
                          "reason": "candidate_not_on_detected_room_boundary",
                          "nearest_boundary_distance_px": round(distance, 2)})
            continue
        half_span = max(0.0, span_px / 2)
        low_px = max(along0, (cx if orientation == "H" else cy) - half_span)
        high_px = min(along1, (cx if orientation == "H" else cy) + half_span)
        if high_px <= low_px:
            audit.append({"candidate_index": index, "status": "rejected",
                          "reason": "candidate_does_not_overlap_room_boundary"})
            continue
        if orientation == "V":
            line_m = (edge - min_x) * scale_m_per_pixel
            interval = [
                (max_y - high_px) * scale_m_per_pixel,
                (max_y - low_px) * scale_m_per_pixel,
            ]
        else:
            line_m = (max_y - edge) * scale_m_per_pixel
            interval = [
                (low_px - min_x) * scale_m_per_pixel,
                (high_px - min_x) * scale_m_per_pixel,
            ]
        window_width = interval[1] - interval[0]
        if window_width < 0.45:
            audit.append({"candidate_index": index, "status": "rejected",
                          "reason": "candidate_width_below_0.45m"})
            continue
        candidate = {
            "window_id": f"image_window_{index + 1:02d}",
            "room_id": room_id,
            "room_type": room_type,
            "wall_orientation": orientation,
            "wall_line_m": round(line_m, 4),
            "window_interval_m": [round(value, 4) for value in interval],
            "window_width_m": round(window_width, 4),
            "sill_height_m": 0.9,
            "head_height_m": 2.4,
            "side": side,
            "source": "local_qwen3_vl_image_candidate",
            "exterior": True,
            "confidence": confidence,
        }
        usable.append(candidate)
        audit.append({"candidate_index": index, "status": "accepted_as_native_candidate",
                      "window_id": candidate["window_id"], "room_id": room_id,
                      "side": side})
    return usable, audit


def resolve_native_window_candidates(
    candidates: list[dict[str, Any]],
    final_windows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    final_by_id = {window.get("window_id"): window for window in final_windows}
    final_by_room: dict[Any, list[dict[str, Any]]] = {}
    for window in final_windows:
        final_by_room.setdefault(window.get("room_id"), []).append(window)
    resolutions = []
    for candidate in candidates:
        candidate_id = candidate.get("window_id")
        room_id = candidate.get("room_id")
        retained = final_by_id.get(candidate_id)
        alternatives = final_by_room.get(room_id, [])
        if retained:
            resolution = {"status": "retained", "final_window_id": retained["window_id"]}
        elif alternatives:
            resolution = {
                "status": "replaced_by_native_window_placement",
                "final_window_ids": [window["window_id"] for window in alternatives],
            }
        else:
            resolution = {"status": "not_retained_by_native_geometry"}
        resolutions.append({
            "candidate_window_id": candidate_id,
            "room_id": room_id,
            **resolution,
        })
    return resolutions


def _area_m2(text: Any) -> float | None:
    if not isinstance(text, str):
        return None
    match = re.fullmatch(
        r"\s*(?:面积\s*[:：]?\s*)?(\d+(?:[.,]\d+)?)\s*(?:m\s*(?:²|\^\s*2|2)|㎡|平方米)\s*",
        text, re.I,
    )
    if match:
        area = float(match.group(1).replace(",", "."))
        if math.isfinite(area) and area > 0:
            return area
    return None


def _scale_estimation(dimensions: list[float], areas: list[float]) -> dict[str, Any]:
    values = dimensions + areas
    center = median(values) if values else None
    spread = (max(values) - min(values)) / center if values else None
    dimension_median = median(dimensions) if dimensions else None
    area_median = median(areas) if areas else None
    difference = None
    if dimension_median is not None and area_median is not None:
        difference = abs(dimension_median - area_median) / min(dimension_median, area_median)
    dimension_spread = ((max(dimensions) - min(dimensions)) / dimension_median
                        if dimensions else None)
    area_spread = (max(areas) - min(areas)) / area_median if areas else None
    # Check each source independently: pooling the spreads can reject sources
    # whose medians differ by less than 10%. Keep the pooled value for auditing.
    # Tiny floating point roundoff at exactly 3%/10% must not change the decision.
    consistent = (bool(values)
                  and all(value is None or value <= .10 + 1e-12
                          for value in (dimension_spread, area_spread))
                  and (difference is None or difference <= .10 + 1e-12))
    reason = ("insufficient_candidates" if len(values) < 2 else
              "inconsistent_candidates" if not consistent else None)
    preferred = dimension_median if dimensions else area_median
    warnings = []
    if difference is not None and .03 + 1e-12 < difference <= .10 + 1e-12:
        warnings.append(
            f"Dimension and area scale medians differ by {difference:.1%} (3-10%); "
            "preferring dimension text. OpenCV extents may follow outer wall "
            "surfaces or centerlines, with uncertainty of about one wall thickness."
        )
    return {
        "candidate_count": len(values),
        "dimension_candidate_count": len(dimensions),
        "area_candidate_count": len(areas),
        "candidate_median_m_per_pixel": center,
        "dimension_median_m_per_pixel": dimension_median,
        "area_median_m_per_pixel": area_median,
        "spread_fraction": spread,
        "spread_definition": "(max - min) / combined_median",
        "dimension_spread_fraction": dimension_spread,
        "area_spread_fraction": area_spread,
        "source_median_difference_fraction": difference,
        "source_difference_definition": "abs(dimension_median - area_median) / min(source_medians)",
        "maximum_spread_fraction": .10,
        "preferred_source": "dimension_text" if dimensions else "area_text" if areas else None,
        "warnings": warnings,
        "accepted": reason is None,
        "rejection_reason": reason,
        # A single consistent candidate remains a hint for the existing draft UI.
        "inferred_scale_m_per_pixel": preferred if consistent else None,
    }


def build_floorplan_plan(
    observation: dict[str, Any],
    *,
    image_size: tuple[int, int],
    scale_m_per_pixel: float | None,
    horizontal_lines: list[float] | None = None,
    vertical_lines: list[float] | None = None,
    source_image: str = "",
    image_sha256: str = "",
    wall_evidence: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if scale_m_per_pixel is not None and (
        isinstance(scale_m_per_pixel, bool)
        or not isinstance(scale_m_per_pixel, (int, float))
        or not math.isfinite(scale_m_per_pixel)
        or scale_m_per_pixel <= 0
    ):
        raise FloorplanImageError("Confirmed scale must be a positive finite number")
    observation, rejected_evidence = _normalize_observation(observation)
    width, height = image_size
    raw_rooms = observation["rooms"]

    horizontal_lines = horizontal_lines or []
    vertical_lines = vertical_lines or []
    tolerance_x = max(6.0, width * 0.015)
    tolerance_y = max(6.0, height * 0.015)
    rooms: list[dict[str, Any]] = []
    semantic_evidence = []
    area_evidence = []
    area_scale_candidates = []
    type_counts: dict[str, int] = {}
    pixel_boxes = []
    for index, row in enumerate(raw_rooms):
        confidence = row["confidence"]
        if confidence < 0.60:
            raise FloorplanImageError(f"rooms[{index}] confidence is too low to build a draft")
        bbox = _box(row.get("bbox_1000"), f"rooms[{index}].bbox_1000")
        x0, y0, x1, y1 = [value * extent / 1000
                          for value, extent in zip(bbox, (width, height, width, height))]
        if x1 - x0 < 20 or y1 - y0 < 20:
            raise FloorplanImageError(f"rooms[{index}] boundary is too small in the source image")
        snapped_x0, line_x0 = _snap(x0, vertical_lines, tolerance_x)
        snapped_x1, line_x1 = _snap(x1, vertical_lines, tolerance_x)
        snapped_y0, line_y0 = _snap(y0, horizontal_lines, tolerance_y)
        snapped_y1, line_y1 = _snap(y1, horizontal_lines, tolerance_y)
        if snapped_x1 <= snapped_x0 or snapped_y1 <= snapped_y0:
            raise FloorplanImageError(f"OpenCV wall snapping collapsed rooms[{index}]")
        room_type = _canonical_room_type(row.get("label"), row.get("room_type"))
        type_counts[room_type] = type_counts.get(room_type, 0) + 1
        if room_type == "bedroom":
            room_id = ("master" if type_counts[room_type] == 1 else
                       "guest" if type_counts[room_type] == 2 else
                       f"bedroom_{type_counts[room_type]}")
            native_type = "master_bedroom" if type_counts[room_type] == 1 else "guest_bedroom"
        else:
            base_id = {
                "living_room": "living", "dining_room": "dining",
                "bathroom": "bath",
            }.get(room_type, room_type)
            room_id = base_id if type_counts[room_type] == 1 else f"{base_id}_{type_counts[room_type]}"
            native_type = room_type
        pixel_boxes.append((
            room_id, [snapped_x0, snapped_y0, snapped_x1, snapped_y1], native_type
        ))
        area_text = row.get("area_text")
        if area_text is not None:
            area = _area_m2(area_text)
            pixel_area = (snapped_x1 - snapped_x0) * (snapped_y1 - snapped_y0)
            candidate = math.sqrt(area / pixel_area) if area is not None else None
            if candidate is not None:
                area_scale_candidates.append(candidate)
            area_evidence.append({
                "room_id": room_id, "text": area_text, "area_m2": area,
                "source": "room_area_text",
                "pixel_area_px2": pixel_area,
                "bounds_px": [snapped_x0, snapped_y0, snapped_x1, snapped_y1],
                "inferred_scale_m_per_pixel": candidate,
            })
        semantic_evidence.append({
            "room_id": room_id,
            "label": str(row.get("label") or ""),
            "room_type": room_type,
            "confidence": round(float(confidence), 4),
            "confidence_defaulted": row["confidence_defaulted"],
            "bbox_1000": [round(value, 3) for value in bbox],
            "opencv_wall_snaps_px": {
                "left": line_x0, "top": line_y0, "right": line_x1, "bottom": line_y1,
            },
        })

    for index, (room_id, (x0, y0, x1, y1), _) in enumerate(pixel_boxes):
        for other_id, (a, b, c, d), _other_type in pixel_boxes[index + 1:]:
            overlap_x = min(x1, c) - max(x0, a)
            overlap_y = min(y1, d) - max(y0, b)
            if overlap_x > 0 and overlap_y > 0:
                raise FloorplanImageError(
                    f"Detected room bounds overlap: {room_id} and {other_id}; "
                    "correct the floorplan draft before building."
                )

    doors = observation.get("doors", [])
    windows = observation.get("windows", [])
    dimension_labels = observation.get("dimension_labels", [])
    candidates = {}
    for key, rows in (("doors", doors), ("windows", windows)):
        candidates[key] = []
        for index, row in enumerate(rows):
            candidates[key].append({
                "bbox_1000": row["bbox_1000"],
                "confidence": round(row["confidence"], 4),
                "confidence_defaulted": row["confidence_defaulted"],
            })
    dimension_evidence = []
    dimension_scale_candidates = []
    # Use detected geometry, never the dimensions of a text box, as the total
    # length denominator. Snapped room boundaries exclude outer annotation lines.
    extents = {}
    for axis, orientation, sides, lines in ((0, "H", ("left", "right"), vertical_lines),
                                            (1, "V", ("top", "bottom"), horizontal_lines)):
        outer_low = min(box[axis] for _, box, _ in pixel_boxes)
        outer_high = max(box[axis + 2] for _, box, _ in pixel_boxes)
        coordinates = [room["opencv_wall_snaps_px"][side]
                       for room in semantic_evidence for side in sides
                       if room["opencv_wall_snaps_px"][side] is not None]
        extent_source = "opencv_room_envelope"
        # Internal walls alone do not locate the house's outer boundary. Both
        # extrema must cover the complete room union, including unsnapped rooms.
        if (not coordinates or min(coordinates) > outer_low
                or max(coordinates) < outer_high):
            coordinates = lines
            extent_source = "opencv_outer_wall_lines"
        if (coordinates and min(coordinates) <= outer_low
                and max(coordinates) >= outer_high and max(coordinates) > min(coordinates)):
            extents[orientation] = (min(coordinates), max(coordinates), extent_source)

    # Parse all labels first to identify the largest metric value per direction.
    # Singleton four-coordinate boxes carry orientation only; legacy endpoint
    # forms retain the line-length method, including slightly skewed lines.
    largest_dimension = {}
    for index, row in enumerate(dimension_labels):
        confidence = row["confidence"]
        points = row["line_1000"]
        dx = (points[1][0] - points[0][0]) * width / 1000
        dy = (points[1][1] - points[0][1]) * height / 1000
        is_text_box = row["geometry_kind"] == "text_box"
        orientation = "H" if abs(dx) > abs(dy) else "V"
        if is_text_box and "H" in extents:
            left, right, _ = extents["H"]
            xs = [point[0] * width / 1000 for point in points]
            if max(xs) < left or min(xs) > right:
                orientation = "V"
        match = re.search(
            r"(?<![\d.,+\-])(\d+(?:[.,]\d+)?)\s*(毫米|厘米|mm|cm|米|m)(?![a-z\d²㎡^])",
            row["text"] + (" mm" if row.get("unit_assumed_mm") else ""),
            re.I,
        )
        meters = None
        if match and confidence >= 0.80:
            unit = match.group(2).casefold()
            number = match.group(1)
            # Millimetre dimensions commonly group thousands (3,600 mm).
            # Preserve decimal commas for metre dimensions and e.g. 3,5 mm.
            if unit in {"mm", "毫米"} and re.fullmatch(r"\d{1,3},\d{3}", number):
                number = number.replace(",", "")
            meters = float(number.replace(",", "."))
            meters *= {"mm": 0.001, "毫米": 0.001, "cm": 0.01, "厘米": 0.01,
                       "m": 1.0, "米": 1.0}[unit]
            if math.isfinite(meters) and meters > 0:
                largest_dimension[orientation] = max(largest_dimension.get(orientation, 0), meters)
            else:
                meters = None
        dimension_evidence.append({
            "text": row["text"],
            "line_1000": points,
            "confidence": round(float(confidence), 4),
            "confidence_defaulted": row["confidence_defaulted"],
            "unit_assumed_mm": row.get("unit_assumed_mm", False),
            "geometry_kind": "text_box" if is_text_box else "line_endpoints",
            "orientation": orientation,
            "meters": meters,
            "source": None,
            "inferred_scale_m_per_pixel": None,
        })
    for evidence in dimension_evidence:
        meters = evidence["meters"]
        if meters is None:
            continue
        orientation = evidence["orientation"]
        if evidence["geometry_kind"] == "text_box":
            if meters != largest_dimension[orientation]:
                evidence["rejection_reason"] = "segment_text_box_has_no_line_endpoints"
                continue
            if orientation not in extents:
                evidence["rejection_reason"] = "total_dimension_requires_opencv_extent"
                continue
            low, high, extent_source = extents[orientation]
            length_px = high - low
            evidence.update(source="total_dimension_extent", extent_px=length_px,
                            extent_source=extent_source, extent_interval_px=[low, high])
        else:
            points = evidence["line_1000"]
            length_px = math.hypot((points[1][0] - points[0][0]) * width / 1000,
                                   (points[1][1] - points[0][1]) * height / 1000)
            evidence.update(source="dimension_line", length_px=length_px)
        if length_px > 1:
            candidate = meters / length_px
            evidence["inferred_scale_m_per_pixel"] = candidate
            dimension_scale_candidates.append(candidate)
    scale_candidates = sorted(dimension_scale_candidates + area_scale_candidates)
    estimation = _scale_estimation(dimension_scale_candidates, area_scale_candidates)
    inferred_scale = estimation["inferred_scale_m_per_pixel"]
    scale_audit = {
        "rejected_evidence": rejected_evidence,
        "observation_cache": "disabled",
        "dimension_evidence": dimension_evidence,
        "area_evidence": area_evidence,
        "inferred_scale_candidates_m_per_pixel": scale_candidates,
        "inferred_scale_m_per_pixel": inferred_scale,
        "scale_estimation": estimation,
        "warnings": estimation["warnings"],
    }
    user_scale = scale_m_per_pixel
    if user_scale is None and not estimation["accepted"]:
        draft = {
            "schema": "robohousegen.floorplan_image_draft.v1",
            "status": "needs_scale_confirmation",
            "source_image": str(Path(source_image).resolve()) if source_image else None,
            "source_image_sha256": image_sha256,
            "image_size_px": [width, height],
            "room_count": len(pixel_boxes),
            "room_evidence": semantic_evidence,
            **scale_audit,
            "opencv_wall_evidence": wall_evidence or {},
            "scale_requires_user_confirmation": True,
            "doors_and_windows_are_candidates": True,
            "notes": observation.get("notes", []),
        }
        reason = (f"insufficient scale candidates ({len(scale_candidates)}; at least 2 required)"
                  if len(scale_candidates) < 2 else
                  "inconsistent scale candidates (within-source spread or source median difference exceeds 10%)")
        raise FloorplanScaleConfirmationRequired(
            f"Floorplan extracted as a draft: {reason}. Review floorplan_draft.json "
            "and rerun with --floorplan-scale-m-per-pixel.",
            draft,
        )
    scale_source = "user_confirmed"
    if user_scale is None:
        scale_m_per_pixel = inferred_scale
        scale_source = ("auto_dimension_and_area_text"
                        if dimension_scale_candidates and area_scale_candidates else
                        "auto_dimension_text" if dimension_scale_candidates else "auto_area_text")
    auto_median = estimation["candidate_median_m_per_pixel"]
    user_deviation = (abs(user_scale - auto_median) / auto_median
                      if user_scale is not None and auto_median is not None else None)
    min_x = min(box[0] for _, box, _ in pixel_boxes)
    max_x = max(box[2] for _, box, _ in pixel_boxes)
    min_y = min(box[1] for _, box, _ in pixel_boxes)
    max_y = max(box[3] for _, box, _ in pixel_boxes)
    for room_id, (x0, y0, x1, y1), native_type in pixel_boxes:
        # Flip image Y so the resulting plan uses the generator's Cartesian axes.
        bounds = [
            round((x0 - min_x) * scale_m_per_pixel, 3),
            round((max_y - y1) * scale_m_per_pixel, 3),
            round((x1 - min_x) * scale_m_per_pixel, 3),
            round((max_y - y0) * scale_m_per_pixel, 3),
        ]
        rooms.append({"room_id": room_id, "room_type": native_type, "bounds_m": bounds})
    window_input_candidates, window_candidate_audit = _native_window_candidates(
        candidates["windows"], pixel_boxes,
        image_size=(width, height), scale_m_per_pixel=float(scale_m_per_pixel),
    )
    image_kind = "png" if Path(source_image).suffix.casefold() == ".png" else "jpg"
    plan = {
        "plan_id": image_kind + "_" + re.sub(r"[^a-zA-Z0-9]+", "_", Path(source_image).stem).strip("_"),
        "source": f"local_qwen3_vl_opencv_{image_kind}_draft",
        "rooms": rooms,
        "wall_thickness_m": 0.15,
        "wall_height_m": 3.0,
        "image_input": {
            "path": str(Path(source_image).resolve()) if source_image else "",
            "sha256": image_sha256,
            "image_size_px": [width, height],
            "scale_m_per_pixel": float(scale_m_per_pixel),
            "scale_source": scale_source,
        },
        "image_semantic_candidates": candidates,
        "image_room_evidence": semantic_evidence,
        "window_input_candidates": window_input_candidates,
    }
    report = {
        "schema": "robohousegen.floorplan_image_draft.v1",
        "status": "scale_confirmed" if user_scale is not None else "scale_auto_estimated",
        "source_image": str(Path(source_image).resolve()) if source_image else None,
        "source_image_sha256": image_sha256,
        "image_size_px": [width, height],
        "room_count": len(rooms),
        "room_evidence": semantic_evidence,
        **scale_audit,
        "opencv_wall_evidence": wall_evidence or {},
        "scale_m_per_pixel": float(scale_m_per_pixel),
        "scale_source": scale_source,
        "user_scale_deviation_fraction": user_deviation,
        "scale_requires_user_confirmation": False,
        "topology_status": "requires_native_topology_and_connectivity_validation",
        "doors_and_windows_are_candidates": True,
        "window_candidate_audit": window_candidate_audit,
        "notes": observation.get("notes", []),
    }
    return plan, report


def _write_observation_json(path: Path, observation: dict[str, Any]) -> None:
    """Publish complete JSON only, including when cache writers run concurrently."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.",
        suffix=".tmp", delete=False,
    ) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(observation, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _archive_raw_response(response: str, artifact_dir: Path) -> None:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "floorplan_vlm_raw.txt").write_text(response, encoding="utf-8")
    # A failed retry must not leave an older observation beside the new raw text.
    (artifact_dir / "floorplan_vlm_observation.json").unlink(missing_ok=True)


def extract_floorplan_from_jpg(
    image_path: str | Path,
    *,
    model_path: str | Path,
    scale_m_per_pixel: float | None,
    gpu: str = "0",
    artifact_dir: str | Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Extract JPG/JPEG/PNG, archiving VLM output in artifact_dir or beside the image.

    RHG_FLOORPLAN_OBSERVATION_CACHE optionally stores observations keyed by image
    bytes, model directory name and prompt. Cache hits still run wall/scale checks.
    """
    image_path = Path(image_path).resolve()
    if image_path.suffix.casefold() not in {".jpg", ".jpeg", ".png"}:
        raise FloorplanImageError("Floorplan image input must be a JPG, JPEG or PNG")
    if not image_path.is_file():
        raise FileNotFoundError(f"Floorplan image does not exist: {image_path}")
    model_path = Path(model_path).expanduser().resolve()
    if not model_path.is_dir() or not (model_path / "config.json").is_file():
        raise FileNotFoundError(
            "Local Qwen3-VL model directory is unavailable; set RHG_FLOORPLAN_VLM_MODEL"
        )
    artifact_dir = (Path(artifact_dir).expanduser().resolve()
                    if artifact_dir is not None else image_path.parent)
    image_sha256 = hashlib.sha256(image_path.read_bytes()).hexdigest()
    cache_dir = os.environ.get("RHG_FLOORPLAN_OBSERVATION_CACHE")
    cache_status = "miss" if cache_dir else "disabled"
    cache_path = None
    observation = None
    if cache_dir:
        key = hashlib.sha256(json.dumps([
            image_sha256, model_path.name, hashlib.sha256(_PROMPT.encode("utf-8")).hexdigest(),
        ], ensure_ascii=False).encode("utf-8")).hexdigest()
        cache_path = Path(cache_dir).expanduser().resolve() / f"{key}.json"
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            _normalize_observation(cached)
        except (OSError, ValueError):
            pass  # Partial, stale or malformed entries are ordinary cache misses.
        else:
            observation = cached
            cache_status = "hit"
            raw_path = cache_path.with_suffix(".txt")
            if raw_path.is_file():
                _archive_raw_response(raw_path.read_text(encoding="utf-8"), artifact_dir)
            else:
                (artifact_dir / "floorplan_vlm_raw.txt").unlink(missing_ok=True)
    from PIL import Image

    with Image.open(image_path) as source:
        if source.mode in {"RGBA", "LA"} or "transparency" in source.info:
            # Transparent plan backgrounds should become paper white, not black.
            background = Image.new("RGBA", source.size, "white")
            image = Image.alpha_composite(background, source.convert("RGBA")).convert("RGB")
        else:
            image = source.convert("RGB")
    width, height, horizontal, vertical, wall_evidence = _wall_lines(image)
    if image.size != (width, height):
        raise FloorplanImageError("OpenCV and Qwen3-VL observed different image dimensions")
    if observation is None:
        observation = _observe_floorplan(
            image, model_path=model_path, gpu=gpu, artifact_dir=artifact_dir,
        )
    _write_observation_json(artifact_dir / "floorplan_vlm_observation.json", observation)
    # Cache the original parsed observation, preserving rejected rows for auditing.
    # Validate before publishing; scale confirmation can then reuse this observation.
    if cache_path is not None and cache_status == "miss":
        _normalize_observation(observation)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path = artifact_dir / "floorplan_vlm_raw.txt"
        if raw_path.is_file():
            cache_path.with_suffix(".txt").write_text(raw_path.read_text(encoding="utf-8"), encoding="utf-8")
        _write_observation_json(cache_path, observation)
    try:
        plan, report = build_floorplan_plan(
            observation,
            image_size=image.size,
            scale_m_per_pixel=scale_m_per_pixel,
            horizontal_lines=horizontal,
            vertical_lines=vertical,
            source_image=str(image_path),
            image_sha256=image_sha256,
            wall_evidence=wall_evidence,
        )
    except FloorplanScaleConfirmationRequired as error:
        error.draft["observation_cache"] = cache_status
        raise
    report["observation_cache"] = cache_status
    return plan, report


def _observe_floorplan(
    image: Any, *, model_path: Path, gpu: str, artifact_dir: Path | None = None,
) -> dict[str, Any]:
    """Run the local model on the same decoded RGB image used for wall snapping."""

    try:
        import torch
        from transformers import (
            AutoTokenizer,
            Qwen2VLImageProcessor,
            Qwen3VLForConditionalGeneration,
            Qwen3VLProcessor,
            Qwen3VLVideoProcessor,
        )
    except ImportError as error:
        raise FloorplanImageError(
            "Qwen3-VL dependencies are unavailable; install requirements-floorplan.txt "
            "in the selected Python environment"
        ) from error

    try:
        image_processor = Qwen2VLImageProcessor.from_pretrained(
            model_path, local_files_only=True
        )
        video_processor = Qwen3VLVideoProcessor.from_pretrained(
            model_path, local_files_only=True
        )
        tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
        chat_template = json.loads(
            (model_path / "chat_template.json").read_text(encoding="utf-8")
        )["chat_template"]
        processor = Qwen3VLProcessor(
            image_processor=image_processor,
            video_processor=video_processor,
            tokenizer=tokenizer,
            chat_template=chat_template,
        )
        model = Qwen3VLForConditionalGeneration.from_pretrained(
            model_path,
            dtype=torch.bfloat16,
            device_map={"": f"cuda:{gpu}"},
            local_files_only=True,
            attn_implementation="sdpa",
        )
    except Exception as error:
        raise FloorplanImageError(
            f"Could not load the configured local Qwen3-VL model: {type(error).__name__}: {error}"
        ) from error

    try:
        messages = [{"role": "user", "content": [
            {"type": "image", "image": "local-image"},
            {"type": "text", "text": _PROMPT},
        ]}]
        prompt = processor.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        inputs = processor(text=[prompt], images=[image], return_tensors="pt").to(model.device)
        with torch.inference_mode():
            generated = model.generate(
                **inputs, max_new_tokens=2400, do_sample=False,
            )
        response = processor.batch_decode(
            generated[:, inputs["input_ids"].shape[1]:],
            skip_special_tokens=True,
        )[0]
        if artifact_dir is not None:
            _archive_raw_response(response, artifact_dir)
    finally:
        del model
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    return _json_object(response)
