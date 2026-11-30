from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("RHG_OUT_ROOT", str(Path.home() / ".cache/robohomegen/audit-v14")))
MIN_DESK_FRONT_CLEARANCE_M = float(os.environ.get("RHG_DESK_FRONT_CLEARANCE_M", "0.72"))
NARROW_BALCONY_SHORT_SIDE_M = float(os.environ.get("RHG_NARROW_BALCONY_SHORT_SIDE_M", "1.35"))
BATH_FIXTURE_FRONT_CLEARANCE_M = float(os.environ.get("RHG_BATH_FIXTURE_FRONT_CLEARANCE_M", "0.62"))
BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2 = float(os.environ.get("RHG_BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2", "0.025"))
ANCHOR_FRONT = {"N": (0.0, -1.0), "S": (0.0, 1.0), "E": (-1.0, 0.0), "W": (1.0, 0.0)}
ANCHOR_HEADBOARD = {"N": (0.0, 1.0), "S": (0.0, -1.0), "E": (1.0, 0.0), "W": (-1.0, 0.0)}
ORIENTATION_ROLES = {"sofa", "television", "cabinet", "wardrobe", "refrigerator", "desk", "sink", "toilet", "bathtub", "shower", "bed", "dining_chair", "armchair"}
EXPECTED_CATS = {
    "bed": {"bed"},
    "sofa": {"sofa"},
    "armchair": {"chair", "armchair"},
    "wardrobe": {"cabinet", "wardrobe", "closet"},
    "cabinet": {"cabinet", "cupboard", "tv stand", "media console"},
    "dining_table": {"table"},
    "dining_chair": {"chair", "dining chair", "stool"},
    "coffee_table": {"table", "coffee table"},
    "side_table": {"table", "side table", "nightstand"},
    "desk": {"desk", "table"},
    "sink": {"sink", "basin", "washbasin"},
    "toilet": {"toilet", "closestool"},
    "bathtub": {"bathtub"},
    "shower": {"shower"},
    "refrigerator": {"refrigerator", "fridge"},
    "television": {"television", "tv"},
    "lamp": {"lamp"},
    "plant": {"plant", "flowerpot"},
    "rug": {"carpet", "rug"},
    "book": {"book"},
    "cup": {"cup", "mug", "bowl", "tray", "plate"},
    "vase": {"vase", "decoration", "plant", "flowerpot"},
}
NEGATIVE_BY_ROLE = {
    "dining_table": {"chair", "stool", "lamp", "toy", "cabinet", "wardrobe"},
    "dining_chair": {"table", "cabinet", "wardrobe", "lamp", "toy"},
    "coffee_table": {"chair", "stool", "lamp", "toy", "cabinet", "wardrobe"},
    "side_table": {"chair", "stool", "lamp", "toy", "cabinet", "wardrobe"},
    "cup": {"cabinet", "wardrobe", "chair", "table", "lamp"},
    "vase": {"cabinet", "wardrobe", "chair", "table", "lamp"},
}


def norm(v: tuple[float, float]) -> tuple[float, float]:
    l = math.hypot(v[0], v[1])
    return (v[0] / l, v[1] / l) if l else (0.0, 0.0)


