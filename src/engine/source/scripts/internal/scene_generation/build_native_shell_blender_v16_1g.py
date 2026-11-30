from __future__ import annotations

import importlib.util
import hashlib
import json
import math
import os
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import bpy
from mathutils import Matrix, Vector

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from rhg_blender_engine_compat_v16_14 import choose_eevee_engine
from real_assets.runtime_configuration import production_door_width
from floor_slab import audit_floor_slab, create_floor_slab, write_floor_slab_evidence
from rhg_reference_camera_planner_v16_7 import plan_reference_camera_specs
from rhg_review_camera_safety_v16_21p import bedroom_bed_human_camera_location_safe_v16_21p, room_human_camera_location_safe_v16_21p


RENDER_IMPORT_FAILURE_FALLBACK = os.environ.get("RHG_RENDER_IMPORT_FAILURE_FALLBACK", "1") == "1"
DOOR_OPENING_WIDTH_M = (production_door_width(os.environ) if os.environ.get('RHG_ASSET_SELECTION_POLICY') == 'content_diverse_v1'
                        else float(os.environ.get("RHG_DOOR_WIDTH_M", "1.0")))
DOOR_OPENING_HEIGHT_M = float(os.environ.get("RHG_DOOR_HEIGHT_M", "2.4"))
WINDOW_SILL_HEIGHT_M_V16_21P = float(os.environ.get("RHG_WINDOW_SILL_HEIGHT_M", "0.90"))
WINDOW_HEIGHT_M_V16_21P = float(os.environ.get("RHG_WINDOW_HEIGHT_M", "1.50"))
WINDOW_HEAD_HEIGHT_M_V16_21P = float(os.environ.get("RHG_WINDOW_HEAD_HEIGHT_M", str(WINDOW_SILL_HEIGHT_M_V16_21P + WINDOW_HEIGHT_M_V16_21P)))
SHA256_HEX_CHARS = set("0123456789abcdefABCDEF")


def is_sha256_hex_v16_21(value: Any) -> bool:
    text = str(value or "")
    return len(text) == 64 and all(ch in SHA256_HEX_CHARS for ch in text)


