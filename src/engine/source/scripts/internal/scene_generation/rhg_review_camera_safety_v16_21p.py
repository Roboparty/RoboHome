from __future__ import annotations

import math
from typing import Any


CAMERA_BLOCKING_ROLES_V16_21P = {
    "bed",
    "wardrobe",
    "cabinet",
    "refrigerator",
    "sofa",
    "desk",
    "dining_table",
    "coffee_table",
    "side_table",
    "sink",
    "toilet",
    "shower",
    "bathtub",
}

TALL_OCCLUDER_ROLES_V16_21P = {"wardrobe", "cabinet", "refrigerator", "shower"}
HARD_CAMERA_OCCLUDER_ROLES_V16_21P = {"wardrobe", "refrigerator", "shower", "bathtub", "door_leaf"}


def room_bounds_xy_v16_21p(room: dict[str, Any]) -> tuple[float, float, float, float]:
    values = room.get("bounds_m") or [0.0, 0.0, 0.0, 0.0]
    x0, y0, x1, y1 = [float(v) for v in values[:4]]
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    return x0, y0, x1, y1


def clamp_xy_to_room_v16_21p(room: dict[str, Any], x: float, y: float, margin: float = 0.42) -> tuple[float, float]:
    x0, y0, x1, y1 = room_bounds_xy_v16_21p(room)
    usable_x = max(0.0, (x1 - x0) - margin * 2.0)
    usable_y = max(0.0, (y1 - y0) - margin * 2.0)
    if usable_x <= 1e-6:
        cx = (x0 + x1) / 2.0
    else:
        cx = min(max(float(x), x0 + margin), x1 - margin)
    if usable_y <= 1e-6:
        cy = (y0 + y1) / 2.0
    else:
        cy = min(max(float(y), y0 + margin), y1 - margin)
    return cx, cy


def entity_aabb_xy_v16_21p(entity: dict[str, Any], pad: float = 0.0) -> tuple[float, float, float, float] | None:
    center = entity.get("center_xy_m")
    dims = entity.get("dimensions_m")
    if not center or not dims or len(center) < 2 or len(dims) < 2:
        return None
    cx, cy = float(center[0]), float(center[1])
    dx, dy = max(0.0, float(dims[0])), max(0.0, float(dims[1]))
    yaw = math.radians(float(entity.get("yaw_deg") or 0.0))
    c, s = abs(math.cos(yaw)), abs(math.sin(yaw))
    half_x = (c * dx + s * dy) / 2.0 + float(pad)
    half_y = (s * dx + c * dy) / 2.0 + float(pad)
    return (cx - half_x, cy - half_y, cx + half_x, cy + half_y)


def point_inside_aabb_xy_v16_21p(x: float, y: float, box: tuple[float, float, float, float] | None) -> bool:
    if box is None:
        return False
    x0, y0, x1, y1 = box
    return x0 <= float(x) <= x1 and y0 <= float(y) <= y1


def point_clearance_to_aabb_xy_v16_21p(x: float, y: float, box: tuple[float, float, float, float] | None) -> float:
    if box is None:
        return 999.0
    x0, y0, x1, y1 = box
    px, py = float(x), float(y)
    if x0 <= px <= x1 and y0 <= py <= y1:
        return -min(px - x0, x1 - px, py - y0, y1 - py)
    dx = max(x0 - px, 0.0, px - x1)
    dy = max(y0 - py, 0.0, py - y1)
    return math.sqrt(dx * dx + dy * dy)


def segment_intersects_aabb_xy_v16_21p(
    p0: tuple[float, float],
    p1: tuple[float, float],
    box: tuple[float, float, float, float] | None,
) -> bool:
    if box is None:
        return False
    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    bx0, by0, bx1, by1 = box
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - bx0), (dx, bx1 - x0), (-dy, y0 - by0), (dy, by1 - y0)):
        if abs(p) < 1e-9:
            if q < 0.0:
                return False
            continue
        r = q / p
        if p < 0.0:
            if r > t1:
                return False
            t0 = max(t0, r)
        else:
            if r < t0:
                return False
            t1 = min(t1, r)
    return True


def bed_open_side_vector_v16_21p(wall_anchor: Any) -> tuple[float, float] | None:
    return {
        "W": (1.0, 0.0),
        "E": (-1.0, 0.0),
        "N": (0.0, -1.0),
        "S": (0.0, 1.0),
    }.get(str(wall_anchor or "").upper())