def dot(a: tuple[float, float], b: tuple[float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1]


def distance_xy(a: tuple[float, float], bb: tuple[float, float]) -> float:
    return math.hypot(a[0] - bb[0], a[1] - bb[1])


def coffee_table_relation_ok_v16_21(
    sofa_center: tuple[float, float],
    media_center: tuple[float, float],
    coffee_center: tuple[float, float],
) -> bool:
    sx, sy = float(sofa_center[0]), float(sofa_center[1])
    mx, my = float(media_center[0]), float(media_center[1])
    cx, cy = float(coffee_center[0]), float(coffee_center[1])
    mid = ((sx + mx) / 2.0, (sy + my) / 2.0)
    if distance_xy((cx, cy), mid) <= 0.70:
        return True
    vx, vy = mx - sx, my - sy
    axis_len = math.hypot(vx, vy)
    if axis_len < 0.75:
        return False
    ux, uy = vx / axis_len, vy / axis_len
    wx, wy = cx - sx, cy - sy
    projection = wx * ux + wy * uy
    lateral = abs(wx * uy - wy * ux)
    sofa_distance = math.hypot(wx, wy)
    return (
        0.55 <= projection <= min(1.70, axis_len - 0.35)
        and lateral <= 0.72
        and 0.45 <= sofa_distance <= 1.85
    )


def text_for(item: dict[str, Any]) -> str:
    return " ".join(str(item.get(k, "")) for k in ("category", "asset_id", "source", "suffix")).lower()


def semantic_text_without_source_v16_16(item: dict[str, Any]) -> str:
    return " ".join(str(item.get(k, "")) for k in ("category", "asset_id", "suffix")).lower()


def semantic_terms_v16_16(text: str) -> set[str]:
    return {term for term in re.split(r"[^a-z0-9]+", text.lower()) if term}


def lamp_category_ok_v16_16(item: dict[str, Any]) -> bool:
    text = semantic_text_without_source_v16_16(item)
    terms = semantic_terms_v16_16(text)
    lamp_like = (
        "lamp" in terms
        or "light" in terms
        or "lighting" in terms
        or any(term.endswith("lamp") or term.endswith("light") for term in terms)
    )
    if not lamp_like:
        return False
    return not any(word in text for word in ("kitchenroom", "kitchen_room", "kitchen other", "pot", "box", "chair", "cabinet", "toy"))


def negative_category_hit_v16_87(role: str, text: str) -> bool:
    terms = semantic_terms_v16_16(text)
    for negative in NEGATIVE_BY_ROLE.get(role, set()):
        negative = str(negative).strip().lower()
        if not negative:
            continue
        if " " in negative:
            if negative in text:
                return True
            continue
        if negative in terms:
            return True
    return False


def category_ok(ent: dict[str, Any]) -> bool:
    if ent.get("procedural_kind"):
        return True
    role = ent.get("role")
    text = text_for(ent)
    if ent.get("asset_certified_role") == role and ent.get("asset_certification") == "v14_fixed_asset_whitelist":
        if any(word in text for word in ("sink", "basin", "vanity", "bath", "toilet", "shower")) and role == "wardrobe":
            return False
        return True
    if role == "wardrobe":
        if ent.get("asset_certified_role") == "wardrobe" or ent.get("replaces_procedural_kind") in {"wardrobe", "wardrobe_compact"}:
            return not any(word in text for word in ("sink", "basin", "vanity", "bath", "toilet", "shower"))
        return any(word in text for word in ("wardrobe", "closet", "armoire")) and not any(word in text for word in ("sink", "basin", "vanity", "bath", "toilet", "shower", "shoe"))
    if role == "plant":
        return any(word in text for word in ("plant", "potted", "flower", "flowerpot")) and not any(word in text for word in ("basket", "box", "trash", "bin"))
    if role == "lamp":
        return lamp_category_ok_v16_16(ent)
    if role not in EXPECTED_CATS:
        return True
    if not any(word in text for word in EXPECTED_CATS[role]):
        return False
    if negative_category_hit_v16_87(str(role), text):
        return False
    return True


def is_balcony_adjacency_v16_21p(adj: dict[str, Any]) -> bool:
    values = {str(v) for v in adj.get("room_ids", [])} | {str(v) for v in adj.get("room_types", [])}
    return "balcony" in values


def has_compliant_balcony_opening_v16_21p(plan: dict[str, Any]) -> bool:
    for adj in plan.get("topology_adjacencies", []) or []:
        if not adj.get("open_connection") or not is_balcony_adjacency_v16_21p(adj):
            continue
        if abs(float(adj.get("balcony_side_clearance_m", 0.0) or 0.0) - 0.45) > 0.02:
            continue
        if float(adj.get("clear_width_m", 0.0) or 0.0) < 1.0:
            continue
        if abs(float(adj.get("opening_height_m", 0.0) or 0.0) - 2.4) > 0.02:
            continue
        return True
    return False


def master_balcony_seal_allowed_v16_21p(plan: dict[str, Any], adj: dict[str, Any]) -> bool:
    if not adj.get("balcony_opening_suppressed_v16_21p"):
        return False
    return has_compliant_balcony_opening_v16_21p(plan)


def expected_front(ent: dict[str, Any], slots: dict[str, dict[str, Any]], ents: dict[str, dict[str, Any]]) -> tuple[tuple[float, float] | None, str]:
    center = ent.get("center_xy_m") or [0.0, 0.0]
    # Chairs must face their functional support, not merely occupy a nearby
    # clearance zone. This catches the previous chair-back-to-table error.
    if ent.get("role") == "dining_chair":
        target = None
        target_id = ent.get("face_target_entity_id")
        if target_id:
            target = ents.get(target_id)
        if target is None:
            if ent.get("procedural_kind") == "desk_chair":
                target = next((ee for ee in ents.values() if ee.get("room_id") == ent.get("room_id") and ee.get("role") == "desk"), None)
            else:
                target = next((ee for ee in ents.values() if ee.get("room_id") == ent.get("room_id") and ee.get("role") == "dining_table"), None)
        if target:
            tc = target.get("center_xy_m") or [0.0, 0.0]
            return norm((float(tc[0]) - float(center[0]), float(tc[1]) - float(center[1]))), f"chair_faces_{target.get('role')}"
    target_slot_id = ent.get("face_target_slot_id")
    # Counter-embedded fixtures such as kitchen sinks and cooktops inherit the wall
    # anchor direction; they should not face the center of the counter they sit on.
    if target_slot_id and target_slot_id in slots and ent.get("role") not in {"sink", "oven"}:
        tc = slots[target_slot_id]["center_xy_m"]
        return norm((float(tc[0]) - float(center[0]), float(tc[1]) - float(center[1]))), f"face_target_slot_id={target_slot_id}"
    if ent.get("role") == "television":
        target = next((ee for ee in ents.values() if ee.get("role") == "sofa" and ee.get("room_id") == ent.get("room_id")), None)
        if target:
            tc = target["center_xy_m"]
            return norm((float(tc[0]) - float(center[0]), float(tc[1]) - float(center[1]))), "television_should_face_sofa"
    anchor = ent.get("wall_anchor") or ent.get("placement_side")
    if ent.get("role") == "bed" and anchor in ANCHOR_HEADBOARD and "headboard" in str(ent.get("layout_relation") or ""):
        return ANCHOR_HEADBOARD[anchor], f"bed_headboard_faces_wall={anchor}"
    if anchor in ANCHOR_FRONT:
        return ANCHOR_FRONT[anchor], f"wall_anchor={anchor}"
    return None, "no_expected_front_rule"



def room_by_id(manifest: dict[str, Any], room_id: str) -> dict[str, Any] | None:
    for room in manifest.get("floor_plan", {}).get("rooms", []):
        if room.get("room_id") == room_id:
            return room
    return None


def bounds(room: dict[str, Any]) -> tuple[float, float, float, float]:
    return tuple(float(v) for v in room.get("bounds_m", [0, 0, 0, 0]))  # type: ignore[return-value]


def dims(room: dict[str, Any]) -> tuple[float, float]:
    x0, y0, x1, y1 = bounds(room)
    return x1 - x0, y1 - y0


def side_for_wall(room: dict[str, Any], orient: str, line: float) -> str:
    x0, y0, x1, y1 = bounds(room)
    if orient == "V":
        return "W" if abs(line - x0) <= abs(line - x1) else "E"
    return "S" if abs(line - y0) <= abs(line - y1) else "N"


def access_sides(manifest: dict[str, Any], room_id: str) -> set[str]:
    room = room_by_id(manifest, room_id)
    if not room:
        return set()
    sides: set[str] = set()
    for adj in manifest.get("floor_plan", {}).get("topology_adjacencies", []):
        if room_id not in adj.get("room_ids", []):
            continue
        if not adj.get("open_connection") and not adj.get("door_interval_m"):
            continue
        sides.add(side_for_wall(room, adj.get("wall_orientation", ""), float(adj.get("wall_line_m", 0.0))))
    return sides



def door_access_sides(manifest: dict[str, Any], room_id: str) -> set[str]:
    room = room_by_id(manifest, room_id)
    if not room:
        return set()
    sides: set[str] = set()
    for adj in manifest.get("floor_plan", {}).get("topology_adjacencies", []):
        if room_id not in adj.get("room_ids", []):
            continue
        if adj.get("door_interval_m") and not adj.get("open_connection"):
            sides.add(side_for_wall(room, adj.get("wall_orientation", ""), float(adj.get("wall_line_m", 0.0))))
    for door in manifest.get("floor_plan", {}).get("doors", []):
        if room_id in door.get("room_ids", []) and door.get("door_interval_m"):
            sides.add(side_for_wall(room, str(door.get("wall_orientation", "")), float(door.get("wall_line_m", 0.0))))
    return sides


def low_window_sides_manifest(manifest: dict[str, Any], room_id: str, max_sill_m: float = 0.75) -> set[str]:
    out: set[str] = set()
    for w in manifest.get("floor_plan", {}).get("windows", []):
        if str(w.get("room_id")) == room_id and float(w.get("sill_height_m", 0.0)) <= max_sill_m:
            side = str(w.get("side") or "")
            if side in {"N", "S", "E", "W"}:
                out.add(side)
    return out


def windows_on_side_manifest(manifest: dict[str, Any], room_id: str, side: str) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for win in manifest.get("floor_plan", {}).get("windows", []):
        if str(win.get("room_id")) != room_id or str(win.get("side")) != side:
            continue
        lo, hi = [float(v) for v in win.get("window_interval_m", [0.0, 0.0])]
        if hi > lo:
            out.append((lo, hi))
    return out


def box_overlaps_window_on_side_manifest(manifest: dict[str, Any], room_id: str, side: str, bb: list[float], min_axis_overlap: float = 0.05) -> bool:
    for wlo, whi in windows_on_side_manifest(manifest, room_id, side):
        if side in {"N", "S"}:
            overlap = max(0.0, min(float(bb[2]), whi) - max(float(bb[0]), wlo))
        else:
            overlap = max(0.0, min(float(bb[3]), whi) - max(float(bb[1]), wlo))
        if overlap > min_axis_overlap:
            return True
    return False



def opening_intervals_on_side_manifest(manifest: dict[str, Any], room_id: str, side: str) -> list[tuple[float, float]]:
    room = room_by_id(manifest, room_id)
    if not room:
        return []
    out: list[tuple[float, float]] = []
    for adj in manifest.get("floor_plan", {}).get("topology_adjacencies", []):
        if room_id not in adj.get("room_ids", []):
            continue
        adj_side = side_for_wall(room, str(adj.get("wall_orientation", "")), float(adj.get("wall_line_m", 0.0)))
        if adj_side != side:
            continue
        if adj.get("door_interval_m"):
            lo, hi = [float(v) for v in adj.get("door_interval_m", [0.0, 0.0])]
            out.append((lo, hi))
        elif adj.get("open_connection"):
            lo, hi = [float(v) for v in adj.get("overlap_interval_m", [0.0, 0.0])]
            out.append((lo, hi))
    for door in manifest.get("floor_plan", {}).get("doors", []):
        if room_id not in door.get("room_ids", []):
            continue
        adj_side = side_for_wall(room, str(door.get("wall_orientation", "")), float(door.get("wall_line_m", 0.0)))
        if adj_side == side and door.get("door_interval_m"):
            lo, hi = [float(v) for v in door.get("door_interval_m", [0.0, 0.0])]
            out.append((lo, hi))
    return out


def box_overlaps_opening_on_side_manifest(manifest: dict[str, Any], room_id: str, side: str, bb: list[float], min_axis_overlap: float = 0.05) -> bool:
    for olo, ohi in opening_intervals_on_side_manifest(manifest, room_id, side):
        if side in {"N", "S"}:
            overlap = max(0.0, min(float(bb[2]), ohi) - max(float(bb[0]), olo))
        else:
            overlap = max(0.0, min(float(bb[3]), ohi) - max(float(bb[1]), olo))
        if overlap > min_axis_overlap:
            return True
    return False


def bath_allows_bathtub(room: dict[str, Any]) -> bool:
    w, d = dims(room)
    return w * d >= 4.6 and min(w, d) >= 1.75 and max(w, d) >= 2.35


def aabb(poly: list[list[float]]) -> list[float]:
    xs = [float(p[0]) for p in poly]
    ys = [float(p[1]) for p in poly]
    return [min(xs), min(ys), max(xs), max(ys)]


def inter(a: list[float], b: list[float]) -> list[float]:
    return [max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])]


