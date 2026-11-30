#!/usr/bin/env python3
"""Format-neutral source asset material and mesh lineage bridge."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any

MODULE_DIR = Path(__file__).resolve().parent
if str(MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE_DIR))

from rhg_visual_pipeline_core_v17 import normalize_mesh_name


SCHEMA = "robohavengen.asset_material_bridge.v17"
SUPPORTED_EXTENSIONS = {".usd", ".usda", ".usdc", ".glb", ".gltf"}


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def temporary_usd_path(destination: Path):
    handle, name = tempfile.mkstemp(prefix=f".{destination.stem}_", suffix=destination.suffix, dir=destination.parent)
    os.close(handle)
    path = Path(name)
    path.unlink()
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def unique_mesh_name_match(exported_name: str, source_names: list[str]) -> str | None:
    normalized = normalize_mesh_name(exported_name)
    exact = [name for name in source_names if normalize_mesh_name(name) == normalized]
    if exact:
        return exact[0] if len(exact) == 1 else None
    candidates = [name for name in source_names if re.search(
        r"(?:^|_)" + re.escape(normalize_mesh_name(name)) + r"(?:$|_)", normalized
    )]
    return candidates[0] if len(candidates) == 1 else None


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _safe_identifier(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_]+", "_", _text(value)).strip("_")
    return clean or "asset"


def _resolve_image_path(image: Any, bpy_module: Any, source_path: Path) -> str | None:
    raw = _text(getattr(image, "filepath", ""))
    if raw:
        try:
            resolved = Path(bpy_module.path.abspath(raw))
        except Exception:
            resolved = Path(raw)
        if not resolved.is_absolute():
            resolved = source_path.parent / resolved
        if resolved.exists():
            return str(resolved.resolve())
    packed = getattr(image, "packed_file", None)
    if packed is not None:
        try:
            suffix = "." + _text(getattr(image, "file_format", "PNG")).lower()
            out = Path(tempfile.mkdtemp(prefix="rhg_glb_embedded_")) / f"{_safe_identifier(image.name)}{suffix}"
            image.save_render(str(out))
            if out.exists():
                return str(out.resolve())
        except Exception:
            return None
    return None


def _mapping_nodes(material: Any) -> list[dict[str, Any]]:
    tree = getattr(material, "node_tree", None)
    if tree is None:
        return []
    rows = []
    for node in tree.nodes:
        if _text(getattr(node, "bl_idname", "")).casefold() not in {"shadernodemapping", "shadernodevectortransform"}:
            continue
        rows.append(
            {
                "name": _text(getattr(node, "name", "")),
                "type": _text(getattr(node, "bl_idname", "")),
                "location": list(getattr(getattr(node, "inputs", {}).get("Location"), "default_value", []) or []),
                "rotation": list(getattr(getattr(node, "inputs", {}).get("Rotation"), "default_value", []) or []),
                "scale": list(getattr(getattr(node, "inputs", {}).get("Scale"), "default_value", []) or []),
            }
        )
    return rows


def _node_input(node: Any, names: tuple[str, ...]) -> Any:
    inputs = getattr(node, "inputs", None)
    if inputs is None:
        return None
    for name in names:
        try:
            socket = inputs.get(name)
        except AttributeError:
            socket = None
        if socket is None:
            try:
                socket = inputs[name]
            except (KeyError, TypeError):
                socket = None
        if socket is not None and hasattr(socket, "default_value"):
            return socket.default_value
    return None


def _numeric_value(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _color_value(value: Any, fallback: Any) -> list[float]:
    source = value if value is not None else fallback
    try:
        values = [float(item) for item in source]
    except (TypeError, ValueError):
        values = []
    return values[:4]


def _active_principled_node(material: Any) -> Any | None:
    tree = getattr(material, "node_tree", None)
    if tree is None:
        return None
    outputs = [node for node in tree.nodes if _text(getattr(node, "bl_idname", "")) == "ShaderNodeOutputMaterial"
               and getattr(node, "is_active_output", False)]
    if outputs:
        links = [link for link in tree.links if link.to_node == outputs[0] and link.to_socket.name == "Surface"]
        node = links[0].from_node if len(links) == 1 else None
        return node if node and node.bl_idname == "ShaderNodeBsdfPrincipled" else None
    # Older probe fixtures may omit the output node; only a single shader is unambiguous.
    nodes = [node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled"]
    return nodes[0] if len(nodes) == 1 and not any(node.bl_idname == "ShaderNodeOutputMaterial" for node in tree.nodes) else None


def _blender_material_record(material: Any, bpy_module: Any, source_path: Path) -> dict[str, Any]:
    tree = getattr(material, "node_tree", None)
    textures = []
    principled = _active_principled_node(material)
    diagnostics = []
    if tree is not None and principled is None:
        diagnostics.append({"kind": "unsupported_active_surface", "material": material.name,
                            "node_types": [node.bl_idname for node in tree.nodes]})
    links = list(tree.links) if tree is not None else []

    def incoming(node, socket_name):
        return [link for link in links if link.to_node == node and link.to_socket.name == socket_name]

    def trace(node, socket_name, channel, seen=None, component=None):
        seen = set() if seen is None else seen
        key = (id(node), socket_name)
        if key in seen:
            diagnostics.append({"kind": "cyclic_surface_channel", "channel": channel})
            return
        seen.add(key)
        sources = incoming(node, socket_name)
        if not sources:
            return
        if len(sources) != 1:
            diagnostics.append({"kind": "ambiguous_surface_channel", "channel": channel})
            return
        link = sources[0]
        source = link.from_node
        output = _text(getattr(link.from_socket, "name", ""))
        kind = source.bl_idname
        if kind == "ShaderNodeSeparateColor" or kind == "ShaderNodeSeparateRGB":
            trace(source, "Color" if kind == "ShaderNodeSeparateColor" else "Image", channel, seen,
                  {"Red": "r", "Green": "g", "Blue": "b", "R": "r", "G": "g", "B": "b"}.get(output))
            return
        if kind == "ShaderNodeNormalMap" and channel == "normal":
            strength = _node_input(source, ("Strength",))
            if strength is not None and float(strength) != 1.0:
                diagnostics.append({"kind": "unsupported_normal_strength", "channel": channel, "value": strength})
                return
            trace(source, "Color", channel, seen, "rgb")
            return
        if kind == "NodeReroute":
            trace(source, "Input", channel, seen, component)
            return
        if kind != "ShaderNodeTexImage":
            diagnostics.append({"kind": "unsupported_surface_channel_node", "channel": channel,
                                "node": source.name, "shader": kind})
            return
        image = getattr(source, "image", None)
        image_path = _resolve_image_path(image, bpy_module, source_path) if image else None
        uv_name, mapping = "st", None
        vector = incoming(source, "Vector")
        if vector:
            uv_node = vector[0].from_node
            if uv_node.bl_idname == "ShaderNodeMapping":
                rotation = _node_input(uv_node, ("Rotation",)) or (0, 0, 0)
                if rotation[0] != 0 or rotation[1] != 0 or getattr(uv_node, "vector_type", "POINT") != "POINT":
                    diagnostics.append({"kind": "unsupported_uv_mapping", "channel": channel})
                    return
                mapping = {"translation": list(_node_input(uv_node, ("Location",)) or (0, 0, 0))[:2],
                           "scale": list(_node_input(uv_node, ("Scale",)) or (1, 1, 1))[:2],
                           "rotation": math.degrees(rotation[2])}
                upstream = incoming(uv_node, "Vector")
                uv_node = upstream[0].from_node if len(upstream) == 1 else None
                uv_output = upstream[0].from_socket.name if len(upstream) == 1 else None
            else:
                uv_output = vector[0].from_socket.name
            if uv_node is None or uv_node.bl_idname not in {"ShaderNodeUVMap", "ShaderNodeTexCoord"}:
                diagnostics.append({"kind": "unsupported_texture_coordinates", "channel": channel})
                return
            if uv_node.bl_idname == "ShaderNodeTexCoord" and uv_output != "UV":
                diagnostics.append({"kind": "unsupported_texture_coordinates", "channel": channel})
                return
            uv_name = _text(getattr(uv_node, "uv_map", "")) or "st"
        color_space = _text(getattr(getattr(image, "colorspace_settings", None), "name", ""))
        if color_space not in {"sRGB", "Non-Color", "Raw", "Linear Rec.709"}:
            diagnostics.append({"kind": "unsupported_texture_color_space", "channel": channel, "color_space": color_space})
        extension = getattr(source, "extension", "REPEAT")
        if extension not in {"REPEAT", "EXTEND", "CLIP", "MIRROR"}:
            diagnostics.append({"kind": "unsupported_texture_wrap", "channel": channel, "extension": extension})
        wrap = {"REPEAT": "repeat", "EXTEND": "clamp", "CLIP": "black", "MIRROR": "mirror"}.get(extension, "repeat")
        textures.append({"node_name": source.name, "image_name": getattr(image, "name", None),
                         "path": image_path, "channels": [channel],
                         "component": component or ("a" if output == "Alpha" else "rgb" if channel in {"baseColor", "normal"} else "r"),
                         "color_space": "sRGB" if color_space == "sRGB" else "raw",
                         "source_color_space": color_space, "uv_primvar": uv_name, "mapping": mapping,
                         "wrapS": wrap, "wrapT": wrap,
                         "scale": [2, 2, 2, 1] if channel == "normal" else None,
                         "bias": [-1, -1, -1, 0] if channel == "normal" else None})
        if not image_path:
            diagnostics.append({"kind": "unresolved_texture_asset", "channel": channel, "node": source.name})

    if principled is not None:
        for name, channel in (("Base Color", "baseColor"), ("Roughness", "roughness"),
                              ("Metallic", "metallic"), ("Alpha", "opacity"), ("Normal", "normal")):
            trace(principled, name, channel)
    material_diffuse = getattr(material, "diffuse_color", None)
    material_metallic = getattr(material, "metallic", 0.0)
    material_roughness = getattr(material, "roughness", 0.5)
    if principled is not None:
        # Blender's Material fields are legacy display values for node-based
        # materials. The Principled inputs are the values exported to USD.
        node_base_color = _node_input(principled, ("Base Color", "baseColor", "Diffuse"))
        node_metallic = _node_input(principled, ("Metallic", "Metallic IOR Level"))
        node_roughness = _node_input(principled, ("Roughness",))
        if node_base_color is not None:
            material_diffuse = node_base_color
        if node_metallic is not None:
            material_metallic = node_metallic
        if node_roughness is not None:
            material_roughness = node_roughness
    return {
        "name": _text(getattr(material, "name", "")),
        "use_nodes": bool(getattr(material, "use_nodes", False)),
        "textures": textures,
        "mapping_nodes": _mapping_nodes(material),
        "base_color": _color_value(material_diffuse, (0.8, 0.8, 0.8, 1.0)) if principled is not None or tree is None else None,
        "metallic": _numeric_value(material_metallic, 0.0),
        "roughness": _numeric_value(material_roughness, 0.5),
        "opacity": _numeric_value(_node_input(principled, ("Alpha",)) if principled else None, 1.0),
        "supported": not diagnostics,
        "diagnostics": diagnostics,
    }


def inspect_blender_asset(path: Path, bpy_module: Any) -> dict[str, Any]:
    """Import GLB/GLTF into an isolated temporary collection and inspect real Blender nodes."""

    path = path.resolve()
    collections = ("objects", "meshes", "materials", "images", "textures", "node_groups", "collections", "cameras", "lights")
    before_data = {name: set(getattr(bpy_module.data, name, [])) for name in collections}
    before = before_data["objects"]
    imported = []
    status = "parsed"
    errors = []
    try:
        if path.suffix.lower() == ".glb":
            with path.open("rb") as stream:
                header = stream.read(20)
                size, chunk_type = struct.unpack_from("<II", header, 12)
                if header[:4] != b"glTF" or chunk_type != 0x4E4F534A:
                    raise ValueError("invalid_glb_json_chunk")
                document = json.loads(stream.read(size))
        else:
            document = json.loads(path.read_text(encoding="utf-8"))
        bpy_module.ops.import_scene.gltf(filepath=str(path))
        imported = [obj for obj in getattr(bpy_module.data, "objects", []) if obj not in before]
        mesh_records = []
        material_records = {}
        for obj in imported:
            if getattr(obj, "type", None) != "MESH":
                continue
            mesh = obj.data
            raw_mesh_name = _text(getattr(mesh, "name", obj.name))
            mesh_candidates = [(index, source_mesh) for index, source_mesh in enumerate(document.get("meshes", []))
                               if raw_mesh_name == source_mesh.get("name")
                               or re.sub(r"\.\d{3}$", "", raw_mesh_name) == source_mesh.get("name")]
            source_index = mesh_candidates[0][0] if len(mesh_candidates) == 1 else None
            source_name = mesh_candidates[0][1]["name"] if source_index is not None else raw_mesh_name
            material_slots = []
            for index, slot in enumerate(getattr(obj, "material_slots", [])):
                material = getattr(slot, "material", None)
                if material is None:
                    continue
                record = material_records.setdefault(
                    _text(material.name),
                    _blender_material_record(material, bpy_module, path),
                )
                material_slots.append({"slot_index": index, "material_name": _text(material.name),
                                       "face_indices": [polygon.index for polygon in getattr(mesh, "polygons", [])
                                                        if polygon.material_index == index]})
                errors.extend({**item, "material_name": material.name, "mesh_name": source_name}
                              for item in record.get("diagnostics", []))
            matrix_world = getattr(obj, "matrix_world", None)
            mesh_records.append(
                {
                    "object_name": _text(obj.name),
                    "mesh_name": source_name,
                    "source_mesh_path": f"gltf:meshes/{source_index}" if source_index is not None else None,
                    "source_node_paths": [f"gltf:nodes/{index}" for index, node in enumerate(document.get("nodes", []))
                                          if source_index is not None and node.get("mesh") == source_index],
                    "imported_mesh_name": raw_mesh_name,
                    "normalized_mesh_name": normalize_mesh_name(source_name),
                    "face_count": len(getattr(mesh, "polygons", [])),
                    "face_vertex_counts": [len(polygon.vertices) for polygon in getattr(mesh, "polygons", [])],
                    "face_vertex_indices": [vertex for polygon in getattr(mesh, "polygons", []) for vertex in polygon.vertices],
                    "uv_layers": [_text(layer.name) for layer in getattr(mesh, "uv_layers", [])],
                    "material_slots": material_slots,
                    "matrix_world": [list(row) for row in matrix_world] if matrix_world is not None else None,
                }
            )
        return {
            "schema": SCHEMA,
            "status": status,
            "format": path.suffix.lower().lstrip("."),
            "source_path": str(path),
            "mesh_names": [row["mesh_name"] for row in mesh_records],
            "mesh_records": mesh_records,
            "materials": list(material_records.values()),
            "diagnostics": errors,
        }
    except Exception as exc:
        return {
            "schema": SCHEMA,
            "status": "parse_failed",
            "format": path.suffix.lower().lstrip("."),
            "source_path": str(path),
            "mesh_names": [],
            "mesh_records": [],
            "materials": [],
            "diagnostics": [{"kind": "blender_import_failed", "error": repr(exc)}],
        }
    finally:
        # Import failures can also leave objects and unused datablocks behind.
        for name in collections:
            data = getattr(bpy_module.data, name, None)
            if data is None:
                continue
            for item in list(data):
                if item not in before_data[name]:
                    data.remove(item, do_unlink=True)


def inspect_usd_material(material: Any, source_path: Path, usd_modules: tuple[Any, Any, Any],
                         layer_directories: list[Path] | None = None) -> dict[str, Any]:
    """Trace the effective surface; disconnected shaders never supply channels."""
    Usd, UsdShade, Sdf = usd_modules
    diagnostics = []
    result = {"name": material.GetPrim().GetName(), "material_path": str(material.GetPath()),
              "textures": [], "mapping_nodes": [], "base_color": None, "roughness": None,
              "metallic": None, "opacity": None, "supported": False, "diagnostics": diagnostics}
    surface = material.ComputeSurfaceSource()
    shader = surface[0] if surface else None
    if not shader:
        for context in ("mdl", "mtlx"):
            candidate = material.ComputeSurfaceSource(context)
            if candidate and candidate[0]:
                shader = candidate[0]
                result["render_context"] = context
                break
    if not shader:
        diagnostics.append({"kind": "missing_active_surface", "material_path": str(material.GetPath())})
        return result
    shader_id = _text(shader.GetIdAttr().Get())
    result.update({"shader_path": str(shader.GetPath()), "shader_id": shader_id,
                   "implementation_source": _text(shader.GetImplementationSource())})
    if shader_id != "UsdPreviewSurface":
        source_assets = [{"attribute": attr.GetName(), "asset": _text(attr.Get())}
                         for attr in shader.GetPrim().GetAttributes() if "sourceAsset" in attr.GetName()]
        diagnostics.append({"kind": "unsupported_surface_shader", "material_path": str(material.GetPath()),
                            "shader_path": str(shader.GetPath()), "shader_id": shader_id,
                            "source_assets": source_assets})
        return result

    def resolve_asset(value):
        if not isinstance(value, Sdf.AssetPath):
            return None
        candidates = [Path(value.resolvedPath)] if value.resolvedPath else []
        if value.path:
            raw = Path(value.path)
            candidates.extend([raw] if raw.is_absolute() else [directory / raw for directory in
                              (layer_directories or [source_path.parent])])
        return next((str(path.resolve()) for path in candidates if path.is_file()), None)

    def endpoint(input_attr):
        seen = set()
        attr = input_attr
        while attr and attr.GetConnectedSource():
            api, output_name, kind = attr.GetConnectedSource()
            key = (str(api.GetPrim().GetPath()), str(output_name), str(kind))
            if key in seen:
                return None
            seen.add(key)
            if api.GetPrim().GetTypeName() == "Shader":
                return UsdShade.Shader(api.GetPrim()), str(output_name)
            attr = api.GetInput(output_name) if kind == UsdShade.AttributeType.Input else api.GetOutput(output_name)
        return None

    def value(shader_node, name):
        attr = shader_node.GetInput(name)
        return attr.Get() if attr else None

    for input_name, channel in (("diffuseColor", "baseColor"), ("roughness", "roughness"),
                                ("metallic", "metallic"), ("opacity", "opacity"), ("normal", "normal")):
        input_attr = shader.GetInput(input_name)
        if not input_attr:
            continue
        if not input_attr.GetConnectedSource():
            constant = input_attr.Get()
            if constant is not None:
                result["base_color" if channel == "baseColor" else channel] = list(constant) if channel in {"baseColor", "normal"} else float(constant)
            continue
        connection = endpoint(input_attr)
        texture, component = connection if connection else (None, None)
        if not texture or _text(texture.GetIdAttr().Get()) != "UsdUVTexture":
            diagnostics.append({"kind": "unsupported_surface_channel_node", "channel": channel,
                                "shader_path": str(texture.GetPath()) if texture else None})
            continue
        if component not in ({"rgb"} if channel in {"baseColor", "normal"} else {"r", "g", "b", "a"}):
            diagnostics.append({"kind": "unsupported_texture_component", "channel": channel, "component": component})
            continue
        file_value = value(texture, "file")
        path = resolve_asset(file_value)
        if not path:
            diagnostics.append({"kind": "unresolved_texture_asset", "channel": channel,
                                "material_path": str(material.GetPath()), "shader_path": str(texture.GetPath()),
                                "raw_asset_path": file_value.path if isinstance(file_value, Sdf.AssetPath) else str(file_value)})
        mapping, uv_name = None, "st"
        st_input = texture.GetInput("st")
        uv = endpoint(st_input) if st_input else None
        if uv and _text(uv[0].GetIdAttr().Get()) == "UsdTransform2d":
            transform = uv[0]
            mapping = {name: value(transform, name) for name in ("translation", "rotation", "scale")}
            mapping = {name: list(item) if name != "rotation" else item for name, item in mapping.items() if item is not None}
            result["mapping_nodes"].append({"node_path": str(transform.GetPath()), **mapping})
            uv = endpoint(transform.GetInput("in"))
        if uv and _text(uv[0].GetIdAttr().Get()) == "UsdPrimvarReader_float2":
            uv_name = _text(value(uv[0], "varname")) or "st"
        elif st_input and st_input.GetConnectedSource():
            diagnostics.append({"kind": "unsupported_texture_coordinates", "channel": channel})
        texture_row = {"node_name": texture.GetPrim().GetName(), "shader_path": str(texture.GetPath()),
                       "image_name": Path(path).name if path else None, "path": path, "channels": [channel],
                       "component": component, "uv_primvar": uv_name, "mapping": mapping,
                       "raw_asset_path": file_value.path if isinstance(file_value, Sdf.AssetPath) else None,
                       "color_space": _text(value(texture, "sourceColorSpace")) or ("sRGB" if channel == "baseColor" else "raw")}
        for name in ("scale", "bias", "fallback"):
            item = value(texture, name)
            if item is not None:
                texture_row[name] = list(item)
        for name in ("wrapS", "wrapT"):
            item = value(texture, name)
            if item is not None:
                texture_row[name] = str(item)
        result["textures"].append(texture_row)
    result["supported"] = not diagnostics and bool(result["base_color"] is not None or any(
        "baseColor" in row["channels"] and row["path"] for row in result["textures"]))
    return result


def _usd_asset(path: Path, usd_modules: tuple[Any, Any, Any]) -> dict[str, Any]:
    Usd, UsdShade, Sdf = usd_modules
    stage = Usd.Stage.Open(str(path))
    if stage is None:
        return {
            "schema": SCHEMA,
            "status": "parse_failed",
            "format": path.suffix.lower().lstrip("."),
            "source_path": str(path),
            "mesh_names": [],
            "mesh_records": [],
            "materials": [],
            "diagnostics": [{"kind": "usd_stage_open_failed"}],
        }

    def layer_directories() -> list[Path]:
        directories = [path.parent]
        try:
            layers = stage.GetUsedLayers()
        except Exception:
            layers = []
        for layer in layers:
            layer_path = _text(getattr(layer, "realPath", "")) or _text(
                getattr(layer, "resolvedPath", "")
            )
            if layer_path:
                directories.append(Path(layer_path).parent)
        unique = []
        seen = set()
        for directory in directories:
            directory = directory.resolve()
            if directory in seen:
                continue
            seen.add(directory)
            unique.append(directory)
        return unique

    usd_layer_dirs = layer_directories()
    diagnostics = []

    material_records = {}
    for prim in stage.Traverse():
        if prim.GetTypeName() != "Material":
            continue
        record = inspect_usd_material(UsdShade.Material(prim), path, usd_modules, usd_layer_dirs)
        material_records[str(prim.GetPath())] = record
        diagnostics.extend(record["diagnostics"])
    def binding_targets(prim: Any) -> list[Any]:
        api = UsdShade.MaterialBindingAPI(prim)
        try:
            computed = api.ComputeBoundMaterial()
            material = computed[0] if isinstance(computed, tuple) else computed
            material_path = material.GetPath() if material else None
            return [material_path] if material_path else []
        except Exception:
            return []

    def slot_record(target: Any, slot_index: int, *, subset: Any | None = None) -> dict[str, Any]:
        material_path = str(target)
        material = material_records.get(material_path, {})
        row = {
            "slot_index": slot_index,
            "material_name": material.get("name"),
            "material_path": material_path,
            "channels": material.get("textures") and [
                channel
                for texture in material.get("textures", [])
                for channel in texture.get("channels", [])
            ] or [],
            "base_color": material.get("base_color"),
            "roughness": material.get("roughness"),
            "metallic": material.get("metallic"),
        }
        if subset is not None:
            indices = subset.GetAttribute("indices")
            row.update(
                {
                    "subset_name": subset.GetName(),
                    "subset_path": str(subset.GetPath()),
                    "face_indices": list(indices.Get() or []) if indices and indices.HasAuthoredValueOpinion() else [],
                }
            )
        return row

    mesh_records = []
    for prim in stage.Traverse():
        if prim.GetTypeName() != "Mesh":
            continue
        slots = [
            slot_record(target, index)
            for index, target in enumerate(binding_targets(prim))
        ]
        subset_index = len(slots)
        for child in prim.GetChildren():
            if child.GetTypeName() != "GeomSubset":
                continue
            if child.GetAttribute("familyName").Get() != "materialBind":
                continue
            for target in binding_targets(child):
                slots.append(slot_record(target, subset_index, subset=child))
                subset_index += 1
        from pxr import UsdGeom
        imageable = UsdGeom.Imageable(prim)
        mesh_records.append(
            {
                "object_name": prim.GetName(),
                "mesh_name": prim.GetName(),
                "source_mesh_path": str(prim.GetPath()),
                "source_node_path": str(prim.GetPath()),
                "normalized_mesh_name": normalize_mesh_name(prim.GetName()),
                "uv_layers": ["st"] if prim.GetAttribute("primvars:st").IsValid() else [],
                "purpose": str(imageable.ComputePurpose()),
                "effective_visibility": str(imageable.ComputeVisibility()),
                "face_count": len(prim.GetAttribute("faceVertexCounts").Get() or []),
                "material_slots": slots,
            }
        )
    return {
        "schema": SCHEMA,
        "status": "parsed",
        "format": path.suffix.lower().lstrip("."),
        "source_path": str(path),
        "mesh_names": [row["mesh_name"] for row in mesh_records],
        "mesh_records": mesh_records,
        "materials": list(material_records.values()),
        "diagnostics": diagnostics,
    }


def inspect_asset_source(
    path: Path,
    *,
    blender_module: Any | None = None,
    usd_modules: tuple[Any, Any, Any] | None = None,
) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return {
            "schema": SCHEMA,
            "status": "missing_source",
            "source_path": str(path),
            "mesh_names": [],
            "mesh_records": [],
            "materials": [],
            "diagnostics": [{"kind": "source_path_missing"}],
        }
    suffix = path.suffix.lower()
    if suffix in {".glb", ".gltf"}:
        if blender_module is None:
            try:
                import bpy as blender_module  # type: ignore
            except Exception:
                blender_module = None
        if blender_module is None:
            return {
                "schema": SCHEMA,
                "status": "unsupported_without_blender",
                "format": suffix.lstrip("."),
                "source_path": str(path.resolve()),
                "mesh_names": [],
                "mesh_records": [],
                "materials": [],
                "diagnostics": [{"kind": "glb_requires_blender_importer"}],
            }
        return inspect_blender_asset(path, blender_module)
    if suffix in {".usd", ".usda", ".usdc"}:
        if usd_modules is None:
            try:
                from pxr import Sdf, Usd, UsdShade  # type: ignore

                usd_modules = (Usd, UsdShade, Sdf)
            except Exception:
                usd_modules = None
        if usd_modules is None:
            return {
                "schema": SCHEMA,
                "status": "unsupported_without_usd",
                "format": suffix.lstrip("."),
                "source_path": str(path.resolve()),
                "mesh_names": [],
                "mesh_records": [],
                "materials": [],
                "diagnostics": [{"kind": "usd_requires_pxr"}],
            }
        return _usd_asset(path, usd_modules)
    return {
        "schema": SCHEMA,
        "status": "unsupported_format",
        "format": suffix.lstrip("."),
        "source_path": str(path.resolve()),
        "mesh_names": [],
        "mesh_records": [],
        "materials": [],
        "diagnostics": [{"kind": "unsupported_asset_extension", "extension": suffix}],
    }


def build_source_mesh_material_registry(path: Path, **kwargs: Any) -> dict[str, Any]:
    return inspect_asset_source(path, **kwargs)


def match_exported_mesh_to_source(prim_metadata: dict[str, Any], registry: dict[str, Any]) -> dict[str, Any]:
    if prim_metadata.get("source_asset_path") and registry.get("source_path") and Path(
        prim_metadata["source_asset_path"]
    ).resolve() != Path(registry["source_path"]).resolve():
        return {"status": "mapping_failed", "source_mesh_name": None, "confidence": 0.0,
                "diagnostics": [{"kind": "source_asset_lineage_mismatch", "declared": prim_metadata["source_asset_path"],
                                 "actual": registry["source_path"]}]}
    records = registry.get("mesh_records") or [{"mesh_name": name} for name in registry.get("mesh_names", [])]
    source_names = [str(row.get("mesh_name")) for row in records if row.get("mesh_name")]
    for key in ("source_mesh_path", "source_node_path"):
        identity = prim_metadata.get(key)
        if not identity:
            continue
        matches = [row for row in records if row.get(key) == identity]
        if len(matches) == 1:
            row = matches[0]
            return {"status": "matched_by_source_lineage", "source_mesh_name": row["mesh_name"],
                    "source_mesh_path": row.get("source_mesh_path"), "source_mesh_key": row.get("source_mesh_path") or row["mesh_name"],
                    "confidence": 1.0}
        return {"status": "mapping_failed", "source_mesh_name": None, "confidence": 0.0,
                "diagnostics": [{"kind": "source_lineage_unmatched_or_ambiguous", "identity": identity}]}
    exported_name = _text(prim_metadata.get("mesh_name") or prim_metadata.get("prim_name"))
    matched = unique_mesh_name_match(exported_name, source_names) if exported_name else None
    if not matched and exported_name:
        # Blender datablock suffixes have three digits; model_10 retains its identity.
        canonical_names = [re.sub(r"\.\d{3}$", "", name) for name in source_names]
        exported_base = re.sub(r"[._]\d{3}$", "", exported_name)
        canonical = unique_mesh_name_match(exported_base, canonical_names)
        if canonical:
            matched = source_names[canonical_names.index(canonical)]
    if matched:
        row = next(row for row in records if row.get("mesh_name") == matched)
        return {
            "status": "matched_by_normalized_mesh_name",
            "source_mesh_name": matched,
            "source_mesh_path": row.get("source_mesh_path"),
            "source_mesh_key": row.get("source_mesh_path") or matched,
            "confidence": 1.0 if normalize_mesh_name(exported_name) == normalize_mesh_name(matched) else 0.85,
        }
    return {
        "status": "mapping_failed",
        "source_mesh_name": None,
        "confidence": 0.0,
        "diagnostics": [{"kind": "exported_mesh_name_unmatched", "exported_name": exported_name, "source_names": source_names}],
    }


def write_asset_lineage_attributes(prim: Any, mapping: dict[str, Any], Sdf: Any) -> None:
    attrs = {
        "rhg:sourceAssetPath": (Sdf.ValueTypeNames.String, mapping.get("source_asset_path")),
        "rhg:sourceEntityId": (Sdf.ValueTypeNames.String, mapping.get("entity_id")),
        "rhg:sourceMeshName": (Sdf.ValueTypeNames.String, mapping.get("source_mesh_name")),
        "rhg:sourceMeshPath": (Sdf.ValueTypeNames.String, mapping.get("source_mesh_path")),
        "rhg:sourceNodePath": (Sdf.ValueTypeNames.String, mapping.get("source_node_path")),
        "rhg:sourceMaterialPath": (Sdf.ValueTypeNames.String, mapping.get("source_material_path")),
        "rhg:materialMappingStatus": (Sdf.ValueTypeNames.String, mapping.get("status")),
        "rhg:sourceMaterialSlots": (
            Sdf.ValueTypeNames.String,
            json.dumps(mapping.get("material_slots", []), ensure_ascii=False, default=str),
        ),
    }
    for name, (value_type, value) in attrs.items():
        if value is not None:
            prim.CreateAttribute(name, value_type).Set(str(value))
    uv_layers = mapping.get("uv_layers")
    if uv_layers:
        prim.CreateAttribute("rhg:sourceUVLayers", Sdf.ValueTypeNames.String).Set(
            json.dumps(uv_layers, ensure_ascii=False, default=str)
        )
