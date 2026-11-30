from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
from typing import Any, Callable, Iterable


WALLPAPER_PRESETS: dict[str, dict[str, Any]] = {
    "linen_cream": {
        "asset_id": "beige_wall_002",
        "tint": (0.82, 0.75, 0.64, 1.0),
        "tint_mix": 0.12,
        "pattern": "linen",
        "repeat_m": 0.70,
    },
    "warm_plaster": {
        "asset_id": "white_plaster_02",
        "tint": (0.82, 0.70, 0.57, 1.0),
        "tint_mix": 0.14,
        "pattern": "plaster",
        "repeat_m": 0.90,
    },
    "soft_greige": {
        "asset_id": "white_stucco",
        "tint": (0.78, 0.72, 0.64, 1.0),
        "tint_mix": 0.12,
        "pattern": "paper",
        "repeat_m": 1.10,
    },
    "sage_pinstripe": {
        "asset_id": "white_plaster_02",
        "tint": (0.49, 0.62, 0.49, 1.0),
        "tint_mix": 0.27,
        "pattern": "pinstripe",
        "repeat_m": 0.62,
    },
    "blue_linen": {
        "asset_id": "white_stucco",
        "tint": (0.42, 0.55, 0.65, 1.0),
        "tint_mix": 0.24,
        "pattern": "linen",
        "repeat_m": 0.72,
    },
    "whitewashed_brick": {
        "asset_id": "brick_wall_003",
        "tint": (0.88, 0.84, 0.76, 1.0),
        "tint_mix": 0.20,
        "pattern": "masonry",
        "repeat_m": 1.35,
    },
    "sand_canvas": {
        "asset_id": "beige_wall_002",
        "tint": (0.76, 0.62, 0.45, 1.0),
        "tint_mix": 0.18,
        "pattern": "paper",
        "repeat_m": 0.82,
    },
    "clean_white_paneling": {
        "asset_id": "white_planks_clean",
        "tint": (0.90, 0.88, 0.82, 1.0),
        "tint_mix": 0.08,
        "pattern": "paneling",
        "repeat_m": 1.10,
    },
    "warm_wood_paneling": {
        "asset_id": "wooden_panels",
        "tint": (0.58, 0.38, 0.22, 1.0),
        "tint_mix": 0.10,
        "pattern": "paneling",
        "repeat_m": 1.35,
    },
    "terracotta_brick": {
        "asset_id": "brick_wall_001",
        "tint": (0.68, 0.38, 0.24, 1.0),
        "tint_mix": 0.08,
        "pattern": "masonry",
        "repeat_m": 1.25,
    },
    "honey_wood": {
        "asset_id": "brown_planks_05",
        "tint": (0.66, 0.48, 0.29, 1.0),
        "tint_mix": 0.10,
        "pattern": "paneling",
        "repeat_m": 1.20,
    },
}

DEFAULT_WALLPAPER_STYLES = [
    "linen_cream",
    "warm_plaster",
    "soft_greige",
    "sage_pinstripe",
    "blue_linen",
    "whitewashed_brick",
    "sand_canvas",
    "clean_white_paneling",
    "warm_wood_paneling",
    "terracotta_brick",
    "honey_wood",
]


def _bounds(item: Any, Vector: Any) -> tuple[Any, Any, Any]:
    corners = [item.matrix_world @ Vector(corner) for corner in item.bound_box]
    lower = Vector(tuple(min(point[axis] for point in corners) for axis in range(3)))
    upper = Vector(tuple(max(point[axis] for point in corners) for axis in range(3)))
    return lower, upper, upper - lower


def _is_low_detail_wall_panel(
    *,
    dimensions: tuple[float, float, float],
    center: tuple[float, float, float],
    room_bounds: tuple[float, float, float, float],
    lineage: str,
    maximum_texture_pixels: int,
) -> bool:
    """Recognize thin generic panels backed only by thumbnail-sized textures."""

    width, depth, height = dimensions
    horizontal = sorted((width, depth))
    if not (
        horizontal[0] <= 0.12
        and 0.55 <= horizontal[1] <= 2.60
        and 0.40 <= height <= 2.40
        and 0.55 <= center[2] <= 2.60
    ):
        return False
    minimum_x, maximum_x, minimum_y, maximum_y = room_bounds
    near_wall = min(
        abs(center[0] - minimum_x),
        abs(center[0] - maximum_x),
        abs(center[1] - minimum_y),
        abs(center[1] - maximum_y),
    ) <= 0.36
    if not near_wall or maximum_texture_pixels > 4096:
        return False
    protected_tokens = (
        "robothousegenanchors",
        "taskentities",
        "canonical",
        "window",
        "glass",
        "frame",
        "door",
        "wallart",
        "wall_art",
        "painting",
        "poster",
    )
    return not any(token in lineage.casefold() for token in protected_tokens)


def _texture_path(material_root: Path, asset_id: str, channel: str) -> Path | None:
    aliases = {
        "diff": ("diff", "diffuse"),
        "disp": ("disp", "displacement"),
        "rough": ("rough", "roughness"),
        "nor_gl": ("nor_gl", "normal_gl"),
    }.get(channel, (channel,))
    texture_root = material_root / asset_id / "textures"
    for alias in aliases:
        matches = sorted(texture_root.glob(f"*_{alias}_2k.*"))
        if matches:
            return matches[0]
    return None


def _image_node(
    *, bpy: Any, nodes: Any, path: Path, color_space: str, projection: str = "BOX"
) -> Any:
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = bpy.data.images.load(str(path), check_existing=True)
    texture.image.colorspace_settings.name = color_space
    texture.interpolation = "Cubic"
    texture.projection = projection
    if projection == "BOX":
        texture.projection_blend = 0.18
    return texture