def bedroom_human_camera_candidates_v16_21p(
    room: dict[str, Any],
    bed: dict[str, Any],
) -> list[tuple[float, float, float]]:
    center = bed.get("center_xy_m")
    if not center or len(center) < 2:
        return []
    direction = bed_open_side_vector_v16_21p(bed.get("wall_anchor"))
    if direction is None:
        return []
    cx, cy = float(center[0]), float(center[1])
    dx, dy = direction
    px, py = -dy, dx
    dims = bed.get("dimensions_m") or [1.8, 2.0, 0.9]
    footprint_depth = max(float(dims[0]), float(dims[1]), 1.6)
    base_distance = min(2.05, footprint_depth * 0.5 + 1.05)
    distances = [base_distance, max(1.35, base_distance - 0.45), min(2.35, base_distance + 0.30)]
    offsets = [0.0, 0.82, -0.82, 1.18, -1.18, 1.55, -1.55]
    out: list[tuple[float, float, float]] = []
    seen: set[tuple[float, float]] = set()
    for distance in distances:
        for offset in offsets:
            x, y = clamp_xy_to_room_v16_21p(room, cx + dx * distance + px * offset, cy + dy * distance + py * offset)
            key = (round(x, 3), round(y, 3))
            if key in seen:
                continue
            seen.add(key)
            out.append((round(x, 4), round(y, 4), 1.48))
    return out


def room_human_camera_candidates_v16_21p(
    room: dict[str, Any],
    focus_xy: tuple[float, float],
) -> list[tuple[float, float, float]]:
    x0, y0, x1, y1 = room_bounds_xy_v16_21p(room)
    dx, dy = max(0.1, x1 - x0), max(0.1, y1 - y0)
    margin = min(0.62, max(0.36, min(dx, dy) * 0.18))
    raw_candidates = [
        (x0 + margin, y0 + margin),
        (x1 - margin, y0 + margin),
        (x0 + margin, y1 - margin),
        (x1 - margin, y1 - margin),
        ((x0 + x1) / 2.0, y0 + margin),
        ((x0 + x1) / 2.0, y1 - margin),
        (x0 + margin, (y0 + y1) / 2.0),
        (x1 - margin, (y0 + y1) / 2.0),
    ]
    fx, fy = float(focus_xy[0]), float(focus_xy[1])
    ranked = sorted(raw_candidates, key=lambda xy: (xy[0] - fx) ** 2 + (xy[1] - fy) ** 2, reverse=True)
    out: list[tuple[float, float, float]] = []
    seen: set[tuple[float, float]] = set()
    for x, y in ranked:
        cx, cy = clamp_xy_to_room_v16_21p(room, x, y, margin=min(0.48, margin))
        key = (round(cx, 3), round(cy, 3))
        if key in seen:
            continue
        seen.add(key)
        out.append((round(cx, 4), round(cy, 4), 1.55))
    return out


def dining_human_camera_location_v16_21p(
    room: dict[str, Any],
    focus_xy: tuple[float, float],
) -> tuple[float, float, float] | None:
    x0, y0, x1, y1 = room_bounds_xy_v16_21p(room)
    dx, dy = max(0.1, x1 - x0), max(0.1, y1 - y0)
    margin = min(0.58, max(0.42, min(dx, dy) * 0.20))
    fx, fy = float(focus_xy[0]), float(focus_xy[1])
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    if dy >= dx:
        x, y = clamp_xy_to_room_v16_21p(room, fx, y0 + margin if fy >= cy else y1 - margin, margin=margin)
    else:
        x, y = clamp_xy_to_room_v16_21p(room, x0 + margin if fx >= cx else x1 - margin, fy, margin=margin)
    return round(x, 4), round(y, 4), 1.55


