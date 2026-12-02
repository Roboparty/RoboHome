"""Add measured, translucent sheers to living and bedroom windows.

The revision is intentionally procedural because the reviewed curtain USD
sources live on the generation host. Window dimensions remain authoritative;
the generated panels are a separate scene entity and never change the shell.
"""
import rhg_paths
import copy
import json
import math
import os
from pathlib import Path


TARGET_ROOM_TYPES = frozenset(("living_room", "master_bedroom", "guest_bedroom"))
TARGET_ROOM_IDS = frozenset(("living", "master", "guest", "bedroom_3"))
CURTAIN_ASSET_ID = "interioragent:kujiale_0066/Meshes/curtain_0000"
CURTAIN_ASSET_SHA256 = "0185757911a00d2e7c2d7f5cbb326636557c8412a6643d68e626f385c7f1712d"
CURTAIN_ASSET_PATH = Path(
    os.environ.get(
        "RHG_WINDOW_CURTAIN_ASSET",
        '${RHG_LIBRARY_ROOT}/models/robohousegen/high_quality/InteriorAgent/kujiale_0066/Meshes/curtain_0000.usd',
    )
)
CURTAIN_ASSET_DIMENSIONS_M = (2.8520536423, 0.1927373037, 2.8598862886)
PANEL_SPAN_RATIO = 0.58
TRACK_HEIGHT_OFFSET_M = 0.06
TRACK_DEPTH_M = 0.028
FOLD_AMPLITUDE_M = 0.012


def _window_width(window):
    if "window_width_m" in window:
        return float(window["window_width_m"])
    lo, hi = window["window_interval_m"]
    return abs(float(hi) - float(lo))


def target_windows(manifest):
    """Return living and bedroom exterior windows in manifest order."""
    windows = manifest.get("floor_plan", {}).get("windows", [])
    return [
        w
        for w in windows
        if w.get("room_type") in TARGET_ROOM_TYPES or w.get("room_id") in TARGET_ROOM_IDS
    ]


def _interior_coordinate(window, wall_thickness):
    half = float(wall_thickness) / 2.0
    side = window.get("side")
    orientation = window["wall_orientation"]
    if orientation == "H":
        return "y", float(window["wall_line_m"]) + (half if side == "S" else -half)
    if orientation == "V":
        return "x", float(window["wall_line_m"]) + (half if side == "W" else -half)
    raise ValueError("Unsupported window wall orientation: " + str(orientation))


def build_sheer_plan(manifest):
    """Build immutable placement records for the target windows."""
    floor_plan = manifest["floor_plan"]
    wall_thickness = floor_plan.get("wall_thickness_m", 0.20)
    wall_height = float(floor_plan.get("wall_height_m", 3.0))
    plan = []
    for window in target_windows(manifest):
        width = _window_width(window)
        sill = float(window["sill_height_m"])
        head = float(window["head_height_m"])
        if not 0.1 < width < 8.0 or not 0.2 < sill < head <= wall_height:
            raise ValueError("Invalid window bounds for sheer: " + window["window_id"])
        axis, interior = _interior_coordinate(window, wall_thickness)
        lo, hi = map(float, window["window_interval_m"])
        if hi <= lo:
            raise ValueError("Invalid window interval for sheer: " + window["window_id"])
        span = width * PANEL_SPAN_RATIO
        center = (lo + hi) / 2.0
        offset = width * 0.23
        track_width = width + 0.08
        panels = []
        for side, panel_center in (("left", center - offset), ("right", center + offset)):
            panels.append(
                {
                    "entity_id": "window_sheer__" + window["window_id"] + "__" + side,
                    "side": side,
                    "axis": axis,
                    "center_m": panel_center,
                    "span_m": span,
                    "low_m": panel_center - span / 2.0,
                    "high_m": panel_center + span / 2.0,
                    "interior_coordinate_m": interior,
                }
            )
        plan.append(
            {
                "window": copy.deepcopy(window),
                "window_id": window["window_id"],
                "room_id": window["room_id"],
                "axis": axis,
                "interior_coordinate_m": interior,
                "panel_span_m": span,
                "panel_height_m": head - sill,
                "asset_depth_m": CURTAIN_ASSET_DIMENSIONS_M[1],
                "track": {
                    "entity_id": "window_sheer__" + window["window_id"] + "__track",
                    "axis": axis,
                    "center_m": center,
                    "width_m": track_width,
                    "height_m": min(wall_height - 0.02, head + TRACK_HEIGHT_OFFSET_M),
                    "depth_m": TRACK_DEPTH_M,
                    "interior_coordinate_m": interior,
                },
                "panels": panels,
            }
        )
    return plan


