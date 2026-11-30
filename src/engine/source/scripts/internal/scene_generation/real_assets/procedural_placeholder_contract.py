"""Asset-independent placeholder dimensions and real-asset matching contract."""
from __future__ import annotations

import hashlib
import math
from typing import Any


PLACEHOLDER_DIMENSION_TOLERANCE_M = 0.05
PLACEHOLDER_DIMENSION_TOLERANCE_RATIO = 0.10
PROCEDURAL_FALLBACK_ASSET_DIMS = {
    "bed": [(1.55, 2.05, 0.62), (1.25, 1.92, 0.58), (1.80, 2.08, 0.65)],
    "sofa": [(2.15, 0.88, 0.82), (1.75, 0.82, 0.78), (2.55, 0.92, 0.84)],
    "armchair": [(0.72, 0.72, 0.78), (0.62, 0.70, 0.75), (0.82, 0.78, 0.80)],
    "wardrobe": [(1.20, 0.52, 2.05), (0.92, 0.48, 1.92), (1.55, 0.58, 2.10)],
    "dining_table": [(1.35, 0.82, 0.74), (1.05, 1.05, 0.74), (1.60, 0.90, 0.74)],
    "dining_chair": [(0.42, 0.46, 0.82), (0.46, 0.50, 0.84), (0.38, 0.42, 0.80)],
    "coffee_table": [(0.95, 0.60, 0.38), (0.72, 0.72, 0.36), (1.15, 0.55, 0.40)],
    "side_table": [(0.42, 0.38, 0.50), (0.35, 0.35, 0.48), (0.50, 0.42, 0.52)],
    "cabinet": [(1.35, 0.42, 0.72), (0.90, 0.38, 0.92), (1.80, 0.46, 0.68)],
    "sink": [(0.58, 0.46, 0.84), (0.72, 0.52, 0.88), (0.48, 0.42, 0.82)],
    "toilet": [(0.46, 0.68, 0.78), (0.42, 0.62, 0.76), (0.50, 0.70, 0.80)],
    "plant": [(0.42, 0.42, 1.10), (0.32, 0.32, 0.72), (0.56, 0.56, 1.45)],
    "lamp": [(0.25, 0.25, 0.62), (0.32, 0.32, 1.35), (0.22, 0.22, 0.50)],
    "refrigerator": [(0.66, 0.70, 1.80), (0.60, 0.64, 1.68), (0.72, 0.74, 1.88)],
    "oven": [(0.62, 0.58, 0.86), (0.55, 0.52, 0.78), (0.72, 0.62, 0.88)],
    "desk": [(1.05, 0.55, 0.74), (0.88, 0.48, 0.74), (1.25, 0.60, 0.76)],
    "television": [(1.15, 0.08, 0.68), (0.92, 0.08, 0.55), (1.35, 0.09, 0.78)],
    "rug": [(1.80, 1.20, 0.025), (2.20, 1.50, 0.025), (1.45, 1.05, 0.025)],
    "book": [(0.22, 0.16, 0.04), (0.28, 0.20, 0.05), (0.18, 0.13, 0.035)],
    "vase": [(0.20, 0.20, 0.42), (0.16, 0.16, 0.30), (0.26, 0.26, 0.55)],
    "cup": [(0.09, 0.09, 0.12), (0.12, 0.12, 0.08), (0.18, 0.14, 0.04)],
    "bathtub": [(1.55, 0.72, 0.48), (1.70, 0.78, 0.50), (1.40, 0.70, 0.46)],
    "mirror": [(0.06, 0.70, 0.95), (0.06, 0.55, 0.80), (0.06, 0.90, 1.20)],
    "shower": [(0.88, 0.88, 1.95), (0.78, 0.82, 1.90), (1.00, 0.90, 2.00)],
    "range_hood": [(0.76, 0.30, 0.42), (0.62, 0.28, 0.35), (0.90, 0.32, 0.45)],
    "upper_cabinet": [(1.20, 0.36, 0.72), (0.90, 0.36, 0.68), (1.50, 0.38, 0.76)],
    "vanity": [(0.90, 0.50, 0.82), (0.75, 0.48, 0.80), (1.10, 0.55, 0.86)],
    "bookcase": [(0.90, 0.34, 1.80), (0.70, 0.32, 1.60), (1.10, 0.38, 1.95)],
}