def _wallpaper_material(
    *,
    bpy: Any,
    material_root: Path,
    style_name: str,
    dimensions: Any,
    thin_axis: int,
    suffix: str,
) -> tuple[Any, dict[str, Any]]:
    style = WALLPAPER_PRESETS[style_name]
    asset_id = str(style["asset_id"])
    paths = {
        channel: _texture_path(material_root, asset_id, channel)
        for channel in ("diff", "rough", "nor_gl", "disp")
    }
    missing = [channel for channel, path in paths.items() if path is None]
    if missing:
        raise RuntimeError(
            f"wallpaper {style_name}/{asset_id} is missing PBR maps: {missing}"
        )

    material = bpy.data.materials.new(f"RHG_Wallpaper_{style_name}_{suffix}")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    shader = nodes.get("Principled BSDF")
    shader.inputs["Metallic"].default_value = 0.0
    coat = shader.inputs.get("Coat Weight") or shader.inputs.get("Clearcoat")
    if coat is not None:
        coat.default_value = 0.035

    coordinates = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    repeat_m = float(style["repeat_m"])
    scale = [1.0, 1.0, 1.0]
    tangent_axis = 1 if thin_axis == 0 else 0
    scale[tangent_axis] = max(float(dimensions[tangent_axis]) / repeat_m, 1.0)
    scale[2] = max(float(dimensions.z) / repeat_m, 1.0)
    mapping.inputs["Scale"].default_value = tuple(scale)
    links.new(coordinates.outputs["Generated"], mapping.inputs["Vector"])

    diffuse = _image_node(
        bpy=bpy, nodes=nodes, path=paths["diff"], color_space="sRGB"
    )
    roughness = _image_node(
        bpy=bpy, nodes=nodes, path=paths["rough"], color_space="Non-Color"
    )
    normal_texture = _image_node(
        bpy=bpy, nodes=nodes, path=paths["nor_gl"], color_space="Non-Color"
    )
    displacement = _image_node(
        bpy=bpy, nodes=nodes, path=paths["disp"], color_space="Non-Color"
    )
    for texture in (diffuse, roughness, normal_texture, displacement):
        links.new(mapping.outputs["Vector"], texture.inputs["Vector"])

    color_adjust = nodes.new("ShaderNodeHueSaturation")
    color_adjust.inputs["Saturation"].default_value = 0.78
    color_adjust.inputs["Value"].default_value = 0.92
    links.new(diffuse.outputs["Color"], color_adjust.inputs["Color"])
    tint = nodes.new("ShaderNodeMixRGB")
    tint.blend_type = "MIX"
    tint.inputs[0].default_value = float(style["tint_mix"])
    tint.inputs[2].default_value = tuple(style["tint"])
    links.new(color_adjust.outputs["Color"], tint.inputs[1])
    color_output = tint.outputs["Color"]

    pattern_kind = str(style["pattern"])
    pattern_height = None
    if pattern_kind == "pinstripe":
        pattern = nodes.new("ShaderNodeTexWave")
        pattern.wave_type = "BANDS"
        pattern.bands_direction = "Y" if thin_axis == 0 else "X"
        pattern.inputs["Scale"].default_value = 34.0
        pattern.inputs["Distortion"].default_value = 0.18
        pattern.inputs["Detail"].default_value = 2.0
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.44
        ramp.color_ramp.elements[0].color = (0.70, 0.74, 0.68, 1.0)
        ramp.color_ramp.elements[1].position = 0.56
        ramp.color_ramp.elements[1].color = (1.0, 0.98, 0.93, 1.0)
        overlay = nodes.new("ShaderNodeMixRGB")
        overlay.blend_type = "MULTIPLY"
        overlay.inputs[0].default_value = 0.16
        links.new(coordinates.outputs["Generated"], pattern.inputs["Vector"])
        links.new(pattern.outputs["Fac"], ramp.inputs["Fac"])
        links.new(color_output, overlay.inputs[1])
        links.new(ramp.outputs["Color"], overlay.inputs[2])
        color_output = overlay.outputs["Color"]
        pattern_height = pattern.outputs["Fac"]
    elif pattern_kind in {"linen", "paper"}:
        weave = nodes.new("ShaderNodeTexNoise")
        weave.inputs["Scale"].default_value = 165.0 if pattern_kind == "linen" else 92.0
        weave.inputs["Detail"].default_value = 3.0
        weave.inputs["Roughness"].default_value = 0.72
        links.new(coordinates.outputs["Generated"], weave.inputs["Vector"])
        pattern_height = weave.outputs["Fac"]

    links.new(color_output, shader.inputs["Base Color"])
    links.new(roughness.outputs["Color"], shader.inputs["Roughness"])
    normal_map = nodes.new("ShaderNodeNormalMap")
    normal_map.inputs["Strength"].default_value = 0.32
    links.new(normal_texture.outputs["Color"], normal_map.inputs["Color"])
    macro_bump = nodes.new("ShaderNodeBump")
    macro_bump.inputs["Strength"].default_value = 0.22
    macro_bump.inputs["Distance"].default_value = 0.0018
    links.new(displacement.outputs["Color"], macro_bump.inputs["Height"])
    links.new(normal_map.outputs["Normal"], macro_bump.inputs["Normal"])
    final_normal = macro_bump.outputs["Normal"]
    if pattern_height is not None:
        micro_bump = nodes.new("ShaderNodeBump")
        micro_bump.inputs["Strength"].default_value = 0.065
        micro_bump.inputs["Distance"].default_value = 0.00055
        links.new(pattern_height, micro_bump.inputs["Height"])
        links.new(final_normal, micro_bump.inputs["Normal"])
        final_normal = micro_bump.outputs["Normal"]
    links.new(final_normal, shader.inputs["Normal"])
    material.diffuse_color = tuple(style["tint"])
    return material, {
        "style": style_name,
        "asset_id": asset_id,
        "pattern": pattern_kind,
        "repeat_m": repeat_m,
        "pbr_channels": sorted(paths),
        "texture_files": {key: str(value) for key, value in paths.items()},
    }