def _asset_rotation_z(window):
    """Rotate the asset's +X width and +Y front axis into the window wall."""
    orientation = window["wall_orientation"]
    side = window.get("side")
    if orientation == "H":
        return 0.0 if side == "S" else math.pi
    if orientation == "V":
        return math.pi / 2.0 if side == "E" else -math.pi / 2.0
    raise ValueError("Unsupported window wall orientation: " + str(orientation))


def _import_usd_asset(bpy, row):
    """Import one measured USD curtain and bind all of its meshes as one entity."""
    source_path = Path(rhg_paths.resolve(str(CURTAIN_ASSET_PATH)))
    if not source_path.is_file():
        raise FileNotFoundError(
            "Verified curtain USD is unavailable: " + str(CURTAIN_ASSET_PATH)
        )
    before = {obj.name for obj in bpy.context.scene.objects}
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    result = bpy.ops.wm.usd_import(
        filepath=str(source_path),
        import_materials=True,
    )
    if "FINISHED" not in result:
        raise RuntimeError("USD curtain import did not finish: " + str(result))
    imported = [obj for obj in bpy.context.scene.objects if obj.name not in before]
    meshes = [obj for obj in imported if obj.type == "MESH"]
    if not meshes:
        raise RuntimeError("USD curtain import produced no mesh objects")

    asset_id = "window_sheer__" + row["window_id"] + "__asset"
    root = bpy.data.objects.new(asset_id + "__root", None)
    bpy.context.scene.collection.objects.link(root)
    top_level = [obj for obj in imported if obj.parent not in imported]
    for obj in top_level:
        world = obj.matrix_world.copy()
        obj.parent = root
        obj.matrix_world = world

    source_bounds = _bounds(meshes)
    source_dims = tuple(source_bounds[1][i] - source_bounds[0][i] for i in range(3))
    if any(abs(source_dims[i] - CURTAIN_ASSET_DIMENSIONS_M[i]) > 0.02 for i in range(3)):
        raise ValueError("Imported curtain dimensions differ from the verified asset record")
    window = row["window"]
    lo, hi = map(float, window["window_interval_m"])
    sill, head = float(window["sill_height_m"]), float(window["head_height_m"])
    width = hi - lo
    panel_height = head - sill
    root.location = (0.0, 0.0, 0.0)
    root.rotation_euler[2] = _asset_rotation_z(window)
    root.scale = (width / source_dims[0], 1.0, panel_height / source_dims[2])
    bpy.context.view_layer.update()
    placed_bounds = _bounds(meshes)
    target_center = (
        ((lo + hi) / 2.0, row["interior_coordinate_m"], sill + panel_height / 2.0)
        if row["axis"] == "y"
        else (row["interior_coordinate_m"], (lo + hi) / 2.0, sill + panel_height / 2.0)
    )
    placed_center = tuple((placed_bounds[0][i] + placed_bounds[1][i]) / 2.0 for i in range(3))
    root.location = tuple(target_center[i] - placed_center[i] for i in range(3))
    root["entity_id"] = asset_id
    root["window_id"] = row["window_id"]
    root["kind"] = "curtain_asset"
    root["role"] = "window_sheer"
    root["asset_id"] = CURTAIN_ASSET_ID
    root["asset_sha256"] = CURTAIN_ASSET_SHA256
    for obj in meshes:
        obj["entity_id"] = asset_id
        obj["window_id"] = row["window_id"]
        obj["kind"] = "curtain_asset"
        obj["role"] = "window_sheer"
        obj["asset_id"] = CURTAIN_ASSET_ID
    bpy.context.view_layer.update()
    return root, meshes, asset_id