_KIND_ROLE = {
    "master_bed": "bed", "guest_bed": "bed", "bedroom_bed": "bed",
    "kitchen_counter": "cabinet", "media_console": "cabinet",
    "bookcase": "bookcase", "bath_sink": "sink", "kitchen_sink": "sink",
    "cooktop": "oven", "shower_stall": "shower", "nightstand": "side_table",
    "bedside_lamp": "lamp",
    "fallback_asset_pool_side_table": "side_table",
    "fallback_asset_pool_lamp": "lamp",
}


def _valid_dimensions(value: Any) -> bool:
    return (isinstance(value, (list, tuple)) and len(value) == 3
            and all(type(item) in (int, float) and math.isfinite(item) and item > 0
                    for item in value))


def placeholder_role(entity: dict[str, Any]) -> str:
    raw = str(entity.get("procedural_kind") or entity.get("category") or entity.get("role") or "asset")
    if raw.startswith("fallback_asset_pool_"):
        raw = raw.removeprefix("fallback_asset_pool_")
    return _KIND_ROLE.get(raw, raw)


def placeholder_dimensions(entity: dict[str, Any], seed: int) -> list[float]:
    role = placeholder_role(entity)
    presets = PROCEDURAL_FALLBACK_ASSET_DIMS.get(role, [(0.60, 0.60, 0.80)])
    digest = hashlib.sha256(f"{seed}:{entity['entity_id']}:{role}".encode()).digest()
    choice = int.from_bytes(digest[:8], "big") % len(presets)
    return [float(value) for value in presets[choice]]


def dimension_match(actual: Any, placeholder: Any,
                    tolerance_m: float | None = None, *,
                    tolerance_ratio: float = PLACEHOLDER_DIMENSION_TOLERANCE_RATIO) -> bool:
    # Explicit legacy absolute contracts remain readable for saved old cases.
    tolerance = tolerance_ratio if tolerance_m is None else tolerance_m
    if (not _valid_dimensions(actual) or not _valid_dimensions(placeholder)
            or isinstance(tolerance, bool) or not isinstance(tolerance, (int, float))
            or not math.isfinite(tolerance) or tolerance < 0):
        return False
    return all(abs(float(real) - float(block)) <=
               (tolerance * float(block) if tolerance_m is None else tolerance) + 1e-9
               for real, block in zip(actual, placeholder))


