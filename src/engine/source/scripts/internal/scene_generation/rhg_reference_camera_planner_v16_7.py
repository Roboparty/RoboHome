from __future__ import annotations

from typing import Any


ROOM_ALIASES = {
    "living": ["living", "living_room"],
    "dining": ["dining", "dining_room"],
    "primary_bedroom": ["primary_bedroom", "master_bedroom", "master"],
    "secondary_bedroom": ["secondary_bedroom", "guest_bedroom", "guest", "bedroom"],
    "kitchen": ["kitchen", "kitchen_room"],
    "bathroom": ["bathroom", "bath"],
}

REFERENCE_ROOM_SPECS = [
    ("diagnostic_living_closeup", ROOM_ALIASES["living"], ["sofa", "coffee_table", "television"]),
    ("diagnostic_dining_closeup", ROOM_ALIASES["dining"], ["dining_table", "dining_chair"]),
    ("diagnostic_primary_bedroom_closeup", ROOM_ALIASES["primary_bedroom"], ["bed", "side_table", "wardrobe"]),
    ("diagnostic_secondary_bedroom_closeup", ROOM_ALIASES["secondary_bedroom"], ["bed", "desk", "bookcase", "wardrobe"]),
    ("diagnostic_kitchen_closeup", ROOM_ALIASES["kitchen"], ["sink", "oven", "refrigerator", "counter"]),
    ("diagnostic_bathroom_closeup", ROOM_ALIASES["bathroom"], ["sink", "toilet", "bathtub", "shower"]),
]

CAMERA_PROFILES = {
    "diagnostic_living_closeup": {
        "focus_strategy": "preferred_entity",
        "scale_multiplier": 1.08,
        "scale_padding": 0.75,
        "location_xy_multiplier": 1.0,
        "height_multiplier": 0.80,
        "height_padding": 0.85,
    },
    "diagnostic_dining_closeup": {
        "focus_strategy": "preferred_entity",
        "scale_multiplier": 1.12,
        "scale_padding": 0.70,
        "location_xy_multiplier": 1.0,
        "height_multiplier": 0.78,
        "height_padding": 0.82,
    },
    "diagnostic_primary_bedroom_closeup": {
        "focus_strategy": "preferred_entity",
        "scale_multiplier": 1.08,
        "scale_padding": 0.75,
        "location_xy_multiplier": 1.0,
        "height_multiplier": 0.80,
        "height_padding": 0.85,
    },
    "diagnostic_secondary_bedroom_closeup": {
        "focus_strategy": "preferred_entity",
        "scale_multiplier": 1.12,
        "scale_padding": 0.70,
        "location_xy_multiplier": 1.0,
        "height_multiplier": 0.80,
        "height_padding": 0.85,
    },
    "diagnostic_kitchen_closeup": {
        "focus_strategy": "room_center",
        "location_strategy": "compact_overhead",
        "scale_multiplier": 1.28,
        "scale_padding": 0.65,
        "location_xy_multiplier": 1.12,
        "height_multiplier": 0.92,
        "height_padding": 1.05,
    },
    "diagnostic_bathroom_closeup": {
        "focus_strategy": "room_center",
        "location_strategy": "compact_overhead",
        "scale_multiplier": 1.18,
        "scale_padding": 0.55,
        "location_xy_multiplier": 1.12,
        "height_multiplier": 0.92,
        "height_padding": 1.05,
    },
}


def room_camera_profile(name: str) -> dict[str, float | str]:
    return dict(CAMERA_PROFILES.get(name, CAMERA_PROFILES["diagnostic_living_closeup"]))


def room_by_id_for_camera(manifest: dict[str, Any], room_id: str) -> dict[str, Any] | None:
    for room in manifest.get("floor_plan", {}).get("rooms", []):
        if str(room.get("room_id")) == room_id:
            return room
    return None


def _first_room(manifest: dict[str, Any], room_ids: list[str]) -> dict[str, Any] | None:
    for room_id in room_ids:
        room = room_by_id_for_camera(manifest, room_id)
        if room is not None:
            return room
    wanted = set(room_ids)
    for room in manifest.get("floor_plan", {}).get("rooms", []):
        if str(room.get("room_type", "")) in wanted:
            return room
    return None