def _bounds(objects):
    vertices = [obj.matrix_world @ vertex.co for obj in objects for vertex in obj.data.vertices]
    if not vertices:
        raise ValueError("Window sheer has no mesh vertices")
    return [
        [min(v[i] for v in vertices) for i in range(3)],
        [max(v[i] for v in vertices) for i in range(3)],
    ]


def _make_track_mesh(bpy, name, row):
    fixed_axis = row["axis"]
    track = row["track"]
    u0 = track["center_m"] - track["width_m"] / 2.0
    u1 = track["center_m"] + track["width_m"] / 2.0
    z = track["height_m"]
    d = track["depth_m"]
    c = track["interior_coordinate_m"]
    if fixed_axis == "y":
        low = (u0, c - d / 2.0, z - d / 2.0)
        high = (u1, c + d / 2.0, z + d / 2.0)
    else:
        low = (c - d / 2.0, u0, z - d / 2.0)
        high = (c + d / 2.0, u1, z + d / 2.0)
    x0, y0, z0 = low
    x1, y1, z1 = high
    vertices = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    mesh = bpy.data.meshes.new(name + "__mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _material(bpy):
    name = "window_sheer__white_translucent"
    material = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    shader = next((node for node in nodes if node.type == "BSDF_PRINCIPLED"), None)
    if shader is None:
        shader = nodes.new("ShaderNodeBsdfPrincipled")
    shader.inputs["Base Color"].default_value = (0.92, 0.95, 0.98, 1.0)
    shader.inputs["Roughness"].default_value = 0.68
    if "Alpha" in shader.inputs:
        shader.inputs["Alpha"].default_value = 0.36
    if "Transmission Weight" in shader.inputs:
        shader.inputs["Transmission Weight"].default_value = 0.08
    try:
        material.surface_render_method = "DITHERED"
    except (AttributeError, TypeError):
        try:
            material.blend_method = "BLEND"
        except (AttributeError, TypeError):
            pass
    material.diffuse_color = (0.92, 0.95, 0.98, 0.36)
    return material


def _build_procedural_curtain_blender(bpy, row):
    """Build procedural pleated curtains in Blender when the external USD curtain asset is unavailable."""
    from procedural_assets import build_procedural_curtain_pair

    window = row["window"]
    lo, hi = map(float, window["window_interval_m"])
    sill, head = float(window["sill_height_m"]), float(window["head_height_m"])
    width = hi - lo
    panel_height = head - sill
    asset = build_procedural_curtain_pair(
        window_width_m=width,
        curtain_height_m=panel_height,
        seed=abs(hash(row["window_id"])) % 10000,
        rod_overhang_m=0.04,
        panel_coverage=0.28,
        include_sheer=True,
    )
    asset_id = "window_sheer__" + row["window_id"] + "__asset"
    root = bpy.data.objects.new(asset_id + "__root", None)
    bpy.context.scene.collection.objects.link(root)
    meshes = []
    for sm in asset.submeshes:
        if sm.name == "rod_hardware":
            continue
        me = bpy.data.meshes.new(f"{asset_id}__{sm.name}_mesh")
        me.from_pydata(sm.vertices.tolist(), [], sm.faces.tolist())
        me.update()
        obj = bpy.data.objects.new(f"{asset_id}__{sm.name}", me)
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = root
        meshes.append(obj)
    side = str(window.get("side") or "").upper()
    ori = str(window["wall_orientation"]).upper()
    if ori == "H":
        inward_y = 1.0 if side == "S" else -1.0
        root.location = ((lo + hi) / 2.0, row["interior_coordinate_m"] + inward_y * 0.008, sill)
        root.rotation_euler[2] = 0.0 if inward_y > 0 else math.pi
    else:
        inward_x = 1.0 if side == "W" else -1.0
        root.location = (row["interior_coordinate_m"] + inward_x * 0.008, (lo + hi) / 2.0, sill)
        root.rotation_euler[2] = -0.5 * math.pi if inward_x > 0 else 0.5 * math.pi
    bpy.context.view_layer.update()
    root["entity_id"] = asset_id
    root["window_id"] = row["window_id"]
    root["kind"] = "curtain_asset"
    root["role"] = "window_sheer"
    for obj in meshes:
        obj["entity_id"] = asset_id
        obj["window_id"] = row["window_id"]
        obj["kind"] = "curtain_asset"
        obj["role"] = "window_sheer"
    return root, meshes, asset_id


def apply(bpy, manifest, tree, *, allow_procedural_fallback=True):
    """Add sheers to an open saved scene and return bound evidence."""
    if manifest.get("window_sheer_revision"):
        raise ValueError("Window sheer revision already applied")
    plan = build_sheer_plan(manifest)
    material = _material(bpy)
    added = []
    used_procedural = False
    for row in plan:
        window_id = row["window_id"]
        source_path = Path(rhg_paths.resolve(str(CURTAIN_ASSET_PATH)))
        if source_path.is_file() or not allow_procedural_fallback:
            _curtain_root, curtain_meshes, curtain_id = _import_usd_asset(bpy, row)
        else:
            _curtain_root, curtain_meshes, curtain_id = _build_procedural_curtain_blender(bpy, row)
            used_procedural = True
        # The source USD's MDL bindings are readable but render black in this
        # Blender/Cycles runtime. Keep the imported pleated geometry and bind
        # the verified scene-compatible translucent fabric material instead.
        for obj in curtain_meshes:
            obj.data.materials.clear()
            obj.data.materials.append(material)
        curtain_bounds = _bounds(curtain_meshes)
        added.append(
            {
                "entity_id": curtain_id,
                "room_id": row["room_id"],
                "window_id": window_id,
                "category": "curtain_asset",
                "role": "window_sheer",
                "world_bbox_m": curtain_bounds,
                "base_z_m": curtain_bounds[0][2],
                "material_name": material.name,
                "support_entity_id": window_id,
                "layout_authority": "explicit_window_sheer_revision",
                "asset_id": CURTAIN_ASSET_ID,
                "asset_sha256": CURTAIN_ASSET_SHA256,
                "asset_path": rhg_paths.resolve(str(CURTAIN_ASSET_PATH)),
            }
        )
        track = _make_track_mesh(bpy, row["track"]["entity_id"], row)
        track.data.materials.append(material)
        track["entity_id"] = row["track"]["entity_id"]
        track["window_id"] = window_id
        track["kind"] = "curtain_track"
        bpy.context.view_layer.update()
        track_bounds = _bounds([track])
        added.append(
            {
                "entity_id": row["track"]["entity_id"],
                "room_id": row["room_id"],
                "window_id": window_id,
                "category": "curtain_track",
                "role": "window_sheer",
                "world_bbox_m": track_bounds,
                "base_z_m": track_bounds[0][2],
                "material_name": material.name,
                "support_entity_id": window_id,
                "layout_authority": "explicit_window_sheer_revision",
            }
        )
    manifest["entities"].extend(added)
    evidence = {
        "schema": "rhg.window-sheer-revision.v1",
        "passed": True,
        "target_window_ids": [row["window_id"] for row in plan],
        "room_ids": sorted({row["room_id"] for row in plan}),
        "added_entities": [e["entity_id"] for e in added],
        "asset_id": CURTAIN_ASSET_ID,
        "asset_path": rhg_paths.resolve(str(CURTAIN_ASSET_PATH)),
        "asset_sha256": CURTAIN_ASSET_SHA256,
        "asset_dimensions_m": list(CURTAIN_ASSET_DIMENSIONS_M),
        "material": material.name,
        "asset_depth_m": CURTAIN_ASSET_DIMENSIONS_M[1],
        "source": "procedural_pleated_fallback" if used_procedural else "verified_usd_asset",
        "curtain_geometry": "paired_pleated_fabric_mesh",
        "material_binding": "scene_compatible_white_translucent_override",
        "procedural_fallback_used": used_procedural,
        "wholehouse_physics_qualified": False,
    }
    manifest["window_sheer_revision"] = evidence
    bpy.context.scene["rhg_window_sheer_revision_json"] = json.dumps(evidence, sort_keys=True)
    return evidence