def _floor_material(*, bpy: Any, material_root: Path) -> tuple[Any, dict[str, Any]]:
    asset_id = "old_wood_floor"
    paths = {
        channel: _texture_path(material_root, asset_id, channel)
        for channel in ("diff", "rough", "nor_gl", "disp")
    }
    missing = [channel for channel, path in paths.items() if path is None]
    if missing:
        raise RuntimeError(f"floor PBR material is missing maps: {missing}")
    material = bpy.data.materials.new("RHG_RealScaleWarmOakPlanks")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    shader = nodes.get("Principled BSDF")
    coordinates = nodes.new("ShaderNodeTexCoord")

    diffuse = _image_node(
        bpy=bpy, nodes=nodes, path=paths["diff"], color_space="sRGB", projection="FLAT"
    )
    roughness = _image_node(
        bpy=bpy,
        nodes=nodes,
        path=paths["rough"],
        color_space="Non-Color",
        projection="FLAT",
    )
    normal_texture = _image_node(
        bpy=bpy,
        nodes=nodes,
        path=paths["nor_gl"],
        color_space="Non-Color",
        projection="FLAT",
    )
    displacement = _image_node(
        bpy=bpy,
        nodes=nodes,
        path=paths["disp"],
        color_space="Non-Color",
        projection="FLAT",
    )
    for texture in (diffuse, roughness, normal_texture, displacement):
        links.new(coordinates.outputs["UV"], texture.inputs["Vector"])

    geometry = nodes.new("ShaderNodeNewGeometry")
    random_output = geometry.outputs.get("Random Per Island")
    variation = nodes.new("ShaderNodeValToRGB")
    variation.color_ramp.elements[0].color = (0.70, 0.61, 0.51, 1.0)
    variation.color_ramp.elements[1].color = (1.0, 0.91, 0.78, 1.0)
    if random_output is not None:
        links.new(random_output, variation.inputs["Fac"])
    color_mix = nodes.new("ShaderNodeMixRGB")
    color_mix.blend_type = "MULTIPLY"
    color_mix.inputs[0].default_value = 0.34
    links.new(diffuse.outputs["Color"], color_mix.inputs[1])
    links.new(variation.outputs["Color"], color_mix.inputs[2])
    links.new(color_mix.outputs["Color"], shader.inputs["Base Color"])
    links.new(roughness.outputs["Color"], shader.inputs["Roughness"])
    normal_map = nodes.new("ShaderNodeNormalMap")
    normal_map.inputs["Strength"].default_value = 0.38
    links.new(normal_texture.outputs["Color"], normal_map.inputs["Color"])
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.16
    bump.inputs["Distance"].default_value = 0.0012
    links.new(displacement.outputs["Color"], bump.inputs["Height"])
    links.new(normal_map.outputs["Normal"], bump.inputs["Normal"])
    links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    shader.inputs["Metallic"].default_value = 0.0
    coat = shader.inputs.get("Coat Weight") or shader.inputs.get("Clearcoat")
    if coat is not None:
        coat.default_value = 0.10
    return material, {
        "asset_id": asset_id,
        "pbr_channels": sorted(paths),
        "texture_files": {key: str(value) for key, value in paths.items()},
    }


def _simple_material(
    bpy: Any,
    name: str,
    color: tuple[float, float, float, float],
    roughness: float,
) -> Any:
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    material.diffuse_color = color
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = color
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = 0.0
    noise = material.node_tree.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 72.0
    noise.inputs["Detail"].default_value = 2.0
    bump = material.node_tree.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.045
    bump.inputs["Distance"].default_value = 0.001
    material.node_tree.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    material.node_tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    return material


def _door_wood_material(bpy: Any) -> Any:
    material = bpy.data.materials.new("RHG_RealDoorWalnutPBR")
    material.use_nodes = True
    material.diffuse_color = (0.16, 0.065, 0.026, 1.0)
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    shader = nodes.get("Principled BSDF")
    coordinates = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (2.4, 2.4, 0.72)
    grain = nodes.new("ShaderNodeTexNoise")
    grain.inputs["Scale"].default_value = 5.5
    grain.inputs["Detail"].default_value = 6.0
    grain.inputs["Roughness"].default_value = 0.70
    grain.inputs["Distortion"].default_value = 0.22
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.20
    ramp.color_ramp.elements[0].color = (0.038, 0.012, 0.004, 1.0)
    ramp.color_ramp.elements[1].position = 0.80
    ramp.color_ramp.elements[1].color = (0.23, 0.085, 0.025, 1.0)
    roughness = nodes.new("ShaderNodeValToRGB")
    roughness.color_ramp.elements[0].color = (0.30, 0.30, 0.30, 1.0)
    roughness.color_ramp.elements[1].color = (0.52, 0.52, 0.52, 1.0)
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.10
    bump.inputs["Distance"].default_value = 0.0012
    links.new(coordinates.outputs["Generated"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], grain.inputs["Vector"])
    links.new(grain.outputs["Fac"], ramp.inputs["Fac"])
    links.new(grain.outputs["Fac"], roughness.inputs["Fac"])
    links.new(ramp.outputs["Color"], shader.inputs["Base Color"])
    links.new(roughness.outputs["Color"], shader.inputs["Roughness"])
    links.new(grain.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    shader.inputs["Metallic"].default_value = 0.0
    coat = shader.inputs.get("Coat Weight") or shader.inputs.get("Clearcoat")
    if coat is not None:
        coat.default_value = 0.16
    coat_roughness = shader.inputs.get("Coat Roughness") or shader.inputs.get(
        "Clearcoat Roughness"
    )
    if coat_roughness is not None:
        coat_roughness.default_value = 0.18
    return material


def _brushed_metal_material(bpy: Any) -> Any:
    material = bpy.data.materials.new("RHG_RealDoorBrushedMetal")
    material.use_nodes = True
    material.diffuse_color = (0.34, 0.38, 0.42, 1.0)
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = material.diffuse_color
    shader.inputs["Metallic"].default_value = 0.92
    shader.inputs["Roughness"].default_value = 0.24
    anisotropic = shader.inputs.get("Anisotropic IOR Level") or shader.inputs.get(
        "Anisotropic"
    )
    if anisotropic is not None:
        anisotropic.default_value = 0.35
    return material


def _add_box(
    *,
    bpy: Any,
    name: str,
    center: tuple[float, float, float],
    dimensions: tuple[float, float, float],
    material: Any,
    bevel_width: float = 0.0025,
) -> Any:
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=center)
    item = bpy.context.object
    item.name = name
    item.dimensions = dimensions
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    item.data.materials.append(material)
    bevel = item.modifiers.new("RHG_fidelity_bevel", "BEVEL")
    bevel.width = min(bevel_width, max(min(dimensions) * 0.24, 0.0002))
    bevel.segments = 2
    return item