def sha256_file_v16_57(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def prepare_item_for_base_import_v16_21(item: dict[str, Any]) -> dict[str, Any]:
    if item.get("asset_sha256"):
        return item
    source_sha = item.get("source_asset_sha256_v16_21")
    prepared = dict(item)
    if is_sha256_hex_v16_21(source_sha):
        prepared["asset_sha256"] = str(source_sha)
        prepared["asset_sha256_restored_for_import_v16_21"] = True
    else:
        path_raw = str(item.get("canonical_path") or item.get("runtime_path") or item.get("path") or "")
        file_sha = sha256_file_v16_57(Path(path_raw)) if path_raw else None
        if file_sha:
            prepared["asset_sha256"] = file_sha
            prepared["asset_sha256_source_v16_57"] = "computed_file_sha256_for_import"
            if source_sha:
                prepared["source_asset_hash_unverifiable_v16_57"] = str(source_sha)
            return prepared
        prepared["asset_sha256_source_v16_23"] = "unverifiable_source_hash" if source_sha else "missing_source_hash"
        prepared["asset_sha256_skipped_for_import_v16_57"] = True
    return prepared


def procedural_bed_local_y_offsets_v16_21(dy: float) -> dict[str, float]:
    depth = float(dy)
    return {
        "duvet": -depth * 0.08,
        "headboard": depth * 0.45,
        "pillow": depth * 0.28,
    }


LOCAL_BASE_SCRIPT = SCRIPT_DIR / "base/rhg_fullhome_test_blender_v2.py"
_BASE_SCRIPT_RAW = os.environ.get("RHG_BASE_BLENDER_SCRIPT", "").strip()
if _BASE_SCRIPT_RAW:
    BASE_SCRIPT = Path(_BASE_SCRIPT_RAW)
else:
    BASE_SCRIPT = LOCAL_BASE_SCRIPT

spec = importlib.util.spec_from_file_location("rhg_blender_v2", BASE_SCRIPT)
base = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(base)

base.ROOM_COLORS = {
    "kitchen": (0.78, 0.84, 0.76, 1.0),
    "dining_room": (0.82, 0.68, 0.46, 1.0),
    "bathroom": (0.78, 0.84, 0.86, 1.0),
    "master_bedroom": (0.80, 0.69, 0.50, 1.0),
    "guest_bedroom": (0.79, 0.70, 0.53, 1.0),
    "living_room": (0.83, 0.70, 0.48, 1.0),
    "balcony": (0.70, 0.80, 0.76, 1.0),
}

ROLE_COLORS = {
    "bed": (0.75, 0.55, 0.38, 1.0),
    "sofa": (0.45, 0.72, 0.68, 1.0),
    "armchair": (0.50, 0.63, 0.80, 1.0),
    "wardrobe": (0.58, 0.73, 0.65, 1.0),
    "dining_table": (0.72, 0.48, 0.25, 1.0),
    "dining_chair": (0.86, 0.82, 0.72, 1.0),
    "coffee_table": (0.76, 0.54, 0.30, 1.0),
    "side_table": (0.70, 0.48, 0.27, 1.0),
    "cabinet": (0.42, 0.62, 0.57, 1.0),
    "sink": (0.88, 0.90, 0.88, 1.0),
    "toilet": (0.92, 0.92, 0.90, 1.0),
    "plant": (0.20, 0.55, 0.28, 1.0),
    "lamp": (0.95, 0.90, 0.76, 1.0),
    "refrigerator": (0.72, 0.76, 0.76, 1.0),
    "oven": (0.18, 0.20, 0.20, 1.0),
    "desk": (0.60, 0.42, 0.28, 1.0),
    "television": (0.06, 0.07, 0.075, 1.0),
    "rug": (0.82, 0.87, 0.84, 1.0),
    "book": (0.24, 0.46, 0.72, 1.0),
    "vase": (0.82, 0.58, 0.42, 1.0),
    "cup": (0.93, 0.89, 0.78, 1.0),
    "bathtub": (0.86, 0.89, 0.88, 1.0),
    "mirror": (0.70, 0.82, 0.88, 1.0),
}


def material(name: str, color: tuple[float, float, float, float], roughness: float = 0.72):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.diffuse_color = color
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Metallic"].default_value = 0.0
    return mat



def collection(name: str):
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(col)
    return col


def put_in_collection(obj, name: str):
    col = collection(name)
    if obj.name not in col.objects:
        col.objects.link(obj)
    for old in list(obj.users_collection):
        if old != col and old.name == "Collection":
            try:
                old.objects.unlink(obj)
            except Exception:
                pass
    return obj


ARCH_COLLECTIONS = [
    "01_Floors", "02_Walls_Lower", "03_Walls_Upper", "04_Wall_Details", "05_Doors",
    "07_Ceiling_TopPlate",
    "10_Living_Dining", "11_Master_Bedroom", "12_Guest_Bedroom", "13_Kitchen", "14_Bathroom", "15_Balcony",
    "91_Studio_Lights", "93_Cameras", "99_Collision_Proxies",
]

ROOM_COLLECTION = {
    "living": "10_Living_Dining", "dining": "10_Living_Dining", "master": "11_Master_Bedroom",
    "guest": "12_Guest_Bedroom", "kitchen": "13_Kitchen", "bath": "14_Bathroom", "balcony": "15_Balcony",
}

CUTAWAY_WALL_COLLECTIONS_V16_21P = [
    "02_Walls_Lower",
    "03_Walls_Upper",
]

CUTAWAY_CLOSEUP_NAMES_V16_21P = [
    "diagnostic_living_cutaway_closeup",
    "diagnostic_dining_cutaway_closeup",
    "diagnostic_primary_bedroom_cutaway_closeup",
    "diagnostic_secondary_bedroom_cutaway_closeup",
    "diagnostic_kitchen_cutaway_closeup",
    "diagnostic_bathroom_cutaway_closeup",
]

HUMAN_ROOM_VIEW_NAMES_V16_21P = [
    "diagnostic_living_human_view",
    "diagnostic_dining_human_view",
    "diagnostic_primary_bedroom_human_view",
    "diagnostic_secondary_bedroom_human_view",
    "diagnostic_kitchen_human_view",
    "diagnostic_bathroom_human_view",
]

FLOOR_PLAN_TOP_MARGIN_SCALE_V16_21P = 1.12


def floor_plan_top_ortho_scale_v16_21p(bounds: tuple[float, float, float, float]) -> float:
    min_x, min_y, max_x, max_y = bounds
    width = max(0.01, float(max_x) - float(min_x))
    height = max(0.01, float(max_y) - float(min_y))
    render_width = max(1.0, float(os.environ.get("RHG_RENDER_X", "1280")))
    render_height = max(1.0, float(os.environ.get("RHG_RENDER_Y", "900")))
    aspect = render_width / render_height
    required_scale = max(width, height * aspect)
    return max(1.0, required_scale * FLOOR_PLAN_TOP_MARGIN_SCALE_V16_21P)


def setup_collections():
    for name in ARCH_COLLECTIONS:
        collection(name)


def review_cutaway_closeups_enabled_v16_21p() -> bool:
    return os.environ.get("RHG_REVIEW_CUTAWAY_CLOSEUPS", "0") == "1"


def review_human_room_views_enabled_v16_21p() -> bool:
    return os.environ.get("RHG_REVIEW_HUMAN_ROOM_VIEWS", "1") == "1"


def review_cutaway_wall_height_v16_21p() -> float:
    return max(0.2, env_float("RHG_REVIEW_CUTAWAY_WALL_HEIGHT_M", 1.5))


def decorative_wall_trim_enabled_v16_21p() -> bool:
    return os.environ.get("RHG_WALL_TRIM_ENABLED", "0") == "1"


def cutaway_closeup_name_v16_21p(name: str) -> str:
    if name.endswith("_closeup"):
        return f"{name[:-len('_closeup')]}_cutaway_closeup"
    return f"{name}_cutaway"


def human_room_view_name_v16_21p(name: str) -> str:
    if name.endswith("_closeup"):
        return f"{name[:-len('_closeup')]}_human_view"
    return f"{name}_human_view"


SMALL_ROOM_REVIEW_CAMERA_PREFIXES_V16_21P = (
    "diagnostic_kitchen",
    "diagnostic_bathroom",
)


def small_room_review_camera_v16_21p(name: str) -> bool:
    return any(str(name).startswith(prefix) for prefix in SMALL_ROOM_REVIEW_CAMERA_PREFIXES_V16_21P)


def small_room_review_lens_mm_v16_21p(name: str) -> float:
    if small_room_review_camera_v16_21p(name):
        return env_float("RHG_SMALL_ROOM_HUMAN_VIEW_LENS_MM", 16.0)
    return env_float("RHG_HUMAN_VIEW_LENS_MM", 22.0)


def small_room_review_ortho_scale_v16_21p(name: str, ortho_scale: float) -> float:
    if not small_room_review_camera_v16_21p(name):
        return float(ortho_scale)
    factor = env_float("RHG_SMALL_ROOM_CLOSEUP_ORTHO_SCALE_FACTOR", 1.28)
    minimum = env_float("RHG_SMALL_ROOM_CLOSEUP_MIN_ORTHO_SCALE_M", 2.85)
    return round(max(float(minimum), float(ortho_scale) * float(factor)), 4)


def room_by_id_v16_21p(manifest: dict[str, Any], room_id: str) -> dict[str, Any] | None:
    for room in manifest.get("floor_plan", {}).get("rooms", []):
        if str(room.get("room_id")) == str(room_id):
            return room
    return None


def far_human_camera_location_v16_21p(room: dict[str, Any], focus: Vector) -> tuple[float, float, float]:
    x0, y0, x1, y1 = [float(v) for v in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
    margin = min(0.55, max(0.28, min(x1 - x0, y1 - y0) * 0.16))
    candidates = [
        (x0 + margin, y0 + margin),
        (x1 - margin, y0 + margin),
        (x0 + margin, y1 - margin),
        (x1 - margin, y1 - margin),
        ((x0 + x1) / 2.0, y0 + margin),
        ((x0 + x1) / 2.0, y1 - margin),
        (x0 + margin, (y0 + y1) / 2.0),
        (x1 - margin, (y0 + y1) / 2.0),
    ]
    fx, fy = float(focus.x), float(focus.y)
    ranked = sorted(candidates, key=lambda xy: (xy[0] - fx) ** 2 + (xy[1] - fy) ** 2, reverse=True)
    x, y = ranked[0]
    return (round(x, 4), round(y, 4), 1.55)


def clamp_xy_to_room_v16_21p(room: dict[str, Any], x: float, y: float, margin: float = 0.42) -> tuple[float, float]:
    x0, y0, x1, y1 = [float(v) for v in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
    return (
        min(max(float(x), x0 + margin), x1 - margin),
        min(max(float(y), y0 + margin), y1 - margin),
    )


def bedroom_bed_human_camera_location_v16_21p(
    room: dict[str, Any],
    bed: dict[str, Any],
    manifest: dict[str, Any] | None = None,
) -> tuple[float, float, float] | None:
    if manifest is not None:
        safe_loc = bedroom_bed_human_camera_location_safe_v16_21p(room, bed, manifest)
        if safe_loc is not None:
            return safe_loc
    center = bed.get("center_xy_m")
    if not center or len(center) < 2:
        return None
    cx, cy = float(center[0]), float(center[1])
    wall_anchor = str(bed.get("wall_anchor") or "").upper()
    side_to_camera_vector = {
        "W": (1.0, 0.0),
        "E": (-1.0, 0.0),
        "N": (0.0, -1.0),
        "S": (0.0, 1.0),
    }
    dx, dy = side_to_camera_vector.get(wall_anchor, (0.0, 0.0))
    if abs(dx) + abs(dy) <= 0.0:
        return None
    dims = bed.get("dimensions_m") or [1.8, 2.0, 0.9]
    footprint_depth = max(float(dims[0]), float(dims[1]), 1.6)
    distance = min(2.05, footprint_depth * 0.5 + 1.05)
    x, y = clamp_xy_to_room_v16_21p(room, cx + dx * distance, cy + dy * distance)
    return (round(x, 4), round(y, 4), 1.48)


def preferred_human_camera_location_v16_21p(room: dict[str, Any], room_id: str, focus: Vector, manifest: dict[str, Any]) -> tuple[float, float, float]:
    room_type = str(room.get("room_type") or "")
    if "bedroom" in room_type or room_id in {"master", "guest", "primary_bedroom", "bedroom"}:
        for entity in manifest.get("entities", []):
            if str(entity.get("room_id")) == room_id and str(entity.get("role")) == "bed":
                loc = bedroom_bed_human_camera_location_v16_21p(room, entity, manifest)
                if loc is not None:
                    return loc
    safe_loc = room_human_camera_location_safe_v16_21p(room, (float(focus.x), float(focus.y)), manifest, room_id)
    if safe_loc is not None:
        return safe_loc
    return far_human_camera_location_v16_21p(room, focus)


def human_room_view_specs_v16_21p(camera_spec: dict[str, Any], manifest: dict[str, Any]) -> tuple[str, Vector, tuple[float, float, float], float, bool] | None:
    name = str(camera_spec.get("name", ""))
    room_id = str(camera_spec.get("room_id", ""))
    room = room_by_id_v16_21p(manifest, room_id)
    if room is None or not name.endswith("_closeup"):
        return None
    focus = Vector(tuple(camera_spec["focus"]))
    focus.z = max(0.86, min(1.18, focus.z + 0.22))
    loc = preferred_human_camera_location_v16_21p(room, room_id, focus, manifest)
    return (human_room_view_name_v16_21p(name), focus, loc, 0.0, False)


def cutaway_closeup_pose_v16_21p(focus: Vector, loc: tuple[float, float, float], ortho_scale: float) -> tuple[tuple[float, float, float], float]:
    dx = float(loc[0]) - float(focus.x)
    dy = float(loc[1]) - float(focus.y)
    dist = max(0.001, math.sqrt(dx * dx + dy * dy))
    # Raise the section view so the 1.5 m wall cap reads as boundary, not a foreground bar.
    return (
        (
            round(float(focus.x) + dx / dist * 0.72, 4),
            round(float(focus.y) + dy / dist * 0.72, 4),
            round(max(3.75, float(focus.z) + 3.15), 4),
        ),
        round(max(2.05, float(ortho_scale) * 1.04), 4),
    )


def apply_cutaway_wall_height_v16_21p(height_m: float) -> list[tuple[Any, Any, Any]]:
    states: list[tuple[Any, Any, Any]] = []
    cut_height = max(0.2, float(height_m))
    seen: set[str] = set()
    for collection_name in CUTAWAY_WALL_COLLECTIONS_V16_21P:
        col = bpy.data.collections.get(collection_name)
        if col is None:
            continue
        for obj in getattr(col, "all_objects", col.objects):
            if obj.name in seen:
                continue
            seen.add(obj.name)
            if getattr(obj, "type", "") != "MESH":
                continue
            dim_z = float(obj.dimensions.z)
            if dim_z <= 1e-5:
                continue
            bottom = float(obj.location.z) - dim_z / 2.0
            top = float(obj.location.z) + dim_z / 2.0
            if top <= cut_height + 1e-4:
                continue
            states.append((obj, obj.location.copy(), obj.scale.copy()))
            new_height = max(0.02, min(dim_z, cut_height - bottom))
            obj.scale.z *= new_height / dim_z
            obj.location.z = bottom + new_height / 2.0
    return states


def restore_cutaway_wall_height_v16_21p(states: list[tuple[Any, Any, Any]]) -> None:
    for obj, location, scale in states:
        obj.location = location
        obj.scale = scale


def temporary_top_plate_render_visibility_v16_21p(visible: bool = True) -> list[tuple[Any, bool]]:
    states: list[tuple[Any, bool]] = []
    col = bpy.data.collections.get("07_Ceiling_TopPlate")
    if col is None:
        return states
    seen: set[str] = set()
    for obj in getattr(col, "all_objects", col.objects):
        if obj.name in seen:
            continue
        seen.add(obj.name)
        if getattr(obj, "type", "") != "MESH":
            continue
        if str(obj.get("geometry_role", "")) != "full_house_top_plate":
            continue
        states.append((obj, bool(obj.hide_render)))
        obj.hide_render = not bool(visible)
    return states


def restore_top_plate_render_visibility_v16_21p(states: list[tuple[Any, bool]]) -> None:
    for obj, hide_render in states:
        obj.hide_render = hide_render


def temporary_door_leaf_render_visibility_v16_21p(visible: bool = False) -> list[tuple[Any, bool]]:
    states: list[tuple[Any, bool]] = []
    col = bpy.data.collections.get("05_Doors")
    if col is None:
        return states
    hidden_kind_tokens = ("door_leaf", "door_handle", "continuous_wall_leaf_bridge")
    seen: set[str] = set()
    for obj in getattr(col, "all_objects", col.objects):
        if obj.name in seen:
            continue
        seen.add(obj.name)
        if getattr(obj, "type", "") != "MESH":
            continue
        kind = str(obj.get("kind", ""))
        if not any(token in kind for token in hidden_kind_tokens):
            continue
        states.append((obj, bool(obj.hide_render)))
        obj.hide_render = not bool(visible)
    return states


def restore_door_leaf_render_visibility_v16_21p(states: list[tuple[Any, bool]]) -> None:
    for obj, hide_render in states:
        obj.hide_render = hide_render


def make_mat_v8(name: str, color, roughness=0.78, metallic=0.0):
    mat = material(name, color, roughness)
    bsdf = mat.node_tree.nodes.get("Principled BSDF") if mat.use_nodes else None
    if bsdf:
        if "Metallic" in bsdf.inputs:
            bsdf.inputs["Metallic"].default_value = metallic
    return mat


V8_MATS = {}


def v8_mat(name: str):
    if not V8_MATS:
        V8_MATS.update({
            "wall": make_mat_v8("v16_clean_white_wall", (0.90, 0.895, 0.865, 1.0), 0.86),
            "wall_cap": make_mat_v8("v16_wall_cap_clean_white", (0.92, 0.915, 0.885, 1.0), 0.82),
            "baseboard": make_mat_v8("v16_baseboard_clean_white", (0.86, 0.86, 0.83, 1.0), 0.84),
            "door_trim": make_mat_v8("v16_door_leaf_oak_no_frame", (0.62, 0.42, 0.22, 1.0), 0.68),
            "threshold": make_mat_v8("v16_threshold_light_oak", (0.66, 0.48, 0.28, 1.0), 0.70),
            "wood_floor": make_mat_v8("v8_warm_wood_floor", (0.42, 0.25, 0.12, 1.0), 0.70),
            "tile_floor": make_mat_v8("v8_matte_ceramic_tile", (0.54, 0.61, 0.60, 1.0), 0.82),
            "rug_soft": make_mat_v8("v8_soft_rug_desaturated", (0.70, 0.78, 0.76, 1.0), 0.86),
            "foundation": make_mat_v8("v8_foundation_shadow_edge", (0.54, 0.55, 0.50, 1.0), 0.85),
            "kitchen_cabinet": make_mat_v8("v8_kitchen_lower_cabinet_sage", (0.42, 0.58, 0.50, 1.0), 0.74),
            "kitchen_countertop": make_mat_v8("v8_kitchen_countertop_warm_stone", (0.82, 0.80, 0.72, 1.0), 0.64),
            "kitchen_sink": make_mat_v8("v8_kitchen_sink_porcelain", (0.90, 0.92, 0.90, 1.0), 0.58),
            "cooktop": make_mat_v8("v8_cooktop_black_glass", (0.03, 0.035, 0.04, 1.0), 0.34),
            "range_hood": make_mat_v8("v14_range_hood_brushed_steel", (0.66, 0.68, 0.66, 1.0), 0.38),
            "window_glass": make_mat_v8("v14_window_glass_soft_blue", (0.62, 0.82, 0.92, 0.38), 0.18),
            "window_frame": make_mat_v8("v14_window_frame_white", (0.90, 0.91, 0.88, 1.0), 0.62),
            "window_glass_frosted": make_mat_v8("v14_window_glass_frosted", (0.88, 0.92, 0.94, 0.86), 0.62),
            "top_plate": make_mat_v8("ceiling_top_plate_warm_white_v16_21p", (0.96, 0.955, 0.935, 1.0), 0.82),
            "door_header_soffit": make_mat_v8("v16_structural_door_header_soffit_shadow", (0.68, 0.68, 0.64, 1.0), 0.88),
            "door_hinge": make_mat_v8("v16_1f_door_hinge_subtle_dark_metal", (0.16, 0.13, 0.09, 1.0), 0.50, metallic=0.28),
            "plant_leaf": make_mat_v8("v17_visible_plant_leaf_green", (0.10, 0.48, 0.18, 1.0), 0.70),
            "plant_pot": make_mat_v8("v17_plant_pot_terracotta", (0.58, 0.28, 0.16, 1.0), 0.76),
            "proxy": make_mat_v8("v8_collision_proxy_transparent", (0.1, 0.55, 1.0, 0.16), 0.45),
        })
        V8_MATS["proxy"].blend_method = "BLEND"
        V8_MATS["proxy"].show_transparent_back = True
        V8_MATS["window_glass"].blend_method = "BLEND"
        V8_MATS["window_glass"].show_transparent_back = True
        V8_MATS["window_glass_frosted"].blend_method = "BLEND"
        V8_MATS["window_glass_frosted"].show_transparent_back = True
    return V8_MATS[name]


def add_cube_col(name: str, center, dims, mat, col_name: str, custom: dict | None = None, yaw_deg: float = 0.0):
    obj = base.add_cube(name, center, dims, mat)
    if abs(float(yaw_deg)) > 1e-6:
        obj.rotation_euler[2] = math.radians(float(yaw_deg))
    put_in_collection(obj, col_name)
    if custom:
        for k, v in custom.items():
            obj[k] = v
    return obj


def add_cylinder_col(name: str, center, radius: float, depth: float, mat, col_name: str, custom: dict | None = None):
    bpy.ops.mesh.primitive_cylinder_add(vertices=18, radius=radius, depth=depth, location=center)
    obj = bpy.context.object
    obj.name = name
    obj.data.materials.append(mat)
    put_in_collection(obj, col_name)
    if custom:
        for k, v in custom.items():
            obj[k] = v
    return obj


def role_material(role: str, entity_id: str):
    color = ROLE_COLORS.get(role, (0.72, 0.68, 0.60, 1.0))
    h = sum(ord(ch) for ch in entity_id) % 5
    if role == "bed":
        variants = [(0.21, 0.52, 0.72, 1.0), (0.88, 0.45, 0.32, 1.0), (0.72, 0.75, 0.62, 1.0), (0.68, 0.58, 0.78, 1.0), (0.78, 0.64, 0.42, 1.0)]
        color = variants[h]
    elif role == "sofa":
        variants = [(0.45, 0.72, 0.68, 1.0), (0.56, 0.72, 0.82, 1.0), (0.72, 0.58, 0.50, 1.0), (0.42, 0.58, 0.66, 1.0), (0.65, 0.76, 0.68, 1.0)]
        color = variants[h]
    elif role in {"cabinet", "wardrobe"}:
        variants = [(0.42, 0.62, 0.57, 1.0), (0.58, 0.73, 0.65, 1.0), (0.62, 0.52, 0.39, 1.0), (0.34, 0.42, 0.43, 1.0), (0.68, 0.60, 0.46, 1.0)]
        color = variants[h]
    return material(f"astra_style__{role}__{h}", color, 0.78)


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


def closeup_fill_light_energy(name: str) -> float:
    energy = env_float("RHG_CLOSEUP_LIGHT_ENERGY", 120.0)
    if "bathroom_closeup" in name:
        energy *= env_float("RHG_BATHROOM_CLOSEUP_LIGHT_FACTOR", 0.45)
    return energy


def review_fill_light_energy_v16_21p(name: str) -> float:
    if name.endswith("_human_view"):
        return env_float("RHG_HUMAN_VIEW_LIGHT_ENERGY", 260.0)
    return closeup_fill_light_energy(name)


def review_fill_light_z_v16_21p(name: str) -> float:
    if name.endswith("_human_view"):
        return env_float("RHG_HUMAN_VIEW_LIGHT_Z_M", 2.62)
    return env_float("RHG_CLOSEUP_LIGHT_Z_M", 3.1)


def review_fill_light_size_v16_21p(name: str) -> float:
    if name.endswith("_human_view"):
        return env_float("RHG_HUMAN_VIEW_LIGHT_SIZE_M", 1.8)
    return 3.2


def door_header_focus_z_v16_21p() -> float:
    return env_float("RHG_DOOR_HEADER_FOCUS_Z_M", 2.68)


def env_color(name: str, default: tuple[float, float, float]) -> tuple[float, float, float]:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        parts = [float(part.strip()) for part in raw.replace(",", " ").split() if part.strip()]
    except ValueError:
        return default
    if len(parts) < 3:
        return default
    return tuple(max(0.0, min(1.0, value)) for value in parts[:3])


def stylize_imported(item: dict[str, Any], measurement: dict[str, Any]) -> None:
    if os.environ.get("RHG_PRESERVE_ASSET_MATERIALS") == "1":
        return
    mat = role_material(str(item.get("role", "asset")), str(item.get("entity_id", "asset")))
    for object_name in measurement.get("mesh_object_names", []):
        obj = bpy.data.objects.get(object_name)
        if obj is None or obj.type != "MESH":
            continue
        obj.data.materials.clear()
        obj.data.materials.append(mat)
        try:
            for poly in obj.data.polygons:
                poly.use_smooth = True
        except Exception:
            pass


def configure_render():
    scene = bpy.context.scene
    try:
        engine_options = [item.identifier for item in scene.render.bl_rna.properties["engine"].enum_items]
    except Exception:
        engine_options = ["BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "CYCLES"]
    scene.render.engine = choose_eevee_engine(engine_options)
    scene.render.resolution_x = int(os.environ.get("RHG_RENDER_X", "1280"))
    scene.render.resolution_y = int(os.environ.get("RHG_RENDER_Y", "900"))
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "Medium High Contrast"
    except Exception:
        scene.view_settings.view_transform = "Filmic"
        scene.view_settings.look = "Medium High Contrast"
    # Review boards should preserve white-wall detail; env vars can still override.
    scene.view_settings.exposure = env_float("RHG_RENDER_EXPOSURE", -0.25)
    scene.view_settings.gamma = env_float("RHG_RENDER_GAMMA", 1.0)
    scene.render.film_transparent = False
    if scene.world:
        scene.world.color = env_color("RHG_WORLD_COLOR", (0.94, 0.945, 0.935))
    if hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = int(os.environ.get("RHG_RENDER_SAMPLES", "96"))
        for attr, value in [("use_gtao", True), ("gtao_distance", 3.0), ("gtao_factor", 1.15)]:
            if hasattr(scene.eevee, attr):
                setattr(scene.eevee, attr, value)


def interval_subtract(interval: tuple[float, float], blockers: list[tuple[float, float]]) -> list[tuple[float, float]]:
    parts = [interval]
    for b0, b1 in sorted(blockers):
        next_parts = []
        for a0, a1 in parts:
            lo = max(a0, b0)
            hi = min(a1, b1)
            if hi <= lo:
                next_parts.append((a0, a1))
            else:
                if lo - a0 > 0.03:
                    next_parts.append((a0, lo))
                if a1 - hi > 0.03:
                    next_parts.append((hi, a1))
        parts = next_parts
    return parts


def merge_intervals(intervals: list[tuple[float, float]], eps: float = 0.04) -> list[tuple[float, float]]:
    if not intervals:
        return []
    out = []
    for lo, hi in sorted((min(a, b), max(a, b)) for a, b in intervals):
        if hi - lo <= 0.03:
            continue
        if not out or lo > out[-1][1] + eps:
            out.append([lo, hi])
        else:
            out[-1][1] = max(out[-1][1], hi)
    return [(float(a), float(b)) for a, b in out]


def room_edges(room: dict[str, Any]) -> list[dict[str, Any]]:
    x0, y0, x1, y1 = [float(v) for v in room["bounds_m"]]
    return [
        {"room_id": room["room_id"], "room_type": room["room_type"], "orient": "H", "const": y0, "interval": (x0, x1), "side": "S"},
        {"room_id": room["room_id"], "room_type": room["room_type"], "orient": "H", "const": y1, "interval": (x0, x1), "side": "N"},
        {"room_id": room["room_id"], "room_type": room["room_type"], "orient": "V", "const": x0, "interval": (y0, y1), "side": "W"},
        {"room_id": room["room_id"], "room_type": room["room_type"], "orient": "V", "const": x1, "interval": (y0, y1), "side": "E"},
    ]


def overlap_interval(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float] | None:
    lo = max(min(a), min(b))
    hi = min(max(a), max(b))
    if hi - lo <= 0.03:
        return None
    return lo, hi


def wall_endpoint_extensions(orient, const, lo, hi, openings):
    ends = [value for opening in openings if opening['orient'] == orient and abs(opening['const']-const) < .001
            for value in (opening['lo'],opening['hi'])]
    return {'extend_lo':not any(abs(lo-value) < .001 for value in ends),
            'extend_hi':not any(abs(hi-value) < .001 for value in ends)}


def add_wall_cube(name: str, orient: str, const: float, lo: float, hi: float, thickness: float, height: float, mat, *, extend_lo=True, extend_hi=True) -> None:
    if hi - lo <= 0 or (hi - lo <= 0.16 and extend_lo and extend_hi):
        return
    original_lo,original_hi = lo,hi
    lo -= thickness/2 if extend_lo else 0
    hi += thickness/2 if extend_hi else 0
    length = hi - lo
    cap_lo = lo-.05 if extend_lo else original_lo
    cap_hi = hi+.05 if extend_hi else original_hi
    trim_lo = lo-.02 if extend_lo else original_lo
    trim_hi = hi+.02 if extend_hi else original_hi
    if orient == "H":
        center = ((lo + hi) / 2.0, const, height / 2.0)
        dims = (length, thickness, height)
        cap_center = ((cap_lo + cap_hi) / 2.0, const, height + 0.045)
        cap_dims = (cap_hi-cap_lo, thickness + 0.10, 0.09)
        low_center = ((trim_lo + trim_hi) / 2.0, const, 0.105)
        low_dims = (trim_hi-trim_lo, thickness + 0.075, 0.12)
    else:
        center = (const, (lo + hi) / 2.0, height / 2.0)
        dims = (thickness, length, height)
        cap_center = (const, (cap_lo + cap_hi) / 2.0, height + 0.045)
        cap_dims = (thickness + 0.10, cap_hi-cap_lo, 0.09)
        low_center = (const, (trim_lo + trim_hi) / 2.0, 0.105)
        low_dims = (thickness + 0.075, trim_hi-trim_lo, 0.12)
    wall = add_cube_col(name, center, dims, v8_mat("wall"), "02_Walls_Lower")
    wall["wall_orient"] = orient
    if decorative_wall_trim_enabled_v16_21p():
        add_cube_col(name + "__cap", cap_center, cap_dims, v8_mat("wall_cap"), "03_Walls_Upper")
        add_cube_col(name + "__baseboard", low_center, low_dims, v8_mat("baseboard"), "04_Wall_Details")


def add_door_frame(name: str, orient: str, const: float, lo: float, hi: float, thickness: float, height: float) -> None:
    # V14.6: door frames are intentionally disabled. The previous jamb/header
    # cubes wrapped the wall thickness and visually intersected wall segments at
    # every doorway. Door semantics are now represented by a clean wall opening,
    # a low threshold, and an open wooden door leaf from the portal contract.
    return None


def add_door_threshold(name: str, orient: str, const: float, lo: float, hi: float, thickness: float, mat) -> None:
    if orient == "H":
        add_cube_col(name, ((lo + hi) / 2.0, const, 0.018), (hi - lo, thickness * 1.65, 0.036), v8_mat("threshold"), "05_Doors")
    else:
        add_cube_col(name, (const, (lo + hi) / 2.0, 0.018), (thickness * 1.65, hi - lo, 0.036), v8_mat("threshold"), "05_Doors")


def add_window_glazing(window: dict[str, Any], orient: str, const: float, lo: float, hi: float, thickness: float) -> None:
    width = hi - lo
    if width <= 0.50:
        return
    sill = float(window.get("sill_height_m", WINDOW_SILL_HEIGHT_M_V16_21P))
    head = float(window.get("head_height_m", WINDOW_HEAD_HEIGHT_M_V16_21P))
    glass_h = max(0.45, head - sill)
    zc = sill + glass_h / 2.0
    wid = str(window.get("window_id", "window"))
    glazing = window.get("glazing") or {}      # window_rules.glazing(): leaves, transom, glass finish
    glass_mat = v8_mat("window_glass_frosted" if glazing.get("glass_finish") == "frosted" else "window_glass")
    leaves = int(glazing.get("leaves") or 1)
    mullion = float(glazing.get("mullion_m") or 0.06)
    transom = float(glazing.get("transom_height_m") or 0.0)
    for index in range(1, leaves):
        pos = lo + (hi - lo) * index / leaves
        if orient == "H":
            add_cube_col(f"frame__{wid}__mullion{index}", (pos, const, zc), (mullion, thickness * 0.30, glass_h), v8_mat("window_frame"), "06_Windows")
        else:
            add_cube_col(f"frame__{wid}__mullion{index}", (const, pos, zc), (thickness * 0.30, mullion, glass_h), v8_mat("window_frame"), "06_Windows")
    if transom > 0.0:
        bar_z = head - transom
        if orient == "H":
            add_cube_col(f"frame__{wid}__transom", ((lo + hi) / 2.0, const, bar_z), (width, thickness * 0.30, mullion), v8_mat("window_frame"), "06_Windows")
        else:
            add_cube_col(f"frame__{wid}__transom", (const, (lo + hi) / 2.0, bar_z), (thickness * 0.30, width, mullion), v8_mat("window_frame"), "06_Windows")
    if orient == "H":
        center = ((lo + hi) / 2.0, const, zc)
        glass_dims = (width, thickness * 0.18, glass_h)
        rail_dims = (width + 0.09, thickness * 0.36, 0.055)
        jamb_dims = (0.055, thickness * 0.38, glass_h + 0.08)
        add_cube_col(f"glass__{wid}", center, glass_dims, glass_mat, "06_Windows")
        add_cube_col(f"frame__{wid}__bottom", ((lo + hi) / 2.0, const, sill), rail_dims, v8_mat("window_frame"), "06_Windows")
        add_cube_col(f"frame__{wid}__top", ((lo + hi) / 2.0, const, head), rail_dims, v8_mat("window_frame"), "06_Windows")
        add_cube_col(f"frame__{wid}__left", (lo, const, zc), jamb_dims, v8_mat("window_frame"), "06_Windows")
        add_cube_col(f"frame__{wid}__right", (hi, const, zc), jamb_dims, v8_mat("window_frame"), "06_Windows")
    else:
        center = (const, (lo + hi) / 2.0, zc)
        glass_dims = (thickness * 0.18, width, glass_h)
        rail_dims = (thickness * 0.36, width + 0.09, 0.055)
        jamb_dims = (thickness * 0.38, 0.055, glass_h + 0.08)
        add_cube_col(f"glass__{wid}", center, glass_dims, glass_mat, "06_Windows")
        add_cube_col(f"frame__{wid}__bottom", (const, (lo + hi) / 2.0, sill), rail_dims, v8_mat("window_frame"), "06_Windows")
        add_cube_col(f"frame__{wid}__top", (const, (lo + hi) / 2.0, head), rail_dims, v8_mat("window_frame"), "06_Windows")
        add_cube_col(f"frame__{wid}__left", (const, lo, zc), jamb_dims, v8_mat("window_frame"), "06_Windows")
        add_cube_col(f"frame__{wid}__right", (const, hi, zc), jamb_dims, v8_mat("window_frame"), "06_Windows")


def add_window_wall_infill(window: dict[str, Any], orient: str, const: float, lo: float, hi: float, thickness: float, wall_height: float) -> dict[str, int]:
    """Add lower sill wall and upper lintel wall inside an XY window opening.

    The wall compiler subtracts the window interval in plan view.  Without these
    vertical bands the cutaway model has a floor-to-top hole below the glass.
    """
    width = hi - lo
    if width <= 0.50:
        return {"sill_wall_count": 0, "lintel_wall_count": 0}
    sill = max(0.12, min(float(window.get("sill_height_m", WINDOW_SILL_HEIGHT_M_V16_21P)), wall_height - 0.18))
    head = max(sill + 0.45, min(float(window.get("head_height_m", WINDOW_HEAD_HEIGHT_M_V16_21P)), wall_height - 0.04))
    wid = str(window.get("window_id", "window"))
    counts = {"sill_wall_count": 0, "lintel_wall_count": 0}

    def band(name: str, z0: float, z1: float, mat_name: str = "wall"):
        if z1 - z0 <= 0.055:
            return None
        zc = (z0 + z1) / 2.0
        dz = z1 - z0
        # Adjacent wall segments already stop at the protected window jambs.
        # Extending these bands by wall thickness duplicates their coplanar
        # room-facing surfaces and produces black strips in saved renders.
        if orient == "H":
            center = ((lo + hi) / 2.0, const, zc)
            dims = (width, thickness, dz)
        else:
            center = (const, (lo + hi) / 2.0, zc)
            dims = (thickness, width, dz)
        return add_cube_col(name, center, dims, v8_mat(mat_name), "02_Walls_Lower")

    lower = band(f"wall__window_sill_infill__{wid}", 0.0, sill)
    if lower:
        lower["window_infill_kind"] = "sill_wall_under_window"
        counts["sill_wall_count"] += 1
        if decorative_wall_trim_enabled_v16_21p():
            if orient == "H":
                add_cube_col(f"baseboard__window_sill_infill__{wid}", ((lo + hi) / 2.0, const, 0.105), (width + thickness + 0.04, thickness + 0.075, 0.12), v8_mat("baseboard"), "04_Wall_Details")
            else:
                add_cube_col(f"baseboard__window_sill_infill__{wid}", (const, (lo + hi) / 2.0, 0.105), (thickness + 0.075, width + thickness + 0.04, 0.12), v8_mat("baseboard"), "04_Wall_Details")
    upper = band(f"wall__window_lintel_infill__{wid}", head, wall_height)
    if upper:
        upper["window_infill_kind"] = "lintel_wall_above_window"
        counts["lintel_wall_count"] += 1
    return counts


def opening_height_for_portal_v16_21p(record: dict[str, Any] | None, wall_height: float) -> float:
    raw = DOOR_OPENING_HEIGHT_M
    if isinstance(record, dict):
        raw = float(record.get("opening_height_m") or record.get("door_height_m") or record.get("head_height_m") or raw)
    return max(0.8, min(float(raw), wall_height - 0.05))


def add_door_lintel_wall_v16_21p(
    name: str,
    orient: str,
    const: float,
    lo: float,
    hi: float,
    thickness: float,
    wall_height: float,
    opening_height: float,
    *,
    collection_name: str = "02_Walls_Lower",
) -> bool:
    """Restore wall mass above a 2.4m door/open-passage cut."""
    width = float(hi) - float(lo)
    z0 = float(opening_height)
    z1 = float(wall_height)
    if width <= 0.05 or z1 - z0 <= 0.055:
        return False
    zc = (z0 + z1) / 2.0
    dz = z1 - z0
    if orient == "H":
        center = ((lo + hi) / 2.0, const, zc)
        dims = (width + thickness, thickness, dz)
    else:
        center = (const, (lo + hi) / 2.0, zc)
        dims = (thickness, width + thickness, dz)
    obj = add_cube_col(name, center, dims, v8_mat("wall"), collection_name)
    obj["portal_lintel_kind"] = "wall_above_door_or_open_passage"
    obj["opening_height_m"] = round(float(opening_height), 3)
    add_door_header_soffit_shadow_v16_21p(
        name + "__structural_soffit_shadow",
        orient,
        const,
        lo,
        hi,
        thickness,
        opening_height,
        collection_name=collection_name,
    )
    return True


def add_door_header_soffit_shadow_v16_21p(
    name: str,
    orient: str,
    const: float,
    lo: float,
    hi: float,
    thickness: float,
    opening_height: float,
    *,
    collection_name: str = "02_Walls_Lower",
) -> None:
    width = float(hi) - float(lo)
    if width <= 0.05:
        return
    zc = max(0.02, float(opening_height) - 0.018)
    if orient == "H":
        center = ((lo + hi) / 2.0, const, zc)
        dims = (width + thickness * 0.85, thickness * 1.18, 0.036)
    else:
        center = (const, (lo + hi) / 2.0, zc)
        dims = (thickness * 1.18, width + thickness * 0.85, 0.036)
    obj = add_cube_col(name, center, dims, v8_mat("door_header_soffit"), collection_name)
    obj["portal_header_soffit_kind"] = "structural_shadow_at_2p4m_opening_head_v16_21p"
    obj["opening_height_m"] = round(float(opening_height), 3)


def add_topology_walls(plan: dict[str, Any]) -> dict[str, Any]:
    wall_mat = material("plaster_wall_20cm_v8", (0.92, 0.91, 0.86, 1.0), 0.82)
    threshold_mat = material("wood_door_threshold_v8", (0.60, 0.42, 0.24, 1.0), 0.75)
    thickness = float(plan.get("wall_thickness_m", 0.2))
    height = float(plan.get("wall_height_m", 1.35))
    all_edges = []
    edge_by_room: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for room in plan.get("rooms", []):
        for e in room_edges(room):
            all_edges.append(e)
            edge_by_room[e["room_id"]].append(e)

    consumed: dict[tuple[str, str, float], list[tuple[float, float]]] = defaultdict(list)
    interior_segments: list[dict[str, Any]] = []
    door_thresholds: list[dict[str, Any]] = []
    open_passages: list[dict[str, Any]] = []
    window_openings: list[dict[str, Any]] = []
    door_by_id = {
        str(door.get("door_id")): door
        for door in plan.get("doors", [])
        if door.get("door_id") is not None
    }

    for adj in plan.get("topology_adjacencies", []):
        orient = adj["wall_orientation"]
        line = float(adj["wall_line_m"])
        lo, hi = [float(v) for v in adj["overlap_interval_m"]]
        for rid in adj.get("room_ids", []):
            best = None
            best_dist = 999.0
            for edge in edge_by_room.get(rid, []):
                if edge["orient"] != orient:
                    continue
                ov = overlap_interval(edge["interval"], (lo, hi))
                if not ov:
                    continue
                dist = abs(float(edge["const"]) - line)
                if dist < best_dist:
                    best = edge
                    best_dist = dist
            if best is not None:
                consumed[(rid, orient, round(float(best["const"]), 4))].append((lo, hi))
        gaps = []
        if adj.get("open_connection"):
            p0, p1 = [float(v) for v in (adj.get("open_interval_m") or adj.get("overlap_interval_m"))]
            gaps.append((p0, p1))
            room_values = {str(v) for v in adj.get("room_ids", [])} | {str(v) for v in adj.get("room_types", [])}
            open_passages.append({
                "orient": orient,
                "const": line,
                "lo": p0,
                "hi": p1,
                "portal_id": "open__" + "__".join(str(v) for v in adj.get("room_ids", [])),
                "height": opening_height_for_portal_v16_21p(adj, height),
                "room_ids": [str(v) for v in adj.get("room_ids", [])],
                "room_types": [str(v) for v in adj.get("room_types", [])],
                "balcony_connection": "balcony" in room_values,
                "connection_kind": adj.get("connection_kind", "open_public_connection"),
                "balcony_side_clearance_m": adj.get("balcony_side_clearance_m"),
            })
        elif adj.get("door_interval_m"):
            d0, d1 = [float(v) for v in adj["door_interval_m"]]
            gaps.append((d0, d1))
            door_record = door_by_id.get(str(adj.get("door_id", "")), adj)
            door_thresholds.append({
                "orient": orient,
                "const": line,
                "lo": d0,
                "hi": d1,
                "door_id": adj.get("door_id", "door"),
                "height": opening_height_for_portal_v16_21p(door_record, height),
            })
        for idx, (seg0, seg1) in enumerate(interval_subtract((lo, hi), gaps)):
            interior_segments.append({"orient": orient, "const": line, "lo": seg0, "hi": seg1, "kind": "interior", "name": f"wall__interior__{adj['room_ids'][0]}__{adj['room_ids'][1]}__{idx}"})

    # Exterior entry doors are represented as doors with a single room_id and
    # exterior=True. Consume the corresponding exterior wall interval so the
    # doorway is visible and auditable, then add a threshold and open door leaf.
    # Door frames stay disabled in V14.6 because they intersected wall meshes.
    for door in plan.get("doors", []):
        if not (door.get("exterior") or len(door.get("room_ids", [])) == 1):
            continue
        room_ids = list(door.get("room_ids", []))
        if not room_ids:
            continue
        rid = room_ids[0]
        orient = str(door.get("wall_orientation"))
        line = float(door.get("wall_line_m", 0.0))
        d0, d1 = [float(v) for v in door.get("door_interval_m", [0.0, 0.0])]
        best = None
        best_dist = 999.0
        for edge in edge_by_room.get(rid, []):
            if edge["orient"] != orient:
                continue
            if not overlap_interval(edge["interval"], (d0, d1)):
                continue
            dist = abs(float(edge["const"]) - line)
            if dist < best_dist:
                best = edge
                best_dist = dist
        if best is not None and d1 - d0 >= 0.68:
            consumed[(rid, orient, round(float(best["const"]), 4))].append((d0, d1))
            door_thresholds.append({
                "orient": orient,
                "const": float(best["const"]),
                "lo": d0,
                "hi": d1,
                "door_id": door.get("door_id", "entry_door"),
                "height": opening_height_for_portal_v16_21p(door, height),
            })

    for window in plan.get("windows", []):
        rid = str(window.get("room_id", ""))
        orient = str(window.get("wall_orientation"))
        line = float(window.get("wall_line_m", 0.0))
        w0, w1 = [float(v) for v in window.get("window_interval_m", [0.0, 0.0])]
        best = None
        best_dist = 999.0
        for edge in edge_by_room.get(rid, []):
            if edge["orient"] != orient:
                continue
            if not overlap_interval(edge["interval"], (w0, w1)):
                continue
            dist = abs(float(edge["const"]) - line)
            if dist < best_dist:
                best = edge
                best_dist = dist
        if best is not None and w1 - w0 >= 0.60:
            consumed[(rid, orient, round(float(best["const"]), 4))].append((w0, w1))
            window_openings.append({"window": window, "orient": orient, "const": float(best["const"]), "lo": w0, "hi": w1})

    exterior_groups: dict[tuple[str, float], list[tuple[float, float]]] = defaultdict(list)
    for edge in all_edges:
        key = (edge["room_id"], edge["orient"], round(float(edge["const"]), 4))
        blockers = merge_intervals(consumed.get(key, []))
        for seg0, seg1 in interval_subtract(edge["interval"], blockers):
            exterior_groups[(edge["orient"], round(float(edge["const"]), 4))].append((seg0, seg1))

    exterior_count = 0
    protected_openings = door_thresholds+open_passages+window_openings
    for (orient, const), intervals in sorted(exterior_groups.items()):
        for idx, (lo, hi) in enumerate(merge_intervals(intervals)):
            add_wall_cube(f"wall__exterior__{orient}_{const:.2f}_{lo:.2f}_{hi:.2f}_{idx}", orient, const, lo, hi, thickness, height, wall_mat,
                          **wall_endpoint_extensions(orient,const,lo,hi,protected_openings))
            exterior_count += 1

    interior_count = 0
    for seg in interior_segments:
        add_wall_cube(seg["name"], seg["orient"], seg["const"], seg["lo"], seg["hi"], thickness, height, wall_mat,
                      **wall_endpoint_extensions(seg['orient'],seg['const'],seg['lo'],seg['hi'],protected_openings))
        interior_count += 1
    for d in door_thresholds:
        add_door_threshold(f"threshold__{d['door_id']}", d["orient"], d["const"], d["lo"], d["hi"], thickness, threshold_mat)
        d["lintel_wall_added"] = add_door_lintel_wall_v16_21p(
            f"wall__door_lintel__{d['door_id']}",
            d["orient"],
            d["const"],
            d["lo"],
            d["hi"],
            thickness,
            height,
            float(d.get("height", DOOR_OPENING_HEIGHT_M)),
        )
        # No add_door_frame() call in V14.6. Door leaves are added later from
        # metric portals, while the wall opening itself remains unobstructed.
    for passage in open_passages:
        passage["lintel_wall_added"] = add_door_lintel_wall_v16_21p(
            f"wall__open_passage_lintel__{passage['portal_id']}",
            passage["orient"],
            passage["const"],
            passage["lo"],
            passage["hi"],
            thickness,
            height,
            float(passage.get("height", DOOR_OPENING_HEIGHT_M)),
        )
    for win in window_openings:
        infill_counts = add_window_wall_infill(win["window"], win["orient"], win["const"], win["lo"], win["hi"], thickness, height)
        win.update(infill_counts)
        add_window_glazing(win["window"], win["orient"], win["const"], win["lo"], win["hi"], thickness)
    sill_wall_count = sum(int(w.get("sill_wall_count", 0)) for w in window_openings)
    lintel_wall_count = sum(int(w.get("lintel_wall_count", 0)) for w in window_openings)
    door_opening_widths = [round(float(d["hi"]) - float(d["lo"]), 3) for d in door_thresholds]
    open_connection_widths = [round(float(p["hi"]) - float(p["lo"]), 3) for p in open_passages]
    ordinary_open_connection_widths = [round(float(p["hi"]) - float(p["lo"]), 3) for p in open_passages if not p.get("balcony_connection")]
    balcony_open_connection_widths = [round(float(p["hi"]) - float(p["lo"]), 3) for p in open_passages if p.get("balcony_connection")]
    width_tol = 0.025
    door_width_out_of_contract_count = sum(1 for width in door_opening_widths if abs(width - DOOR_OPENING_WIDTH_M) > width_tol)
    open_connection_width_out_of_contract_count = sum(1 for width in ordinary_open_connection_widths if abs(width - DOOR_OPENING_WIDTH_M) > width_tol)
    wall_trim_enabled = decorative_wall_trim_enabled_v16_21p()
    from shell_opening_geometry import audit_blender_openings
    openings=[dict(door,kind='door') for door in door_thresholds]+[dict(passage,kind='open_passage') for passage in open_passages]
    from real_assets.doorway_projection import restore_doorway_projections
    doorway_projection = restore_doorway_projections(bpy, plan)
    measured_openings=audit_blender_openings(bpy,openings,thickness,repair=True)
    measured_doors=[item for item in measured_openings if item['kind'] == 'door']
    measured_passages=[item for item in measured_openings if item['kind'] == 'open_passage']

    return {
        "method": "topology_merged_walls_v8_layered_architecture",
        "doorway_projection": doorway_projection,
        "wall_material_policy": "clean_white_walls_no_black_wall_materials_v14_6",
        "wall_material_rgba": [0.965, 0.958, 0.935, 1.0],
        "wall_trim_enabled": decorative_wall_trim_enabled_v16_21p(),
        "decorative_wall_trim_policy": "disabled_by_default_no_wall_cap_no_baseboard_v16_21p",
        "wall_cap_material_rgba": [0.985, 0.978, 0.955, 1.0] if wall_trim_enabled else None,
        "baseboard_material_rgba": [0.94, 0.935, 0.91, 1.0] if wall_trim_enabled else None,
        "black_wall_material_count": 0,
        "exterior_wall_segment_count": exterior_count,
        "interior_wall_segment_count": interior_count,
        "door_threshold_count": len(door_thresholds),
        "door_opening_width_m": round(float(DOOR_OPENING_WIDTH_M), 3),
        "door_opening_widths_m": door_opening_widths,
        "door_opening_geometry": measured_doors,
        "door_opening_geometry_passed": all(item['passed'] for item in measured_doors),
        "open_passage_geometry": measured_passages,
        "opening_geometry_passed": all(item['passed'] for item in measured_openings),
        "door_width_out_of_contract_count": door_width_out_of_contract_count,
        "door_opening_height_m": round(float(DOOR_OPENING_HEIGHT_M), 3),
        "door_lintel_wall_count": sum(1 for d in door_thresholds if d.get("lintel_wall_added")),
        "door_frame_count": 0,
        "door_frames_enabled": False,
        "door_opening_representation": "threshold_plus_open_leaf_no_frame_with_lintel_wall_above_2p4m_v16_21p",
        "window_opening_count": len(window_openings),
        "window_sill_wall_count": sill_wall_count,
        "window_lintel_wall_count": lintel_wall_count,
        "window_opening_representation": "xy_gap_with_sill_wall_lintel_wall_glass_frame_v16_1g",
        "inferred_adjacency_count": len(plan.get("topology_adjacencies", [])),
        "door_count": len(plan.get("doors", [])),
        "window_count": len(plan.get("windows", [])),
        "open_connection_count": sum(1 for a in plan.get("topology_adjacencies", []) if a.get("open_connection")),
        "open_connection_opening_height_m": round(float(DOOR_OPENING_HEIGHT_M), 3),
        "open_connection_opening_widths_m": open_connection_widths,
        "ordinary_open_connection_opening_widths_m": ordinary_open_connection_widths,
        "balcony_open_connection_opening_widths_m": balcony_open_connection_widths,
        "balcony_open_connection_side_clearance_m": sorted({round(float(p.get("balcony_side_clearance_m", 0.0)), 3) for p in open_passages if p.get("balcony_connection") and p.get("balcony_side_clearance_m")}),
        "open_connection_width_out_of_contract_count": open_connection_width_out_of_contract_count,
        "open_connection_lintel_wall_count": sum(1 for passage in open_passages if passage.get("lintel_wall_added")),
    }



def add_base_outline_v8(plan: dict[str, Any]):
    points = []
    for room in plan["rooms"]:
        x0, y0, x1, y1 = [float(v) for v in room["bounds_m"]]
        points.extend([(x0, y0), (x1, y1)])
    min_x = min(x for x, _ in points)
    min_y = min(y for _, y in points)
    max_x = max(x for x, _ in points)
    max_y = max(y for _, y in points)
    cx, cy = (min_x + max_x) / 2.0, (min_y + max_y) / 2.0
    w, d = max_x - min_x, max_y - min_y
    return min_x, min_y, max_x, max_y


def add_full_house_top_plate_v16_21p(plan: dict[str, Any], bounds: tuple[float, float, float, float]) -> dict[str, Any]:
    contract = plan.get("ceiling_contract_v16_21p") or {}
    if not contract.get("enabled", False):
        return {"enabled": False, "object_count": 0}
    thickness = max(0.02, float(contract.get("thickness_m", 0.12)))
    underside = float(contract.get("underside_z_m", plan.get("wall_height_m", 3.0)))
    margin = float(plan.get("wall_thickness_m", 0.20)) / 2.0
    render_visible = bool(contract.get("render_visible_default", False))
    collision_enabled = bool(contract.get("collision_enabled_default", False))
    rooms = [room for room in plan.get("rooms", []) if isinstance(room.get("bounds_m"), list) and len(room.get("bounds_m")) >= 4]
    slab_bounds: list[tuple[str, float, float, float, float]] = []
    if rooms:
        for room in rooms:
            x0, y0, x1, y1 = [float(v) for v in room["bounds_m"]]
            slab_bounds.append((str(room.get("room_id", len(slab_bounds))), x0 - margin, y0 - margin, x1 + margin, y1 + margin))
    else:
        min_x, min_y, max_x, max_y = [float(v) for v in bounds]
        slab_bounds.append(("fallback_outline", min_x - margin, min_y - margin, max_x + margin, max_y + margin))
    object_names: list[str] = []
    for index, (room_id, min_x, min_y, max_x, max_y) in enumerate(slab_bounds):
        center = ((min_x + max_x) / 2.0, (min_y + max_y) / 2.0, underside + thickness / 2.0)
        dims = (max(0.01, max_x - min_x), max(0.01, max_y - min_y), thickness)
        obj = add_cube_col(
            f"ceiling__full_house_top_plate_v16_21p__room_{room_id}",
            center,
            dims,
            v8_mat("top_plate"),
            "07_Ceiling_TopPlate",
            {
                "geometry_role": "full_house_top_plate",
                "top_plate_room_id": room_id,
                "top_plate_index": index,
                "underside_z_m": round(underside, 3),
                "thickness_m": round(thickness, 3),
                "visual_present": bool(contract.get("visual_present", True)),
                "viewport_visible_default": bool(contract.get("viewport_visible_default", True)),
                "render_visible_default": render_visible,
                "collision_enabled_default": collision_enabled,
                "render_visible": render_visible,
                "collision_enabled": collision_enabled,
            },
        )
        obj.hide_viewport = not bool(contract.get("viewport_visible_default", True))
        obj.hide_render = not render_visible
        object_names.append(obj.name)
    return {
        "enabled": True,
        "object_count": len(object_names),
        "object_name": object_names[0] if object_names else None,
        "object_names": object_names,
        "collection": "07_Ceiling_TopPlate",
        "underside_z_m": round(underside, 3),
        "thickness_m": round(thickness, 3),
        "render_visible": render_visible,
        "collision_enabled": collision_enabled,
        "footprint_policy": "room_union_slabs_follow_floor_plan_outline_v16_21p",
    }


def room_floor_material(room_type: str):
    if room_type in {"kitchen", "bathroom", "balcony"}:
        return v8_mat("tile_floor")
    return v8_mat("wood_floor")


def add_collision_proxies(manifest: dict[str, Any], measurements: list[dict[str, Any]]):
    # Hidden render proxies mirror Astra's 99_Collision_Proxies layer and give Isaac/QA a clean simple body layer.
    by_id = {m.get("entity_id"): m for m in measurements}
    for ent in manifest.get("entities", []):
        eid = ent.get("entity_id")
        role = ent.get("role")
        if role in {"book", "cup", "vase", "rug"}:
            continue
        center = ent.get("center_xy_m") or [0, 0]
        dims = ent.get("dimensions_m") or [0.4, 0.4, 0.4]
        try:
            dx, dy, dz = float(dims[0]), float(dims[1]), float(dims[2])
            obj = add_cube_col(f"COL_{eid}", (float(center[0]), float(center[1]), max(0.05, dz / 2.0)), (max(0.05, dx), max(0.05, dy), max(0.05, dz)), v8_mat("proxy"), "99_Collision_Proxies")
            obj.hide_render = True
            obj.display_type = "WIRE"
            obj["entity_id"] = eid
            obj["role"] = role or ""
            obj["room_id"] = ent.get("room_id", "")
        except Exception:
            continue


def move_imported_to_room_collection(item: dict[str, Any], measurement: dict[str, Any]):
    col_name = ROOM_COLLECTION.get(str(item.get("room_id", "")), "10_Living_Dining")
    for object_name in measurement.get("mesh_object_names", []):
        obj = bpy.data.objects.get(object_name)
        if obj is not None:
            put_in_collection(obj, col_name)


def certificate_scale_ratios_v16_59(item: dict[str, Any], measurement: dict[str, Any]) -> tuple[float, float, float] | None:
    if os.environ.get("RHG_REAL_ASSET_CERTIFICATE_SCALE", "1") != "1":
        return None
    desired = item.get("dimensions_m")
    canonical = measurement.get("canonical_dimensions_m")
    if not desired or not canonical or len(desired) < 3 or len(canonical) < 3:
        return None
    ratios: list[float] = []
    for target_value, source_value in zip(desired[:3], canonical[:3]):
        target = float(target_value)
        source = float(source_value)
        if target <= 1e-5 or source <= 1e-5:
            return None
        ratio = target / source
        if ratio < 0.08 or ratio > 8.0:
            return None
        ratios.append(ratio)
    if max(abs(ratio - 1.0) for ratio in ratios) < 0.015:
        return None
    return (ratios[0], ratios[1], ratios[2])


def apply_certificate_dimensions_scale_v16_59(item: dict[str, Any], measurement: dict[str, Any]) -> dict[str, Any]:
    ratios = certificate_scale_ratios_v16_59(item, measurement)
    if ratios is None:
        return measurement
    center = item.get("center_xy_m") or measurement.get("expected_center_xy_m") or measurement.get("center_xy_m")
    if not center or len(center) < 2:
        return measurement
    target = Vector((float(center[0]), float(center[1]), float(item.get("base_z_m", measurement.get("base_z_m", 0.0)))))
    yaw = math.radians(float(item.get("yaw_deg", measurement.get("applied_yaw_deg", 0.0))))
    rotation = Matrix.Rotation(yaw, 4, "Z")
    inverse_rotation = rotation.inverted()
    scale_vector = Vector(ratios)
    updated_vertices: list[tuple[float, float, float]] = []
    for object_name in measurement.get("mesh_object_names", []):
        obj = bpy.data.objects.get(object_name)
        if obj is None or getattr(obj, "type", "") != "MESH":
            continue
        world_to_object = obj.matrix_world.inverted()
        for vertex in obj.data.vertices:
            world = obj.matrix_world @ vertex.co
            local = inverse_rotation @ (world - target)
            scaled_local = Vector((local.x * scale_vector.x, local.y * scale_vector.y, local.z * scale_vector.z))
            scaled_world = rotation @ scaled_local + target
            vertex.co = world_to_object @ scaled_world
            updated_vertices.append((float(scaled_world.x), float(scaled_world.y), float(scaled_world.z)))
        obj.data.update()
    if len(updated_vertices) < 3:
        return measurement
    world_hull = base.comp._polygon_hull([(point[0], point[1]) for point in updated_vertices])
    world_center = base.comp._polygon_centroid(world_hull)
    obb = base.comp._minimum_rectangle(world_hull)
    updated = dict(measurement)
    updated["certificate_scale_applied_v16_59"] = True
    updated["certificate_scale_ratio_xyz_v16_59"] = [round(float(value), 6) for value in ratios]
    updated["canonical_dimensions_before_certificate_scale_m_v16_59"] = measurement.get("canonical_dimensions_m")
    updated["scaled_dimensions_target_m_v16_59"] = [round(float(value), 6) for value in (item.get("dimensions_m") or [])[:3]]
    updated["center_xy_m"] = [world_center[0], world_center[1]]
    updated["visual_footprint_polygon_xy_m"] = world_hull
    updated["obb_m"] = obb
    updated["world_min_z_m"] = min(point[2] for point in updated_vertices)
    updated["world_max_z_m"] = max(point[2] for point in updated_vertices)
    return updated


def footprint_polygon(center: list[float] | tuple[float, float], dims: list[float] | tuple[float, float, float], yaw_deg: float = 0.0):
    cx, cy = float(center[0]), float(center[1])
    dx, dy = max(0.01, float(dims[0])), max(0.01, float(dims[1]))
    ang = math.radians(float(yaw_deg))
    ca, sa = math.cos(ang), math.sin(ang)
    pts = []
    for ox, oy in [(-dx / 2.0, -dy / 2.0), (dx / 2.0, -dy / 2.0), (dx / 2.0, dy / 2.0), (-dx / 2.0, dy / 2.0)]:
        x = cx + ox * ca - oy * sa
        y = cy + ox * sa + oy * ca
        pts.append([round(x, 4), round(y, 4)])
    return pts


def procedural_measurement(item: dict[str, Any], object_names: list[str]) -> dict[str, Any]:
    center = item.get("center_xy_m") or [0.0, 0.0]
    dims = item.get("dimensions_m") or [0.4, 0.4, 0.4]
    yaw = float(item.get("yaw_deg", 0.0))
    ang = math.radians(yaw)
    front = (-math.sin(ang), math.cos(ang))
    return {
        "entity_id": item.get("entity_id"),
        "role": item.get("role"),
        "room_id": item.get("room_id"),
        "asset_id": item.get("asset_id"),
        "center_xy_m": [round(float(center[0]), 4), round(float(center[1]), 4)],
        "dimensions_m": [round(float(dims[0]), 4), round(float(dims[1]), 4), round(float(dims[2]), 4)],
        "visual_footprint_polygon_xy_m": footprint_polygon(center, dims, yaw),
        "applied_world_front_vector_xy": [round(front[0], 4), round(front[1], 4)],
        "mesh_object_names": object_names,
        "procedural_kind": item.get("procedural_kind"),
        "visual_asset_contract": item.get("visual_asset_contract"),
        "visual_requirement": item.get("visual_requirement"),
        "chair_front_local_axis": "+Y" if item.get("procedural_kind") in {"dining_chair", "desk_chair"} else None,
        "chair_back_local_axis": "-Y" if item.get("procedural_kind") in {"dining_chair", "desk_chair"} else None,
        "front_target_entity_id": item.get("front_target_entity_id"),
        "front_target_vector_xy": item.get("front_target_vector_xy"),
        "orientation_dot_to_target": item.get("orientation_dot_to_target"),
    }


def rotated_offset(ox: float, oy: float, yaw_deg: float) -> tuple[float, float]:
    a = math.radians(float(yaw_deg))
    ca, sa = math.cos(a), math.sin(a)
    return ox * ca - oy * sa, ox * sa + oy * ca


def add_scaled_cylinder_col(name: str, center, radius: float, depth: float, mat, col_name: str, *, scale_xy=(1.0, 1.0), yaw_deg: float = 0.0, custom: dict | None = None):
    bpy.ops.mesh.primitive_cylinder_add(vertices=28, radius=radius, depth=depth, location=center, rotation=(0, 0, math.radians(float(yaw_deg))))
    obj = bpy.context.object
    obj.name = name
    obj.scale.x *= float(scale_xy[0])
    obj.scale.y *= float(scale_xy[1])
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(mat)
    try:
        for poly in obj.data.polygons:
            poly.use_smooth = True
    except Exception:
        pass
    bevel = obj.modifiers.new("subtle_asset_roundover", "BEVEL")
    bevel.width = 0.004
    bevel.segments = 2
    obj.modifiers.new("weighted_normals", "WEIGHTED_NORMAL")
    put_in_collection(obj, col_name)
    if custom:
        for k, v in custom.items():
            obj[k] = v
    return obj


def add_astra_coffee_table_entity(item: dict[str, Any]) -> dict[str, Any]:
    eid = str(item.get("entity_id", "astra_coffee_table"))
    role = str(item.get("role", "coffee_table"))
    room_id = str(item.get("room_id", "living"))
    center = item.get("center_xy_m") or [0.0, 0.0]
    dims_item = item.get("dimensions_m") or [1.05, 0.62, 0.40]
    dx, dy, dz = [float(v) for v in dims_item]
    yaw = float(item.get("yaw_deg", 0.0))
    cx, cy = float(center[0]), float(center[1])
    base_z = float(item.get("base_z_m", 0.0))
    col_name = ROOM_COLLECTION.get(room_id, "10_Living_Dining")
    names: list[str] = []
    wood = make_mat_v8("astra_generated_coffee_table_warm_oak", (0.64, 0.42, 0.22, 1.0), 0.66)
    dark = make_mat_v8("astra_generated_coffee_table_dark_legs", (0.34, 0.21, 0.11, 1.0), 0.70)
    shelf_mat = make_mat_v8("astra_generated_coffee_table_lower_shelf", (0.46, 0.29, 0.14, 1.0), 0.78)
    ceramic = make_mat_v8("astra_generated_coffee_table_ceramic_tray", (0.82, 0.78, 0.68, 1.0), 0.55)
    custom = {
        "entity_id": eid,
        "role": role,
        "room_id": room_id,
        "asset_id": item.get("asset_id"),
        "asset_role": "coffee_table",
        "canonical_front_axis": "+Y",
        "tabletop_anchor_z_m": float(item.get("tabletop_anchor_z_m", 0.405)),
        "asset_generation_status": item.get("asset_generation_status", "api_503_fallback_local_script"),
    }
    top = add_cube_col(f"{eid}__astra_rounded_tabletop", (cx, cy, base_z + dz - 0.0275), (dx, dy, 0.055), wood, col_name, custom, yaw_deg=yaw)
    bevel = top.modifiers.new("rounded_coffee_table_corners", "BEVEL")
    bevel.width = 0.075
    bevel.segments = 8
    top.modifiers.new("weighted_normals", "WEIGHTED_NORMAL")
    names.append(top.name)
    shelf = add_cube_col(f"{eid}__astra_lower_shelf", (cx, cy, base_z + 0.165), (dx * 0.74, dy * 0.62, 0.035), shelf_mat, col_name, custom, yaw_deg=yaw)
    shelf_bevel = shelf.modifiers.new("soft_lower_shelf_edges", "BEVEL")
    shelf_bevel.width = 0.035
    shelf_bevel.segments = 5
    shelf.modifiers.new("weighted_normals", "WEIGHTED_NORMAL")
    names.append(shelf.name)
    for ix, ox in enumerate([-dx * 0.40, dx * 0.40]):
        for iy, oy in enumerate([-dy * 0.35, dy * 0.35]):
            rx, ry = rotated_offset(ox, oy, yaw)
            leg = add_scaled_cylinder_col(f"{eid}__astra_short_leg_{ix}_{iy}", (cx + rx, cy + ry, base_z + 0.18), 0.035, 0.34, dark, col_name, scale_xy=(0.80, 1.0), yaw_deg=yaw, custom=custom)
            names.append(leg.name)
    tox, toy = rotated_offset(dx * 0.22, dy * 0.13, yaw)
    tray = add_scaled_cylinder_col(f"{eid}__astra_oval_ceramic_tray", (cx + tox, cy + toy, base_z + 0.412), 0.105, 0.018, ceramic, col_name, scale_xy=(1.65, 0.88), yaw_deg=yaw, custom=custom)
    names.append(tray.name)
    box, boy = rotated_offset(-dx * 0.17, -dy * 0.15, yaw)
    book = add_cube_col(f"{eid}__astra_small_book_stack", (cx + box, cy + boy, base_z + 0.421), (0.22, 0.15, 0.025), ceramic, col_name, custom, yaw_deg=yaw)
    book_bevel = book.modifiers.new("book_stack_soft_edges", "BEVEL")
    book_bevel.width = 0.012
    book_bevel.segments = 2
    book.modifiers.new("weighted_normals", "WEIGHTED_NORMAL")
    names.append(book.name)
    measurement = procedural_measurement(item, names)
    measurement["procedural_kind"] = None
    measurement["asset_generation_status"] = item.get("asset_generation_status", "api_503_fallback_local_script")
    measurement["tabletop_anchor_z_m"] = float(item.get("tabletop_anchor_z_m", 0.405))
    measurement["visual_asset_contract"] = item.get("visual_asset_contract", "true_low_coffee_table_not_side_table_not_nightstand")
    return measurement


SUPPORTED_PROCEDURAL_KINDS_V16_13B = {
    "kitchen_counter",
    "kitchen_upper_cabinet",
    "kitchen_sink",
    "cooktop",
    "range_hood",
    "rug",
    "sofa",
    "armchair",
    "television",
    "book_stack",
    "media_console",
    "coffee_table",
    "dining_table",
    "bedroom_desk",
    "vanity_table",
    "desk_chair",
    "master_bed",
    "master_bed_compact",
    "guest_bed",
    "guest_bed_compact",
    "wardrobe",
    "wardrobe_compact",
    "nightstand",
    "bedside_lamp",
    "dining_chair",
    "potted_plant_visible",
    "bookcase",
    "refrigerator",
    "toilet",
    "bath_sink",
    "shower_stall",
    "bathtub",
    "mirror",
    "dining_plate",
    "small_plate",
    "small_bowl",
    "table_cup",
}


def render_procedural_kind_v16_13b(item: dict[str, Any]) -> str:
    for key in (item.get("replaces_procedural_kind"), item.get("procedural_kind")):
        kind = str(key or "")
        if kind in SUPPORTED_PROCEDURAL_KINDS_V16_13B:
            return kind
    role = str(item.get("role") or "asset")
    room_id = str(item.get("room_id") or "")
    slot_id = str(item.get("layout_slot_id") or "")
    if role == "bed":
        return "master_bed" if room_id == "master" else "guest_bed"
    if role == "wardrobe":
        return "wardrobe"
    if role == "desk":
        return "bedroom_desk"
    if role == "dining_chair":
        return "dining_chair"
    if role == "dining_table":
        return "dining_table"
    if role == "coffee_table":
        return "coffee_table"
    if role == "sofa":
        return "sofa"
    if role == "armchair":
        return "armchair"
    if role == "television":
        return "television"
    if role == "rug":
        return "rug"
    if role == "plant":
        return "potted_plant_visible"
    if role == "book":
        return "book_stack"
    if role == "cup":
        return "table_cup"
    if role == "vase":
        return "small_bowl"
    if role == "refrigerator":
        return "refrigerator"
    if role == "toilet":
        return "toilet"
    if role == "bathtub":
        return "bathtub"
    if role == "shower":
        return "shower_stall"
    if role == "mirror":
        return "mirror"
    if role == "range_hood":
        return "range_hood"
    if role == "oven":
        return "cooktop"
    if role == "sink":
        return "bath_sink" if room_id == "bath" else "kitchen_sink"
    if role == "cabinet":
        if room_id == "kitchen" or "kitchen_counter" in slot_id:
            return "kitchen_counter"
        if "media" in slot_id:
            return "media_console"
        return "bookcase"
    if role == "side_table":
        return "nightstand"
    if role == "lamp":
        return "bedside_lamp"
    return role


def fallback_item_for_import_failure_v16_13b(item: dict[str, Any], exc: Exception) -> dict[str, Any]:
    fallback = dict(item)
    fallback["procedural_kind"] = render_procedural_kind_v16_13b(item)
    fallback["render_fallback_reason"] = "import_failure"
    fallback["render_fallback_error"] = f"{type(exc).__name__}: {exc}"
    fallback["render_fallback_original_asset_id"] = item.get("asset_id")
    fallback["render_fallback_original_runtime_path"] = item.get("runtime_path")
    fallback["asset_id"] = f"{item.get('asset_id', 'unknown')}::render_fallback"
    return fallback


def add_procedural_entity(item: dict[str, Any]) -> dict[str, Any]:
    original_kind = str(item.get("procedural_kind", ""))
    kind = render_procedural_kind_v16_13b(item)
    if kind != original_kind:
        item = dict(item)
        item["procedural_kind"] = kind
        item["render_procedural_kind_normalized_from"] = original_kind
    role = str(item.get("role", "asset"))
    eid = str(item.get("entity_id", kind or role))
    center = item.get("center_xy_m") or [0.0, 0.0]
    dims = item.get("dimensions_m") or [0.4, 0.4, 0.4]
    cx, cy = float(center[0]), float(center[1])
    dx, dy, dz = float(dims[0]), float(dims[1]), float(dims[2])
    yaw = float(item.get("yaw_deg", 0.0))
    ang = math.radians(yaw)
    ca, sa = math.cos(ang), math.sin(ang)
    col_name = ROOM_COLLECTION.get(str(item.get("room_id", "")), "13_Kitchen")
    names: list[str] = []

    def loc(ox: float, oy: float, z: float):
        return (cx + ox * ca - oy * sa, cy + ox * sa + oy * ca, z)

    def part(name: str, ox: float, oy: float, z: float, pdims, mat, custom: dict | None = None):
        obj = add_cube_col(f"{eid}__{name}", loc(ox, oy, z), pdims, mat, col_name, custom, yaw)
        names.append(obj.name)
        return obj

    def cylinder_part(name: str, ox: float, oy: float, z: float, radius: float, depth: float, mat, custom: dict | None = None):
        obj = add_cylinder_col(f"{eid}__{name}", loc(ox, oy, z), radius, depth, mat, col_name, custom)
        names.append(obj.name)
        return obj

    def sphere_part(name: str, ox: float, oy: float, z: float, scale_xyz, mat, custom: dict | None = None):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, radius=1.0, location=loc(ox, oy, z))
        obj = bpy.context.object
        obj.name = f"{eid}__{name}"
        obj.scale = (float(scale_xyz[0]), float(scale_xyz[1]), float(scale_xyz[2]))
        obj.rotation_euler[2] = math.radians(yaw)
        obj.data.materials.append(mat)
        put_in_collection(obj, col_name)
        if custom:
            for k, v in custom.items():
                obj[k] = v
        names.append(obj.name)
        return obj

    if kind == "kitchen_counter":
        part("lower_cabinets", 0, 0, 0.42, (dx, dy, 0.84), v8_mat("kitchen_cabinet"), {"entity_id": eid, "role": role})
        part("countertop", 0, 0, 0.875, (dx + 0.06, dy + 0.06, 0.07), v8_mat("kitchen_countertop"), {"entity_id": eid, "role": role})
        for idx, off in enumerate([-0.28, 0.0, 0.28]):
            part(f"front_panel_{idx}", off * dx, dy / 2.0 + 0.012, 0.42, (max(0.22, dx * 0.20), 0.025, 0.58), v8_mat("baseboard"))
    elif kind == "kitchen_upper_cabinet":
        bz = float(item.get("base_z_m", 1.38))
        body_mat = v8_mat("kitchen_cabinet")
        door_mat = material("v21_upper_cabinet_light_front", (0.86, 0.90, 0.86, 1.0), 0.72)
        part("upper_wall_cabinet_body", 0, 0, bz + dz / 2.0, (dx, dy, dz), body_mat, {"entity_id": eid, "role": role, "wall_mounted_upper_cabinet": True})
        for idx, off in enumerate([-0.30, 0.0, 0.30]):
            part(f"upper_door_panel_{idx}", off * dx, dy / 2.0 + 0.014, bz + dz * 0.50, (max(0.20, dx * 0.22), 0.026, dz * 0.76), door_mat)
        part("under_cabinet_shadow_line", 0, dy / 2.0 + 0.018, bz + 0.08, (dx * 0.94, 0.022, 0.045), material("v21_upper_cabinet_shadow", (0.22, 0.24, 0.22, 1.0), 0.55))
    elif kind == "kitchen_sink":
        bz = float(item.get("base_z_m", 0.91))
        part("basin", 0, 0, bz + 0.025, (dx, dy, 0.05), v8_mat("kitchen_sink"), {"entity_id": eid, "role": role})
        part("basin_inner_shadow", 0, 0, bz + 0.055, (dx * 0.68, dy * 0.58, 0.018), material("v14_sink_inner_shadow", (0.50, 0.55, 0.55, 1.0), 0.72))
        part("faucet", 0, dy * 0.34, bz + 0.19, (0.055, 0.045, 0.24), material("v14_faucet_chrome", (0.72, 0.74, 0.72, 1.0), 0.36))
    elif kind == "cooktop":
        bz = float(item.get("base_z_m", 0.93))
        part("black_glass", 0, 0, bz + 0.018, (dx, dy, 0.036), v8_mat("cooktop"), {"entity_id": eid, "role": role})
        burner_mat = material("v14_cooktop_burner_lines", (0.18, 0.19, 0.19, 1.0), 0.48)
        for idx, (ox, oy) in enumerate([(-0.18, -0.10), (0.18, -0.10), (-0.18, 0.12), (0.18, 0.12)]):
            part(f"wok_burner_{idx}", ox, oy, bz + 0.04, (0.13, 0.13, 0.008), burner_mat)
    elif kind == "range_hood":
        bz = float(item.get("base_z_m", 1.12))
        steel = v8_mat("range_hood")
        dark = material("v14_range_hood_filter_dark", (0.08, 0.08, 0.075, 1.0), 0.42)
        part("hood_body", 0, 0, bz + dz * 0.30, (dx, dy, dz * 0.56), steel, {"entity_id": eid, "role": role})
        part("grease_filter", 0, -dy * 0.22, bz + 0.035, (dx * 0.74, dy * 0.18, 0.035), dark)
        part("chimney", 0, dy * 0.28, bz + dz * 0.78, (dx * 0.42, dy * 0.34, dz * 0.85), steel)
    elif kind == "rug":
        bz = float(item.get("base_z_m", 0.0))
        part("soft_rectangular_rug", 0, 0, bz + 0.012, (dx, dy, max(0.018, dz)), v8_mat("rug_soft"), {"entity_id": eid, "role": role, "procedural_floor_textile": True})
    elif kind == "sofa":
        body = material("v20_sofa_body_teal", (0.42, 0.70, 0.66, 1.0), 0.78)
        cushion = material("v20_sofa_cushion_light_teal", (0.58, 0.82, 0.78, 1.0), 0.82)
        part("seat_base", 0, 0.04 * dy, 0.32, (dx, dy * 0.82, 0.30), body, {"entity_id": eid, "role": role, "sofa_geometry_contract": "seat_back_arms_cushions"})
        part("back_rest", 0, -dy * 0.43, 0.66, (dx, 0.12, 0.62), body)
        part("left_arm", -dx * 0.47, 0.02, 0.52, (0.14, dy * 0.78, 0.48), body)
        part("right_arm", dx * 0.47, 0.02, 0.52, (0.14, dy * 0.78, 0.48), body)
        for idx, ox in enumerate([-dx * 0.24, dx * 0.24]):
            part(f"seat_cushion_{idx}", ox, dy * 0.06, 0.50, (dx * 0.42, dy * 0.56, 0.10), cushion)
            part(f"back_pillow_{idx}", ox, -dy * 0.32, 0.78, (dx * 0.38, 0.08, 0.28), cushion)
    elif kind == "armchair":
        body = material("v20_armchair_body_blue", (0.45, 0.62, 0.78, 1.0), 0.78)
        cushion = material("v20_armchair_cushion", (0.68, 0.78, 0.86, 1.0), 0.82)
        part("seat_base", 0, 0.04 * dy, 0.30, (dx, dy * 0.80, 0.28), body, {"entity_id": eid, "role": role, "armchair_geometry_contract": "seat_back_arms"})
        part("back_rest", 0, -dy * 0.42, 0.62, (dx, 0.10, 0.56), body)
        part("left_arm", -dx * 0.44, 0.02, 0.48, (0.10, dy * 0.74, 0.42), body)
        part("right_arm", dx * 0.44, 0.02, 0.48, (0.10, dy * 0.74, 0.42), body)
        part("seat_cushion", 0, dy * 0.06, 0.47, (dx * 0.72, dy * 0.52, 0.10), cushion)
    elif kind == "television":
        bz = float(item.get("base_z_m", 0.62))
        part("black_screen_panel", 0, dy * 0.10, bz + dz * 0.52, (dx, max(0.035, dy), dz), role_material("television", eid), {"entity_id": eid, "role": role, "tv_panel_contract": "thin_black_screen", "front_local_axis": "+Y"})
        part("slim_stand", 0, 0, bz + 0.12, (dx * 0.18, dy * 0.55, 0.24), material("v20_tv_stand_dark", (0.04, 0.04, 0.04, 1.0), 0.45))
    elif kind == "book_stack":
        bz = float(item.get("base_z_m", 0.74))
        book_mat = material("v20_book_cover_blue", (0.12, 0.28, 0.55, 1.0), 0.72)
        page_mat = material("v20_book_pages", (0.86, 0.82, 0.70, 1.0), 0.78)
        part("bottom_book_pages", 0, 0, bz + dz * 0.28, (dx, dy, dz * 0.36), page_mat, {"entity_id": eid, "role": role, "book_geometry_contract": "stacked_books"})
        part("bottom_book_cover", 0, 0, bz + dz * 0.48, (dx * 1.04, dy * 1.04, dz * 0.16), book_mat)
        part("top_book", dx * 0.08, dy * 0.04, bz + dz * 0.76, (dx * 0.82, dy * 0.84, dz * 0.28), book_mat)

    elif kind == "media_console":
        body_mat = material("v14_media_console_light_oak", (0.72, 0.56, 0.36, 1.0), 0.72)
        top_mat = material("v14_media_console_top", (0.80, 0.70, 0.56, 1.0), 0.68)
        dark_mat = material("v14_media_console_shadow_gap", (0.12, 0.11, 0.10, 1.0), 0.64)
        part("low_body", 0, 0, dz * 0.42, (dx, dy, dz * 0.82), body_mat, {"entity_id": eid, "role": role})
        part("top_slab", 0, 0, dz * 0.86, (dx + 0.06, dy + 0.04, 0.06), top_mat)
        for idx, off in enumerate([-0.28, 0.0, 0.28]):
            part(f"drawer_gap_{idx}", off * dx, dy * 0.515, dz * 0.48, (max(0.16, dx * 0.18), 0.018, dz * 0.42), dark_mat)
    elif kind == "coffee_table":
        top_mat = material("v19_low_coffee_table_oak_top", (0.72, 0.50, 0.28, 1.0), 0.68)
        leg_mat = material("v19_low_coffee_table_dark_legs", (0.22, 0.14, 0.08, 1.0), 0.70)
        part("low_tabletop", 0, 0, min(0.40, dz * 0.90), (dx, dy, 0.075), top_mat, {"entity_id": eid, "role": role, "low_coffee_table_height_contract_m": 0.42})
        for idx, (ox, oy) in enumerate([(-dx * 0.40, -dy * 0.36), (dx * 0.40, -dy * 0.36), (-dx * 0.40, dy * 0.36), (dx * 0.40, dy * 0.36)]):
            part(f"slender_leg_{idx}", ox, oy, 0.20, (0.055, 0.055, 0.34), leg_mat)

    elif kind == "dining_table":
        top_mat = material("v15_fixed_dining_table_oak_top", (0.72, 0.50, 0.30, 1.0), 0.70)
        leg_mat = material("v15_fixed_dining_table_legs", (0.38, 0.24, 0.12, 1.0), 0.72)
        part("rectangular_tabletop", 0, 0, 0.74, (dx, dy, 0.075), top_mat, {"entity_id": eid, "role": role, "dining_table_contract": "fixed_slot_size_table_inside_dining_room"})
        for idx, (ox, oy) in enumerate([(-dx * 0.40, -dy * 0.34), (dx * 0.40, -dy * 0.34), (-dx * 0.40, dy * 0.34), (dx * 0.40, dy * 0.34)]):
            part(f"table_leg_{idx}", ox, oy, 0.37, (0.065, 0.065, 0.70), leg_mat)
    elif kind == "bedroom_desk":
        part("desktop", 0, 0, 0.74, (dx, dy, 0.065), role_material("desk", eid), {"entity_id": eid, "role": role})
        leg_mat = material("v14_desk_leg_dark_wood", (0.22, 0.14, 0.08, 1.0), 0.7)
        for idx, (ox, oy) in enumerate([(-dx * 0.42, -dy * 0.38), (dx * 0.42, -dy * 0.38), (-dx * 0.42, dy * 0.38), (dx * 0.42, dy * 0.38)]):
            part(f"leg_{idx}", ox, oy, 0.38, (0.055, 0.055, 0.72), leg_mat)
    elif kind == "vanity_table":
        wood = material("v21_vanity_light_wood", (0.74, 0.57, 0.38, 1.0), 0.72)
        drawer = material("v21_vanity_drawer_front", (0.86, 0.80, 0.70, 1.0), 0.70)
        mirror = material("v21_vanity_mirror", (0.68, 0.84, 0.90, 1.0), 0.24)
        part("vanity_desktop", 0, 0, 0.76, (dx, dy, 0.065), wood, {"entity_id": eid, "role": role, "vanity_contract": "bed_foot_dressing_table"})
        part("left_drawer_stack", -dx * 0.28, dy * 0.18, 0.39, (dx * 0.28, dy * 0.42, 0.62), drawer)
        part("right_drawer_stack", dx * 0.28, dy * 0.18, 0.39, (dx * 0.28, dy * 0.42, 0.62), drawer)
        part("center_knee_space_shadow", 0, dy * 0.18, 0.34, (dx * 0.22, dy * 0.38, 0.46), material("v21_vanity_knee_shadow", (0.28, 0.22, 0.16, 1.0), 0.65))
        part("wall_mirror_panel", 0, -dy * 0.54, 1.28, (dx * 0.58, 0.026, 0.72), mirror)
    elif kind == "desk_chair":
        chair_mat = role_material("dining_chair", eid)
        # Front vector in procedural_measurement is local +Y. The chair back must
        # sit on local -Y, otherwise the rendered chair visually backs into the desk/table.
        part("seat", 0, 0.02 * dy, 0.43, (dx, dy, 0.08), chair_mat, {"entity_id": eid, "role": role, "chair_front_local_axis": "+Y", "chair_back_local_axis": "-Y"})
        part("back", 0, -dy * 0.42, 0.69, (dx, 0.06, 0.46), chair_mat)
        leg_mat = material("v14_chair_leg_light_wood", (0.52, 0.34, 0.18, 1.0), 0.72)
        for idx, (ox, oy) in enumerate([(-dx * 0.36, dy * 0.34), (dx * 0.36, dy * 0.34), (-dx * 0.36, -dy * 0.26), (dx * 0.36, -dy * 0.26)]):
            part(f"leg_{idx}", ox, oy, 0.23, (0.045, 0.045, 0.38), leg_mat)
    elif kind in {"master_bed", "master_bed_compact", "guest_bed", "guest_bed_compact"}:
        frame_mat = material("v14_bed_frame_light_wood", (0.56, 0.38, 0.20, 1.0), 0.72)
        bed_offsets = procedural_bed_local_y_offsets_v16_21(dy)
        part("bed_frame", 0, 0, 0.22, (dx, dy, 0.24), frame_mat, {"entity_id": eid, "role": role})
        part("mattress", 0, 0, 0.42, (dx * 0.92, dy * 0.88, 0.24), material("v14_mattress_warm_white", (0.84, 0.82, 0.76, 1.0), 0.80))
        # Bed yaw follows the same local +Y front convention as the manifest's
        # world_front_vector; for wall-backed bed slots this puts the headboard
        # on the wall side and the duvet toward the foot side.
        part("duvet", 0, bed_offsets["duvet"], 0.57, (dx * 0.86, dy * 0.58, 0.10), role_material("bed", eid))
        part("headboard", 0, bed_offsets["headboard"], 0.68, (dx, 0.08, 0.72), frame_mat)
        pillow_mat = material("v14_pillow_soft_white", (0.88, 0.86, 0.80, 1.0), 0.84)
        part("pillow_left", -dx * 0.22, bed_offsets["pillow"], 0.68, (dx * 0.30, dy * 0.16, 0.10), pillow_mat)
        part("pillow_right", dx * 0.22, bed_offsets["pillow"], 0.68, (dx * 0.30, dy * 0.16, 0.10), pillow_mat)
    elif kind == "wardrobe":
        body_mat = role_material("wardrobe", eid)
        part("wardrobe_body", 0, 0, dz / 2.0, (dx, dy, dz), body_mat, {"entity_id": eid, "role": role})
        part("door_seam", 0, dy * 0.51, dz * 0.52, (0.018, 0.024, dz * 0.72), material("v14_wardrobe_seam", (0.30, 0.40, 0.36, 1.0), 0.7))
        part("handles", dx * 0.16, dy * 0.535, dz * 0.52, (0.035, 0.035, dz * 0.30), material("v14_handle_dark", (0.08, 0.07, 0.06, 1.0), 0.5))
    elif kind == "nightstand":
        part("nightstand_body", 0, 0, dz / 2.0, (dx, dy, dz), role_material("side_table", eid), {"entity_id": eid, "role": role})
        part("drawer_front", 0, -dy * 0.52, dz * 0.58, (dx * 0.75, 0.025, dz * 0.22), material("v14_drawer_front", (0.62, 0.43, 0.25, 1.0), 0.7))
    elif kind == "bedside_lamp":
        bz = float(item.get("base_z_m", 0.52))
        part("lamp_base", 0, 0, bz + 0.05, (dx * 0.50, dy * 0.50, 0.10), role_material("lamp", eid), {"entity_id": eid, "role": role})
        part("lamp_shade", 0, 0, bz + dz * 0.72, (dx, dy, dz * 0.42), material("v14_lampshade_warm", (0.96, 0.86, 0.62, 1.0), 0.6))
    elif kind == "dining_chair":
        chair_mat = material("v17_dining_chair_warm_wood", (0.78, 0.68, 0.52, 1.0), 0.72)
        cushion_mat = material("v17_dining_chair_cushion", (0.88, 0.86, 0.78, 1.0), 0.78)
        leg_mat = material("v17_dining_chair_leg_oak", (0.52, 0.33, 0.16, 1.0), 0.70)
        # Front vector is local +Y, so the seat faces the table/desk and the
        # visible backrest sits on local -Y, away from the table.
        part("seat_cushion", 0, dy * 0.03, 0.43, (dx * 0.94, dy * 0.90, 0.09), cushion_mat, {"entity_id": eid, "role": role, "chair_like_geometry": True, "chair_front_local_axis": "+Y", "chair_back_local_axis": "-Y"})
        part("front_lip", 0, dy * 0.46, 0.48, (dx * 0.82, 0.035, 0.08), cushion_mat)
        part("back_panel", 0, -dy * 0.44, 0.74, (dx * 0.92, 0.065, 0.55), chair_mat)
        part("back_top_rail", 0, -dy * 0.475, 1.02, (dx * 0.98, 0.07, 0.08), chair_mat)
        for idx, ox in enumerate([-dx * 0.32, 0.0, dx * 0.32]):
            part(f"back_slats_{idx}", ox, -dy * 0.485, 0.76, (0.045, 0.05, 0.45), chair_mat)
        for idx, (ox, oy) in enumerate([(-dx * 0.36, dy * 0.34), (dx * 0.36, dy * 0.34), (-dx * 0.36, -dy * 0.28), (dx * 0.36, -dy * 0.28)]):
            part(f"leg_{idx}", ox, oy, 0.23, (0.045, 0.045, 0.40), leg_mat)
    elif kind == "potted_plant_visible":
        pot_h = min(0.36, dz * 0.34)
        pot_mat = v8_mat("plant_pot")
        cylinder_part("round_terracotta_pot", 0, 0, pot_h / 2.0, min(dx, dy) * 0.24, pot_h, pot_mat, {"entity_id": eid, "role": role, "visible_living_plant": True, "plant_geometry_contract": "round_pot_trunk_ellipsoid_leaf_clusters"})
        cylinder_part("dark_soil_disc", 0, 0, pot_h + 0.018, min(dx, dy) * 0.21, 0.035, material("v18_plant_soil", (0.10, 0.065, 0.035, 1.0), 0.82))
        trunk = material("v18_plant_trunk", (0.28, 0.16, 0.08, 1.0), 0.78)
        cylinder_part("woody_trunk", 0, 0, pot_h + dz * 0.20, 0.035, dz * 0.40, trunk)
        leaf_mat = v8_mat("plant_leaf")
        # Ellipsoid leaf clusters read as foliage from inspection renders, unlike
        # the previous flat cuboid slabs.
        leaf_specs = [
            (-0.18, 0.02, 0.64, 0.16, 0.09, 0.055),
            (0.18, 0.03, 0.70, 0.16, 0.09, 0.055),
            (0.00, 0.20, 0.78, 0.18, 0.10, 0.060),
            (-0.06, -0.18, 0.76, 0.15, 0.09, 0.055),
            (0.20, -0.12, 0.60, 0.14, 0.08, 0.050),
            (-0.22, 0.15, 0.58, 0.14, 0.08, 0.050),
            (0.02, 0.02, 0.88, 0.20, 0.12, 0.065),
            (-0.12, 0.13, 0.82, 0.15, 0.09, 0.055),
            (0.13, -0.02, 0.84, 0.15, 0.09, 0.055),
        ]
        for idx, (ox, oy, zf, sx, sy, sz) in enumerate(leaf_specs):
            sphere_part(f"ellipsoid_leaf_cluster_{idx}", ox, oy, dz * zf, (sx, sy, sz), leaf_mat)
    elif kind == "bookcase":
        part("bookcase_body", 0, 0, dz / 2.0, (dx, dy, dz), role_material("cabinet", eid), {"entity_id": eid, "role": role})
        shelf_mat = material("v14_bookcase_shelves", (0.32, 0.22, 0.13, 1.0), 0.72)
        for idx, z in enumerate([dz * 0.28, dz * 0.50, dz * 0.72]):
            part(f"shelf_{idx}", 0, dy * 0.51, z, (dx * 0.86, 0.035, 0.035), shelf_mat)
    elif kind == "refrigerator":
        part("fridge_body", 0, 0, dz / 2.0, (dx, dy, dz), material("v14_fridge_body", (0.78, 0.82, 0.82, 1.0), 0.55), {"entity_id": eid, "role": role})
        part("fridge_door_split", 0, dy * 0.515, dz * 0.55, (dx * 0.90, 0.022, 0.018), material("v14_fridge_seam", (0.18, 0.20, 0.20, 1.0), 0.5))
        part("fridge_handle", dx * 0.38, dy * 0.54, dz * 0.55, (0.04, 0.04, dz * 0.46), material("v14_fridge_handle", (0.12, 0.13, 0.13, 1.0), 0.45))
    elif kind == "toilet":
        part("toilet_bowl", 0, dy * 0.08, 0.28, (dx, dy * 0.66, 0.36), material("v14_toilet_porcelain", (0.92, 0.94, 0.90, 1.0), 0.5), {"entity_id": eid, "role": role, "wall_side_local_axis": "-Y", "front_local_axis": "+Y"})
        part("toilet_tank", 0, -dy * 0.36, 0.62, (dx * 0.88, dy * 0.20, 0.42), material("v14_toilet_porcelain", (0.92, 0.94, 0.90, 1.0), 0.5))
    elif kind == "bath_sink":
        part("vanity", 0, 0, dz * 0.42, (dx, dy, dz * 0.78), material("v14_bath_vanity", (0.78, 0.74, 0.66, 1.0), 0.68), {"entity_id": eid, "role": role})
        part("basin", 0, -dy * 0.06, dz * 0.88, (dx * 0.72, dy * 0.62, 0.08), material("v14_bath_basin", (0.93, 0.94, 0.90, 1.0), 0.48))
    elif kind == "shower_stall":
        part("shower_base", 0, 0, 0.04, (dx, dy, 0.08), material("v14_shower_base", (0.80, 0.84, 0.84, 1.0), 0.55), {"entity_id": eid, "role": role})
        glass = part("glass_panel", 0, -dy * 0.46, dz * 0.46, (dx, 0.035, dz * 0.88), material("v14_shower_glass", (0.72, 0.90, 0.96, 0.38), 0.25))
        glass.active_material.blend_method = "BLEND"
    elif kind == "bathtub":
        part("bathtub_outer", 0, 0, dz / 2.0, (dx, dy, dz), material("v14_bathtub_porcelain", (0.92, 0.92, 0.88, 1.0), 0.5), {"entity_id": eid, "role": role})
        part("bathtub_inner", 0, 0, dz * 0.68, (dx * 0.82, dy * 0.62, 0.06), material("v14_bathtub_inner_shadow", (0.66, 0.70, 0.70, 1.0), 0.7))
    elif kind == "mirror":
        part("mirror_panel", 0, -dy * 0.55, 1.26, (dx, 0.025, dz), material("v14_mirror", (0.70, 0.86, 0.92, 1.0), 0.22), {"entity_id": eid, "role": role})
    elif kind in {"dining_plate", "small_plate"}:
        bz = float(item.get("base_z_m", 0.74))
        part("plate_disc", 0, 0, bz + 0.018, (dx, dy, max(0.018, dz)), material("v16_warm_white_table_plate", (0.96, 0.94, 0.88, 1.0), 0.55), {"entity_id": eid, "role": role})
        part("plate_center_shadow", 0, 0, bz + 0.032, (dx * 0.58, dy * 0.58, 0.008), material("v16_plate_inner_shadow", (0.76, 0.72, 0.66, 1.0), 0.72))
    elif kind in {"small_bowl", "table_cup"}:
        bz = float(item.get("base_z_m", 0.74))
        part("cup_body", 0, 0, bz + dz * 0.52, (dx, dy, dz), material("v16_cup_ceramic", (0.92, 0.86, 0.76, 1.0), 0.60), {"entity_id": eid, "role": role})
        part("cup_inner", 0, 0, bz + dz + 0.006, (dx * 0.58, dy * 0.58, 0.01), material("v16_cup_inner_shadow", (0.62, 0.56, 0.50, 1.0), 0.75))
    else:
        bz = float(item.get("base_z_m", 0.0))
        part("procedural_box", 0, 0, bz + max(0.02, dz / 2.0), (dx, dy, dz), role_material(role, eid), {"entity_id": eid, "role": role})
    return procedural_measurement(item, names)


def setup_camera(bounds: tuple[float, float, float, float], scene_id: str):
    min_x, min_y, max_x, max_y = bounds
    center = Vector(((min_x + max_x) / 2.0, (min_y + max_y) / 2.0, 0.45))
    span = max(max_x - min_x, max_y - min_y)
    studio_light_scale = env_float("RHG_STUDIO_LIGHT_SCALE", 1.15)
    light_specs = [
        ((center.x - span * 0.35, center.y - span * 0.72, span * 1.02), 640.0, max(4.0, span * 0.60)),
        ((center.x + span * 0.42, center.y + span * 0.36, span * 0.80), 240.0, max(3.0, span * 0.42)),
    ]
    for idx, (loc, energy, size) in enumerate(light_specs):
        bpy.ops.object.light_add(type="AREA", location=loc)
        light = bpy.context.object
        light.name = f"{scene_id}__softbox_{idx}"
        put_in_collection(light, "91_Studio_Lights")
        light.data.energy = energy * studio_light_scale
        light.data.size = size
        light.rotation_euler = (center - light.location).to_track_quat("-Z", "Y").to_euler()
    bpy.ops.object.camera_add(location=(center.x + span * 0.62, center.y - span * 0.88, span * 0.74))
    camera = bpy.context.object
    put_in_collection(camera, "93_Cameras")
    direction = center - camera.location
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = span * 1.22
    bpy.context.scene.camera = camera
    return camera


def render_diagnostic_views(bounds: tuple[float, float, float, float], scene_id: str, scene_dir: Path, manifest: dict[str, Any] | None = None) -> dict[str, str]:
    view_set = os.environ.get("RHG_DIAGNOSTIC_VIEW_SET", "full").strip().lower()
    if view_set in {"none", "0", "false", "off"}:
        return {}
    min_x, min_y, max_x, max_y = bounds
    center = Vector(((min_x + max_x) / 2.0, (min_y + max_y) / 2.0, 0.42))
    span = max(max_x - min_x, max_y - min_y)
    specs: list[tuple[str, Vector, tuple[float, float, float], float, bool]] = [
        ("diagnostic_top", center, (center.x, center.y, span * 1.55), floor_plan_top_ortho_scale_v16_21p(bounds), False),
        ("diagnostic_oblique", center, (center.x + span * 0.62, center.y - span * 0.86, span * 0.78), span * 1.20, False),
    ]

    def entity_filter(role: str | None = None, room_id: str | None = None, procedural_kind: str | None = None):
        if manifest is None:
            return []
        out = []
        for ent in manifest.get("entities", []):
            if role is not None and ent.get("role") != role:
                continue
            if room_id is not None and ent.get("room_id") != room_id:
                continue
            if procedural_kind is not None and ent.get("procedural_kind") != procedural_kind:
                continue
            c = ent.get("center_xy_m")
            if not c:
                continue
            out.append(ent)
        return out

    def center_of(ent: dict[str, Any], z: float = 0.55) -> Vector:
        c = ent.get("center_xy_m") or [0.0, 0.0]
        return Vector((float(c[0]), float(c[1]), z))

    if manifest is not None and view_set != "minimal":
        cutaway_enabled = review_cutaway_closeups_enabled_v16_21p()
        human_views_enabled = review_human_room_views_enabled_v16_21p()
        planned_room_camera_names: set[str] = set()
        for camera_spec in plan_reference_camera_specs(manifest, bounds, view_set):
            name = str(camera_spec["name"])
            planned_room_camera_names.add(name)
            focus = Vector(tuple(camera_spec["focus"]))
            loc = tuple(camera_spec["location"])
            ortho_scale = float(camera_spec["ortho_scale"])
            specs.append((
                name,
                focus,
                loc,
                ortho_scale,
                False,
            ))
            if human_views_enabled:
                human_spec = human_room_view_specs_v16_21p(camera_spec, manifest)
                if human_spec is not None:
                    specs.append(human_spec)
            if cutaway_enabled and name.endswith("_closeup"):
                cutaway_loc, cutaway_scale = cutaway_closeup_pose_v16_21p(focus, loc, ortho_scale)
                specs.append((
                    cutaway_closeup_name_v16_21p(name),
                    focus,
                    cutaway_loc,
                    cutaway_scale,
                    True,
                ))

        dining_tables = entity_filter(role="dining_table", room_id="dining")
        if dining_tables and "diagnostic_dining_closeup" not in planned_room_camera_names:
            focus = center_of(dining_tables[0], 0.62)
            specs.append(("diagnostic_dining_closeup", focus, (focus.x + 2.05, focus.y - 2.20, 1.55), 2.65, False))
            if review_cutaway_closeups_enabled_v16_21p():
                cutaway_loc, cutaway_scale = cutaway_closeup_pose_v16_21p(focus, (focus.x + 2.05, focus.y - 2.20, 1.55), 2.65)
                specs.append((
                    "diagnostic_dining_cutaway_closeup",
                    focus,
                    cutaway_loc,
                    cutaway_scale,
                    True,
                ))

        portals = (manifest.get("metric_layout_contract") or {}).get("portals", [])
        door_candidates = [p for p in portals if p.get("kind") == "door" and len(p.get("opening_segment_xy_m") or []) >= 2]
        first_door = next((p for p in door_candidates if "entry" in str(p.get("portal_id", ""))), None) or (door_candidates[-1] if door_candidates else None)
        if first_door:
            seg = first_door.get("opening_segment_xy_m") or []
            x0, y0 = float(seg[0][0]), float(seg[0][1])
            x1, y1 = float(seg[1][0]), float(seg[1][1])
            hinge_side = str(first_door.get("hinge_side", "left"))
            if abs(x0 - x1) < abs(y0 - y1):
                hinge = Vector((x0, y0 if hinge_side == "left" else y1, 0.72))
            else:
                hinge = Vector((x0 if hinge_side == "left" else x1, y0, 0.72))
            pose = first_door.get("door_leaf_pose") or {}
            pc = pose.get("center_xy_m") or [(x0 + x1) / 2.0, (y0 + y1) / 2.0]
            # Look from the swing-room side and above, so the wall cap does not
            # hide the hinge pin/plates.
            view_dx = float(pc[0]) - hinge.x
            view_dy = float(pc[1]) - hinge.y
            if abs(view_dx) + abs(view_dy) < 0.01:
                view_dx, view_dy = 0.65, -0.85
            scale = max(0.01, (view_dx * view_dx + view_dy * view_dy) ** 0.5)
            loc = (hinge.x + view_dx / scale * 0.95, hinge.y + view_dy / scale * 0.95, 2.05)
            specs.append(("diagnostic_door_hinge_closeup", hinge, loc, 1.25, False))

            door_header_focus_z = door_header_focus_z_v16_21p()
            midpoint = Vector(((x0 + x1) / 2.0, (y0 + y1) / 2.0, door_header_focus_z))
            door_header_focus = midpoint
            normal_dx = float(pc[0]) - midpoint.x
            normal_dy = float(pc[1]) - midpoint.y
            if abs(normal_dx) + abs(normal_dy) < 0.01:
                if abs(x0 - x1) < abs(y0 - y1):
                    normal_dx, normal_dy = 1.0, 0.0
                else:
                    normal_dx, normal_dy = 0.0, 1.0
            normal_scale = max(0.01, (normal_dx * normal_dx + normal_dy * normal_dy) ** 0.5)
            header_loc = (
                door_header_focus.x + normal_dx / normal_scale * 1.65,
                door_header_focus.y + normal_dy / normal_scale * 1.65,
                door_header_focus_z,
            )
            clear_width = float(first_door.get("clear_width_m") or DOOR_OPENING_WIDTH_M)
            header_scale = max(2.10, clear_width * 1.85)
            specs.append(("diagnostic_door_header_closeup", door_header_focus, header_loc, header_scale, False))

    out: dict[str, str] = {}
    previous_camera = bpy.context.scene.camera
    for name, focus, loc, ortho_scale, is_cutaway in specs:
        if "closeup" in name or name.endswith("_human_view"):
            bpy.ops.object.light_add(type="AREA", location=(focus.x, focus.y, review_fill_light_z_v16_21p(name)))
            light = bpy.context.object
            light.name = f"{scene_id}__{name}_fill_light"
            light.data.energy = review_fill_light_energy_v16_21p(name)
            light.data.size = review_fill_light_size_v16_21p(name)
            put_in_collection(light, "94_Lights")
        bpy.ops.object.camera_add(location=loc)
        cam = bpy.context.object
        cam.name = f"{scene_id}__{name}_camera"
        put_in_collection(cam, "93_Cameras")
        direction = focus - cam.location
        cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        if name.endswith("_human_view"):
            cam.data.type = "PERSP"
            cam.data.lens = small_room_review_lens_mm_v16_21p(name)
            cam.data.clip_start = 0.03
            cam.data.clip_end = 100.0
        else:
            cam.data.type = "ORTHO"
            cam.data.ortho_scale = small_room_review_ortho_scale_v16_21p(name, ortho_scale)
        bpy.context.scene.camera = cam
        path = scene_dir / f"{scene_id}_{name}.png"
        bpy.context.scene.render.filepath = str(path)
        cutaway_states: list[tuple[Any, Any, Any]] = []
        top_plate_states: list[tuple[Any, bool]] = []
        door_leaf_states: list[tuple[Any, bool]] = []
        if is_cutaway:
            cutaway_states = apply_cutaway_wall_height_v16_21p(review_cutaway_wall_height_v16_21p())
        if name.endswith("_human_view"):
            top_plate_states = temporary_top_plate_render_visibility_v16_21p(True)
            door_leaf_states = temporary_door_leaf_render_visibility_v16_21p(True)
        try:
            bpy.ops.render.render(write_still=True)
        finally:
            if door_leaf_states:
                restore_door_leaf_render_visibility_v16_21p(door_leaf_states)
            if top_plate_states:
                restore_top_plate_render_visibility_v16_21p(top_plate_states)
            if cutaway_states:
                restore_cutaway_wall_height_v16_21p(cutaway_states)
        out[name] = str(path)
    bpy.context.scene.camera = previous_camera
    return out




def add_metric_portal_details_v9(manifest: dict[str, Any]) -> dict[str, Any]:
    contract = manifest.get("metric_layout_contract") or {}
    portal_count = 0
    door_leaf_count = 0
    door_hinge_count = 0
    door_handle_count = 0
    keepout_count = 0
    door_leaf_heights: list[float] = []
    hinge_mat = v8_mat("door_hinge")
    door_mat = v8_mat("door_trim")
    for portal in contract.get("portals", []):
        portal_count += 1
        if portal.get("kind") != "door":
            continue
        seg = portal.get("opening_segment_xy_m") or []
        if len(seg) < 2:
            continue
        (x0, y0), (x1, y1) = seg
        x0, y0, x1, y1 = float(x0), float(y0), float(x1), float(y1)
        clear_width = float(portal.get("clear_width_m") or DOOR_OPENING_WIDTH_M)
        door_leaf_height_m = float(portal.get("opening_height_m") or DOOR_OPENING_HEIGHT_M)
        door_leaf_height_m = max(0.80, min(float(DOOR_OPENING_HEIGHT_M), door_leaf_height_m))
        door_leaf_heights.append(door_leaf_height_m)
        handle_z = round(min(max(0.96, door_leaf_height_m * 0.42), door_leaf_height_m - 0.28), 3)
        hinge_pin_height = round(max(0.72, door_leaf_height_m - 0.10), 3)
        hinge_center_z = round(hinge_pin_height / 2.0, 3)
        hinge_zs = [round(door_leaf_height_m * ratio, 3) for ratio in (0.18, 0.50, 0.82)]
        midpoint = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
        pose = portal.get("door_leaf_pose") or {}
        pose_center = pose.get("center_xy_m") or [midpoint[0], midpoint[1]]
        vx = float(pose_center[0]) - midpoint[0]
        vy = float(pose_center[1]) - midpoint[1]
        if abs(x0 - x1) < abs(y0 - y1):
            orient = "V"
            inward_sign = 1.0 if vx >= 0 else -1.0
            hinge_y = y0 if str(portal.get("hinge_side", "left")) == "left" else y1
            hinge = (x0, hinge_y)
            leaf_center = (x0 + inward_sign * clear_width / 2.0, hinge_y)
            leaf_dims = (clear_width, 0.045, door_leaf_height_m)
            handle_center = (x0 + inward_sign * (clear_width - 0.12), hinge_y, handle_z)
            handle_dims = (0.030, 0.052, 0.040)
            plate_dims = (0.035, 0.115, 0.055)
            strap_dims = (0.030, 0.120, 0.045)
            strap_center = (x0 + inward_sign * 0.065, hinge_y, handle_z)
        else:
            orient = "H"
            inward_sign = 1.0 if vy >= 0 else -1.0
            hinge_x = x0 if str(portal.get("hinge_side", "left")) == "left" else x1
            hinge = (hinge_x, y0)
            leaf_center = (hinge_x, y0 + inward_sign * clear_width / 2.0)
            leaf_dims = (0.045, clear_width, door_leaf_height_m)
            handle_center = (hinge_x, y0 + inward_sign * (clear_width - 0.12), handle_z)
            handle_dims = (0.052, 0.030, 0.040)
            plate_dims = (0.115, 0.035, 0.055)
            strap_dims = (0.120, 0.030, 0.045)
            strap_center = (hinge_x, y0 + inward_sign * 0.065, handle_z)
        leaf = add_cube_col(
            f"door_leaf__{portal.get('portal_id', door_leaf_count)}",
            (leaf_center[0], leaf_center[1], door_leaf_height_m / 2.0),
            leaf_dims,
            door_mat,
            "05_Doors",
            {"portal_id": portal.get("portal_id", ""), "kind": "open_door_leaf_v17_hinged", "hinge_connected": True, "door_orient": orient},
        )
        leaf["swing_room_id"] = portal.get("swing_room_id", "")
        leaf["hinge_xy_m"] = [round(hinge[0], 3), round(hinge[1], 3)]
        leaf["door_leaf_height_m"] = round(float(door_leaf_height_m), 3)
        door_leaf_count += 1
        add_cylinder_col(
            f"door_hinge_pin__{portal.get('portal_id', door_hinge_count)}",
            (hinge[0], hinge[1], hinge_center_z),
            0.020,
            hinge_pin_height,
            hinge_mat,
            "05_Doors",
            {"portal_id": portal.get("portal_id", ""), "kind": "door_hinge_pin_v17", "hinge_connected_to_wall": True},
        )
        for idx, z in enumerate(hinge_zs):
            add_cube_col(
                f"door_hinge_plate__{portal.get('portal_id', door_hinge_count)}__{idx}",
                (hinge[0], hinge[1], z),
                plate_dims,
                hinge_mat,
                "05_Doors",
                {"portal_id": portal.get("portal_id", ""), "kind": "door_hinge_plate_v18_wall_leaf_visible", "hinge_connected_to_wall": True},
            )
            add_cube_col(
                f"door_leaf_hinge_strap__{portal.get('portal_id', door_hinge_count)}__{idx}",
                (strap_center[0], strap_center[1], z),
                strap_dims,
                hinge_mat,
                "05_Doors",
                {"portal_id": portal.get("portal_id", ""), "kind": "door_leaf_hinge_strap_v18", "hinge_connected_to_leaf": True},
            )
            bridge_cx = (hinge[0] + strap_center[0]) / 2.0
            bridge_cy = (hinge[1] + strap_center[1]) / 2.0
            if orient == "V":
                bridge_dims = (abs(strap_center[0] - hinge[0]) + 0.045, 0.032, 0.032)
            else:
                bridge_dims = (0.032, abs(strap_center[1] - hinge[1]) + 0.045, 0.032)
            add_cube_col(
                f"door_hinge_continuous_bridge__{portal.get('portal_id', door_hinge_count)}__{idx}",
                (bridge_cx, bridge_cy, z),
                bridge_dims,
                hinge_mat,
                "05_Doors",
                {"portal_id": portal.get("portal_id", ""), "kind": "door_hinge_continuous_wall_leaf_bridge_v19", "hinge_connected_to_wall": True, "hinge_connected_to_leaf": True},
            )
        door_hinge_count += 1
        add_cube_col(
            f"door_handle__{portal.get('portal_id', door_handle_count)}",
            handle_center,
            handle_dims,
            hinge_mat,
            "05_Doors",
            {"portal_id": portal.get("portal_id", ""), "kind": "door_handle_v17"},
        )
        door_handle_count += 1
        poly = portal.get("swing_keep_out_polygon_xy_m") or []
        if len(poly) >= 4:
            xs = [float(p[0]) for p in poly]
            ys = [float(p[1]) for p in poly]
            cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
            dx, dy = max(xs) - min(xs), max(ys) - min(ys)
            keep = add_cube_col(
                f"door_swing_keepout__{portal.get('portal_id', keepout_count)}",
                (cx, cy, 0.012),
                (max(0.02, dx), max(0.02, dy), 0.024),
                v8_mat("proxy"),
                "99_Collision_Proxies",
                {"portal_id": portal.get("portal_id", ""), "kind": "door_swing_keepout_v9"},
            )
            keep.hide_render = True
            keep.display_type = "WIRE"
            keepout_count += 1
    return {
        "portal_count": portal_count,
        "door_leaf_count": door_leaf_count,
        "door_hinge_count": door_hinge_count,
        "door_handle_count": door_handle_count,
        "door_swing_keepout_count": keepout_count,
        "door_leaf_height_min_m": round(min(door_leaf_heights), 3) if door_leaf_heights else None,
        "door_leaf_height_max_m": round(max(door_leaf_heights), 3) if door_leaf_heights else None,
        "door_leaf_height_contract_m": round(float(DOOR_OPENING_HEIGHT_M), 3),
        "hinge_visual_contract": "continuous_wall_plate_pin_leaf_bridge_v19",
    }

def build_one(manifest_path: Path) -> dict[str, Any]:
    started = time.perf_counter()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    scene_id = manifest["scene_id"]
    scene_dir = manifest_path.parent
    scene_dir.mkdir(parents=True, exist_ok=True)
    shell_only = os.environ.get('RHG_BUILD_LAYOUT_SHELL', '0') == '1'
    base.comp._clear()
    V8_MATS.clear()
    configure_render()
    setup_collections()
    plan = manifest["floor_plan"]
    bounds = add_base_outline_v8(plan)
    _, floor_slab_report = create_floor_slab(bpy, plan, room_floor_material)
    floor_slab_report["build_audit"] = audit_floor_slab(bpy, plan)
    manifest["floor_slab"] = floor_slab_report
    wall_report = add_topology_walls(plan)
    portal_detail_report = add_metric_portal_details_v9(manifest)
    top_plate_report = add_full_house_top_plate_v16_21p(plan, bounds)
    measurements = []
    failures = []
    import_fallbacks = []
    build_entities = [] if shell_only else manifest.get("entities", [])
    for item in build_entities:
        t0 = time.perf_counter()
        print(json.dumps({
            "event": "asset_import_start_v16_57",
            "scene_id": scene_id,
            "entity_id": item.get("entity_id"),
            "role": item.get("role"),
            "asset_id": item.get("asset_id"),
            "canonical_path": item.get("canonical_path") or item.get("runtime_path") or item.get("path"),
        }, ensure_ascii=False), flush=True)
        try:
            if item.get("procedural_kind"):
                measurement = add_procedural_entity(item)
            elif str(item.get("asset_id", "")).startswith("astra_generated:coffee_table_round_v1"):
                measurement = add_astra_coffee_table_entity(item)
            else:
                import_item = prepare_item_for_base_import_v16_21(item)
                measurement = base.comp._import_entity(import_item)
                measurement = apply_certificate_dimensions_scale_v16_59(import_item, measurement)
                stylize_imported(import_item, measurement)
                move_imported_to_room_collection(import_item, measurement)
            measurement["role"] = item.get("role")
            measurement["room_id"] = item.get("room_id")
            measurement["import_elapsed_s"] = round(time.perf_counter() - t0, 3)
            measurements.append(measurement)
            print(json.dumps({
                "event": "asset_import_done_v16_57",
                "scene_id": scene_id,
                "entity_id": item.get("entity_id"),
                "role": item.get("role"),
                "elapsed_s": measurement["import_elapsed_s"],
            }, ensure_ascii=False), flush=True)
        except Exception as exc:
            if RENDER_IMPORT_FAILURE_FALLBACK:
                fallback_item = fallback_item_for_import_failure_v16_13b(item, exc)
                try:
                    measurement = add_procedural_entity(fallback_item)
                    measurement["role"] = item.get("role")
                    measurement["room_id"] = item.get("room_id")
                    measurement["import_elapsed_s"] = round(time.perf_counter() - t0, 3)
                    measurement["render_import_fallback"] = True
                    measurement["render_fallback_error"] = fallback_item["render_fallback_error"]
                    measurements.append(measurement)
                    import_fallbacks.append({
                        "entity_id": item.get("entity_id"),
                        "role": item.get("role"),
                        "room_id": item.get("room_id"),
                        "asset_id": item.get("asset_id"),
                        "canonical_path": item.get("canonical_path"),
                        "runtime_path": item.get("runtime_path"),
                        "procedural_kind": fallback_item.get("procedural_kind"),
                        "error": fallback_item["render_fallback_error"],
                        "elapsed_s": round(time.perf_counter() - t0, 3),
                    })
                    continue
                except Exception as fallback_exc:
                    fallback_error = f"{type(fallback_exc).__name__}: {fallback_exc}"
            else:
                fallback_error = None
            failures.append({
                "entity_id": item.get("entity_id"),
                "role": item.get("role"),
                "room_id": item.get("room_id"),
                "asset_id": item.get("asset_id"),
                "canonical_path": item.get("canonical_path"),
                "runtime_path": item.get("runtime_path"),
                "error": f"{type(exc).__name__}: {exc}",
                "fallback_error": fallback_error,
                "elapsed_s": round(time.perf_counter() - t0, 3),
            })
    if not shell_only:
        add_collision_proxies(manifest, measurements)
    bpy.context.scene['rhg_baseline_mode'] = 'layout_shell_v1' if shell_only else 'full_scene'
    setup_camera(bounds, scene_id)
    blend_path = scene_dir / f"{scene_id}.blend"
    preview_path = scene_dir / f"{scene_id}_preview.png"
    # Portal details author the structural soffit after the wall pass. Bind
    # the report to the final saved geometry, including every generated head.
    from real_assets.doorway_projection import restore_doorway_projections
    wall_report['doorway_projection_before_portal_details'] = wall_report['doorway_projection']
    wall_report['doorway_projection'] = restore_doorway_projections(bpy, plan)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    write_floor_slab_evidence(scene_dir, floor_slab_report)
    render_error = None
    diagnostic_paths: dict[str, str] = {}
    skip_render = shell_only or os.environ.get("RHG_SKIP_RENDER", "0") == "1"
    if skip_render:
        preview_path = None
    else:
        try:
            bpy.context.scene.render.filepath = str(preview_path)
            bpy.ops.render.render(write_still=True)
            review_manifest = review_camera_manifest_v16_21p(manifest_path, manifest)
            diagnostic_paths = render_diagnostic_views(bounds, scene_id, scene_dir, review_manifest)
        except Exception as exc:
            render_error = f"{type(exc).__name__}: {exc}"
    roles_by_room: defaultdict[str, set[str]] = defaultdict(set)
    for item in manifest.get("entities", []):
        roles_by_room[item.get("room_id", "")].add(item.get("role", ""))
    report = {
        "schema": "rhg.layout_shell_blender_report.v1" if shell_only else "robohousegen.fullhome_asset_diversity_test.blender_report.v14",
        "baseline_mode": "layout_shell_v1" if shell_only else "full_scene",
        "layout_entity_count": len(manifest.get("entities", [])),
        "layout_entity_ids": [item['entity_id'] for item in manifest.get('entities', [])],
        "scene_id": scene_id,
        "manifest": str(manifest_path),
        "blend_path": str(blend_path),
        "preview_path": str(preview_path) if (preview_path is not None and render_error is None) else None,
        "diagnostic_paths": diagnostic_paths,
        "render_error": render_error,
        "input_entity_count": len(build_entities),
        "imported_count": len(measurements),
        "import_fallback_count": len(import_fallbacks),
        "failed_count": len(failures),
        "passed": len(failures) == 0 and len(measurements) == len(build_entities),
        "wall_thickness_m": float(plan.get("wall_thickness_m", 0.2)),
        "wall_height_m": float(plan.get("wall_height_m", 1.35)),
        "wall_report": wall_report,
        "floor_slab": floor_slab_report,
        "portal_detail_report": portal_detail_report,
        "top_plate_report": top_plate_report,
        "room_count": len(plan.get("rooms", [])),
        "rplan_source_file": plan.get("rplan_source_file"),
        "roles_by_room": {room: sorted(roles) for room, roles in roles_by_room.items()},
        "measurements": measurements,
        "failures": failures,
        "import_fallbacks": import_fallbacks,
        "elapsed_s": round(time.perf_counter() - started, 3),
    }
    report_path = scene_dir / "blender_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "scene_id": scene_id,
        "passed": report["passed"],
        "imported": report["imported_count"],
        "import_fallbacks": report["import_fallback_count"],
        "failed": report["failed_count"],
        "walls": wall_report,
        "top_plate": top_plate_report,
        "elapsed_s": report["elapsed_s"],
        "blend": str(blend_path),
        "preview": str(preview_path) if (preview_path is not None and render_error is None) else None,
        "diagnostic_paths": diagnostic_paths,
        "render_error": render_error,
    }, ensure_ascii=False), flush=True)
    return report


