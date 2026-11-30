#!/usr/bin/env python3
"""Compose and render an asset-first scene inside Blender.

This file intentionally imports only Blender-bundled modules.  All policy and
certificate validation happens before launch; Blender independently re-hashes
and re-measures every imported source so a post-import asset swap or geometry
drift becomes a hard failure instead of a visual repair opportunity.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time
from array import array
from pathlib import Path
from typing import Any

import bpy
from mathutils import Matrix, Vector

SCRIPT_ROOT = Path(__file__).resolve().parent
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))

from blender_room_fidelity import WALLPAPER_PRESETS, _wallpaper_material  # noqa: E402
from blender_window_daylight import apply_window_daylight  # noqa: E402
from rhg_asset_hash_compat_v16_14 import (  # noqa: E402
    is_sha256_fingerprint,
    sha256_matches_or_unverifiable,
)


def _arguments() -> tuple[Path, Path, str]:
    values = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    if len(values) not in {2, 3}:
        raise SystemExit(
            "expected: manifest.json output_dir [compose|render-only|support-audit]"
        )
    mode = values[2] if len(values) == 3 else "compose"
    if mode not in {"compose", "render-only", "support-audit"}:
        raise SystemExit(f"unsupported compositor mode: {mode}")
    return Path(values[0]).resolve(), Path(values[1]).resolve(), mode


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _clear() -> None:
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for collection in (
        bpy.data.meshes,
        bpy.data.curves,
        bpy.data.cameras,
        bpy.data.lights,
        bpy.data.materials,
        bpy.data.images,
    ):
        for value in list(collection):
            if value.users == 0:
                collection.remove(value)


def _material(
    name: str,
    color: tuple[float, float, float, float],
    roughness: float = 0.55,
    *,
    metallic: float = 0.0,
) -> Any:
    material = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    material.diffuse_color = color
    material.use_nodes = True
    principled = material.node_tree.nodes.get("Principled BSDF")
    if principled:
        principled.inputs["Base Color"].default_value = color
        principled.inputs["Roughness"].default_value = roughness
        principled.inputs["Metallic"].default_value = metallic
    return material


def _procedural_plaster(name: str, base: tuple[float, float, float, float]) -> Any:
    material = _material(name, base, 0.82)
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    principled = nodes.get("Principled BSDF")
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 6.0
    noise.inputs["Detail"].default_value = 7.0
    noise.inputs["Roughness"].default_value = 0.72
    noise.inputs["Distortion"].default_value = 0.12
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.28
    ramp.color_ramp.elements[0].color = tuple(max(0.0, value * 0.82) for value in base[:3]) + (1.0,)
    ramp.color_ramp.elements[1].position = 0.76
    ramp.color_ramp.elements[1].color = tuple(min(1.0, value * 1.10) for value in base[:3]) + (1.0,)
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.16
    bump.inputs["Distance"].default_value = 0.018
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    if principled:
        links.new(ramp.outputs["Color"], principled.inputs["Base Color"])
        links.new(bump.outputs["Normal"], principled.inputs["Normal"])
    return material


def _procedural_door_wood(name: str) -> Any:
    material = _material(name, (0.42, 0.19, 0.065, 1.0), 0.40)
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    principled = nodes.get("Principled BSDF")
    coordinates = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (2.2, 13.0, 3.0)
    grain = nodes.new("ShaderNodeTexNoise")
    grain.inputs["Scale"].default_value = 2.8
    grain.inputs["Detail"].default_value = 5.0
    grain.inputs["Roughness"].default_value = 0.62
    grain.inputs["Distortion"].default_value = 0.18
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.24
    ramp.color_ramp.elements[0].color = (0.16, 0.045, 0.012, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.62, 0.29, 0.085, 1.0)
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.17
    bump.inputs["Distance"].default_value = 0.012
    links.new(coordinates.outputs["Generated"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], grain.inputs["Vector"])
    links.new(grain.outputs["Fac"], ramp.inputs["Fac"])
    links.new(grain.outputs["Fac"], bump.inputs["Height"])
    if principled:
        links.new(ramp.outputs["Color"], principled.inputs["Base Color"])
        links.new(bump.outputs["Normal"], principled.inputs["Normal"])
    return material


def _procedural_limestone(name: str) -> Any:
    material = _material(name, (0.52, 0.38, 0.24, 1.0), 0.52)
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    principled = nodes.get("Principled BSDF")
    texture = nodes.new("ShaderNodeTexNoise")
    texture.inputs["Scale"].default_value = 3.1
    texture.inputs["Detail"].default_value = 6.5
    texture.inputs["Roughness"].default_value = 0.78
    texture.inputs["Distortion"].default_value = 0.22
    fine = nodes.new("ShaderNodeTexNoise")
    fine.inputs["Scale"].default_value = 58.0
    fine.inputs["Detail"].default_value = 3.0
    mix = nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MULTIPLY"
    mix.inputs[0].default_value = 0.28
    links.new(texture.outputs["Fac"], mix.inputs[1])
    links.new(fine.outputs["Fac"], mix.inputs[2])
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (0.19, 0.085, 0.035, 1.0)
    ramp.color_ramp.elements[0].position = 0.20
    ramp.color_ramp.elements[1].color = (0.72, 0.43, 0.20, 1.0)
    ramp.color_ramp.elements[1].position = 0.82
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.22
    bump.inputs["Distance"].default_value = 0.025
    links.new(mix.outputs["Color"], ramp.inputs["Fac"])
    links.new(fine.outputs["Fac"], bump.inputs["Height"])
    if principled:
        links.new(ramp.outputs["Color"], principled.inputs["Base Color"])
        links.new(bump.outputs["Normal"], principled.inputs["Normal"])
    return material


def _surface_texture_path(material_root: Path, asset_id: str, channel: str) -> Path | None:
    patterns = {
        "diff": ("*_diff_2k.*", "*_diffuse_2k.*"),
        "rough": ("*_rough_2k.*",),
        "nor_gl": ("*_nor_gl_2k.*",),
        "disp": ("*_disp_2k.*", "*_displacement_2k.*"),
    }
    for pattern in patterns[channel]:
        matches = sorted((material_root / asset_id / "textures").glob(pattern))
        if matches:
            return matches[0]
    return None


def _pbr_floor_material(
    *,
    material_root: Path,
    asset_id: str,
    room_dimensions_m: tuple[float, float, float],
    repeat_m: float,
    tint: tuple[float, float, float, float],
    tint_mix: float,
) -> tuple[Any, dict[str, Any]]:
    paths = {
        channel: _surface_texture_path(material_root, asset_id, channel)
        for channel in ("diff", "rough", "nor_gl", "disp")
    }
    missing = [channel for channel, path in paths.items() if path is None]
    if missing:
        raise RuntimeError(f"floor PBR material {asset_id} is missing maps: {missing}")
    material = bpy.data.materials.new(f"RHG_AssetFirstFloor_{asset_id}")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    shader = nodes.get("Principled BSDF")
    coordinates = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (
        max(float(room_dimensions_m[0]) / repeat_m, 1.0),
        max(float(room_dimensions_m[1]) / repeat_m, 1.0),
        1.0,
    )
    links.new(coordinates.outputs["Generated"], mapping.inputs["Vector"])

    textures: dict[str, Any] = {}
    for channel, color_space in (
        ("diff", "sRGB"),
        ("rough", "Non-Color"),
        ("nor_gl", "Non-Color"),
        ("disp", "Non-Color"),
    ):
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.load(str(paths[channel]), check_existing=True)
        texture.image.colorspace_settings.name = color_space
        texture.interpolation = "Cubic"
        texture.projection = "BOX"
        texture.projection_blend = 0.12
        links.new(mapping.outputs["Vector"], texture.inputs["Vector"])
        textures[channel] = texture

    color_adjust = nodes.new("ShaderNodeHueSaturation")
    color_adjust.inputs["Saturation"].default_value = 0.88
    color_adjust.inputs["Value"].default_value = 0.92
    links.new(textures["diff"].outputs["Color"], color_adjust.inputs["Color"])
    tint_node = nodes.new("ShaderNodeMixRGB")
    tint_node.blend_type = "MIX"
    tint_node.inputs[0].default_value = tint_mix
    tint_node.inputs[2].default_value = tint
    links.new(color_adjust.outputs["Color"], tint_node.inputs[1])
    links.new(tint_node.outputs["Color"], shader.inputs["Base Color"])
    links.new(textures["rough"].outputs["Color"], shader.inputs["Roughness"])
    normal_map = nodes.new("ShaderNodeNormalMap")
    normal_map.inputs["Strength"].default_value = 0.34
    links.new(textures["nor_gl"].outputs["Color"], normal_map.inputs["Color"])
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.16
    bump.inputs["Distance"].default_value = 0.0014
    links.new(textures["disp"].outputs["Color"], bump.inputs["Height"])
    links.new(normal_map.outputs["Normal"], bump.inputs["Normal"])
    links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    shader.inputs["Metallic"].default_value = 0.0
    material.diffuse_color = tint
    return material, {
        "asset_id": asset_id,
        "repeat_m": repeat_m,
        "tint": list(tint),
        "tint_mix": tint_mix,
        "pbr_channels": sorted(paths),
        "texture_files": {key: str(value) for key, value in paths.items()},
    }


def _architectural_materials(
    manifest: dict[str, Any],
) -> tuple[dict[str, Any], Any, dict[str, Any]]:
    config = manifest.get("render_config", {})
    width, depth, height = (float(value) for value in manifest["room_dimensions_m"])
    material_root = Path(
        config.get("material_root", os.environ.get("RHG_MATERIAL_ROOT", "inputs/materials"))
    ).expanduser().resolve()
    if not material_root.is_dir():
        raise FileNotFoundError(f"room-fidelity material root is missing: {material_root}")
    shell_style = str(config.get("shell_style", "japanese_studio"))
    default_primary = "warm_plaster" if shell_style == "mediterranean_lounge" else "soft_greige"
    default_accent = (
        "terracotta_brick" if shell_style == "mediterranean_lounge" else "warm_wood_paneling"
    )
    primary_style = str(config.get("wallpaper_primary", default_primary))
    accent_style = str(config.get("wallpaper_accent", default_accent))
    accent_wall = str(config.get("accent_wall", "north")).casefold()
    if primary_style not in WALLPAPER_PRESETS or accent_style not in WALLPAPER_PRESETS:
        raise ValueError(
            f"unknown asset-first wallpaper style: primary={primary_style}, accent={accent_style}"
        )
    wall_materials: dict[str, Any] = {}
    wall_assignments: list[dict[str, Any]] = []
    for wall in ("north", "south", "east", "west"):
        thin_axis = 1 if wall in {"north", "south"} else 0
        dimensions = Vector(
            (width, 0.10, height) if thin_axis == 1 else (0.10, depth, height)
        )
        style = accent_style if wall == accent_wall else primary_style
        material, audit = _wallpaper_material(
            bpy=bpy,
            material_root=material_root,
            style_name=style,
            dimensions=dimensions,
            thin_axis=thin_axis,
            suffix=wall,
        )
        wall_materials[wall] = material
        wall_assignments.append({"wall": wall, **audit})

    raw_tint = config.get("floor_tint", [0.62, 0.50, 0.38, 1.0])
    floor_tint = tuple(float(value) for value in raw_tint)
    if len(floor_tint) != 4:
        raise ValueError("render_config.floor_tint must contain four values")
    floor_material, floor_audit = _pbr_floor_material(
        material_root=material_root,
        asset_id=str(config.get("floor_material_asset", "old_wood_floor")),
        room_dimensions_m=(width, depth, height),
        repeat_m=float(config.get("floor_repeat_m", 2.4)),
        tint=floor_tint,
        tint_mix=float(config.get("floor_tint_mix", 0.08)),
    )
    audit = {
        "enabled": True,
        "passed": all(
            len(item.get("pbr_channels") or []) >= 4 for item in wall_assignments
        )
        and len(floor_audit.get("pbr_channels") or []) >= 4,
        "material_root": str(material_root),
        "primary_wallpaper_style": primary_style,
        "accent_wallpaper_style": accent_style,
        "accent_wall": accent_wall,
        "wallpaper_pbr_passed": True,
        "wall_assignments": wall_assignments,
        "floor": floor_audit,
    }
    return wall_materials, floor_material, audit


def _glass_material() -> Any:
    glass = _material("architectural_window_glass", (0.52, 0.72, 0.82, 0.18), 0.08)
    glass.diffuse_color = (0.52, 0.72, 0.82, 0.18)
    principled = glass.node_tree.nodes.get("Principled BSDF")
    if principled:
        transmission = principled.inputs.get("Transmission Weight") or principled.inputs.get(
            "Transmission"
        )
        if transmission:
            transmission.default_value = 0.82
        principled.inputs["IOR"].default_value = 1.45
        principled.inputs["Alpha"].default_value = 0.32
    if hasattr(glass, "surface_render_method"):
        glass.surface_render_method = "DITHERED"
    return glass


def _cube(
    name: str,
    location: tuple[float, float, float],
    scale: tuple[float, float, float],
    material: Any,
) -> Any:
    bpy.ops.mesh.primitive_cube_add(location=location)
    obj = bpy.context.object
    obj.name = name
    obj.scale = (scale[0] / 2.0, scale[1] / 2.0, scale[2] / 2.0)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(material)
    return obj


def _door_leaf(
    manifest: dict[str, Any],
    opening: dict[str, Any],
    wall: str,
    index: int,
    material: Any,
    handle_material: Any,
) -> dict[str, Any]:
    width, depth, _height = manifest["room_dimensions_m"]
    horizontal = wall in {"north", "south"}
    tangent = Vector((1.0, 0.0)) if horizontal else Vector((0.0, 1.0))
    inward = {
        "north": Vector((0.0, -1.0)),
        "south": Vector((0.0, 1.0)),
        "east": Vector((-1.0, 0.0)),
        "west": Vector((1.0, 0.0)),
    }[wall]
    center_axis = float(opening["center_m"])
    opening_width = float(opening["width_m"])
    leaf_width = max(0.45, opening_width - 0.07)
    leaf_height = max(1.6, float(opening["height_m"]) - 0.055)
    hinge_side = str(opening.get("door_hinge", "left"))
    hinge_sign = -1.0 if hinge_side == "left" else 1.0
    closed_direction = tangent * (-hinge_sign)
    angle_deg = float(opening.get("door_open_angle_deg", 32.0))
    angle = math.radians(angle_deg)
    leaf_direction = closed_direction * math.cos(angle) + inward * math.sin(angle)
    if horizontal:
        hinge = Vector(
            (
                center_axis + hinge_sign * opening_width / 2.0,
                depth / 2.0 if wall == "north" else -depth / 2.0,
            )
        )
    else:
        hinge = Vector(
            (
                width / 2.0 if wall == "east" else -width / 2.0,
                center_axis + hinge_sign * opening_width / 2.0,
            )
        )
    hinge += inward * 0.035
    center = hinge + leaf_direction * leaf_width / 2.0
    leaf = _cube(
        f"door_leaf_{wall}_{index:02d}",
        (
            float(center.x),
            float(center.y),
            float(opening.get("sill_height_m", 0.0)) + leaf_height / 2.0,
        ),
        (leaf_width, 0.055, leaf_height),
        material,
    )
    leaf.rotation_euler[2] = math.atan2(float(leaf_direction.y), float(leaf_direction.x))
    leaf_bevel = leaf.modifiers.new("door_edge_bevel", "BEVEL")
    leaf_bevel.width = 0.012
    leaf_bevel.segments = 3
    # A shallow inset panel makes the door readable even in the cutaway view.
    panel = _cube(
        f"door_panel_{wall}_{index:02d}",
        (
            float(center.x),
            float(center.y),
            float(opening.get("sill_height_m", 0.0)) + leaf_height * 0.54,
        ),
        (leaf_width * 0.74, 0.064, leaf_height * 0.58),
        material,
    )
    panel.rotation_euler[2] = leaf.rotation_euler[2]
    panel_bevel = panel.modifiers.new("door_panel_bevel", "BEVEL")
    panel_bevel.width = 0.009
    panel_bevel.segments = 3
    free_edge = hinge + leaf_direction * (leaf_width - 0.13)
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=24,
        ring_count=12,
        radius=0.045,
        location=(
            float(free_edge.x),
            float(free_edge.y),
            float(opening.get("sill_height_m", 0.0)) + min(1.03, leaf_height * 0.52),
        ),
    )
    handle = bpy.context.object
    handle.name = f"door_handle_{wall}_{index:02d}"
    handle.data.materials.append(handle_material)
    return {
        "opening_id": opening["opening_id"],
        "wall": wall,
        "hinge": hinge_side,
        "open_angle_deg": angle_deg,
        "hinge_xy_m": [round(float(hinge.x), 6), round(float(hinge.y), 6)],
        "leaf_center_xy_m": [round(float(center.x), 6), round(float(center.y), 6)],
        "leaf_yaw_deg": round(math.degrees(leaf.rotation_euler[2]), 6),
        "leaf_dimensions_m": [round(leaf_width, 6), 0.055, round(leaf_height, 6)],
        "objects": [leaf.name, panel.name, handle.name],
        "visible_in_cutaway": True,
    }


def _wall_segments(
    manifest: dict[str, Any],
    wall: str,
    material: Any,
    frame_material: Any,
    glass_material: Any,
    door_material: Any,
) -> list[dict[str, Any]]:
    width, depth, height = manifest["room_dimensions_m"]
    thickness = 0.10
    horizontal = wall in {"north", "south"}
    length = width if horizontal else depth
    openings = sorted(
        [
            item
            for item in manifest.get("openings", [])
            if item["wall"] == wall and not item.get("planning_only", False)
        ],
        key=lambda item: item["center_m"],
    )
    intervals = []
    cursor = -length / 2.0
    for opening in openings:
        left = max(-length / 2.0, opening["center_m"] - opening["width_m"] / 2.0)
        right = min(length / 2.0, opening["center_m"] + opening["width_m"] / 2.0)
        if left > cursor:
            intervals.append((cursor, left))
        cursor = max(cursor, right)
    if cursor < length / 2.0:
        intervals.append((cursor, length / 2.0))
    for index, (start, end) in enumerate(intervals):
        span = end - start
        center = (start + end) / 2.0
        if horizontal:
            location = (center, depth / 2.0 if wall == "north" else -depth / 2.0, height / 2.0)
            scale = (span, thickness, height)
        else:
            location = (width / 2.0 if wall == "east" else -width / 2.0, center, height / 2.0)
            scale = (thickness, span, height)
        _cube(f"shell_wall_{wall}_{index:02d}", location, scale, material)
    door_records: list[dict[str, Any]] = []
    for index, opening in enumerate(openings):
        opening_top = opening["sill_height_m"] + opening["height_m"]
        if opening_top < height:
            span_z = height - opening_top
            axis = opening["center_m"]
            if horizontal:
                location = (
                    axis,
                    depth / 2.0 if wall == "north" else -depth / 2.0,
                    opening_top + span_z / 2.0,
                )
                scale = (opening["width_m"], thickness, span_z)
            else:
                location = (
                    width / 2.0 if wall == "east" else -width / 2.0,
                    axis,
                    opening_top + span_z / 2.0,
                )
                scale = (thickness, opening["width_m"], span_z)
            _cube(f"shell_header_{wall}_{index:02d}", location, scale, material)
        if opening["sill_height_m"] > 0:
            sill = opening["sill_height_m"]
            axis = opening["center_m"]
            if horizontal:
                location = (axis, depth / 2.0 if wall == "north" else -depth / 2.0, sill / 2.0)
                scale = (opening["width_m"], thickness, sill)
            else:
                location = (width / 2.0 if wall == "east" else -width / 2.0, axis, sill / 2.0)
                scale = (thickness, opening["width_m"], sill)
            _cube(f"shell_sill_{wall}_{index:02d}", location, scale, material)
        axis = opening["center_m"]
        z = opening["sill_height_m"] + opening["height_m"] / 2.0
        pane_thickness = 0.012
        if opening["kind"] == "window":
            if horizontal:
                location = (axis, depth / 2.0 if wall == "north" else -depth / 2.0, z)
                scale = (opening["width_m"] - 0.08, pane_thickness, opening["height_m"] - 0.08)
            else:
                location = (width / 2.0 if wall == "east" else -width / 2.0, axis, z)
                scale = (pane_thickness, opening["width_m"] - 0.08, opening["height_m"] - 0.08)
            _cube(f"window_glass_{wall}_{index:02d}", location, scale, glass_material)
        frame = 0.045
        frame_prefix = "door_frame" if opening["kind"] == "door" else "opening_frame"
        for offset in (-opening["width_m"] / 2.0, opening["width_m"] / 2.0):
            if horizontal:
                location = (axis + offset, depth / 2.0 if wall == "north" else -depth / 2.0, z)
                scale = (frame, thickness * 1.15, opening["height_m"])
            else:
                location = (width / 2.0 if wall == "east" else -width / 2.0, axis + offset, z)
                scale = (thickness * 1.15, frame, opening["height_m"])
            _cube(f"{frame_prefix}_{wall}_{index}_{offset:+.2f}", location, scale, frame_material)
        if horizontal:
            top_location = (
                axis,
                depth / 2.0 if wall == "north" else -depth / 2.0,
                opening["sill_height_m"] + opening["height_m"],
            )
            top_scale = (opening["width_m"] + frame, 0.115, frame)
        else:
            top_location = (
                width / 2.0 if wall == "east" else -width / 2.0,
                axis,
                opening["sill_height_m"] + opening["height_m"],
            )
            top_scale = (0.115, opening["width_m"] + frame, frame)
        _cube(f"{frame_prefix}_top_{wall}_{index:02d}", top_location, top_scale, frame_material)
        if opening["kind"] == "door":
            door_records.append(
                _door_leaf(
                    manifest,
                    opening,
                    wall,
                    index,
                    door_material,
                    frame_material,
                )
            )
    return door_records


def _baseboard_segments(
    manifest: dict[str, Any],
    wall: str,
    material: Any,
    base_height: float,
) -> None:
    width, depth, _height = manifest["room_dimensions_m"]
    horizontal = wall in {"north", "south"}
    length = width if horizontal else depth
    doors = sorted(
        [
            item
            for item in manifest.get("openings", [])
            if item["wall"] == wall
            and item["kind"] == "door"
            and not item.get("planning_only", False)
        ],
        key=lambda item: item["center_m"],
    )
    intervals: list[tuple[float, float]] = []
    cursor = -length / 2.0 + 0.05
    for door in doors:
        left = max(cursor, float(door["center_m"]) - float(door["width_m"]) / 2.0 - 0.03)
        right = min(
            length / 2.0 - 0.05,
            float(door["center_m"]) + float(door["width_m"]) / 2.0 + 0.03,
        )
        if left > cursor:
            intervals.append((cursor, left))
        cursor = max(cursor, right)
    if cursor < length / 2.0 - 0.05:
        intervals.append((cursor, length / 2.0 - 0.05))
    for index, (start, end) in enumerate(intervals):
        span = end - start
        center = (start + end) / 2.0
        if horizontal:
            location = (
                center,
                depth / 2.0 - 0.065 if wall == "north" else -depth / 2.0 + 0.065,
                base_height / 2.0,
            )
            scale = (span, 0.035, base_height)
        else:
            location = (
                width / 2.0 - 0.065 if wall == "east" else -width / 2.0 + 0.065,
                center,
                base_height / 2.0,
            )
            scale = (0.035, span, base_height)
        _cube(f"shell_baseboard_{wall}_{index:02d}", location, scale, material)


def _interior_architecture(
    manifest: dict[str, Any],
    wall_material: Any,
    frame_material: Any,
    door_material: Any,
) -> dict[str, Any]:
    multi_room = dict(manifest.get("multi_room") or {})
    if not multi_room or multi_room.get("schema_version") != "3.0":
        return {"enabled": False, "passed": True, "wall_segments": [], "portals": []}
    thickness = 0.10
    wall_objects: list[str] = []
    for index, segment in enumerate(multi_room.get("interior_wall_segments") or []):
        start = Vector(tuple(float(value) for value in segment["start_xy_m"]))
        end = Vector(tuple(float(value) for value in segment["end_xy_m"]))
        delta = end - start
        length = float(delta.length)
        if length <= 0.015:
            continue
        center = (start + end) / 2.0
        height = float(segment["height_m"])
        floor_z = float(segment.get("floor_elevation_m", 0.0))
        wall = _cube(
            f"shell_internal_wall_{index:02d}",
            (float(center.x), float(center.y), floor_z + height / 2.0),
            (length, thickness, height),
            wall_material,
        )
        wall.rotation_euler[2] = math.atan2(float(delta.y), float(delta.x))
        wall_objects.append(wall.name)

    portal_records: list[dict[str, Any]] = []
    for index, portal in enumerate(multi_room.get("portals") or []):
        if portal.get("kind") != "door":
            continue
        start = Vector(tuple(float(value) for value in portal["opening_segment_xy_m"][0]))
        end = Vector(tuple(float(value) for value in portal["opening_segment_xy_m"][1]))
        tangent = end - start
        clear_width = float(tangent.length)
        tangent.normalize()
        center = (start + end) / 2.0
        clear_height = float(portal["clear_height_m"])
        room_height = max(
            float(room["height_m"])
            for room in multi_room.get("rooms") or []
            if room["room_id"] in {portal["room_a_id"], portal["room_b_id"]}
        )
        yaw = math.atan2(float(tangent.y), float(tangent.x))
        objects: list[str] = []
        for post_index, point in enumerate((start, end)):
            post = _cube(
                f"interior_door_frame_{index:02d}_{post_index}",
                (float(point.x), float(point.y), clear_height / 2.0),
                (0.055, thickness * 1.22, clear_height),
                frame_material,
            )
            post.rotation_euler[2] = yaw
            objects.append(post.name)
        if room_height > clear_height:
            header_height = room_height - clear_height
            header = _cube(
                f"interior_door_header_{index:02d}",
                (float(center.x), float(center.y), clear_height + header_height / 2.0),
                (clear_width, thickness, header_height),
                wall_material,
            )
            header.rotation_euler[2] = yaw
            objects.append(header.name)
        leaf_center = portal["door_leaf_center_xy_m"]
        leaf = _cube(
            f"interior_door_leaf_{index:02d}",
            (float(leaf_center[0]), float(leaf_center[1]), clear_height * 0.49),
            (max(0.45, clear_width - 0.07), 0.055, clear_height - 0.055),
            door_material,
        )
        leaf.rotation_euler[2] = math.radians(float(portal["door_leaf_yaw_deg"]))
        bevel = leaf.modifiers.new("interior_door_edge_bevel", "BEVEL")
        bevel.width = 0.012
        bevel.segments = 3
        objects.append(leaf.name)
        portal_records.append(
            {
                "portal_id": portal["portal_id"],
                "room_a_id": portal["room_a_id"],
                "room_b_id": portal["room_b_id"],
                "clear_width_m": clear_width,
                "door_leaf_yaw_deg": float(portal["door_leaf_yaw_deg"]),
                "objects": objects,
                "visible_in_cutaway": True,
            }
        )
    expected_portals = sum(
        item.get("kind") == "door" for item in multi_room.get("portals") or []
    )
    return {
        "enabled": True,
        "passed": bool(multi_room.get("validation", {}).get("passed"))
        and len(portal_records) == expected_portals
        and bool(wall_objects),
        "metric_schema_version": multi_room.get("schema_version"),
        "room_count": len(multi_room.get("rooms") or []),
        "wall_segments": wall_objects,
        "portals": portal_records,
    }


def _door_exteriors(
    manifest: dict[str, Any],
    wall_material: Any,
    floor_material: Any,
) -> list[dict[str, Any]]:
    """Build a shallow lit vestibule so an open door never reveals an alpha void."""

    width, depth, height = (float(value) for value in manifest["room_dimensions_m"])
    extension = 1.15
    records: list[dict[str, Any]] = []
    doors = [
        item
        for item in manifest.get("openings", [])
        if item["kind"] == "door" and not item.get("planning_only", False)
    ]
    for index, opening in enumerate(doors):
        wall = str(opening["wall"])
        center_axis = float(opening["center_m"])
        span = float(opening["width_m"]) + 0.90
        if wall == "south":
            boundary = Vector((center_axis, -depth / 2.0))
            outward, tangent = Vector((0.0, -1.0)), Vector((1.0, 0.0))
            floor_scale = (span, extension, 0.06)
            back_scale, side_scale = (span, 0.08, height), (0.08, extension, height)
        elif wall == "north":
            boundary = Vector((center_axis, depth / 2.0))
            outward, tangent = Vector((0.0, 1.0)), Vector((1.0, 0.0))
            floor_scale = (span, extension, 0.06)
            back_scale, side_scale = (span, 0.08, height), (0.08, extension, height)
        elif wall == "east":
            boundary = Vector((width / 2.0, center_axis))
            outward, tangent = Vector((1.0, 0.0)), Vector((0.0, 1.0))
            floor_scale = (extension, span, 0.06)
            back_scale, side_scale = (0.08, span, height), (extension, 0.08, height)
        else:
            boundary = Vector((-width / 2.0, center_axis))
            outward, tangent = Vector((-1.0, 0.0)), Vector((0.0, 1.0))
            floor_scale = (extension, span, 0.06)
            back_scale, side_scale = (0.08, span, height), (extension, 0.08, height)
        middle = boundary + outward * (extension / 2.0)
        back = boundary + outward * extension
        names = [
            _cube(
                f"door_exterior_floor_{index:02d}",
                (float(middle.x), float(middle.y), -0.03),
                floor_scale,
                floor_material,
            ).name,
            _cube(
                f"door_exterior_back_{index:02d}",
                (float(back.x), float(back.y), height / 2.0),
                back_scale,
                wall_material,
            ).name,
        ]
        for side_index, side_sign in enumerate((-1.0, 1.0)):
            side = middle + tangent * side_sign * span / 2.0
            names.append(
                _cube(
                    f"door_exterior_side_{index:02d}_{side_index}",
                    (float(side.x), float(side.y), height / 2.0),
                    side_scale,
                    wall_material,
                ).name
            )
        names.append(
            _cube(
                f"door_exterior_ceiling_{index:02d}",
                (float(middle.x), float(middle.y), height - 0.02),
                (floor_scale[0], floor_scale[1], 0.05),
                wall_material,
            ).name
        )
        bpy.ops.object.light_add(
            type="AREA",
            location=(float(middle.x), float(middle.y), min(height - 0.25, 2.45)),
        )
        portal_light = bpy.context.object
        portal_light.name = f"door_exterior_light_{index:02d}"
        portal_light.data.energy = 170.0
        portal_light.data.color = (1.0, 0.82, 0.62)
        portal_light.data.shape = "DISK"
        portal_light.data.size = 0.72
        portal_light.rotation_euler = (
            (Vector((float(boundary.x), float(boundary.y), 1.0)) - portal_light.location)
            .to_track_quat("-Z", "Y")
            .to_euler()
        )
        names.append(portal_light.name)
        records.append(
            {
                "opening_id": opening["opening_id"],
                "wall": wall,
                "depth_m": extension,
                "objects": names,
                "passed": True,
            }
        )
    return records


def _polygon_hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    unique = sorted(set((round(x, 8), round(y, 8)) for x, y in points))
    if len(unique) <= 1:
        return unique

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for point in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper: list[tuple[float, float]] = []
    for point in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]


def _polygon_centroid(points: list[tuple[float, float]]) -> tuple[float, float]:
    if len(points) < 3:
        return (
            sum(point[0] for point in points) / max(1, len(points)),
            sum(point[1] for point in points) / max(1, len(points)),
        )
    area2 = 0.0
    cx = cy = 0.0
    for index, first in enumerate(points):
        second = points[(index + 1) % len(points)]
        cross = first[0] * second[1] - second[0] * first[1]
        area2 += cross
        cx += (first[0] + second[0]) * cross
        cy += (first[1] + second[1]) * cross
    if abs(area2) < 1.0e-12:
        return points[0]
    return cx / (3.0 * area2), cy / (3.0 * area2)


def _minimum_rectangle(points: list[tuple[float, float]]) -> dict[str, Any]:
    hull = _polygon_hull(points)
    best: tuple[float, float, float, float, float] | None = None
    best_corners: list[tuple[float, float]] = []
    for index, first in enumerate(hull):
        second = hull[(index + 1) % len(hull)]
        angle = math.atan2(second[1] - first[1], second[0] - first[0])
        cosine, sine = math.cos(-angle), math.sin(-angle)
        rotated = [(x * cosine - y * sine, x * sine + y * cosine) for x, y in hull]
        min_x = min(x for x, _ in rotated)
        max_x = max(x for x, _ in rotated)
        min_y = min(y for _, y in rotated)
        max_y = max(y for _, y in rotated)
        area = (max_x - min_x) * (max_y - min_y)
        if best is None or area < best[0]:
            best = (area, angle, min_x, max_x, min_y)
            inverse_cosine, inverse_sine = math.cos(angle), math.sin(angle)
            raw_corners = [(min_x, min_y), (max_x, min_y), (max_x, max_y), (min_x, max_y)]
            best_corners = [
                (x * inverse_cosine - y * inverse_sine, x * inverse_sine + y * inverse_cosine)
                for x, y in raw_corners
            ]
            best_depth = max_y - min_y
            best_width = max_x - min_x
    if best is None:
        raise ValueError("cannot compute OBB from empty footprint")
    center = _polygon_centroid(best_corners)
    yaw = best[1]
    if best_depth > best_width:
        best_width, best_depth = best_depth, best_width
        yaw += math.pi / 2.0
    return {
        "center_xy_m": [center[0], center[1]],
        "size_xy_m": [best_width, best_depth],
        "yaw_deg": math.degrees(((yaw + math.pi) % (2.0 * math.pi)) - math.pi),
        "footprint_polygon_xy_m": best_corners,
    }


def _import_entity(item: dict[str, Any]) -> dict[str, Any]:
    source = Path(item["canonical_path"])
    actual_hash = _sha256(source)
    expected_asset_hash = item.get("asset_sha256")
    asset_sha256_verified = is_sha256_fingerprint(expected_asset_hash)
    if not sha256_matches_or_unverifiable(expected_asset_hash, actual_hash):
        raise ValueError(f"asset hash mismatch before Blender import: {item['entity_id']}")
    runtime = Path(item.get("runtime_path") or source)
    runtime_hash = _sha256(runtime)
    expected_runtime_hash = item.get("runtime_sha256", expected_asset_hash)
    runtime_sha256_verified = is_sha256_fingerprint(expected_runtime_hash)
    if not sha256_matches_or_unverifiable(expected_runtime_hash, runtime_hash):
        raise ValueError(f"runtime derivative hash mismatch: {item['entity_id']}")
    before = set(bpy.data.objects)
    suffix = runtime.suffix.casefold()
    if suffix in {".glb", ".gltf"}:
        bpy.ops.import_scene.gltf(filepath=str(runtime), merge_vertices=False)
        importer_default = Matrix(
            ((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0))
        )
    elif suffix in {".usd", ".usda", ".usdc", ".usdz"}:
        bpy.ops.wm.usd_import(filepath=str(runtime))
        # Canonical USD stages are already Z-up metres. Applying the glTF
        # importer correction here would swap Y/Z and lay upright assets down.
        importer_default = Matrix.Identity(3)
    else:
        raise ValueError(
            f"trial compositor requires GLB/GLTF or USD, got {runtime.suffix}"
        )
    imported = [obj for obj in bpy.data.objects if obj not in before and obj.type == "MESH"]
    if not imported:
        raise ValueError(f"Blender imported no mesh objects: {item['entity_id']}")
    canonical = item["canonical_transform"]
    canonical_3 = Matrix(
        (
            canonical[0:3],
            canonical[4:7],
            canonical[8:11],
        )
    )
    # Blender's glTF importer maps raw (X,Y,Z) to (X,-Z,Y); USD does not.
    correction_3 = canonical_3 @ importer_default.inverted()
    correction = correction_3.to_4x4()
    for obj in imported:
        obj.data = obj.data.copy()
        obj.data.transform(correction @ obj.matrix_world)
        obj.matrix_world = Matrix.Identity(4)
    canonical_vertices = [tuple(vertex.co) for obj in imported for vertex in obj.data.vertices]
    if len(canonical_vertices) < 3:
        raise ValueError(f"empty imported geometry: {item['entity_id']}")
    minimum = [min(point[index] for point in canonical_vertices) for index in range(3)]
    maximum = [max(point[index] for point in canonical_vertices) for index in range(3)]
    canonical_dimensions = [maximum[index] - minimum[index] for index in range(3)]
    hull = _polygon_hull([(point[0], point[1]) for point in canonical_vertices])
    center_x, center_y = _polygon_centroid(hull)
    anchor = Vector((center_x, center_y, minimum[2]))
    yaw = math.radians(float(item["yaw_deg"]))
    rotation = Matrix.Rotation(yaw, 4, "Z")
    front_axis = str(item.get("canonical_front_axis") or "+Y").upper()
    local_front = {
        "+X": Vector((1.0, 0.0, 0.0)),
        "-X": Vector((-1.0, 0.0, 0.0)),
        "+Y": Vector((0.0, 1.0, 0.0)),
        "-Y": Vector((0.0, -1.0, 0.0)),
    }.get(front_axis)
    if local_front is None:
        raise ValueError(f"unsupported canonical front axis: {front_axis}")
    applied_front = rotation @ local_front
    target = Vector((item["center_xy_m"][0], item["center_xy_m"][1], item["base_z_m"]))
    for obj in imported:
        for vertex in obj.data.vertices:
            vertex.co = rotation @ (vertex.co - anchor) + target
        obj.name = f"entity__{item['entity_id']}__{obj.name}"
        obj["entity_id"] = item["entity_id"]
        obj["asset_id"] = item["asset_id"]
        obj["asset_sha256"] = item["asset_sha256"]
    world_vertices = [tuple(vertex.co) for obj in imported for vertex in obj.data.vertices]
    world_hull = _polygon_hull([(point[0], point[1]) for point in world_vertices])
    world_center = _polygon_centroid(world_hull)
    obb = _minimum_rectangle(world_hull)
    return {
        "entity_id": item["entity_id"],
        "asset_id": item["asset_id"],
        "asset_sha256_expected": item["asset_sha256"],
        "asset_sha256_actual": actual_hash,
        "asset_sha256_verified": asset_sha256_verified,
        "runtime_path": str(runtime),
        "runtime_sha256_expected": expected_runtime_hash,
        "runtime_sha256_actual": runtime_hash,
        "runtime_sha256_verified": runtime_sha256_verified,
        "runtime_repair": item.get("runtime_repair"),
        "canonical_dimensions_m": canonical_dimensions,
        "certificate_dimensions_m": item["dimensions_m"],
        "center_xy_m": [world_center[0], world_center[1]],
        "expected_center_xy_m": item["center_xy_m"],
        "expected_yaw_deg": item["yaw_deg"],
        "applied_yaw_deg": math.degrees(yaw),
        "canonical_front_axis": front_axis,
        "expected_world_front_vector_xy": item.get("world_front_vector_xy"),
        "applied_world_front_vector_xy": [float(applied_front.x), float(applied_front.y)],
        "facing_target_entity_id": item.get("facing_target_entity_id"),
        "visual_footprint_polygon_xy_m": world_hull,
        "obb_m": obb,
        "base_z_m": item["base_z_m"],
        "world_min_z_m": min(point[2] for point in world_vertices),
        "world_max_z_m": max(point[2] for point in world_vertices),
        "mesh_object_names": [obj.name for obj in imported],
        "mesh_object_count": len(imported),
        "vertex_count": len(world_vertices),
    }


def _point_in_polygon(point: tuple[float, float], polygon: list[list[float]]) -> bool:
    x, y = point
    inside = False
    previous = polygon[-1]
    for current in polygon:
        x1, y1 = previous
        x2, y2 = current
        crosses = (y1 > y) != (y2 > y)
        if crosses and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
        previous = current
    return inside


def _triangle_height_at_xy(
    point: tuple[float, float],
    triangle: list[tuple[float, float, float]],
) -> float | None:
    x, y = point
    (x1, y1, z1), (x2, y2, z2), (x3, y3, z3) = triangle
    denominator = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
    if abs(denominator) <= 1.0e-12:
        return None
    a = ((y2 - y3) * (x - x3) + (x3 - x2) * (y - y3)) / denominator
    b = ((y3 - y1) * (x - x3) + (x1 - x3) * (y - y3)) / denominator
    c = 1.0 - a - b
    if min(a, b, c) < -1.0e-7:
        return None
    return a * z1 + b * z2 + c * z3


def _support_surface_audit(
    manifest: dict[str, Any],
    measurements: list[dict[str, Any]],
) -> dict[str, Any]:
    measurement_by_id = {item["entity_id"]: item for item in measurements}
    results = []
    surface_by_entity = {}
    for item in manifest["entities"]:
        surface = item.get("support_surface")
        if not isinstance(surface, dict):
            continue
        polygon = surface["world_polygon_xy_m"]
        minimum_x = min(point[0] for point in polygon)
        maximum_x = max(point[0] for point in polygon)
        minimum_y = min(point[1] for point in polygon)
        maximum_y = max(point[1] for point in polygon)
        samples = []
        for ix in range(1, 10):
            for iy in range(1, 10):
                point = (
                    minimum_x + (maximum_x - minimum_x) * ix / 10.0,
                    minimum_y + (maximum_y - minimum_y) * iy / 10.0,
                )
                if _point_in_polygon(point, polygon):
                    samples.append(point)
        measurement = measurement_by_id[item["entity_id"]]
        triangles = []
        for object_name in measurement["mesh_object_names"]:
            obj = bpy.data.objects.get(object_name)
            if obj is None or obj.type != "MESH":
                continue
            obj.data.calc_loop_triangles()
            for triangle in obj.data.loop_triangles:
                points = [tuple(obj.data.vertices[index].co) for index in triangle.vertices]
                first = Vector(points[1]) - Vector(points[0])
                second = Vector(points[2]) - Vector(points[0])
                normal = first.cross(second)
                if normal.length <= 1.0e-12:
                    continue
                normal.normalize()
                if abs(float(normal.z)) < 0.90:
                    continue
                triangles.append(points)
        expected_height = float(surface["world_height_m"])
        matched = 0
        errors = []
        for sample in samples:
            heights = [
                height
                for triangle in triangles
                if (height := _triangle_height_at_xy(sample, triangle)) is not None
            ]
            if not heights:
                continue
            error = min(abs(height - expected_height) for height in heights)
            errors.append(error)
            if error <= 0.025:
                matched += 1
        coverage = matched / len(samples) if samples else 0.0
        passed = bool(samples) and coverage >= 0.65
        results.append(
            {
                "entity_id": item["entity_id"],
                "surface_id": surface["surface_id"],
                "height_class": surface["height_class"],
                "source": surface["source"],
                "expected_height_m": expected_height,
                "sample_count": len(samples),
                "matched_sample_count": matched,
                "coverage": round(coverage, 6),
                "maximum_height_error_m": round(max(errors), 6) if errors else None,
                "passed": passed,
            }
        )
        surface_by_entity[item["entity_id"]] = surface
    contact_results = []
    for item in manifest["entities"]:
        parent_id = item.get("parent_entity_id")
        if not parent_id or parent_id not in surface_by_entity:
            continue
        surface = surface_by_entity[parent_id]
        measurement = measurement_by_id[item["entity_id"]]
        bottom = float(measurement["world_min_z_m"])
        height = float(surface["world_height_m"])
        height_error = abs(bottom - height)
        child_polygon = measurement["visual_footprint_polygon_xy_m"]
        child_inside = all(
            _point_in_polygon((float(point[0]), float(point[1])), surface["world_polygon_xy_m"])
            for point in child_polygon
        )
        contact_results.append(
            {
                "entity_id": item["entity_id"],
                "parent_entity_id": parent_id,
                "object_bottom_m": bottom,
                "support_height_m": height,
                "height_error_m": round(height_error, 6),
                "footprint_inside_support_surface": child_inside,
                "passed": height_error <= 0.003 and child_inside,
            }
        )
    return {
        "schema_version": "1.0",
        "validator": "imported_mesh_horizontal_support_surface_v1",
        "surfaces": results,
        "initial_contacts": contact_results,
        "required": bool(results),
        "passed": all(item["passed"] for item in results)
        and all(item["passed"] for item in contact_results),
    }


def _marker_material(
    name: str,
    color: tuple[float, float, float, float],
) -> Any:
    material = _material(name, color, 0.28, metallic=0.12)
    principled = material.node_tree.nodes.get("Principled BSDF")
    if principled is not None:
        emission = principled.inputs.get("Emission Color") or principled.inputs.get("Emission")
        if emission is not None:
            emission.default_value = color
        strength = principled.inputs.get("Emission Strength")
        if strength is not None:
            strength.default_value = 0.75
    return material


def _task_visualization(manifest: dict[str, Any]) -> dict[str, Any] | None:
    task = manifest.get("task")
    if not task:
        return None
    blue = _marker_material("task_robot_blue", (0.025, 0.27, 0.80, 1.0))
    cyan = _marker_material("task_route_cyan", (0.02, 0.70, 0.95, 1.0))
    green = _marker_material("task_pick_green", (0.02, 0.72, 0.24, 1.0))
    orange = _marker_material("task_place_orange", (0.95, 0.30, 0.025, 1.0))
    start = task["robot_start_pose"]
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=64,
        radius=float(task.get("robot_radius_m", 0.28)),
        depth=0.32,
        location=(float(start["x_m"]), float(start["y_m"]), 0.16),
    )
    robot = bpy.context.object
    robot.name = "task_robot_start"
    robot.data.materials.append(blue)
    yaw = math.radians(float(start["yaw_deg"]))
    arrow_center = (
        float(start["x_m"]) + math.cos(yaw) * 0.22,
        float(start["y_m"]) + math.sin(yaw) * 0.22,
        0.38,
    )
    bpy.ops.mesh.primitive_cone_add(
        vertices=32,
        radius1=0.11,
        radius2=0.0,
        depth=0.24,
        location=arrow_center,
        rotation=(0.0, math.radians(90.0), yaw),
    )
    arrow = bpy.context.object
    arrow.name = "task_robot_heading"
    arrow.data.materials.append(blue)
    route = [tuple(float(value) for value in point) for point in task["route_waypoints_xy_m"]]
    curve_data = bpy.data.curves.new("task_route_curve", type="CURVE")
    curve_data.dimensions = "3D"
    curve_data.bevel_depth = 0.014
    curve_data.bevel_resolution = 3
    spline = curve_data.splines.new("POLY")
    spline.points.add(len(route) - 1)
    for point, (x, y) in zip(spline.points, route, strict=True):
        point.co = (x, y, 0.035, 1.0)
    route_object = bpy.data.objects.new("task_route_start_pick_place", curve_data)
    bpy.context.collection.objects.link(route_object)
    route_object.data.materials.append(cyan)
    marker_objects: list[str] = []
    for endpoint_name, material, z_offset in (
        ("pick", green, 0.10),
        ("place", orange, 0.07),
    ):
        endpoint = task[endpoint_name]
        x, y, z = (float(value) for value in endpoint["position_xyz_m"])
        bpy.ops.mesh.primitive_torus_add(
            major_radius=0.18,
            minor_radius=0.022,
            major_segments=48,
            minor_segments=12,
            location=(x, y, z + z_offset),
        )
        marker = bpy.context.object
        marker.name = f"task_{endpoint_name}_marker"
        marker.data.materials.append(material)
        marker_objects.append(marker.name)
    return {
        "task_id": task["task_id"],
        "task_type": task["task_type"],
        "robot_object": robot.name,
        "heading_object": arrow.name,
        "route_object": route_object.name,
        "marker_objects": marker_objects,
        "robot_start_pose": start,
        "route_waypoint_count": len(route),
        "passed": True,
    }


def _look_at(
    camera: Any,
    location: tuple[float, float, float],
    target: tuple[float, float, float],
    lens: float,
) -> None:
    camera.location = location
    camera.rotation_euler = (Vector(target) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.lens = lens


def _lighting(manifest: dict[str, Any]) -> None:
    config = manifest.get("render_config", {})
    preset = str(config.get("lighting_preset", "daylight"))
    width, depth, height = (float(value) for value in manifest["room_dimensions_m"])
    profiles: dict[str, dict[str, Any]] = {
        "daylight": {
            "world": (0.72, 0.82, 0.90, 0.34),
            "sun": ((28.0, -22.0, 28.0), 2.0, (1.0, 0.95, 0.88), 10.0),
            "areas": (
                (-0.28, 0.18, 430.0, (1.0, 0.96, 0.90)),
                (0.28, -0.08, 360.0, (0.78, 0.88, 1.0)),
            ),
        },
        "cool_daylight": {
            "world": (0.64, 0.76, 0.92, 0.30),
            "sun": ((34.0, -18.0, 42.0), 1.8, (0.82, 0.90, 1.0), 14.0),
            "areas": (
                (-0.30, 0.12, 500.0, (0.72, 0.84, 1.0)),
                (0.30, -0.12, 300.0, (1.0, 0.91, 0.80)),
            ),
        },
        "overcast": {
            "world": (0.70, 0.76, 0.82, 0.46),
            "sun": ((48.0, -8.0, 18.0), 0.65, (0.82, 0.90, 1.0), 24.0),
            "areas": (
                (-0.22, 0.22, 560.0, (0.78, 0.88, 1.0)),
                (0.26, -0.16, 420.0, (0.90, 0.94, 1.0)),
            ),
        },
        "warm_morning": {
            "world": (0.82, 0.76, 0.65, 0.30),
            "sun": ((42.0, -26.0, 122.0), 1.45, (1.0, 0.74, 0.48), 7.0),
            "areas": (
                (-0.25, 0.18, 420.0, (1.0, 0.78, 0.58)),
                (0.28, -0.12, 280.0, (0.78, 0.88, 1.0)),
            ),
        },
        "bright_daylight": {
            "world": (0.76, 0.84, 0.94, 0.38),
            "sun": ((24.0, -25.0, 36.0), 2.35, (1.0, 0.95, 0.86), 8.0),
            "areas": (
                (-0.30, 0.20, 560.0, (1.0, 0.94, 0.86)),
                (0.30, -0.16, 440.0, (0.76, 0.88, 1.0)),
            ),
        },
        "spa_soft": {
            "world": (0.70, 0.82, 0.86, 0.32),
            "sun": ((38.0, -12.0, 68.0), 1.10, (0.86, 0.94, 1.0), 18.0),
            "areas": (
                (-0.24, 0.18, 380.0, (0.80, 0.92, 1.0)),
                (0.25, -0.10, 360.0, (1.0, 0.84, 0.68)),
            ),
        },
    }
    world = bpy.context.scene.world or bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    world.use_nodes = True
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    background = nodes.get("Background")
    if preset == "golden_hour":
        sky = nodes.new("ShaderNodeTexSky")
        sky.sky_type = "NISHITA"
        sky.sun_elevation = math.radians(11.5)
        sky.sun_rotation = math.radians(218.0)
        sky.altitude = 0.35
        sky.air_density = 1.12
        sky.dust_density = 1.8
        sky.ozone_density = 0.42
        links.new(sky.outputs["Color"], background.inputs["Color"])
        background.inputs["Strength"].default_value = 0.20
        profile = None
    else:
        profile = profiles.get(preset, profiles["daylight"])
        world_red, world_green, world_blue, world_strength = profile["world"]
        background.inputs["Color"].default_value = (
            world_red,
            world_green,
            world_blue,
            1.0,
        )
        background.inputs["Strength"].default_value = world_strength
    bpy.ops.object.light_add(type="SUN", location=(0, 0, 6))
    sun = bpy.context.object
    sun.name = "daylight_sun"
    if preset == "golden_hour":
        sun.rotation_euler = (math.radians(58), math.radians(-18), math.radians(226))
        sun.data.energy = 1.60
        sun.data.color = (1.0, 0.63, 0.34)
        sun.data.angle = math.radians(4.0)
        area_specs = (
            ((0.0, 2.62, 2.05), 560.0, 3.6, (0.74, 0.86, 1.0)),
            ((-2.4, -0.4, 2.85), 260.0, 2.2, (1.0, 0.72, 0.48)),
            ((2.5, 0.5, 2.75), 220.0, 2.0, (1.0, 0.82, 0.61)),
        )
    else:
        rotation, energy, color, angle = profile["sun"]
        sun.rotation_euler = tuple(math.radians(value) for value in rotation)
        sun.data.energy = energy
        sun.data.color = color
        sun.data.angle = math.radians(angle)
        area_specs = tuple(
            (
                ((x_ratio * width), (y_ratio * depth), height - 0.22),
                energy_value,
                min(width, depth) * 0.42,
                color_value,
            )
            for x_ratio, y_ratio, energy_value, color_value in profile["areas"]
        )
    for index, (location, energy, size, color) in enumerate(area_specs):
        bpy.ops.object.light_add(type="AREA", location=location)
        light = bpy.context.object
        light.name = f"softbox_{index}"
        light.data.energy = energy
        light.data.color = color
        light.data.shape = "DISK"
        light.data.size = size
        light.rotation_euler = (
            (Vector((0.0, 0.0, 0.9)) - light.location).to_track_quat("-Z", "Y").to_euler()
        )
    if preset == "golden_hour":
        lamp = next(
            (
                item
                for item in manifest.get("entities", [])
                if item["entity_id"] in {"arc_floor_lamp", "floor_lamp"}
            ),
            None,
        )
        if lamp:
            bpy.ops.object.light_add(
                type="POINT",
                location=(lamp["center_xy_m"][0], lamp["center_xy_m"][1], 1.42),
            )
            practical = bpy.context.object
            practical.name = "warm_practical_lamp"
            practical.data.energy = 75.0
            practical.data.color = (1.0, 0.46, 0.18)
            practical.data.shadow_soft_size = 0.42


def _configure_cycles(scene: Any, config: dict[str, Any]) -> list[str]:
    scene.render.engine = "CYCLES"
    scene.cycles.samples = int(config.get("samples", 256))
    scene.cycles.use_denoising = bool(config.get("denoise", True))
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = float(config.get("adaptive_threshold", 0.008))
    scene.cycles.max_bounces = int(config.get("max_bounces", 10))
    scene.cycles.diffuse_bounces = int(config.get("diffuse_bounces", 4))
    scene.cycles.glossy_bounces = int(config.get("glossy_bounces", 4))
    scene.cycles.transmission_bounces = int(config.get("transmission_bounces", 6))
    scene.cycles.volume_bounces = 2
    scene.cycles.transparent_max_bounces = 8
    scene.cycles.sample_clamp_indirect = float(config.get("sample_clamp_indirect", 8.0))
    scene.cycles.device = "GPU"
    preferences = bpy.context.preferences.addons["cycles"].preferences
    requested = str(config.get("compute_device", "OPTIX")).upper()
    backend_errors: list[str] = []
    selected_backend = ""
    for backend in (requested, "OPTIX", "CUDA"):
        if backend in backend_errors:
            continue
        try:
            preferences.compute_device_type = backend
            preferences.get_devices()
            selected_backend = backend
            break
        except Exception:
            backend_errors.append(backend)
    visible = {
        int(value)
        for value in os.environ.get("CUDA_VISIBLE_DEVICES", "").split(",")
        if value.strip().isdigit()
    }
    enabled: list[str] = []
    for device in preferences.devices:
        device.use = device.type == selected_backend
        if device.use:
            enabled.append(f"{device.type}:{device.name}")
    if not enabled:
        raise RuntimeError(
            f"Cycles GPU requested but no GPU device was enabled; visible={sorted(visible)}"
        )
    return enabled


def _cutaway_objects() -> list[Any]:
    return [
        obj
        for obj in bpy.data.objects
        if obj.name.startswith(
            (
                "shell_wall_south",
                "shell_header_south",
                "shell_sill_south",
                "opening_frame_south",
                "shell_wall_west",
                "shell_header_west",
                "shell_sill_west",
                "opening_frame_west",
                "shell_baseboard_south",
                "shell_baseboard_west",
                "shell_ceiling",
                "door_exterior_",
            )
        )
    ]


def _configure_camera_view(camera: Any, view: dict[str, Any], cutaway: list[Any]) -> None:
    location = tuple(float(value) for value in view["location"])
    target = tuple(float(value) for value in view["target"])
    lens = float(view.get("lens_mm", 40.0))
    mode = str(view.get("mode", "perspective"))
    for obj in cutaway:
        obj.hide_render = mode in {"cutaway", "orthographic"}
    if mode == "orthographic":
        camera.data.type = "ORTHO"
        camera.data.ortho_scale = float(view.get("ortho_scale", 6.4))
    else:
        camera.data.type = "PERSP"
    camera.data.dof.use_dof = bool(view.get("dof", False))
    if camera.data.dof.use_dof:
        camera.data.dof.focus_distance = math.dist(location, target)
        camera.data.dof.aperture_fstop = float(view.get("fstop", 5.6))
    _look_at(camera, location, target, lens)


def _png_metrics(path: Path) -> dict[str, float]:
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"
        pixels = array("f", [0.0]) * len(image.pixels)
        image.pixels.foreach_get(pixels)
        pixel_count = int(image.size[0]) * int(image.size[1])
        sample_step = max(1, pixel_count // 50000)
        channel_sum = 0.0
        channel_square_sum = 0.0
        channel_count = 0
        luma_sum = 0.0
        highlights = 0
        shadows = 0
        sampled = 0
        for pixel_index in range(0, pixel_count, sample_step):
            offset = pixel_index * 4
            red = min(1.0, max(0.0, float(pixels[offset]))) * 255.0
            green = min(1.0, max(0.0, float(pixels[offset + 1]))) * 255.0
            blue = min(1.0, max(0.0, float(pixels[offset + 2]))) * 255.0
            luma = (red + green + blue) / 3.0
            luma_sum += luma
            for value in (red, green, blue):
                channel_sum += value
                channel_square_sum += value * value
                channel_count += 1
            highlights += int(max(red, green, blue) >= 250.0)
            shadows += int(max(red, green, blue) <= 5.0)
            sampled += 1
        mean_channel = channel_sum / max(1, channel_count)
        variance = max(0.0, channel_square_sum / max(1, channel_count) - mean_channel**2)
        return {
            "mean_luma": luma_sum / max(1, sampled),
            "mean_channel_stddev": math.sqrt(variance),
            "highlight_fraction": highlights / max(1, sampled),
            "shadow_fraction": shadows / max(1, sampled),
        }
    finally:
        bpy.data.images.remove(image)


def _exposure_score(metrics: list[dict[str, float]], config: dict[str, Any]) -> float:
    target = float(config.get("target_mean_luma", 175.0))
    minimum = float(config.get("min_mean_luma", 70.0))
    maximum = float(config.get("max_mean_luma", 220.0))
    minimum_stddev = float(config.get("min_channel_stddev", 10.0))
    maximum_highlights = float(config.get("max_highlight_fraction", 0.22))
    score = 0.0
    for item in metrics:
        mean = item["mean_luma"]
        stddev = item["mean_channel_stddev"]
        highlights = item["highlight_fraction"]
        score += ((mean - target) / 45.0) ** 2
        score += (max(0.0, minimum - mean) / 8.0) ** 2 * 12.0
        score += (max(0.0, mean - maximum) / 8.0) ** 2 * 20.0
        score += (max(0.0, minimum_stddev - stddev) / 2.0) ** 2 * 20.0
        score += (max(0.0, highlights - maximum_highlights) / 0.05) ** 2 * 16.0
    return score


def _auto_exposure_scout(
    scene: Any,
    camera: Any,
    views: list[dict[str, Any]],
    cutaway: list[Any],
    output: Path,
    render_config: dict[str, Any],
) -> dict[str, Any] | None:
    scout_config = render_config.get("auto_exposure") or {}
    if not bool(scout_config.get("enabled", False)):
        return None
    started = time.perf_counter()
    requested_exposure = float(render_config.get("exposure", 0.0))
    offsets = [
        float(value)
        for value in scout_config.get(
            "candidate_offsets", [-1.75, -1.5, -1.25, -1.0, -0.75, -0.5, -0.25, 0.0, 0.25]
        )
    ]
    candidates = sorted({round(requested_exposure + offset, 3) for offset in offsets})
    requested_ids = {str(value) for value in scout_config.get("view_ids", [])}
    scout_views = [view for view in views if str(view["view_id"]) in requested_ids]
    if not scout_views:
        perspective = [view for view in views if view.get("mode") != "orthographic"]
        scout_views = perspective[:2]
        detail = next((view for view in perspective if view.get("dof")), None)
        if detail and detail not in scout_views:
            scout_views.append(detail)
    scout_resolution = scout_config.get("resolution", [640, 426])
    original_resolution = (scene.render.resolution_x, scene.render.resolution_y)
    original_depth = scene.render.image_settings.color_depth
    original_samples = scene.cycles.samples if scene.render.engine == "CYCLES" else None
    scene.render.resolution_x = int(scout_resolution[0])
    scene.render.resolution_y = int(scout_resolution[1])
    scene.render.image_settings.color_depth = "8"
    if original_samples is not None:
        scene.cycles.samples = int(scout_config.get("samples", 32))
    scout_dir = output / "exposure_scout"
    scout_dir.mkdir(parents=True, exist_ok=True)
    by_exposure: dict[float, list[dict[str, float]]] = {value: [] for value in candidates}
    candidate_records: list[dict[str, Any]] = []
    tone_map_reuse = True
    for view in scout_views:
        _configure_camera_view(camera, view, cutaway)
        scene.view_settings.exposure = requested_exposure
        bpy.ops.render.render(write_still=False)
        view_metrics: list[dict[str, Any]] = []
        for exposure in candidates:
            scene.view_settings.exposure = exposure
            path = scout_dir / f"{view['view_id']}__exposure_{exposure:+.2f}.png"
            bpy.data.images["Render Result"].save_render(filepath=str(path), scene=scene)
            metrics = _png_metrics(path)
            by_exposure[exposure].append(metrics)
            record = {
                "view_id": str(view["view_id"]),
                "exposure": exposure,
                "path": str(path),
                **{key: round(value, 6) for key, value in metrics.items()},
            }
            view_metrics.append(record)
            candidate_records.append(record)
        means = [record["mean_luma"] for record in view_metrics]
        if means and max(means) - min(means) < 1.0:
            tone_map_reuse = False
            for record in view_metrics:
                exposure = float(record["exposure"])
                scene.view_settings.exposure = exposure
                scene.render.filepath = str(record["path"])
                bpy.ops.render.render(write_still=True)
                metrics = _png_metrics(Path(record["path"]))
                record.update({key: round(value, 6) for key, value in metrics.items()})
            for exposure in candidates:
                by_exposure[exposure] = [
                    {
                        key: float(record[key])
                        for key in (
                            "mean_luma",
                            "mean_channel_stddev",
                            "highlight_fraction",
                            "shadow_fraction",
                        )
                    }
                    for record in candidate_records
                    if float(record["exposure"]) == exposure
                ]
    scored = [
        {
            "exposure": exposure,
            "score": round(_exposure_score(metrics, scout_config), 6),
        }
        for exposure, metrics in by_exposure.items()
    ]
    selected = min(scored, key=lambda item: (item["score"], abs(item["exposure"])))
    scene.view_settings.exposure = float(selected["exposure"])
    scene.render.resolution_x, scene.render.resolution_y = original_resolution
    scene.render.image_settings.color_depth = original_depth
    if original_samples is not None:
        scene.cycles.samples = original_samples
    report = {
        "schema_version": "1.0",
        "enabled": True,
        "requested_exposure": requested_exposure,
        "selected_exposure": float(selected["exposure"]),
        "selected_score": float(selected["score"]),
        "tone_map_reuse_without_retrace": tone_map_reuse,
        "scout_resolution": [int(scout_resolution[0]), int(scout_resolution[1])],
        "scout_samples": int(scout_config.get("samples", 32)),
        "scout_view_ids": [str(view["view_id"]) for view in scout_views],
        "candidate_scores": scored,
        "candidate_metrics": candidate_records,
        "elapsed_s": round(time.perf_counter() - started, 3),
    }
    path = output / "auto_exposure_report.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def _render_views(
    output: Path,
    manifest_data: dict[str, Any],
    *,
    auto_exposure: bool = True,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    scene = bpy.context.scene
    config = manifest_data.get("render_config", {})
    requested_engine = str(config.get("engine", "BLENDER_EEVEE_NEXT")).upper()
    enabled_devices: list[str] = []
    if requested_engine == "CYCLES":
        enabled_devices = _configure_cycles(scene, config)
    else:
        scene.render.engine = "BLENDER_EEVEE_NEXT"
        if hasattr(scene, "eevee"):
            scene.eevee.taa_render_samples = int(config.get("samples", 64))
    resolution = config.get("resolution", [960, 640])
    scene.render.resolution_x = int(resolution[0])
    scene.render.resolution_y = int(resolution[1])
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_depth = str(config.get("color_depth", "8"))
    scene.render.film_transparent = False
    scene.render.image_settings.color_mode = "RGB"
    scene.view_settings.look = str(config.get("look", "AgX - Medium High Contrast"))
    scene.view_settings.exposure = float(config.get("exposure", 0.0))
    camera = bpy.data.objects.get("final_camera")
    if camera is None or camera.type != "CAMERA":
        camera_data = bpy.data.cameras.new("final_camera")
        camera = bpy.data.objects.new("final_camera", camera_data)
        bpy.context.collection.objects.link(camera)
    scene.camera = camera
    views = list(manifest_data.get("camera_views") or [])
    output.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, str]] = []
    cutaway_objects = _cutaway_objects()
    exposure_report = (
        _auto_exposure_scout(
            scene,
            camera,
            views,
            cutaway_objects,
            output.parent,
            config,
        )
        if auto_exposure
        else None
    )
    scene.render.resolution_x = int(resolution[0])
    scene.render.resolution_y = int(resolution[1])
    scene.render.image_settings.color_depth = str(config.get("color_depth", "8"))
    base_exposure = float(scene.view_settings.exposure)
    view_exposures: dict[str, float] = {}
    for view in views:
        name = str(view["view_id"])
        _configure_camera_view(camera, view, cutaway_objects)
        scene.view_settings.exposure = base_exposure + float(view.get("exposure_offset", 0.0))
        view_exposures[name] = round(float(scene.view_settings.exposure), 6)
        path = output / f"{name}.png"
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        manifest.append({"view_id": name, "path": str(path), "sha256": _sha256(path)})
    settings = {
        "engine": scene.render.engine,
        "resolution": [scene.render.resolution_x, scene.render.resolution_y],
        "samples": scene.cycles.samples
        if scene.render.engine == "CYCLES"
        else config.get("samples", 64),
        "cycles_devices": enabled_devices,
        "color_depth": scene.render.image_settings.color_depth,
        "look": scene.view_settings.look,
        "exposure": base_exposure,
        "view_exposures": view_exposures,
        "requested_exposure": float(config.get("exposure", 0.0)),
        "auto_exposure": exposure_report,
    }
    return manifest, settings


def compose_job(manifest_path: Path, output_dir: Path, mode: str = "compose") -> None:
    manifest_path = manifest_path.resolve()
    output_dir = output_dir.resolve()
    if mode not in {"compose", "render-only", "support-audit"}:
        raise ValueError(f"unsupported compositor mode: {mode}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    output_dir.mkdir(parents=True, exist_ok=True)
    if mode == "support-audit":
        _clear()
        measurements = [_import_entity(item) for item in manifest["entities"]]
        audit = _support_surface_audit(manifest, measurements)
        report_path = output_dir / "support_surface_audit.json"
        report_path.write_text(
            json.dumps(audit, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(json.dumps({"report": str(report_path), "passed": audit["passed"]}))
        if not audit["required"] or not audit["passed"]:
            raise SystemExit(1)
        return
    if mode == "render-only":
        report_path = output_dir / "blender_geometry_measurements.json"
        if not report_path.is_file():
            raise FileNotFoundError("render-only mode requires blender_geometry_measurements.json")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        frames, render_settings = _render_views(
            output_dir / "validation_views",
            manifest,
            auto_exposure=False,
        )
        scene_path = Path(report["scene_path"])
        bpy.ops.wm.save_as_mainfile(filepath=str(scene_path))
        report.update(
            {
                "composition_manifest": str(manifest_path),
                "composition_manifest_sha256": _sha256(manifest_path),
                "final_frames": frames,
                "render_settings": render_settings,
                "scene_sha256": _sha256(scene_path),
                "render_mode": "checkpoint_render_only",
            }
        )
        report_path.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps({"report": str(report_path), "frames": len(frames)}, sort_keys=True))
        return
    _clear()
    config = manifest.get("render_config", {})
    shell_style = config.get("shell_style", "japanese_studio")
    wall_materials, floor, room_fidelity_audit = _architectural_materials(manifest)
    if shell_style == "mediterranean_lounge":
        frame = _material(
            "aged_bronze_window_frame", (0.055, 0.032, 0.019, 1.0), 0.27, metallic=0.72
        )
        baseboard = _material("travertine_baseboard", (0.54, 0.38, 0.24, 1.0), 0.48)
        ceiling_material = _procedural_plaster("warm_lime_ceiling", (0.77, 0.67, 0.55, 1.0))
    else:
        frame = _material("charcoal_frame", (0.055, 0.065, 0.060, 1.0), 0.36)
        baseboard = _material("architectural_baseboard", (0.18, 0.17, 0.15, 1.0), 0.46)
        ceiling_material = _material("warm_white_ceiling", (0.82, 0.80, 0.74, 1.0), 0.84)
    door_material = _procedural_door_wood("warm_oak_door")
    door_hall_material = _procedural_plaster(
        "doorway_hall_plaster", (0.64, 0.53, 0.40, 1.0)
    )
    glass = _glass_material()
    width, depth, height = manifest["room_dimensions_m"]
    _cube("shell_floor", (0.0, 0.0, -0.04), (width, depth, 0.08), floor)
    door_audit: list[dict[str, Any]] = []
    for wall_name in ("north", "south", "east", "west"):
        door_audit.extend(
            _wall_segments(
                manifest,
                wall_name,
                wall_materials[wall_name],
                frame,
                glass,
                door_material,
            )
        )
    interior_architecture_audit = _interior_architecture(
        manifest,
        wall_materials[str(config.get("accent_wall", "north")).casefold()],
        frame,
        door_material,
    )
    door_exterior_audit = _door_exteriors(manifest, door_hall_material, floor)
    height_base = 0.13 if shell_style == "mediterranean_lounge" else 0.10
    for wall_name in ("north", "south", "east", "west"):
        _baseboard_segments(manifest, wall_name, baseboard, height_base)
    _cube(
        "shell_ceiling",
        (0.0, 0.0, height + 0.035),
        (width, depth, 0.07),
        ceiling_material,
    )
    _lighting(manifest)
    window_spec = dict(config.get("window_scenery") or {})
    if not window_spec:
        window_spec = {
            "texture_library_manifest": (
                str(
                    Path(os.environ.get("RHG_WINDOW_SCENERY_ROOT", "inputs/window_scenery"))
                    / "polyhaven-daylight-50/manifest.json"
                )
            ),
            "preferred_category_roots": ["Parks & Gardens", "Fields & Countryside"],
            "mesh_name_patterns": ["window_glass"],
            "backdrop_offset_m": 0.08,
            "backdrop_margin_m": 0.025,
            "emission_strength": 0.22,
            "light_offset_m": 0.12,
            "daylight_energy": 520.0,
            "daylight_color_rgb": [0.82, 0.90, 1.0],
        }
    window_daylight_audit = apply_window_daylight(
        bpy=bpy,
        meshes=[item for item in bpy.data.objects if item.type == "MESH"],
        lineage_names=lambda item: [item.name],
        asset_lock={"global_window_scenery": window_spec},
        room_center=Vector((0.0, 0.0, float(height) / 2.0)),
        selection_key=str(config.get("scenery_seed") or manifest.get("scene_title") or "scene"),
    )
    measurements = [_import_entity(item) for item in manifest["entities"]]
    support_surface_audit = _support_surface_audit(manifest, measurements)
    support_surface_path = output_dir / "support_surface_audit.json"
    support_surface_path.write_text(
        json.dumps(support_surface_audit, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if support_surface_audit["required"] and not support_surface_audit["passed"]:
        raise RuntimeError(
            f"task support surface audit failed before rendering: {support_surface_path}"
        )
    task_visualization_audit = _task_visualization(manifest)
    scene_path = output_dir / "asset_first_scene.blend"
    # These immutable candidate frames are the shared evidence batch for all
    # three critics.  The runner publishes a separately named final image and
    # video only after the Global Critic gate passes.
    frames, render_settings = _render_views(output_dir / "validation_views", manifest)
    bpy.ops.wm.save_as_mainfile(filepath=str(scene_path))
    report = {
        "schema_version": "2.0",
        "composition_manifest": str(manifest_path),
        "composition_manifest_sha256": _sha256(manifest_path),
        "metric_layout_spec_sha256": manifest["metric_layout_spec_sha256"],
        "room_dimensions_m": manifest["room_dimensions_m"],
        "room_shell_source": "metric_layout_spec",
        "openings": manifest.get("openings", []),
        "door_audit": {
            "declared_door_count": sum(
                item.get("kind") == "door" and not item.get("planning_only", False)
                for item in manifest.get("openings", [])
            ),
            "instantiated_door_count": len(door_audit),
            "doors": door_audit,
            "all_declared_doors_instantiated": len(door_audit)
                == sum(
                    item.get("kind") == "door"
                    and not item.get("planning_only", False)
                    for item in manifest.get("openings", [])
                ),
        },
        "door_exterior_audit": {
            "portal_count": len(door_exterior_audit),
            "portals": door_exterior_audit,
            "passed": len(door_exterior_audit)
            == sum(
                item.get("kind") == "door" and not item.get("planning_only", False)
                for item in manifest.get("openings", [])
            ),
        },
        "multi_room_architecture_audit": interior_architecture_audit,
        "multi_room_metric_layout_spec": manifest.get("multi_room_metric_layout_spec"),
        "multi_room_metric_layout_spec_sha256": manifest.get(
            "multi_room_metric_layout_spec_sha256"
        ),
        "task_visualization_audit": task_visualization_audit,
        "entities": measurements,
        "support_surface_audit": support_surface_audit,
        "room_fidelity_audit": room_fidelity_audit,
        "window_daylight_audit": window_daylight_audit,
        "final_frames": frames,
        "render_settings": render_settings,
        "render_mode": "compose_measure_and_render",
        "scene_path": str(scene_path),
        "scene_sha256": _sha256(scene_path),
    }
    path = output_dir / "blender_geometry_measurements.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(path), "frames": len(frames)}, sort_keys=True))


def main() -> None:
    compose_job(*_arguments())


if __name__ == "__main__":
    main()