def area(bb: list[float]) -> float:
    return max(0.0, bb[2] - bb[0]) * max(0.0, bb[3] - bb[1])


def fridge_clearance_box(center: list[float], side: str, dims_xyz: list[float], depth: float = 0.78) -> list[float]:
    cx, cy = float(center[0]), float(center[1])
    width, fdepth = float(dims_xyz[0]), float(dims_xyz[1])
    if side == "N":
        return [cx - width / 2, cy - fdepth / 2 - depth, cx + width / 2, cy - fdepth / 2]
    if side == "S":
        return [cx - width / 2, cy + fdepth / 2, cx + width / 2, cy + fdepth / 2 + depth]
    if side == "E":
        return [cx - fdepth / 2 - depth, cy - width / 2, cx - fdepth / 2, cy + width / 2]
    return [cx + fdepth / 2, cy - width / 2, cx + fdepth / 2 + depth, cy + width / 2]


def desk_front_clearance_box(bb: list[float], side: str, depth: float = MIN_DESK_FRONT_CLEARANCE_M) -> list[float]:
    if side == "N":
        return [bb[0], bb[1] - depth, bb[2], bb[1]]
    if side == "S":
        return [bb[0], bb[3], bb[2], bb[3] + depth]
    if side == "E":
        return [bb[0] - depth, bb[1], bb[0], bb[3]]
    return [bb[2], bb[1], bb[2] + depth, bb[3]]


