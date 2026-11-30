from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable, Iterable


def _as_float(spec: dict[str, Any], key: str, env_key: str, default: float) -> float:
    raw = os.environ.get(env_key)
    if raw is None:
        raw = spec.get(key, default)
    return float(raw)


def _window_spec(asset_lock: dict[str, Any]) -> dict[str, Any]:
    configured = asset_lock.get("global_window_scenery") or {}
    if configured and not isinstance(configured, dict):
        raise ValueError("global_window_scenery must be an object")
    return dict(configured)


def _select_scenery(
    spec: dict[str, Any], selection_key: str, selection_offset: int = 0
) -> tuple[Path | None, dict[str, Any]]:
    explicit = str(
        os.environ.get("RHG_WINDOW_SCENERY_IMAGE")
        or spec.get("texture_file")
        or ""
    ).strip()
    if explicit:
        return Path(explicit).expanduser().resolve(), {
            "selection_mode": "explicit",
            "selection_offset": int(selection_offset),
            "library_manifest": None,
            "library_active_count": 1,
            "selected_asset_id": None,
            "source_url": str(
                os.environ.get("RHG_WINDOW_SCENERY_SOURCE_URL")
                or spec.get("source_url")
                or ""
            ),
            "source_license": str(
                os.environ.get("RHG_WINDOW_SCENERY_SOURCE_LICENSE")
                or spec.get("source_license")
                or ""
            ),
        }
    manifest_text = str(
        os.environ.get("RHG_WINDOW_SCENERY_MANIFEST")
        or spec.get("texture_library_manifest")
        or ""
    ).strip()
    if not manifest_text:
        return None, {"selection_mode": "disabled"}
    manifest_path = Path(manifest_text).expanduser().resolve()
    if not manifest_path.is_file():
        raise RuntimeError(f"declared window scenery manifest is missing: {manifest_path}")
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = [
        item
        for item in payload.get("assets", [])
        if isinstance(item, dict)
        and str(item.get("status") or "ACTIVE").upper() == "ACTIVE"
        and str(item.get("file") or "").strip()
    ]
    records.sort(key=lambda item: str(item.get("asset_id") or item["file"]))
    if not records:
        raise RuntimeError(f"window scenery manifest has no ACTIVE assets: {manifest_path}")
    library_active_count = len(records)
    raw_preferred_roots = (
        os.environ.get("RHG_WINDOW_SCENERY_CATEGORY_ROOTS", "").split(",")
        if os.environ.get("RHG_WINDOW_SCENERY_CATEGORY_ROOTS")
        else spec.get("preferred_category_roots") or []
    )
    preferred_roots = [
        str(value).strip() for value in raw_preferred_roots if str(value).strip()
    ]
    selected_category_root = None
    for preferred_root in preferred_roots:
        matching = [
            item
            for item in records
            if str(item.get("category") or "").split("/", 1)[0].casefold()
            == preferred_root.casefold()
        ]
        if len(matching) >= 2:
            records = matching
            selected_category_root = preferred_root
            break
    seed = str(
        os.environ.get("RHG_WINDOW_SCENERY_SEED")
        or spec.get("selection_seed")
        or selection_key
    )
    # Build a deterministic, seed-specific permutation. Consecutive windows
    # then receive different scenery while preview and critic renders retain
    # the exact same assignment for the same scene.
    ranked_records = sorted(
        records,
        key=lambda item: hashlib.sha256(
            (
                seed
                + "\0"
                + str(item.get("asset_id") or item["file"])
            ).encode("utf-8")
        ).digest(),
    )
    selected_index = int(selection_offset) % len(ranked_records)
    selected = ranked_records[selected_index]
    return Path(str(selected["file"])).expanduser().resolve(), {
        "selection_mode": "stable_hash",
        "selection_offset": int(selection_offset),
        "selected_library_index": selected_index,
        "selection_seed_sha256": hashlib.sha256(seed.encode("utf-8")).hexdigest(),
        "library_manifest": str(manifest_path),
        "library_active_count": library_active_count,
        "selection_pool_count": len(records),
        "coherence_category_root": selected_category_root,
        "selected_asset_id": selected.get("asset_id"),
        "selected_category": selected.get("category"),
        "selected_attributes": selected.get("attributes") or {},
        "source_url": str(selected.get("source_page") or ""),
        "source_license": str(selected.get("license") or payload.get("license") or ""),
    }