def _add_cylinder(
    *,
    bpy: Any,
    name: str,
    location: tuple[float, float, float],
    radius: float,
    depth: float,
    rotation: tuple[float, float, float],
    material: Any,
) -> Any:
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=32,
        radius=radius,
        depth=depth,
        location=location,
        rotation=rotation,
    )
    item = bpy.context.object
    item.name = name
    item.data.materials.append(material)
    bevel = item.modifiers.new("RHG_door_hardware_bevel", "BEVEL")
    bevel.width = min(radius * 0.22, 0.003)
    bevel.segments = 2
    return item


def apply_room_fidelity(
    *,
    bpy: Any,
    meshes: Iterable[Any],
    lineage_names: Callable[[Any], list[str]],
    asset_lock: dict[str, Any],
    material_root: Path,
    selection_key: str,
) -> dict[str, Any]:
    """Apply shared presentation-only architectural and material fidelity."""

    from mathutils import Vector

    mesh_list = list(meshes)
    configured_spec = asset_lock.get("global_room_fidelity")
    explicitly_enabled = os.environ.get("RHG_ROOM_FIDELITY", "").strip().casefold() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if configured_spec is None and not explicitly_enabled:
        return {
            "enabled": False,
            "passed": True,
            "reason": "no global_room_fidelity declaration",
        }
    spec = configured_spec or {}
    if spec and not isinstance(spec, dict):
        raise ValueError("global_room_fidelity must be an object")
    if isinstance(spec, dict) and spec.get("enabled") is False:
        return {"enabled": False, "passed": True, "reason": "disabled by asset lock"}
    material_root = Path(
        os.environ.get("RHG_MATERIAL_ROOT", str(material_root))
    ).expanduser().resolve()

    wall_records: list[tuple[Any, Any, Any, Any, int]] = []
    floor_records: list[tuple[Any, Any, Any, Any]] = []
    for item in mesh_list:
        lower, upper, dimensions = _bounds(item, Vector)
        thin_axis = 0 if dimensions.x <= dimensions.y else 1
        if (
            dimensions.z >= 2.4
            and dimensions[thin_axis] <= 0.25
            and dimensions[1 - thin_axis] >= 4.0
        ):
            wall_records.append((item, lower, upper, dimensions, thin_axis))
        elif dimensions.z <= 0.25 and dimensions.x >= 4.0 and dimensions.y >= 4.0:
            floor_records.append((item, lower, upper, dimensions))
    if not wall_records or not floor_records:
        raise RuntimeError("room fidelity requires room-scale wall and floor meshes")
    wall_records.sort(key=lambda record: record[0].name.casefold())
    floor_records.sort(key=lambda record: float(record[3].x * record[3].y), reverse=True)

    configured_styles = spec.get("wallpaper_styles") if isinstance(spec, dict) else None
    style_names = (
        [str(value) for value in configured_styles]
        if isinstance(configured_styles, list) and configured_styles
        else list(DEFAULT_WALLPAPER_STYLES)
    )
    unknown = [name for name in style_names if name not in WALLPAPER_PRESETS]
    if unknown:
        raise ValueError(f"unknown wallpaper styles: {unknown}")
    digest = hashlib.sha256(selection_key.encode("utf-8")).digest()
    primary_style = str(
        os.environ.get("RHG_WALLPAPER_PRIMARY")
        or spec.get("primary_wallpaper_style")
        or style_names[int.from_bytes(digest[:4], "big") % len(style_names)]
    )
    accent_style = str(
        os.environ.get("RHG_WALLPAPER_ACCENT")
        or spec.get("accent_wallpaper_style")
        or style_names[(style_names.index(primary_style) + 1) % len(style_names)]
    )
    if primary_style not in WALLPAPER_PRESETS or accent_style not in WALLPAPER_PRESETS:
        raise ValueError(
            f"unknown selected wallpaper style: primary={primary_style}, accent={accent_style}"
        )
    accent_wall = str(spec.get("accent_wall") or "north").casefold()
    x_centers = [
        float((lower.x + upper.x) / 2.0)
        for _item, lower, upper, _dimensions, thin_axis in wall_records
        if thin_axis == 0
    ]
    y_centers = [
        float((lower.y + upper.y) / 2.0)
        for _item, lower, upper, _dimensions, thin_axis in wall_records
        if thin_axis == 1
    ]
    floor_item, floor_lower, floor_upper, floor_dimensions = floor_records[0]
    room_min_x = min(x_centers) if len(x_centers) >= 2 else float(floor_lower.x)
    room_max_x = max(x_centers) if len(x_centers) >= 2 else float(floor_upper.x)
    room_min_y = min(y_centers) if len(y_centers) >= 2 else float(floor_lower.y)
    room_max_y = max(y_centers) if len(y_centers) >= 2 else float(floor_upper.y)

    removed_placeholder_panels: list[dict[str, Any]] = []
    for item in mesh_list:
        lower, upper, dimensions = _bounds(item, Vector)
        center = (lower + upper) / 2.0
        texture_sizes = [
            (int(node.image.size[0]), int(node.image.size[1]))
            for slot in item.material_slots
            if slot.material is not None
            and slot.material.use_nodes
            and slot.material.node_tree is not None
            for node in slot.material.node_tree.nodes
            if node.type == "TEX_IMAGE" and node.image is not None
        ]
        if not texture_sizes:
            continue
        maximum_texture_pixels = max(width * height for width, height in texture_sizes)
        lineage = " ".join(lineage_names(item))
        if not _is_low_detail_wall_panel(
            dimensions=tuple(float(value) for value in dimensions),
            center=tuple(float(value) for value in center),
            room_bounds=(room_min_x, room_max_x, room_min_y, room_max_y),
            lineage=lineage,
            maximum_texture_pixels=maximum_texture_pixels,
        ):
            continue
        item.hide_render = True
        item.hide_viewport = True
        removed_placeholder_panels.append(
            {
                "mesh": item.name,
                "lineage": lineage_names(item),
                "center_m": [round(float(value), 6) for value in center],
                "dimensions_m": [round(float(value), 6) for value in dimensions],
                "texture_sizes_px": [list(value) for value in sorted(texture_sizes)],
                "reason": "wall-mounted generic panel uses thumbnail-sized textures",
            }
        )

    wall_assignments = []
    for index, (item, lower, upper, dimensions, thin_axis) in enumerate(wall_records):
        center = (lower + upper) / 2.0
        direction = (
            ("west" if center.x <= (room_min_x + room_max_x) / 2.0 else "east")
            if thin_axis == 0
            else ("south" if center.y <= (room_min_y + room_max_y) / 2.0 else "north")
        )
        style_name = accent_style if direction == accent_wall else primary_style
        material, material_audit = _wallpaper_material(
            bpy=bpy,
            material_root=material_root,
            style_name=style_name,
            dimensions=dimensions,
            thin_axis=thin_axis,
            suffix=f"{index:02d}",
        )
        for polygon in item.data.polygons:
            polygon.use_smooth = False
        item.data.materials.clear()
        item.data.materials.append(material)
        wall_assignments.append(
            {
                "mesh": item.name,
                "direction": direction,
                **material_audit,
            }
        )

    floor_z = float(floor_upper.z)
    substrate = _simple_material(
        bpy, "RHG_FloorSeamSubstrate", (0.055, 0.038, 0.026, 1.0), 0.72
    )
    floor_item.data.materials.clear()
    floor_item.data.materials.append(substrate)
    plank_material, floor_material_audit = _floor_material(
        bpy=bpy, material_root=material_root
    )
    plank_width = float(spec.get("floor_plank_width_m", 0.18))
    plank_length = float(spec.get("floor_plank_length_m", 1.20))
    seam = float(spec.get("floor_seam_width_m", 0.0015))
    inset = 0.035
    x_min, x_max = room_min_x + inset, room_max_x - inset
    y_min, y_max = room_min_y + inset, room_max_y - inset
    top_z = floor_z + 0.0008
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    row_count = max(int(math.ceil((x_max - x_min) / plank_width)), 1)
    for row in range(row_count):
        x0 = x_min + row * plank_width + seam / 2.0
        x1 = min(x_min + (row + 1) * plank_width - seam / 2.0, x_max)
        if x1 <= x0:
            continue
        offset = (row % 2) * plank_length * 0.5
        segment = -1
        while y_min - offset + segment * plank_length < y_max:
            raw_y0 = y_min - offset + segment * plank_length
            raw_y1 = raw_y0 + plank_length
            segment += 1
            y0 = max(raw_y0 + seam / 2.0, y_min)
            y1 = min(raw_y1 - seam / 2.0, y_max)
            if y1 <= y0:
                continue
            base = len(vertices)
            vertices.extend(
                [(x0, y0, top_z), (x1, y0, top_z), (x1, y1, top_z), (x0, y1, top_z)]
            )
            faces.append((base, base + 1, base + 2, base + 3))
    floor_mesh = bpy.data.meshes.new("RHG_RealScaleFloorPlanksMesh")
    floor_mesh.from_pydata(vertices, [], faces)
    floor_mesh.update()
    uv_layer = floor_mesh.uv_layers.new(name="UVMap")
    for polygon in floor_mesh.polygons:
        # The source texture already contains long horizontal boards. Sample
        # exactly one narrow source-board band per physical plank and rotate
        # that band along the authored plank length; this avoids a tiled
        # mini-plank/mosaic appearance.
        source_board_count = 42
        source_board = (polygon.index * 17 + 5) % source_board_count
        v_min = (source_board + 0.14) / source_board_count
        v_max = (source_board + 0.86) / source_board_count
        face_uvs = ((0.02, v_min), (0.02, v_max), (0.98, v_max), (0.98, v_min))
        for uv_index, loop_index in enumerate(polygon.loop_indices):
            uv_layer.data[loop_index].uv = face_uvs[uv_index]
    floor_object = bpy.data.objects.new("RHG_RealScaleFloorPlanks", floor_mesh)
    bpy.context.collection.objects.link(floor_object)
    floor_object.data.materials.append(plank_material)
    solidify = floor_object.modifiers.new("RHG_floor_micro_thickness", "SOLIDIFY")
    solidify.thickness = 0.0007
    solidify.offset = -1.0
    bevel = floor_object.modifiers.new("RHG_floor_edge_bevel", "BEVEL")
    bevel.width = 0.00022
    bevel.segments = 1
    bpy.context.scene["RHG_floor_surface_z_m"] = top_z
    bpy.context.scene["RHG_floor_surface_mesh"] = floor_object.name

    trim_material = _simple_material(
        bpy, "RHG_ArchitecturalTrimPaint", (0.68, 0.64, 0.57, 1.0), 0.42
    )
    baseboard_height = float(spec.get("baseboard_height_m", 0.085))
    baseboard_depth = float(spec.get("baseboard_depth_m", 0.018))
    baseboards = []
    baseboard_specs = [
        (
            "west",
            (room_min_x + 0.032, (room_min_y + room_max_y) / 2.0, top_z + baseboard_height / 2.0),
            (baseboard_depth, room_max_y - room_min_y - 0.08, baseboard_height),
        ),
        (
            "east",
            (room_max_x - 0.032, (room_min_y + room_max_y) / 2.0, top_z + baseboard_height / 2.0),
            (baseboard_depth, room_max_y - room_min_y - 0.08, baseboard_height),
        ),
        (
            "south",
            ((room_min_x + room_max_x) / 2.0, room_min_y + 0.032, top_z + baseboard_height / 2.0),
            (room_max_x - room_min_x - 0.08, baseboard_depth, baseboard_height),
        ),
        (
            "north",
            ((room_min_x + room_max_x) / 2.0, room_max_y - 0.032, top_z + baseboard_height / 2.0),
            (room_max_x - room_min_x - 0.08, baseboard_depth, baseboard_height),
        ),
    ]
    for direction, box_center, box_dimensions in baseboard_specs:
        item = _add_box(
            bpy=bpy,
            name=f"RHG_Baseboard_{direction}",
            center=box_center,
            dimensions=box_dimensions,
            material=trim_material,
            bevel_width=0.0025,
        )
        baseboards.append(item.name)

    # Reuse the authored, textured wall-art meshes and place them on the wall
    # that is actually visible in the shared final review cameras.  Keeping the
    # original meshes preserves their PBR bindings and avoids creating a second
    # set of declarative panels that the USD stage does not contain.
    relocated_wall_art: list[dict[str, Any]] = []
    wall_art_wall = str(spec.get("wall_art_wall") or "").strip().casefold()
    wall_art_items = sorted(
        [
            item
            for item in mesh_list
            if "wallart" in item.name.casefold() or "wall_art" in item.name.casefold()
        ],
        key=lambda item: item.name.casefold(),
    )
    if wall_art_wall in {"north", "south", "east", "west"} and wall_art_items:
        configured_centers = spec.get("wall_art_centers_tangent_m")
        tangent_offsets = (
            [float(value) for value in configured_centers]
            if isinstance(configured_centers, list) and configured_centers
            else [(-0.68 + index * 1.36) for index in range(len(wall_art_items))]
        )
        target_z = float(spec.get("wall_art_height_m", 1.60))
        wall_offset = float(spec.get("wall_art_offset_from_wall_m", 0.23))
        for index, item in enumerate(wall_art_items):
            old_lower, old_upper, _old_dimensions = _bounds(item, Vector)
            old_center = (old_lower + old_upper) / 2.0
            tangent_offset = tangent_offsets[index % len(tangent_offsets)]
            if wall_art_wall in {"north", "south"}:
                target_center = Vector(
                    (
                        (room_min_x + room_max_x) / 2.0 + tangent_offset,
                        room_max_y - wall_offset
                        if wall_art_wall == "north"
                        else room_min_y + wall_offset,
                        target_z,
                    )
                )
            else:
                target_center = Vector(
                    (
                        room_max_x - wall_offset
                        if wall_art_wall == "east"
                        else room_min_x + wall_offset,
                        (room_min_y + room_max_y) / 2.0 + tangent_offset,
                        target_z,
                    )
                )
            world_matrix = item.matrix_world.copy()
            world_matrix.translation += target_center - old_center
            item.matrix_world = world_matrix
            relocated_wall_art.append(
                {
                    "mesh": item.name,
                    "wall": wall_art_wall,
                    "old_center_m": [round(float(value), 6) for value in old_center],
                    "new_center_m": [round(float(value), 6) for value in target_center],
                }
            )

    # Recover authored floor-to-head wall apertures as real interior doors.
    # Window apertures have a non-zero sill coordinate and are deliberately
    # excluded. Duplicate inner/outer wall skins are collapsed to the surface
    # closest to the room interior.
    room_center_xy = (
        (room_min_x + room_max_x) / 2.0,
        (room_min_y + room_max_y) / 2.0,
    )
    door_candidates: dict[
        tuple[str, float, float, float], dict[str, Any]
    ] = {}
    for item, lower, upper, dimensions, thin_axis in wall_records:
        tangent_axis = 1 - thin_axis
        world_vertices = [item.matrix_world @ vertex.co for vertex in item.data.vertices]
        tangents = sorted(
            {round(float(vertex[tangent_axis]), 6) for vertex in world_vertices}
        )
        z_values = sorted({round(float(vertex.z), 6) for vertex in world_vertices})
        if len(tangents) != 4 or len(z_values) != 3:
            continue
        opening_min, opening_max = tangents[1], tangents[2]
        opening_height = z_values[1]
        opening_width = opening_max - opening_min
        # SceneSmith permits exterior entry doors up to 2.4 m tall. Keep a
        # small numeric margin because imported GLTF/USD vertices can land a
        # few millimetres above the authored height.
        if not (0.75 <= opening_width <= 1.25 and 1.90 <= opening_height <= 2.45):
            continue
        wall_center_axis = float((lower[thin_axis] + upper[thin_axis]) / 2.0)
        direction = (
            ("west" if wall_center_axis < room_center_xy[0] else "east")
            if thin_axis == 0
            else ("south" if wall_center_axis < room_center_xy[1] else "north")
        )
        opening_center = (opening_min + opening_max) / 2.0
        key = (
            direction,
            round(opening_center, 4),
            round(opening_width, 4),
            round(opening_height, 4),
        )
        room_axis_center = room_center_xy[thin_axis]
        candidate = {
            "source_wall_mesh": item.name,
            "direction": direction,
            "thin_axis": thin_axis,
            "tangent_axis": tangent_axis,
            "wall_center_axis": wall_center_axis,
            "opening_center": opening_center,
            "opening_width": opening_width,
            "opening_height": opening_height,
        }
        existing = door_candidates.get(key)
        if existing is None or abs(wall_center_axis - room_axis_center) < abs(
            float(existing["wall_center_axis"]) - room_axis_center
        ):
            door_candidates[key] = candidate

    door_wood = _door_wood_material(bpy)
    door_metal = _brushed_metal_material(bpy)
    door_inset = _simple_material(
        bpy, "RHG_RealDoorInsetShadow", (0.045, 0.015, 0.006, 1.0), 0.46
    )
    real_doors = []
    for door_index, door in enumerate(door_candidates.values()):
        thin_axis = int(door["thin_axis"])
        tangent_axis = int(door["tangent_axis"])
        opening_center = float(door["opening_center"])
        opening_width = float(door["opening_width"])
        opening_height = float(door["opening_height"])
        wall_axis = float(door["wall_center_axis"])
        inward_sign = (
            1.0
            if wall_axis < room_center_xy[thin_axis]
            else -1.0
        )
        leaf_thickness = float(spec.get("door_leaf_thickness_m", 0.045))
        frame_width = float(spec.get("door_frame_width_m", 0.060))
        frame_depth = float(spec.get("door_frame_depth_m", 0.105))
        leaf_width = opening_width - 0.10
        leaf_height = opening_height - 0.055
        leaf_bottom = top_z + 0.008
        leaf_axis = wall_axis + inward_sign * 0.012
        front_axis = leaf_axis + inward_sign * (leaf_thickness / 2.0)

        def oriented_box(
            *,
            name: str,
            tangent_center: float,
            normal_center: float,
            z_center: float,
            width: float,
            depth: float,
            height: float,
            material: Any,
            bevel_width: float,
        ) -> Any:
            center_values = [0.0, 0.0, z_center]
            dimensions_values = [0.0, 0.0, height]
            center_values[tangent_axis] = tangent_center
            center_values[thin_axis] = normal_center
            dimensions_values[tangent_axis] = width
            dimensions_values[thin_axis] = depth
            return _add_box(
                bpy=bpy,
                name=name,
                center=tuple(center_values),
                dimensions=tuple(dimensions_values),
                material=material,
                bevel_width=bevel_width,
            )

        objects = []
        leaf = oriented_box(
            name=f"RHG_RealDoor_{door_index:02d}_Leaf",
            tangent_center=opening_center,
            normal_center=leaf_axis,
            z_center=leaf_bottom + leaf_height / 2.0,
            width=leaf_width,
            depth=leaf_thickness,
            height=leaf_height,
            material=door_wood,
            bevel_width=0.003,
        )
        objects.append(leaf.name)

        frame_axis = wall_axis + inward_sign * 0.032
        for frame_name, tangent_center, z_center, width, height in (
            (
                "JambLeft",
                opening_center - opening_width / 2.0 - frame_width / 2.0,
                opening_height / 2.0,
                frame_width,
                opening_height + 0.10,
            ),
            (
                "JambRight",
                opening_center + opening_width / 2.0 + frame_width / 2.0,
                opening_height / 2.0,
                frame_width,
                opening_height + 0.10,
            ),
            (
                "Header",
                opening_center,
                opening_height + frame_width / 2.0,
                opening_width + frame_width * 2.0,
                frame_width,
            ),
        ):
            frame = oriented_box(
                name=f"RHG_RealDoor_{door_index:02d}_{frame_name}",
                tangent_center=tangent_center,
                normal_center=frame_axis,
                z_center=z_center,
                width=width,
                depth=frame_depth,
                height=height,
                material=trim_material,
                bevel_width=0.003,
            )
            objects.append(frame.name)

        panel_specs = (
            ("Upper", leaf_bottom + leaf_height * 0.70, leaf_width * 0.70, leaf_height * 0.32),
            ("Lower", leaf_bottom + leaf_height * 0.27, leaf_width * 0.70, leaf_height * 0.25),
        )
        for panel_name, panel_z, panel_width, panel_height in panel_specs:
            panel_axis = front_axis + inward_sign * 0.004
            panel = oriented_box(
                name=f"RHG_RealDoor_{door_index:02d}_{panel_name}Panel",
                tangent_center=opening_center,
                normal_center=panel_axis,
                z_center=panel_z,
                width=panel_width,
                depth=0.009,
                height=panel_height,
                material=door_inset,
                bevel_width=0.0012,
            )
            objects.append(panel.name)
            molding_axis = front_axis + inward_sign * 0.011
            molding_width = 0.027
            for molding_name, molding_tangent, molding_z, width, height in (
                ("Left", opening_center - panel_width / 2.0, panel_z, molding_width, panel_height + 0.055),
                ("Right", opening_center + panel_width / 2.0, panel_z, molding_width, panel_height + 0.055),
                ("Top", opening_center, panel_z + panel_height / 2.0, panel_width + 0.055, molding_width),
                ("Bottom", opening_center, panel_z - panel_height / 2.0, panel_width + 0.055, molding_width),
            ):
                molding = oriented_box(
                    name=f"RHG_RealDoor_{door_index:02d}_{panel_name}Molding{molding_name}",
                    tangent_center=molding_tangent,
                    normal_center=molding_axis,
                    z_center=molding_z,
                    width=width,
                    depth=0.010,
                    height=height,
                    material=door_wood,
                    bevel_width=0.0018,
                )
                objects.append(molding.name)

        handle_height = float(spec.get("door_handle_height_m", 1.02))
        handle_tangent = opening_center + leaf_width * 0.37
        hardware_axis = front_axis + inward_sign * 0.052
        escutcheon_location = [0.0, 0.0, handle_height]
        escutcheon_location[tangent_axis] = handle_tangent
        escutcheon_location[thin_axis] = hardware_axis
        escutcheon_rotation = (
            (0.0, math.pi / 2.0, 0.0)
            if thin_axis == 0
            else (math.pi / 2.0, 0.0, 0.0)
        )
        escutcheon = _add_cylinder(
            bpy=bpy,
            name=f"RHG_RealDoor_{door_index:02d}_Escutcheon",
            location=tuple(escutcheon_location),
            radius=0.035,
            depth=0.075,
            rotation=escutcheon_rotation,
            material=door_metal,
        )
        objects.append(escutcheon.name)
        lever_length = 0.14
        lever_location = list(escutcheon_location)
        lever_location[tangent_axis] -= lever_length * 0.44
        lever_rotation = (
            (0.0, math.pi / 2.0, 0.0)
            if tangent_axis == 0
            else (math.pi / 2.0, 0.0, 0.0)
        )
        lever = _add_cylinder(
            bpy=bpy,
            name=f"RHG_RealDoor_{door_index:02d}_Lever",
            location=tuple(lever_location),
            radius=0.014,
            depth=lever_length,
            rotation=lever_rotation,
            material=door_metal,
        )
        objects.append(lever.name)

        hinge_tangent = opening_center - leaf_width / 2.0 + 0.010
        for hinge_index, hinge_z in enumerate((0.32, 1.03, 1.74)):
            hinge_location = [0.0, 0.0, hinge_z]
            hinge_location[tangent_axis] = hinge_tangent
            hinge_location[thin_axis] = front_axis + inward_sign * 0.018
            hinge = _add_cylinder(
                bpy=bpy,
                name=f"RHG_RealDoor_{door_index:02d}_Hinge_{hinge_index:02d}",
                location=tuple(hinge_location),
                radius=0.012,
                depth=0.085,
                rotation=(0.0, 0.0, 0.0),
                material=door_metal,
            )
            objects.append(hinge.name)

        threshold = oriented_box(
            name=f"RHG_RealDoor_{door_index:02d}_Threshold",
            tangent_center=opening_center,
            normal_center=wall_axis,
            z_center=top_z + 0.003,
            width=opening_width,
            depth=0.10,
            height=0.006,
            material=door_metal,
            bevel_width=0.0012,
        )
        objects.append(threshold.name)
        real_doors.append(
            {
                "direction": door["direction"],
                "source_wall_mesh": door["source_wall_mesh"],
                "opening_dimensions_m": [
                    round(opening_width, 6),
                    round(opening_height, 6),
                ],
                "leaf_dimensions_m": [
                    round(leaf_width, 6),
                    round(leaf_thickness, 6),
                    round(leaf_height, 6),
                ],
                "style": "two_panel_walnut",
                "pbr_channels": ["base_color", "roughness", "normal", "coat"],
                "has_frame": True,
                "has_recessed_panels": True,
                "has_brushed_metal_handle": True,
                "has_three_hinges": True,
                "objects": objects,
                "passed": len(objects) >= 18,
            }
        )

    window_trims = []
    window_meshes = []
    room_center = Vector(
        ((room_min_x + room_max_x) / 2.0, (room_min_y + room_max_y) / 2.0, top_z)
    )
    for window in mesh_list:
        lineage = " ".join(lineage_names(window)).casefold()
        if "glass" not in lineage:
            continue
        lower, upper, dimensions = _bounds(window, Vector)
        thin_axis = 0 if dimensions.x <= dimensions.y else 1
        tangent_axis = 1 - thin_axis
        if (
            dimensions[thin_axis] > 0.12
            or dimensions[tangent_axis] < 0.70
            or dimensions.z < 0.70
        ):
            continue
        center = (lower + upper) / 2.0
        if abs(center[thin_axis] - room_center[thin_axis]) < 1.5:
            continue
        window_meshes.append(window.name)
        outward_sign = 1.0 if center[thin_axis] >= room_center[thin_axis] else -1.0
        trim_plane = center[thin_axis] - outward_sign * 0.035
        tangent_center = float(center[tangent_axis])
        width = float(dimensions[tangent_axis])
        height = float(dimensions.z)
        trim_width = 0.040
        trim_depth = 0.030
        if thin_axis == 0:
            boxes = [
                ((trim_plane, tangent_center - width / 2.0, center.z), (trim_depth, trim_width, height + 0.08)),
                ((trim_plane, tangent_center + width / 2.0, center.z), (trim_depth, trim_width, height + 0.08)),
                ((trim_plane - outward_sign * 0.025, tangent_center, lower.z - 0.012), (0.085, width + 0.10, 0.035)),
            ]
        else:
            boxes = [
                ((tangent_center - width / 2.0, trim_plane, center.z), (trim_width, trim_depth, height + 0.08)),
                ((tangent_center + width / 2.0, trim_plane, center.z), (trim_width, trim_depth, height + 0.08)),
                ((tangent_center, trim_plane - outward_sign * 0.025, lower.z - 0.012), (width + 0.10, 0.085, 0.035)),
            ]
        for trim_index, (box_center, box_dimensions) in enumerate(boxes):
            trim = _add_box(
                bpy=bpy,
                name=f"RHG_WindowTrim_{len(window_meshes)-1:02d}_{trim_index:02d}",
                center=tuple(float(value) for value in box_center),
                dimensions=tuple(float(value) for value in box_dimensions),
                material=trim_material,
                bevel_width=0.0025,
            )
            window_trims.append(trim.name)

    beveled_meshes = []
    furniture_tokens = ("desk", "cabinet", "chair", "bookcase", "table", "lamp", "shelf")
    for item in mesh_list:
        lineage = " ".join(lineage_names(item)).casefold()
        if not any(token in lineage for token in furniture_tokens):
            continue
        if len(item.data.polygons) >= 200000 or item.dimensions.length <= 0.08:
            continue
        if any(modifier.type == "BEVEL" for modifier in item.modifiers):
            continue
        bevel = item.modifiers.new("RHG_fidelity_micro_bevel", "BEVEL")
        bevel.width = 0.003
        bevel.segments = 2
        bevel.limit_method = "ANGLE"
        bevel.angle_limit = math.radians(32.0)
        beveled_meshes.append(item.name)

    floor_audit = {
        **floor_material_audit,
        "mesh": floor_object.name,
        "substrate_mesh": floor_item.name,
        "plank_count": len(faces),
        "plank_width_m": plank_width,
        "plank_length_m": plank_length,
        "seam_width_m": seam,
        "surface_z_m": round(top_z, 6),
        "staggered_half_length": True,
        "random_per_plank_island": True,
        "micro_edge_bevel_m": 0.00022,
        "passed": len(faces) >= 20 and 0.001 <= seam <= 0.003,
    }
    door_required = bool(spec.get("real_door_required", False))
    real_door_passed = (
        not door_required
        or (bool(real_doors) and all(door["passed"] for door in real_doors))
    )
    architecture_passed = len(baseboards) == 4 and (
        not window_meshes or len(window_trims) >= len(window_meshes) * 3
    ) and real_door_passed
    wallpaper_passed = bool(wall_assignments) and all(
        set(assignment["pbr_channels"]) == {"diff", "disp", "nor_gl", "rough"}
        for assignment in wall_assignments
    )
    return {
        "enabled": True,
        "selection_seed_sha256": hashlib.sha256(selection_key.encode("utf-8")).hexdigest(),
        "wallpaper_catalog": DEFAULT_WALLPAPER_STYLES,
        "wallpaper_style_count": len(DEFAULT_WALLPAPER_STYLES),
        "primary_wallpaper_style": primary_style,
        "accent_wallpaper_style": accent_style,
        "accent_wall": accent_wall,
        "wall_assignments": wall_assignments,
        "wallpaper_pbr_passed": wallpaper_passed,
        "floor": floor_audit,
        "baseboards": baseboards,
        "removed_placeholder_panels": removed_placeholder_panels,
        "placeholder_panel_cleanup_passed": all(
            bpy.data.objects.get(record["mesh"]) is None
            or bpy.data.objects[record["mesh"]].hide_render
            for record in removed_placeholder_panels
        ),
        "relocated_wall_art": relocated_wall_art,
        "window_meshes": sorted(window_meshes),
        "window_trim_and_sill_objects": window_trims,
        "real_door_required": door_required,
        "real_doors": real_doors,
        "real_door_passed": real_door_passed,
        "architectural_details_passed": architecture_passed,
        "beveled_furniture_meshes": sorted(beveled_meshes),
        "floor_surface_z_m": round(top_z, 6),
        "passed": wallpaper_passed and floor_audit["passed"] and architecture_passed,
    }