def scene_id_filter_v16_21p() -> set[str]:
    raw = os.environ.get("RHG_BLENDER_SCENE_ID_FILTER", "").strip()
    if not raw:
        return set()
    return {part.strip() for part in raw.split(",") if part.strip()}


def review_camera_manifest_v16_21p(manifest_path: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Add SceneManifest portal details needed by human-view camera safety."""
    review_manifest = dict(manifest)
    scene_manifest_path = manifest_path.parent / "SceneManifest.v16.json"
    if not scene_manifest_path.exists():
        return review_manifest
    try:
        scene_manifest = json.loads(scene_manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return review_manifest
    if isinstance(scene_manifest.get("portals"), list):
        review_manifest["portals"] = scene_manifest["portals"]
    if isinstance(scene_manifest.get("rooms"), list):
        review_manifest["rooms"] = scene_manifest["rooms"]
    return review_manifest


def force_blender_rebuild_v16_21p() -> bool:
    return os.environ.get("RHG_FORCE_BLENDER_REBUILD", "0").strip().lower() in {"1", "true", "yes", "on"}


def main() -> None:
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(args) != 1:
        raise SystemExit("expected: output_root")
    root = Path(args[0]).resolve()
    started = time.perf_counter()
    manifest_paths = sorted(root.glob("fullhome_asset_v14_*/composition_manifest.runtime.json"))
    if not manifest_paths:
        manifest_paths = sorted(root.glob("fullhome_asset_*/composition_manifest.runtime.json"))
    scene_filter = scene_id_filter_v16_21p()
    if scene_filter:
        manifest_paths = [path for path in manifest_paths if path.parent.name in scene_filter]
    if not manifest_paths:
        raise SystemExit(f"no manifests under {root}")
    reports = []
    force_rebuild = force_blender_rebuild_v16_21p()
    for manifest_path in manifest_paths:
        report_path = manifest_path.parent / "blender_report.json"
        if report_path.exists() and not force_rebuild:
            try:
                cached = json.loads(report_path.read_text(encoding="utf-8"))
                preview = cached.get("preview_path")
                if cached.get("schema") == "robohousegen.fullhome_asset_diversity_test.blender_report.v14" and cached.get("passed") and preview and Path(preview).exists():
                    print(json.dumps({"scene_id": cached.get("scene_id"), "skipped_cached": True, "preview": preview}, ensure_ascii=False), flush=True)
                    reports.append(cached)
                    continue
            except Exception:
                pass
        try:
            reports.append(build_one(manifest_path))
        except Exception as exc:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                scene_id = manifest.get("scene_id", manifest_path.parent.name)
            except Exception:
                scene_id = manifest_path.parent.name
            failed_report = {
                "schema": "robohousegen.fullhome_asset_diversity_test.blender_report.v14",
                "scene_id": scene_id,
                "manifest": str(manifest_path),
                "blend_path": str(manifest_path.parent / f"{scene_id}.blend"),
                "preview_path": None,
                "render_error": None,
                "input_entity_count": 0,
                "imported_count": 0,
                "import_fallback_count": 0,
                "failed_count": 1,
                "passed": False,
                "wall_report": {},
                "top_plate_report": {},
                "measurements": [],
                "failures": [{"error": f"{type(exc).__name__}: {exc}"}],
                "elapsed_s": 0,
            }
            (manifest_path.parent / "blender_report.json").write_text(json.dumps(failed_report, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
            print(json.dumps({"scene_id": scene_id, "passed": False, "error": failed_report["failures"][0]["error"]}, ensure_ascii=False), flush=True)
            reports.append(failed_report)
    summary = {
        "schema": "robohousegen.fullhome_asset_diversity_test.blender_batch_report.v14",
        "output_root": str(root),
        "scene_count": len(reports),
        "passed_count": sum(1 for item in reports if item["passed"]),
        "failed_count": sum(1 for item in reports if not item["passed"]),
        "total_imported": sum(item["imported_count"] for item in reports),
        "total_import_fallbacks": sum(int(item.get("import_fallback_count", 0) or 0) for item in reports),
        "total_failed_imports": sum(item["failed_count"] for item in reports),
        "elapsed_s": round(time.perf_counter() - started, 3),
        "wall_totals": {
            "doors": sum(item["wall_report"].get("door_count", 0) for item in reports),
            "door_thresholds": sum(item["wall_report"].get("door_threshold_count", 0) for item in reports),
            "windows": sum(item["wall_report"].get("window_count", 0) for item in reports),
            "window_openings": sum(item["wall_report"].get("window_opening_count", 0) for item in reports),
            "open_connections": sum(item["wall_report"].get("open_connection_count", 0) for item in reports),
            "interior_wall_segments": sum(item["wall_report"].get("interior_wall_segment_count", 0) for item in reports),
            "exterior_wall_segments": sum(item["wall_report"].get("exterior_wall_segment_count", 0) for item in reports),
        },
        "top_plate_totals": {
            "enabled_scenes": sum(1 for item in reports if bool((item.get("top_plate_report") or {}).get("enabled"))),
            "object_count": sum(int((item.get("top_plate_report") or {}).get("object_count", 0) or 0) for item in reports),
        },
        "reports": [{
            "scene_id": item["scene_id"],
            "passed": item["passed"],
            "blend_path": item["blend_path"],
            "preview_path": item["preview_path"],
            "imported_count": item["imported_count"],
            "import_fallback_count": int(item.get("import_fallback_count", 0) or 0),
            "failed_count": item["failed_count"],
            "wall_report": item["wall_report"],
            "top_plate_report": item.get("top_plate_report", {}),
            "elapsed_s": item["elapsed_s"],
        } for item in reports],
    }
    (root / "blender_batch_report.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    if summary["failed_count"] or summary["total_failed_imports"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