def bath_fixture_front_clearance_box(bb: list[float], side: str, depth: float = BATH_FIXTURE_FRONT_CLEARANCE_M) -> list[float] | None:
    if side == "N":
        return [bb[0], bb[1] - depth, bb[2], bb[1]]
    if side == "S":
        return [bb[0], bb[3], bb[2], bb[3] + depth]
    if side == "E":
        return [bb[0] - depth, bb[1], bb[0], bb[3]]
    if side == "W":
        return [bb[2], bb[1], bb[2] + depth, bb[3]]
    return None


def entity_audit_box(ent: dict[str, Any], measurement: dict[str, Any]) -> list[float] | None:
    poly = measurement.get("visual_footprint_polygon_xy_m") or []
    if len(poly) >= 4:
        return aabb(poly)
    center = ent.get("center_xy_m") or []
    dims_xyz = ent.get("dimensions_m") or []
    if len(center) < 2 or len(dims_xyz) < 2:
        return None
    cx, cy = float(center[0]), float(center[1])
    sx, sy = float(dims_xyz[0]), float(dims_xyz[1])
    yaw = math.radians(float(ent.get("yaw_deg", 0.0) or 0.0))
    width = abs(math.cos(yaw)) * sx + abs(math.sin(yaw)) * sy
    depth = abs(math.sin(yaw)) * sx + abs(math.cos(yaw)) * sy
    return [cx - width / 2.0, cy - depth / 2.0, cx + width / 2.0, cy + depth / 2.0]


def access_opening_keepout_boxes_manifest(manifest: dict[str, Any], room_id: str, depth: float = 0.88, pad: float = 0.12) -> list[list[float]]:
    room = room_by_id(manifest, room_id)
    if not room:
        return []
    boxes: list[list[float]] = []
    seen: set[tuple[float, ...]] = set()

    def add_box(orient: str, line: float, interval: list[float]) -> None:
        if len(interval) < 2:
            return
        lo, hi = float(interval[0]), float(interval[1])
        if hi <= lo:
            return
        side = side_for_wall(room, orient, line)
        if orient == "V":
            if side == "W":
                box = [line, lo - pad, line + depth, hi + pad]
            else:
                box = [line - depth, lo - pad, line, hi + pad]
        else:
            if side == "S":
                box = [lo - pad, line, hi + pad, line + depth]
            else:
                box = [lo - pad, line - depth, hi + pad, line]
        key = tuple(round(float(v), 4) for v in box)
        if key not in seen:
            seen.add(key)
            boxes.append(box)

    plan = manifest.get("floor_plan", {})
    for adj in plan.get("topology_adjacencies", []):
        if room_id not in adj.get("room_ids", []):
            continue
        interval = adj.get("door_interval_m") or (adj.get("open_interval_m") or adj.get("overlap_interval_m") if adj.get("open_connection") else None)
        if interval:
            add_box(str(adj.get("wall_orientation", "")), float(adj.get("wall_line_m", 0.0)), interval)
    for door in plan.get("doors", []):
        if room_id in door.get("room_ids", []) and door.get("door_interval_m"):
            add_box(str(door.get("wall_orientation", "")), float(door.get("wall_line_m", 0.0)), door.get("door_interval_m", []))
    return boxes


def bath_fixture_access_conflict(
    ent: dict[str, Any],
    side: str,
    measurements: dict[str, dict[str, Any]],
    opening_boxes: list[list[float]],
) -> tuple[bool, float]:
    bb = entity_audit_box(ent, measurements.get(ent.get("entity_id"), {}))
    if bb is None:
        return True, 0.0
    check_boxes = [bb]
    clear = bath_fixture_front_clearance_box(bb, side)
    if clear is not None:
        check_boxes.append(clear)
    max_overlap = 0.0
    for check_box in check_boxes:
        for opening_box in opening_boxes:
            max_overlap = max(max_overlap, area(inter(check_box, opening_box)))
    return max_overlap > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2, max_overlap


def generation_explains_windowless_bedroom(plan: dict[str, Any], room_id: str) -> bool:
    from bed_head_window_contract import window_head_span
    contract = plan.get('bed_head_window_contract', {})
    if (contract.get('schema') != 'rhg.bed_head_window_contract.v1'
            or contract.get('exclusion_stage') != 'window_candidate_generation'
            or room_id not in contract.get('intentional_windowless_rooms', [])):
        return False
    for window in contract.get('excluded_windows', []):
        if window.get('room_id') != room_id or window.get('exclusion_reason') != 'bed_headboard_wall_span':
            continue
        span = window_head_span(window, contract.get('blocked_spans', []))
        if span and span['entity_id'] == window.get('bed_entity_id'):
            return True
    return False