def build_placeholder_plan(floor_plan: dict[str, Any], entities: list[dict[str, Any]],
                           seed: int) -> dict[str, Any]:
    rooms = {room["room_id"]: room for room in floor_plan.get("rooms", [])}
    if not rooms or not isinstance(entities, list):
        raise ValueError("Procedural preview needs a floor plan and entity list")
    rows = []
    cursors: dict[str, tuple[float, float, float]] = {}
    for entity in entities:
        entity_id = entity.get("entity_id")
        room_id = entity.get("room_id")
        room = rooms.get(room_id)
        if not isinstance(entity_id, str) or not entity_id or room is None:
            raise ValueError("Procedural preview entity has an invalid ID or room")
        bounds = room.get("bounds_m")
        if not (isinstance(bounds, (list, tuple)) and len(bounds) == 4
                and all(type(value) in (int, float) and math.isfinite(value) for value in bounds)):
            raise ValueError("Procedural preview room has invalid bounds: " + room_id)
        dims = placeholder_dimensions(entity, seed)
        yaw = float(entity.get("preferred_yaw_deg", entity.get("yaw_deg", 0.0)))
        preferred = entity.get("preferred_center_xy_m", entity.get("center_xy_m"))
        placement_source = "task_anchor"
        if (isinstance(preferred, (list, tuple)) and len(preferred) == 2
                and all(type(value) in (int, float) and math.isfinite(value) for value in preferred)):
            center = [float(preferred[0]), float(preferred[1])]
        else:
            placement_source = "deterministic_room_grid_preview_only"
            x0, y0, x1, y1 = map(float, bounds)
            dx, dy = dims[:2]
            angle = math.radians(yaw)
            width = abs(math.cos(angle)) * dx + abs(math.sin(angle)) * dy
            depth = abs(math.sin(angle)) * dx + abs(math.cos(angle)) * dy
            cx, cy, row_depth = cursors.get(room_id, (x0 + 0.10 + width / 2.0,
                                                       y0 + 0.10 + depth / 2.0, 0.0))
            if cx + width / 2.0 > x1 - 0.10:
                cx, cy = x0 + 0.10 + width / 2.0, cy + row_depth + 0.10
                row_depth = 0.0
            center = [cx, cy]
            cursors[room_id] = (cx + width + 0.10, cy, max(row_depth, depth))
        rows.append({
            "entity_id": entity_id,
            "room_id": room_id,
            "category": entity.get("category", entity.get("role")),
            "procedural_kind": entity.get("procedural_kind", entity.get("category", entity.get("role"))),
            "dimensions_m": dims,
            "center_xy_m": center,
            "yaw_deg": yaw,
            "base_z_m": float(entity.get("base_z_m", 0.0)),
            "support_entity_id": entity.get("support_entity_id") or entity.get("supported_by_entity_id"),
            "placement_source": placement_source,
            "tolerance_ratio": PLACEHOLDER_DIMENSION_TOLERANCE_RATIO,
        })

    by_id = {row["entity_id"]: row for row in rows}
    for row in rows:
        parent = by_id.get(row.get("support_entity_id"))
        if parent:
            row["center_xy_m"] = list(parent["center_xy_m"])
            row["base_z_m"] = parent["base_z_m"] + parent["dimensions_m"][2]
            row["placement_source"] = "derived_support_preview_only"

    out_of_bounds = []
    overlaps = []
    for index, row in enumerate(rows):
        room = rooms[row["room_id"]]
        x0, y0, x1, y1 = map(float, room["bounds_m"])
        dx, dy = row["dimensions_m"][:2]
        angle = math.radians(row["yaw_deg"])
        width = abs(math.cos(angle)) * dx + abs(math.sin(angle)) * dy
        depth = abs(math.sin(angle)) * dx + abs(math.cos(angle)) * dy
        cx, cy = row["center_xy_m"]
        row["world_bounds_xy_m"] = [cx - width / 2.0, cy - depth / 2.0,
                                    cx + width / 2.0, cy + depth / 2.0]
        if (cx - width / 2.0 < x0 or cy - depth / 2.0 < y0
                or cx + width / 2.0 > x1 or cy + depth / 2.0 > y1):
            out_of_bounds.append(row["entity_id"])
        for other in rows[:index]:
            if (row.get("support_entity_id") == other["entity_id"]
                    or other.get("support_entity_id") == row["entity_id"]):
                continue
            a, b = row["world_bounds_xy_m"], other["world_bounds_xy_m"]
            if min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1]):
                overlaps.append(sorted((row["entity_id"], other["entity_id"])))
    return {
        "schema": "rhg.procedural-placeholder-plan.v1",
        "seed": seed,
        "dimension_tolerance_ratio": PLACEHOLDER_DIMENSION_TOLERANCE_RATIO,
        "matching_rule": "relative_per_axis_difference_at_most_0.10_of_placeholder",
        "rows": rows,
        "out_of_bounds_entity_ids": sorted(out_of_bounds),
        "overlap_pairs": overlaps,
        "layout_qualified": False,
        "scope": "asset_independent_visual_preview_only_not_final_layout_acceptance",
    }


def dimension_mismatch_reason(entity: dict[str, Any], candidate: dict[str, Any]) -> str | None:
    contract = entity.get("procedural_placeholder")
    if not isinstance(contract, dict):
        return None
    actual = candidate.get("dimensions_m")
    expected = contract.get("dimensions_m")
    if not _valid_dimensions(actual):
        return "candidate_dimensions_unavailable_for_placeholder_match"
    if not dimension_match(actual, expected, contract.get("tolerance_m"),
                           tolerance_ratio=contract.get("tolerance_ratio", PLACEHOLDER_DIMENSION_TOLERANCE_RATIO)):
        return "candidate_dimensions_outside_procedural_placeholder_tolerance"
    return None