def _room_center(room: dict[str, Any], z: float = 0.78) -> tuple[float, float, float]:
    x0, y0, x1, y1 = [float(v) for v in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
    return ((x0 + x1) / 2.0, (y0 + y1) / 2.0, z)


def _room_span(room: dict[str, Any]) -> tuple[float, float, float]:
    x0, y0, x1, y1 = [float(v) for v in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
    dx = max(0.1, x1 - x0)
    dy = max(0.1, y1 - y0)
    return dx, dy, max(dx, dy)


def _entity_center(entity: dict[str, Any], z: float = 0.78) -> tuple[float, float, float] | None:
    center = entity.get("center_xy_m")
    if not center or len(center) < 2:
        return None
    return (float(center[0]), float(center[1]), z)


def room_focus_for_camera(
    manifest: dict[str, Any],
    room_ids: list[str],
    preferred_roles: list[str],
) -> tuple[str, tuple[float, float, float]] | None:
    room = _first_room(manifest, room_ids)
    if room is None:
        return None
    room_id = str(room.get("room_id", ""))
    for role in preferred_roles:
        for entity in manifest.get("entities", []):
            if str(entity.get("room_id", "")) != room_id:
                continue
            if str(entity.get("role", "")) != role:
                continue
            center = _entity_center(entity)
            if center is not None:
                return room_id, center
    return room_id, _room_center(room)


def _camera_location_for_room(
    focus: tuple[float, float, float],
    room: dict[str, Any],
    bounds: tuple[float, float, float, float],
    profile: dict[str, float | str] | None = None,
) -> tuple[float, float, float]:
    profile = profile or room_camera_profile("diagnostic_living_closeup")
    dx, dy, span = _room_span(room)
    root_span = max(0.1, bounds[2] - bounds[0], bounds[3] - bounds[1])
    if str(profile.get("location_strategy")) == "compact_overhead":
        return (
            focus[0] + min(0.35, dx * 0.08),
            focus[1] - min(0.35, dy * 0.08),
            max(2.7, min(root_span * 0.62, span * 1.15 + 0.70)),
        )
    xy_multiplier = float(profile.get("location_xy_multiplier", 1.0))
    height_multiplier = float(profile.get("height_multiplier", 0.80))
    height_padding = float(profile.get("height_padding", 0.85))
    view_x = max(1.45, span * 0.68 * xy_multiplier)
    view_y = max(1.55, span * 0.72 * xy_multiplier)
    view_z = max(1.65, min(root_span * 0.48, span * height_multiplier + height_padding))
    if dx < dy:
        return (focus[0] + view_x, focus[1] - view_y * 0.72, view_z)
    return (focus[0] + view_x * 0.72, focus[1] - view_y, view_z)


def room_camera_spec(
    name: str,
    focus: tuple[float, float, float],
    room: dict[str, Any],
    bounds: tuple[float, float, float, float],
) -> dict[str, Any]:
    profile = room_camera_profile(name)
    dx, dy, span = _room_span(room)
    scale = max(
        1.55,
        max(dx, dy) * float(profile.get("scale_multiplier", 1.08)) + float(profile.get("scale_padding", 0.75)),
    )
    return {
        "name": name,
        "focus": tuple(round(v, 4) for v in focus),
        "location": tuple(round(v, 4) for v in _camera_location_for_room(focus, room, bounds, profile)),
        "ortho_scale": round(scale, 4),
        "room_id": str(room.get("room_id", "")),
    }


def plan_reference_camera_specs(
    manifest: dict[str, Any],
    bounds: tuple[float, float, float, float],
    view_set: str,
) -> list[dict[str, Any]]:
    if view_set.strip().lower() in {"minimal", "none", "0", "false", "off"}:
        return []
    specs: list[dict[str, Any]] = []
    for name, room_ids, preferred_roles in REFERENCE_ROOM_SPECS:
        profile = room_camera_profile(name)
        room = _first_room(manifest, room_ids)
        if room is None:
            continue
        if str(profile.get("focus_strategy")) == "room_center":
            focus = _room_center(room)
        else:
            focus_info = room_focus_for_camera(manifest, room_ids, preferred_roles)
            if focus_info is None:
                continue
            room_id, focus = focus_info
            room = room_by_id_for_camera(manifest, room_id)
            if room is None:
                continue
        specs.append(room_camera_spec(name, focus, room, bounds))
    return specs