def audit_scene(scene_dir: Path) -> dict[str, Any]:
    manifest_path = scene_dir / "composition_manifest.runtime.json"
    blender_report_path = scene_dir / "blender_report.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report = json.loads(blender_report_path.read_text(encoding="utf-8")) if blender_report_path.exists() else {"measurements": []}
    portal_detail_report = report.get("portal_detail_report", {}) or {}
    slots = {s["slot_id"]: s for s in manifest.get("furniture_layout_slots", [])}
    ents = {e["entity_id"]: e for e in manifest.get("entities", []) if e.get("entity_id")}
    measurements = {m.get("entity_id"): m for m in report.get("measurements", []) if m.get("entity_id")}
    orientation_failures = []
    orientation_checked = 0
    for eid, ent in ents.items():
        if ent.get("role") not in ORIENTATION_ROLES:
            continue
        measurement = measurements.get(eid, {})
        actual = measurement.get("applied_world_front_vector_xy")
        if actual is None:
            continue
        expected, reason = expected_front(ent, slots, ents)
        if expected is None:
            continue
        orientation_checked += 1
        actual_n = norm((float(actual[0]), float(actual[1])))
        d = dot(actual_n, expected)
        if d < 0.5:
            orientation_failures.append({
                "entity_id": eid,
                "role": ent.get("role"),
                "yaw_deg": ent.get("yaw_deg"),
                "applied_front": [round(actual_n[0], 3), round(actual_n[1], 3)],
                "expected_front": [round(expected[0], 3), round(expected[1], 3)],
                "dot": round(d, 3),
                "reason": reason,
            })
    category_failures = []
    for ent in ents.values():
        if not category_ok(ent):
            category_failures.append({
                "entity_id": ent.get("entity_id"),
                "room_id": ent.get("room_id"),
                "role": ent.get("role"),
                "category": ent.get("category"),
                "asset_id": ent.get("asset_id"),
            })
    relation_failures = []
    wall_report = report.get("wall_report", {}) or {}
    plan = manifest.get("floor_plan", {})
    expected_door_count = len(plan.get("doors", []))
    expected_window_count = len(plan.get("windows", []))
    expected_open_connection_count = sum(1 for a in plan.get("topology_adjacencies", []) if a.get("open_connection"))
    if int(wall_report.get("door_frame_count", 0) or 0) != 0 or wall_report.get("door_frames_enabled") is True:
        relation_failures.append({"kind": "door_frames_should_be_removed", "door_frame_count": wall_report.get("door_frame_count"), "door_frames_enabled": wall_report.get("door_frames_enabled")})
    if int(wall_report.get("door_threshold_count", -1) or -1) != expected_door_count:
        relation_failures.append({"kind": "door_opening_count_mismatch", "expected_doors": expected_door_count, "door_threshold_count": wall_report.get("door_threshold_count")})
    if int(wall_report.get("window_opening_count", -1) or -1) != expected_window_count:
        relation_failures.append({"kind": "window_opening_count_mismatch", "expected_windows": expected_window_count, "window_opening_count": wall_report.get("window_opening_count")})
    if int(wall_report.get("open_connection_count", -1) or -1) != expected_open_connection_count:
        relation_failures.append({"kind": "open_connection_count_mismatch", "expected_open_connections": expected_open_connection_count, "open_connection_count": wall_report.get("open_connection_count")})
    if abs(float(wall_report.get("door_opening_height_m", 0.0) or 0.0) - 2.4) > 0.02:
        relation_failures.append({"kind": "door_opening_height_invalid", "expected_m": 2.4, "actual_m": wall_report.get("door_opening_height_m")})
    if abs(float(wall_report.get("open_connection_opening_height_m", 0.0) or 0.0) - 2.4) > 0.02:
        relation_failures.append({"kind": "open_connection_opening_height_invalid", "expected_m": 2.4, "actual_m": wall_report.get("open_connection_opening_height_m")})
    if int(wall_report.get("door_width_out_of_contract_count", 0) or 0) != 0:
        relation_failures.append({"kind": "door_width_out_of_contract", "expected_m": 1.0, "widths_m": wall_report.get("door_opening_widths_m")})
    if int(wall_report.get("open_connection_width_out_of_contract_count", 0) or 0) != 0:
        relation_failures.append({"kind": "open_connection_width_out_of_contract", "expected_m": 1.0, "widths_m": wall_report.get("open_connection_opening_widths_m")})
    if int(wall_report.get("door_lintel_wall_count", -1) or -1) != expected_door_count:
        relation_failures.append({"kind": "door_lintel_wall_count_mismatch", "expected_doors": expected_door_count, "door_lintel_wall_count": wall_report.get("door_lintel_wall_count")})
    if int(wall_report.get("open_connection_lintel_wall_count", -1) or -1) != expected_open_connection_count:
        relation_failures.append({"kind": "open_connection_lintel_wall_count_mismatch", "expected_open_connections": expected_open_connection_count, "open_connection_lintel_wall_count": wall_report.get("open_connection_lintel_wall_count")})
    # 1. A normal apartment must expose at least one exterior entry door.
    doors = manifest.get("floor_plan", {}).get("doors", [])
    if not any(d.get("exterior") or "exterior" in d.get("room_types", []) for d in doors):
        relation_failures.append({"kind": "missing_exterior_entry_door"})
    # V14.7 visual fidelity: every door opening must have a visible hinged leaf
    # connected to the wall/opening, plus handle hardware. This catches the
    # previous "floating door/no hinge" condition.
    expected_door_count = len(doors)
    if expected_door_count:
        if int(portal_detail_report.get("door_leaf_count", -1) or -1) != expected_door_count:
            relation_failures.append({"kind": "door_leaf_count_mismatch", "expected_doors": expected_door_count, "door_leaf_count": portal_detail_report.get("door_leaf_count")})
        if int(portal_detail_report.get("door_hinge_count", -1) or -1) != expected_door_count:
            relation_failures.append({"kind": "door_hinge_count_mismatch", "expected_doors": expected_door_count, "door_hinge_count": portal_detail_report.get("door_hinge_count")})
        if int(portal_detail_report.get("door_handle_count", -1) or -1) != expected_door_count:
            relation_failures.append({"kind": "door_handle_count_mismatch", "expected_doors": expected_door_count, "door_handle_count": portal_detail_report.get("door_handle_count")})

    # 1b. A normal apartment also needs exterior daylight/ventilation openings.
    windows = manifest.get("floor_plan", {}).get("windows", [])
    if not windows:
        relation_failures.append({"kind": "missing_exterior_windows"})
    explained_windowless_rooms = []
    for rid in ["master", "guest"]:
        if room_by_id(manifest, rid) and not any(w.get("room_id") == rid for w in windows):
            if generation_explains_windowless_bedroom(plan, rid):
                explained_windowless_rooms.append(rid)
            else:
                relation_failures.append({"kind": "bedroom_missing_exterior_window", "room_id": rid})
    if room_by_id(manifest, "kitchen") and not any(w.get("room_id") == "kitchen" for w in windows):
        relation_failures.append({"kind": "kitchen_missing_exterior_window"})
    if not any(w.get("room_id") in {"living", "dining", "balcony"} for w in windows):
        relation_failures.append({"kind": "public_space_missing_exterior_window_or_balcony_glazing"})

    # 1c. Chinese cooking needs a visible extractor over the cooktop in this chain.
    if room_by_id(manifest, "kitchen") and not any(e.get("room_id") == "kitchen" and (e.get("role") == "range_hood" or e.get("procedural_kind") == "range_hood") for e in ents.values()):
        relation_failures.append({"kind": "kitchen_missing_range_hood"})
    for ent in ents.values():
        if ent.get("role") == "sink" and ent.get("room_id") not in {"kitchen", "bath"}:
            relation_failures.append({"kind": "sink_in_wrong_room", "room_id": ent.get("room_id"), "entity_id": ent.get("entity_id")})
        if ent.get("role") == "sink" and ent.get("room_id") == "kitchen" and ent.get("procedural_kind") != "kitchen_sink" and ent.get("layout_slot_id") != "kitchen_sink" and ent.get("replaces_procedural_kind") != "kitchen_sink":
            relation_failures.append({"kind": "kitchen_sink_not_integrated_counter_sink", "entity_id": ent.get("entity_id")})
        if ent.get("role") == "sink" and ent.get("room_id") == "bath" and ent.get("procedural_kind") != "bath_sink" and ent.get("layout_slot_id") != "bath_sink" and ent.get("asset_certified_role") != "sink" and ent.get("replaces_procedural_kind") != "bath_sink":
            relation_failures.append({"kind": "bath_sink_not_vanity_basin", "entity_id": ent.get("entity_id")})

    # 1d. Dining group should read like a table setting, not isolated random furniture.
    dining_ents = [e for e in ents.values() if e.get("room_id") == "dining"]
    dining_tables = [e for e in dining_ents if e.get("role") == "dining_table"]
    if dining_tables:
        tid = dining_tables[0].get("entity_id")
        chairs = [e for e in dining_ents if e.get("role") == "dining_chair"]
        tableware = [e for e in dining_ents if e.get("supported_by_entity_id") == tid and (e.get("procedural_kind") in {"dining_plate", "table_cup", "small_bowl"} or e.get("role") in {"cup", "vase"} or any(word in text_for(e) for word in ("cup", "mug", "bowl", "plate", "tray")))]
        if len(chairs) < 2:
            relation_failures.append({"kind": "too_few_dining_chairs", "count": len(chairs)})
        non_chair_geometry = [e for e in chairs if e.get("procedural_kind") != "dining_chair" and e.get("visual_asset_contract") != "chair_with_seat_back_legs"]
        if non_chair_geometry:
            relation_failures.append({"kind": "dining_chairs_not_fixed_chair_geometry", "entity_ids": [e.get("entity_id") for e in non_chair_geometry]})
        chair_back_axis_failures = []
        for e in chairs:
            if e.get("orientation_contract") == "chair_seat_front_faces_dining_table" and float(e.get("orientation_dot_to_target", 0.0) or 0.0) >= 0.70:
                continue
            m = measurements.get(e.get("entity_id"), {})
            if m.get("chair_front_local_axis") != "+Y" or m.get("chair_back_local_axis") != "-Y":
                chair_back_axis_failures.append(e.get("entity_id"))
        if chair_back_axis_failures:
            relation_failures.append({"kind": "dining_chair_back_axis_not_away_from_table_contract", "entity_ids": chair_back_axis_failures})
        if len(tableware) < 3:
            relation_failures.append({"kind": "too_few_tableware_items_on_dining_table", "count": len(tableware)})

    # 2. Master bedroom to balcony cannot be sealed when adjacent.
    plan = manifest.get("floor_plan", {})
    for adj in plan.get("topology_adjacencies", []):
        types = set(adj.get("room_types", []))
        if "master_bedroom" in types and "balcony" in types and not adj.get("open_connection"):
            if master_balcony_seal_allowed_v16_21p(plan, adj):
                continue
            relation_failures.append({"kind": "master_balcony_sealed", "room_ids": adj.get("room_ids", [])})
    # 3. Bedroom bed must not headboard on access side and must not consume the room span.
    for rid in ["master", "guest"]:
        room = room_by_id(manifest, rid)
        if not room:
            continue
        rw, rd = dims(room)
        entrances = access_sides(manifest, rid)
        door_entrances = door_access_sides(manifest, rid)
        for ent in [e for e in ents.values() if e.get("room_id") == rid and e.get("role") == "bed"]:
            side = str(ent.get("wall_anchor") or ent.get("placement_side") or "")
            m = measurements.get(ent.get("entity_id"), {})
            poly = m.get("visual_footprint_polygon_xy_m") or []
            if len(poly) < 4:
                continue
            bb = aabb(poly)
            parallel = rw if side in {"N", "S"} else rd
            perp = rd if side in {"N", "S"} else rw
            bed_parallel = (bb[2] - bb[0]) if side in {"N", "S"} else (bb[3] - bb[1])
            bed_perp = (bb[3] - bb[1]) if side in {"N", "S"} else (bb[2] - bb[0])
            if side in entrances:
                relation_failures.append({"kind": "bed_headboard_on_access_side", "room_id": rid, "side": side, "access_sides": sorted(entrances), "entity_id": ent.get("entity_id")})
            opposite = {"N": "S", "S": "N", "E": "W", "W": "E"}.get(side)
            if opposite in door_entrances:
                relation_failures.append({"kind": "bed_front_faces_door_side", "room_id": rid, "side": side, "front_side": opposite, "door_access_sides": sorted(door_entrances), "entity_id": ent.get("entity_id")})
            if side in low_window_sides_manifest(manifest, rid):
                relation_failures.append({"kind": "bed_headboard_against_low_window_side", "room_id": rid, "side": side, "entity_id": ent.get("entity_id")})
            if bed_parallel / max(0.01, parallel) > 0.76 or bed_perp / max(0.01, perp) > 0.78:
                relation_failures.append({"kind": "bed_too_large_for_room", "room_id": rid, "entity_id": ent.get("entity_id"), "parallel_ratio": round(bed_parallel/max(0.01, parallel), 3), "depth_ratio": round(bed_perp/max(0.01, perp), 3)})
    # 4. Bathtub only in sufficiently large bathrooms.
    bath = room_by_id(manifest, "bath")
    if bath:
        has_tub = any(e.get("room_id") == "bath" and e.get("role") == "bathtub" for e in ents.values())
        has_shower = any(e.get("room_id") == "bath" and e.get("role") == "shower" for e in ents.values())
        if has_tub and not bath_allows_bathtub(bath):
            relation_failures.append({"kind": "bathtub_in_too_small_bathroom", "bath_dims_m": [round(v, 3) for v in dims(bath)]})
        if not has_tub and not has_shower:
            relation_failures.append({"kind": "bath_missing_wet_fixture"})
        bath_access_sides = access_sides(manifest, "bath")
        bath_opening_boxes = access_opening_keepout_boxes_manifest(manifest, "bath")
        for ent in [e for e in ents.values() if e.get("room_id") == "bath" and e.get("role") in {"toilet", "sink", "shower", "bathtub"}]:
            side = str(ent.get("wall_anchor") or ent.get("placement_side") or "")
            conflict, overlap_area = bath_fixture_access_conflict(ent, side, measurements, bath_opening_boxes)
            if side in bath_access_sides and conflict:
                relation_failures.append({"kind": "bath_fixture_on_door_access_side", "entity_id": ent.get("entity_id"), "role": ent.get("role"), "side": side, "access_sides": sorted(bath_access_sides), "overlap_area_m2": round(overlap_area, 4)})
    # 5. Living TV/media console must use a solid wall, not an open passage or balcony edge.
    living = room_by_id(manifest, "living")
    if living:
        living_access = access_sides(manifest, "living")
        for ent in ents.values():
            if ent.get("room_id") != "living":
                continue
            slot_id = str(ent.get("layout_slot_id") or "")
            relation = str(ent.get("layout_relation") or "")
            is_media = slot_id == "living_media_console" or relation.startswith("media_console") or ent.get("role") == "television"
            side = str(ent.get("wall_anchor") or ent.get("placement_side") or "")
            if is_media and side in {"N", "S", "E", "W"}:
                m = measurements.get(ent.get("entity_id"), {})
                poly = m.get("visual_footprint_polygon_xy_m") or []
                if len(poly) >= 4:
                    bb_media = aabb(poly)
                    if box_overlaps_opening_on_side_manifest(manifest, "living", side, bb_media):
                        relation_failures.append({"kind": "living_media_overlaps_door_or_open_connection_segment", "entity_id": ent.get("entity_id"), "role": ent.get("role"), "side": side, "access_sides": sorted(living_access)})
                    if box_overlaps_window_on_side_manifest(manifest, "living", side, bb_media):
                        relation_failures.append({"kind": "living_media_overlaps_window_wall_segment", "entity_id": ent.get("entity_id"), "role": ent.get("role"), "side": side})
        if not any(e.get("room_id") == "living" and e.get("role") == "plant" and (e.get("procedural_kind") == "potted_plant_visible" or "plant" in text_for(e) or "potted" in text_for(e) or str(e.get("entity_id", "")).endswith("real_visible_living_plant_1") or "real_visible_living_plant" in str(e.get("entity_id", ""))) for e in ents.values()):
            relation_failures.append({"kind": "living_missing_visible_potted_plant"})
        sofa = next((e for e in ents.values() if e.get("room_id") == "living" and e.get("role") == "sofa"), None)
        media = next((e for e in ents.values() if e.get("room_id") == "living" and (e.get("layout_slot_id") == "living_media_console" or e.get("procedural_kind") == "media_console")), None)
        coffee = next((e for e in ents.values() if e.get("room_id") == "living" and e.get("role") == "coffee_table"), None)
        if coffee:
            cm = measurements.get(coffee.get("entity_id"), {})
            cdims = cm.get("dimensions_m") or coffee.get("dimensions_m") or []
            if len(cdims) >= 3 and float(cdims[2]) > 0.52:
                relation_failures.append({"kind": "living_coffee_table_too_tall", "entity_id": coffee.get("entity_id"), "height_m": round(float(cdims[2]), 3)})
        if sofa and media and coffee:
            sc = sofa.get("center_xy_m") or [0, 0]
            mc = media.get("center_xy_m") or [0, 0]
            cc = coffee.get("center_xy_m") or [0, 0]
            mid = ((float(sc[0]) + float(mc[0])) / 2.0, (float(sc[1]) + float(mc[1])) / 2.0)
            dist_mid = ((float(cc[0]) - mid[0]) ** 2 + (float(cc[1]) - mid[1]) ** 2) ** 0.5
            if not coffee_table_relation_ok_v16_21(
                (float(sc[0]), float(sc[1])),
                (float(mc[0]), float(mc[1])),
                (float(cc[0]), float(cc[1])),
            ):
                relation_failures.append({"kind": "coffee_table_not_between_sofa_and_media", "entity_id": coffee.get("entity_id"), "distance_from_midpoint_m": round(dist_mid, 3)})

    # 6. Refrigerator front clearance cannot be outside room or blocked by counters/walls/furniture.
    kitchen = room_by_id(manifest, "kitchen")
    if kitchen:
        kx0, ky0, kx1, ky1 = bounds(kitchen)
        kents = [e for e in ents.values() if e.get("room_id") == "kitchen"]
        for ent in [e for e in kents if e.get("role") == "refrigerator"]:
            center = ent.get("center_xy_m") or [0.0, 0.0]
            side = str(ent.get("wall_anchor") or "")
            dd = ent.get("dimensions_m") or [0.64, 0.68, 1.78]
            clear = fridge_clearance_box(center, side, dd)
            if clear[0] < kx0 - 0.02 or clear[1] < ky0 - 0.02 or clear[2] > kx1 + 0.02 or clear[3] > ky1 + 0.02:
                relation_failures.append({"kind": "fridge_clearance_outside_kitchen", "entity_id": ent.get("entity_id"), "clearance_box": [round(v, 3) for v in clear]})
            for other in kents:
                if other.get("entity_id") == ent.get("entity_id") or other.get("role") in {"book", "cup", "vase"}:
                    continue
                m = measurements.get(other.get("entity_id"), {})
                poly = m.get("visual_footprint_polygon_xy_m") or []
                if len(poly) >= 4 and area(inter(clear, aabb(poly))) > 0.025:
                    relation_failures.append({"kind": "fridge_clearance_blocked", "entity_id": ent.get("entity_id"), "blocked_by": other.get("entity_id")})

    # 7. Bedroom desk must have a usable front work zone for chair pull-out.
    for rid in ["guest", "master"]:
        room = room_by_id(manifest, rid)
        if not room:
            continue
        rx0, ry0, rx1, ry1 = bounds(room)
        rents = [e for e in ents.values() if e.get("room_id") == rid]
        for ent in [e for e in rents if e.get("role") == "desk"]:
            m = measurements.get(ent.get("entity_id"), {})
            poly = m.get("visual_footprint_polygon_xy_m") or []
            side = str(ent.get("wall_anchor") or ent.get("placement_side") or "")
            if len(poly) < 4 or side not in {"N", "S", "E", "W"}:
                continue
            clear = desk_front_clearance_box(aabb(poly), side)
            if clear[0] < rx0 - 0.02 or clear[1] < ry0 - 0.02 or clear[2] > rx1 + 0.02 or clear[3] > ry1 + 0.02:
                relation_failures.append({"kind": "desk_front_clearance_outside_room", "room_id": rid, "entity_id": ent.get("entity_id"), "clearance_box": [round(v, 3) for v in clear]})
            for other in rents:
                if other.get("entity_id") == ent.get("entity_id") or other.get("role") in {"dining_chair", "book", "cup", "vase", "lamp", "rug"}:
                    continue
                om = measurements.get(other.get("entity_id"), {})
                opoly = om.get("visual_footprint_polygon_xy_m") or []
                if len(opoly) >= 4 and area(inter(clear, aabb(opoly))) > 0.025:
                    relation_failures.append({"kind": "desk_front_clearance_blocked", "room_id": rid, "entity_id": ent.get("entity_id"), "blocked_by": other.get("entity_id"), "blocked_role": other.get("role")})

    # 8. Narrow balcony is circulation, not a furnished sitting area.
    balcony = room_by_id(manifest, "balcony")
    if balcony:
        bw, bd = dims(balcony)
        if min(bw, bd) < NARROW_BALCONY_SHORT_SIDE_M:
            for ent in [e for e in ents.values() if e.get("room_id") == "balcony" and e.get("role") in {"armchair", "side_table", "coffee_table", "dining_chair"}]:
                relation_failures.append({"kind": "narrow_balcony_circulation_blocked_by_furniture", "entity_id": ent.get("entity_id"), "role": ent.get("role"), "balcony_short_side_m": round(min(bw, bd), 3)})

    return {
        "scene_id": manifest.get("scene_id", scene_dir.name),
        "orientation_checked": orientation_checked,
        "orientation_failed": len(orientation_failures),
        "orientation_failures": orientation_failures,
        "category_failed": len(category_failures),
        "category_failures": category_failures,
        "relation_failed": len(relation_failures),
        "relation_failures": relation_failures,
        "generation_explained_windowless_rooms": explained_windowless_rooms,
        "passed": not orientation_failures and not category_failures and not relation_failures,
    }


def main() -> None:
    scene_dirs = sorted(p.parent for p in ROOT.glob("fullhome_asset_v14_*/composition_manifest.runtime.json"))
    if not scene_dirs:
        scene_dirs = sorted(p.parent for p in ROOT.glob("fullhome_asset_*/composition_manifest.runtime.json"))
    reports = [audit_scene(scene_dir) for scene_dir in scene_dirs]
    summary = {
        "schema": "robohousegen.semantic_layout_audit.v14",
        "output_root": str(ROOT),
        "scene_count": len(reports),
        "passed_count": sum(1 for r in reports if r["passed"]),
        "failed_count": sum(1 for r in reports if not r["passed"]),
        "orientation_failed_total": sum(r["orientation_failed"] for r in reports),
        "category_failed_total": sum(r["category_failed"] for r in reports),
        "relation_failed_total": sum(r.get("relation_failed", 0) for r in reports),
        "scenes": reports,
    }
    out = ROOT / "semantic_audit_summary_v14.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    raise SystemExit(0 if summary["failed_count"] == 0 else 1)


if __name__ == "__main__":
    main()