def apply_window_daylight(
    *,
    bpy: Any,
    meshes: Iterable[Any],
    lineage_names: Callable[[Any], list[str]],
    asset_lock: dict[str, Any],
    room_center: Any,
    selection_key: str,
) -> dict[str, Any]:
    """Add a photographic exterior and a soft daylight emitter per real window.

    The scenery and lights are presentation-only Blender objects. The benchmark
    USD remains unchanged, while preview and critic renderers share this exact
    implementation and therefore cannot drift independently.
    """

    from mathutils import Vector

    spec = _window_spec(asset_lock)
    initial_image_path, initial_selection_audit = _select_scenery(spec, selection_key)
    if initial_image_path is None:
        return {"enabled": False, "reason": "no window scenery image declared"}
    if not initial_image_path.is_file():
        raise RuntimeError(
            f"declared window scenery image is missing: {initial_image_path}"
        )

    raw_patterns = spec.get("mesh_name_patterns") or ["glass"]
    if not isinstance(raw_patterns, list) or not raw_patterns:
        raise ValueError("global_window_scenery.mesh_name_patterns must be a non-empty list")
    patterns = tuple(str(value).casefold() for value in raw_patterns if str(value).strip())
    if not patterns:
        raise ValueError("global_window_scenery.mesh_name_patterns contains no usable pattern")

    backdrop_offset = _as_float(
        spec, "backdrop_offset_m", "RHG_WINDOW_BACKDROP_OFFSET_M", 0.08
    )
    light_offset = _as_float(
        spec, "light_offset_m", "RHG_WINDOW_LIGHT_OFFSET_M", 0.12
    )
    light_energy = _as_float(
        spec, "daylight_energy", "RHG_WINDOW_DAYLIGHT_ENERGY", 520.0
    )
    emission_strength = _as_float(
        spec, "emission_strength", "RHG_WINDOW_SCENERY_EMISSION", 0.22
    )
    margin = _as_float(spec, "backdrop_margin_m", "RHG_WINDOW_BACKDROP_MARGIN_M", 0.025)
    raw_color = spec.get("daylight_color_rgb") or (0.82, 0.90, 1.0)
    daylight_color = tuple(float(value) for value in raw_color)
    if len(daylight_color) != 3:
        raise ValueError("global_window_scenery.daylight_color_rgb must contain three values")

    candidates = []
    for item in meshes:
        lineage = " ".join(lineage_names(item)).casefold()
        if not any(pattern in lineage for pattern in patterns):
            continue
        corners = [item.matrix_world @ Vector(corner) for corner in item.bound_box]
        lower = Vector(tuple(min(point[axis] for point in corners) for axis in range(3)))
        upper = Vector(tuple(max(point[axis] for point in corners) for axis in range(3)))
        dimensions = upper - lower
        thin_axis = 0 if dimensions.x <= dimensions.y else 1
        tangent_axis = 1 if thin_axis == 0 else 0
        # Exclude cabinet glass, screens, and other small glazing-like details.
        if (
            dimensions[thin_axis] > 0.12
            or dimensions[tangent_axis] < 0.70
            or dimensions.z < 0.70
        ):
            continue
        center = (lower + upper) / 2.0
        horizontal_boundary_distance = abs(center[thin_axis] - room_center[thin_axis])
        if horizontal_boundary_distance < 1.5:
            continue
        candidates.append((item, lower, upper, dimensions, center, thin_axis, tangent_axis))
    candidates.sort(key=lambda candidate: candidate[0].name.casefold())

    scenery_objects = []
    daylight_lights = []
    glass_meshes = []
    window_selections = []
    occluding_decorations_hidden = []
    for index, (window, lower, upper, dimensions, center, thin_axis, tangent_axis) in enumerate(
        candidates
    ):
        image_path, selection_audit = _select_scenery(
            spec, selection_key, selection_offset=index
        )
        if image_path is None or not image_path.is_file():
            raise RuntimeError(
                f"window {window.name} selected missing scenery image: {image_path}"
            )
        image = bpy.data.images.load(str(image_path), check_existing=True)
        image.colorspace_settings.name = "sRGB"
        image_aspect = float(image.size[0]) / max(float(image.size[1]), 1.0)
        texture_sha256 = hashlib.sha256(image_path.read_bytes()).hexdigest()
        window_selections.append(
            {
                "window_mesh": window.name,
                **selection_audit,
                "texture_file": str(image_path),
                "texture_sha256": texture_sha256,
            }
        )

        outward_sign = 1.0 if center[thin_axis] >= room_center[thin_axis] else -1.0
        plane_coordinate = center[thin_axis] + outward_sign * backdrop_offset
        tangent_min = lower[tangent_axis] - margin
        tangent_max = upper[tangent_axis] + margin
        vertical_min = lower.z - margin
        vertical_max = upper.z + margin
        if thin_axis == 0:
            vertices = [
                (plane_coordinate, tangent_min, vertical_min),
                (plane_coordinate, tangent_max, vertical_min),
                (plane_coordinate, tangent_max, vertical_max),
                (plane_coordinate, tangent_min, vertical_max),
            ]
        else:
            vertices = [
                (tangent_min, plane_coordinate, vertical_min),
                (tangent_max, plane_coordinate, vertical_min),
                (tangent_max, plane_coordinate, vertical_max),
                (tangent_min, plane_coordinate, vertical_max),
            ]

        mesh_data = bpy.data.meshes.new(f"RHG_WindowSceneryMesh_{index:02d}")
        mesh_data.from_pydata(vertices, [], [(0, 1, 2, 3)])
        mesh_data.update()
        uv_layer = mesh_data.uv_layers.new(name="UVMap")
        window_aspect = max(tangent_max - tangent_min, 0.01) / max(
            vertical_max - vertical_min, 0.01
        )
        if window_aspect < image_aspect:
            visible_u = window_aspect / image_aspect
            u_min, u_max = (1.0 - visible_u) / 2.0, (1.0 + visible_u) / 2.0
            v_min, v_max = 0.0, 1.0
        else:
            visible_v = image_aspect / window_aspect
            u_min, u_max = 0.0, 1.0
            v_min, v_max = (1.0 - visible_v) / 2.0, (1.0 + visible_v) / 2.0
        uv_coordinates = ((u_min, v_min), (u_max, v_min), (u_max, v_max), (u_min, v_max))
        for loop in mesh_data.loops:
            uv_layer.data[loop.index].uv = uv_coordinates[loop.vertex_index]

        scenery = bpy.data.objects.new(f"RHG_WindowScenery_{index:02d}", mesh_data)
        bpy.context.collection.objects.link(scenery)
        material = bpy.data.materials.new(f"RHG_WindowSceneryMaterial_{index:02d}")
        material.use_nodes = True
        nodes = material.node_tree.nodes
        links = material.node_tree.links
        shader = nodes.get("Principled BSDF")
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = image
        texture.extension = "CLIP"
        links.new(texture.outputs["Color"], shader.inputs["Base Color"])
        shader.inputs["Roughness"].default_value = 0.52
        coat = shader.inputs.get("Coat Weight") or shader.inputs.get("Clearcoat")
        if coat is not None:
            coat.default_value = 0.16
        coat_roughness = shader.inputs.get("Coat Roughness") or shader.inputs.get(
            "Clearcoat Roughness"
        )
        if coat_roughness is not None:
            coat_roughness.default_value = 0.12
        emission_color = shader.inputs.get("Emission Color") or shader.inputs.get("Emission")
        if emission_color is not None:
            links.new(texture.outputs["Color"], emission_color)
        emission_input = shader.inputs.get("Emission Strength")
        if emission_input is not None:
            emission_input.default_value = emission_strength
        scenery.data.materials.append(material)
        scenery_objects.append(scenery.name)

        # Generated window panes can be non-planar after USD triangulation and
        # create bright triangular transmission artifacts. The backplate keeps
        # the authored frame and aperture, while its clear coat provides a
        # stable glass-like reflection in both Eevee and Cycles.
        window.hide_render = True
        glass_meshes.append(window.name)

        light_location = center.copy()
        light_location[thin_axis] -= outward_sign * light_offset
        bpy.ops.object.light_add(type="AREA", location=tuple(light_location))
        light = bpy.context.object
        light.name = f"RHG_WindowDaylight_{index:02d}"
        light.data.energy = light_energy
        light.data.color = daylight_color
        light.data.shape = "RECTANGLE"
        light.data.size = max(float(dimensions[tangent_axis]) * 0.92, 0.35)
        light.data.size_y = max(float(dimensions.z) * 0.92, 0.35)
        light.data.use_shadow = True
        target = room_center.copy()
        target.z = max(center.z - 0.28, room_center.z)
        light.rotation_euler = (target - light.location).to_track_quat("-Z", "Y").to_euler()
        daylight_lights.append(
            {
                "name": light.name,
                "location_m": [round(float(value), 6) for value in light.location],
                "energy": light_energy,
                "size_m": [round(float(light.data.size), 6), round(float(light.data.size_y), 6)],
                "color_rgb": [round(float(value), 6) for value in daylight_color],
                "casts_shadow": True,
            }
        )

        for decoration in meshes:
            if "wallart" not in " ".join(lineage_names(decoration)).casefold():
                continue
            decoration_corners = [
                decoration.matrix_world @ Vector(corner) for corner in decoration.bound_box
            ]
            decoration_min = Vector(
                tuple(min(point[axis] for point in decoration_corners) for axis in range(3))
            )
            decoration_max = Vector(
                tuple(max(point[axis] for point in decoration_corners) for axis in range(3))
            )
            coplanar = abs(
                (decoration_min[thin_axis] + decoration_max[thin_axis]) / 2.0
                - center[thin_axis]
            ) < 0.25
            overlaps = (
                decoration_max[tangent_axis] > lower[tangent_axis]
                and decoration_min[tangent_axis] < upper[tangent_axis]
                and decoration_max.z > lower.z
                and decoration_min.z < upper.z
            )
            if coplanar and overlaps:
                decoration.hide_render = True
                if decoration.name not in occluding_decorations_hidden:
                    occluding_decorations_hidden.append(decoration.name)

    if not candidates:
        raise RuntimeError(
            "window scenery was declared, but no room-boundary window glass matched"
        )
    texture_hashes = [item["texture_sha256"] for item in window_selections]
    distinct_texture_count = len(set(texture_hashes))
    different_image_per_window = distinct_texture_count == len(window_selections)
    distinct_images_required = (
        initial_selection_audit.get("selection_mode") == "stable_hash"
        and int(initial_selection_audit.get("library_active_count") or 0)
        >= len(window_selections)
    )
    return {
        "enabled": True,
        "selection_mode": initial_selection_audit.get("selection_mode"),
        "selection_seed_sha256": initial_selection_audit.get("selection_seed_sha256"),
        "library_manifest": initial_selection_audit.get("library_manifest"),
        "library_active_count": initial_selection_audit.get("library_active_count"),
        "selection_pool_count": initial_selection_audit.get("selection_pool_count"),
        "coherence_category_root": initial_selection_audit.get(
            "coherence_category_root"
        ),
        "window_selections": window_selections,
        "selected_asset_ids": [
            item.get("selected_asset_id") for item in window_selections
        ],
        "texture_files": [item["texture_file"] for item in window_selections],
        "texture_sha256s": texture_hashes,
        "distinct_texture_count": distinct_texture_count,
        "different_image_per_window": different_image_per_window,
        "window_meshes": sorted(glass_meshes),
        "original_window_glass_hidden": sorted(glass_meshes),
        "scenery_objects": sorted(scenery_objects),
        "daylight_lights": daylight_lights,
        "occluding_decorations_hidden": sorted(occluding_decorations_hidden),
        "passed": bool(glass_meshes)
        and len(scenery_objects) == len(glass_meshes)
        and len(daylight_lights) == len(glass_meshes)
        and (not distinct_images_required or different_image_per_window),
    }