def room_entry_camera_candidates_v16_21p(
    room: dict[str, Any],
    focus_xy: tuple[float, float],
    manifest: dict[str, Any],
    room_id: str,
) -> list[tuple[float, float, float]]:
    x0, y0, x1, y1 = room_bounds_xy_v16_21p(room)
    room_center = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    out: list[tuple[float, float, float]] = []
    seen: set[tuple[float, float]] = set()
    for portal in manifest.get("portals", []):
        room_ids = {str(v) for v in portal.get("room_ids", [])}
        if str(portal.get("kind")) != "door" or str(room_id) not in room_ids:
            continue
        segment = portal.get("opening_segment_xy_m") or []
        if len(segment) < 2 or len(segment[0]) < 2 or len(segment[1]) < 2:
            continue
        mx = (float(segment[0][0]) + float(segment[1][0])) / 2.0
        my = (float(segment[0][1]) + float(segment[1][1])) / 2.0
        into_x = room_center[0] - mx
        into_y = room_center[1] - my
        if abs(into_x) + abs(into_y) < 1e-6:
            into_x = float(focus_xy[0]) - mx
            into_y = float(focus_xy[1]) - my
        length = max(1e-6, math.hypot(into_x, into_y))
        ux, uy = into_x / length, into_y / length
        px, py = -uy, ux
        for lateral in (0.0, 0.26, -0.26):
            cx, cy = clamp_xy_to_room_v16_21p(room, mx + ux * 0.55 + px * lateral, my + uy * 0.55 + py * lateral, margin=0.28)
            key = (round(cx, 3), round(cy, 3))
            if key in seen:
                continue
            seen.add(key)
            out.append((round(cx, 4), round(cy, 4), 1.55))
    return out


def _entity_height(entity: dict[str, Any]) -> float:
    dims = entity.get("dimensions_m") or []
    if len(dims) < 3:
        return 0.0
    return float(dims[2])


def _camera_blockers(manifest: dict[str, Any], room_id: str, target: dict[str, Any]) -> list[dict[str, Any]]:
    blockers: list[dict[str, Any]] = []
    for entity in manifest.get("entities", []):
        if entity is target:
            continue
        if str(entity.get("room_id")) != str(room_id):
            continue
        role = str(entity.get("role") or "")
        if role not in CAMERA_BLOCKING_ROLES_V16_21P:
            continue
        if entity_aabb_xy_v16_21p(entity, pad=0.0) is None:
            continue
        blockers.append(entity)
    return blockers


def portal_swing_blockers_v16_21p(manifest: dict[str, Any], room_id: str) -> list[dict[str, Any]]:
    blockers: list[dict[str, Any]] = []
    for portal in manifest.get("portals", []):
        if str(portal.get("kind") or "") != "door":
            continue
        if str(portal.get("swing_room_id") or "") != str(room_id):
            continue
        polygon = portal.get("swing_keep_out_polygon_xy_m") or []
        points = [
            (float(point[0]), float(point[1]))
            for point in polygon
            if isinstance(point, list) and len(point) >= 2
        ]
        if len(points) < 3:
            continue
        x0 = min(point[0] for point in points)
        y0 = min(point[1] for point in points)
        x1 = max(point[0] for point in points)
        y1 = max(point[1] for point in points)
        blockers.append({
            "room_id": room_id,
            "role": "door_leaf",
            "center_xy_m": [(x0 + x1) / 2.0, (y0 + y1) / 2.0],
            "dimensions_m": [max(0.01, x1 - x0), max(0.01, y1 - y0), 2.1],
            "yaw_deg": 0.0,
            "source": "portal_swing_keep_out_camera_blocker_v16_21p",
        })
    return blockers


def bedroom_bed_human_camera_location_safe_v16_21p(
    room: dict[str, Any],
    bed: dict[str, Any],
    manifest: dict[str, Any],
) -> tuple[float, float, float] | None:
    candidates = bedroom_human_camera_candidates_v16_21p(room, bed)
    if not candidates:
        return None
    room_id = str(room.get("room_id") or bed.get("room_id") or "")
    blockers = _camera_blockers(manifest, room_id, bed)
    focus_center = bed.get("center_xy_m") or [0.0, 0.0]
    focus_xy = (float(focus_center[0]), float(focus_center[1]))
    best: tuple[float, tuple[float, float, float]] | None = None
    for candidate in candidates:
        x, y, _z = candidate
        wall_clearance = min(
            x - room_bounds_xy_v16_21p(room)[0],
            room_bounds_xy_v16_21p(room)[2] - x,
            y - room_bounds_xy_v16_21p(room)[1],
            room_bounds_xy_v16_21p(room)[3] - y,
        )
        blocker_boxes = [(entity, entity_aabb_xy_v16_21p(entity, pad=0.18)) for entity in blockers]
        if any(point_inside_aabb_xy_v16_21p(x, y, box) for _entity, box in blocker_boxes):
            continue
        tall_intersections = 0
        for entity, box in blocker_boxes:
            if str(entity.get("role") or "") not in TALL_OCCLUDER_ROLES_V16_21P and _entity_height(entity) < 1.15:
                continue
            if segment_intersects_aabb_xy_v16_21p((x, y), focus_xy, box):
                tall_intersections += 1
        if tall_intersections:
            continue
        clearance = min(
            [point_clearance_to_aabb_xy_v16_21p(x, y, box) for _entity, box in blocker_boxes] or [2.0]
        )
        distance = math.hypot(x - focus_xy[0], y - focus_xy[1])
        lateral = abs(y - focus_xy[1]) + abs(x - focus_xy[0]) * 0.08
        score = wall_clearance * 0.8 + min(clearance, 1.4) * 2.0 - abs(distance - 2.0) * 0.35 + lateral * 0.12
        if best is None or score > best[0]:
            best = (score, candidate)
    if best is not None:
        return best[1]
    return None


def room_human_camera_location_safe_v16_21p(
    room: dict[str, Any],
    focus_xy: tuple[float, float],
    manifest: dict[str, Any],
    room_id: str,
) -> tuple[float, float, float] | None:
    room_type = str(room.get("room_type") or "")
    dining_candidate = (
        dining_human_camera_location_v16_21p(room, focus_xy)
        if "dining" in room_type or str(room_id) == "dining"
        else None
    )
    dining_key = (
        (round(dining_candidate[0], 3), round(dining_candidate[1], 3))
        if dining_candidate is not None
        else None
    )
    entry_candidates = room_entry_camera_candidates_v16_21p(room, focus_xy, manifest, room_id) if room_type == "bathroom" else []
    entry_keys = {(round(x, 3), round(y, 3)) for x, y, _z in entry_candidates}
    candidates = room_human_camera_candidates_v16_21p(room, focus_xy)
    if dining_candidate is not None:
        candidates = [dining_candidate] + [
            candidate for candidate in candidates if (round(candidate[0], 3), round(candidate[1], 3)) != (round(dining_candidate[0], 3), round(dining_candidate[1], 3))
        ]
    if entry_candidates:
        candidates = entry_candidates + [
            candidate for candidate in candidates if (round(candidate[0], 3), round(candidate[1], 3)) not in entry_keys
        ]
    if not candidates:
        return None
    blockers = _camera_blockers(manifest, room_id, {}) + portal_swing_blockers_v16_21p(manifest, room_id)
    hard_blocker_boxes = [(entity, entity_aabb_xy_v16_21p(entity, pad=0.20)) for entity in blockers]
    focus = (float(focus_xy[0]), float(focus_xy[1]))
    bounds = room_bounds_xy_v16_21p(room)
    best: tuple[float, tuple[float, float, float]] | None = None
    for candidate in candidates:
        x, y, _z = candidate
        if any(point_inside_aabb_xy_v16_21p(x, y, box) for _entity, box in hard_blocker_boxes):
            continue
        tall_hits = 0
        for entity, box in hard_blocker_boxes:
            role = str(entity.get("role") or "")
            if role not in HARD_CAMERA_OCCLUDER_ROLES_V16_21P and _entity_height(entity) < 1.35:
                continue
            if segment_intersects_aabb_xy_v16_21p((x, y), focus, box):
                tall_hits += 1
        wall_clearance = min(x - bounds[0], bounds[2] - x, y - bounds[1], bounds[3] - y)
        clearance = min(
            [point_clearance_to_aabb_xy_v16_21p(x, y, box) for _entity, box in hard_blocker_boxes] or [2.0]
        )
        distance = math.hypot(x - focus[0], y - focus[1])
        entry_bonus = 3.2 if (round(x, 3), round(y, 3)) in entry_keys else 0.0
        dining_bonus = 4.2 if dining_key is not None and (round(x, 3), round(y, 3)) == dining_key else 0.0
        score = dining_bonus + entry_bonus + min(distance, 3.0) * 0.7 + wall_clearance * 0.55 + min(clearance, 1.4) * 1.8 - tall_hits * 2.5
        if best is None or score > best[0]:
            best = (score, candidate)
    if best is not None:
        return best[1]
    return None
