#!/usr/bin/env python3
"""Input-driven visual pipeline primitives shared by package, USD and Isaac stages."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Callable


SCHEMA = "robohavengen.visual_pipeline_core.v17"
REQUIRED_MATERIAL_ROLES = {"wall", "floor", "ceiling", "door_wood", "glass"}
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[3] / "configs" / "visual_pipeline_v17.json"


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_contract_visual_config(scene_dir: Path, contract: dict[str, Any]) -> dict[str, Any]:
    """Read a declared package snapshot directly; legacy inline configs stay inline."""
    if not isinstance(contract, dict):
        raise ValueError("expected visual contract object")
    record = contract.get("config", {})
    if not isinstance(record, dict):
        raise ValueError("expected visual contract config object")
    if not (record.get("package_path") or record.get("effective") or record.get("status") == "packaged"):
        return copy.deepcopy(record)
    name = record.get("package_path")
    if not isinstance(name, str) or not name:
        raise ValueError("missing packaged effective visual config")
    scene_dir = Path(scene_dir).resolve()
    snapshot_path = (scene_dir / name).resolve()
    if not snapshot_path.is_relative_to(scene_dir) or not snapshot_path.is_file():
        raise ValueError("invalid packaged effective visual config path")
    digest = hashlib.sha256()
    with snapshot_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if record.get("sha256") and digest.hexdigest() != record["sha256"]:
        raise ValueError("packaged effective visual config content changed")
    config = load_json(snapshot_path)
    if not isinstance(config, dict) or not config.get("schema"):
        raise ValueError("invalid packaged effective visual config")
    return config


def load_visual_config(
    path: Path | None, manifest: dict[str, Any] | None = None, *, scene_dir: Path | None = None,
) -> dict[str, Any]:
    manifest = manifest or {}
    if scene_dir is not None:
        scene_dir = Path(scene_dir).resolve()
        contract_ref = (manifest.get("visual_contract_v16_60") or {}).get("contract_path")
        contract_path = (scene_dir / (contract_ref or "scene_visual_contract_v16_60.json")).resolve()
        if not contract_path.is_relative_to(scene_dir):
            raise ValueError("invalid packaged visual contract path")
        if contract_ref or contract_path.is_file():
            return load_contract_visual_config(scene_dir, load_json(contract_path))
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    config = load_json(config_path) if config_path.exists() else {"schema": SCHEMA}
    pipeline_override = manifest.get("visual_pipeline")
    if isinstance(pipeline_override, dict):
        config = deep_merge(config, pipeline_override)
    style = manifest.get("visual_style") or manifest.get("style_target")
    presets = config.get("style_presets") or {}
    if isinstance(style, str) and isinstance(presets.get(style), dict):
        config = deep_merge(config, presets[style])
    config.setdefault("schema", "robohavengen.visual_pipeline_config.v17")
    config["config_path"] = str(config_path.resolve()) if config_path.exists() else None
    return config


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _safe_identifier(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_]+", "_", _text(value)).strip("_")
    return clean or "item"


def _role_value(metadata: dict[str, Any] | None) -> str | None:
    metadata = metadata or {}
    keys = (
        "rhg:semanticRole",
        "semanticRole",
        "semantic_role",
        "material_role",
        "structural_role",
        "category",
    )
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    tags = metadata.get("semantic_tags") or metadata.get("semanticTags")
    if isinstance(tags, (list, tuple)):
        for value in tags:
            if isinstance(value, str) and value.strip():
                return value.strip().lower()
    return None


def _normalize_role(value: str | None) -> str | None:
    if not value:
        return None
    value = value.casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "wallcloth": "wall",
        "wall_covering": "wall",
        "wall_lintel": "wall_lintel",
        "top": "ceiling",
        "top_plate": "ceiling",
        "glass_window": "glass",
        "glazing": "glass",
        "door": "door_wood",
        "door_leaf": "door_wood",
    }
    return aliases.get(value, value)


def classify_structural_role(
    prim_path: str,
    prim_metadata: dict[str, Any] | None = None,
    manifest: dict[str, Any] | None = None,
    *,
    config: dict[str, Any] | None = None,
) -> str | None:
    """Classify structural geometry using authored metadata first, then manifest registry, then fallback rules."""

    manifest = manifest or {}
    metadata_role = _normalize_role(_role_value(prim_metadata))
    if metadata_role:
        return metadata_role

    semantics = manifest.get("structure_semantics") or {}
    prim_roles = semantics.get("prim_roles") if isinstance(semantics, dict) else {}
    if isinstance(prim_roles, dict):
        direct = prim_roles.get(prim_path)
        if direct:
            return _normalize_role(_text(direct))
        for key, value in prim_roles.items():
            if isinstance(key, str) and (prim_path.startswith(key) or key.startswith(prim_path)):
                return _normalize_role(_text(value))

    path = _text(prim_path).casefold()
    config = config if config is not None else load_visual_config(None, manifest)
    patterns = config.get("structure_role_patterns") or {}
    ordered_roles = ("floor", "ceiling", "glass", "door_wood", "wall_lintel", "wall")
    for role in ordered_roles:
        for token in patterns.get(role, []):
            if _text(token).casefold() in path:
                return role
    return None


def _room_rows(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    rooms = manifest.get("rooms")
    if not isinstance(rooms, list):
        rooms = (manifest.get("floor_plan") or {}).get("rooms", [])
    return [room for room in rooms if isinstance(room, dict) and isinstance(room.get("bounds_m"), list)]


def _side_from_window(window: dict[str, Any]) -> str | None:
    for key in ("side", "wall_side", "wall_anchor", "orientation_side"):
        value = window.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().upper()[0]
    window_id = _text(window.get("window_id"))
    if window_id:
        suffix = window_id.rsplit("__", 1)[-1].strip().upper()
        if suffix in {"N", "E", "S", "W"}:
            return suffix
    return None


def _normal_for_window(window: dict[str, Any]) -> list[float]:
    side = _side_from_window(window)
    if side == "N":
        return [0.0, 1.0]
    if side == "S":
        return [0.0, -1.0]
    if side == "E":
        return [1.0, 0.0]
    if side == "W":
        return [-1.0, 0.0]
    orientation = _text(window.get("wall_orientation")).upper()
    return [0.0, 1.0] if orientation == "H" else [1.0, 0.0]


def extract_windows(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    direct = manifest.get("windows")
    if isinstance(direct, list):
        candidates.extend(row for row in direct if isinstance(row, dict))
    floor_windows = (manifest.get("floor_plan") or {}).get("windows")
    if isinstance(floor_windows, list):
        candidates.extend(row for row in floor_windows if isinstance(row, dict))
    seen = set()
    result = []
    for window in candidates:
        window_id = _text(window.get("window_id")) or f"window_{len(result) + 1}"
        if window_id in seen:
            continue
        seen.add(window_id)
        orientation = _text(window.get("wall_orientation")).upper()
        interval = window.get("window_interval_m") or window.get("interval_m") or []
        if not isinstance(interval, list) or len(interval) != 2:
            continue
        a, b = float(interval[0]), float(interval[1])
        wall_line = window.get("wall_line_m")
        if wall_line is None:
            continue
        wall_line = float(wall_line)
        low, high = sorted((a, b))
        if orientation == "H":
            center = [round((low + high) * 0.5, 5), round(wall_line, 5)]
        elif orientation == "V":
            center = [round(wall_line, 5), round((low + high) * 0.5, 5)]
        else:
            continue
        normal = _normal_for_window(window)
        result.append(
            {
                "window_id": window_id,
                "room_id": window.get("room_id") or window_id.split("__")[1] if "__" in window_id else window.get("room_id"),
                "wall_orientation": orientation,
                "wall_line_m": wall_line,
                "window_interval_m": [low, high],
                "window_width_m": float(window.get("window_width_m", high - low)),
                "sill_height_m": float(window.get("sill_height_m", 0.8)),
                "head_height_m": float(window.get("head_height_m", 2.5)),
                "center_xy_m": center,
                "normal_xy": normal,
                "source": window.get("source", "manifest"),
            }
        )
    return result


def _room_entities(manifest: dict[str, Any], room_id: str) -> list[dict[str, Any]]:
    return [
        entity
        for entity in manifest.get("entities", [])
        if isinstance(entity, dict) and _text(entity.get("room_id")) == room_id
    ]


def _target_for_room(room: dict[str, Any], entities: list[dict[str, Any]], target_height: float) -> list[float]:
    bounds = [float(v) for v in room["bounds_m"]]
    x0, y0, x1, y1 = bounds
    points = []
    for entity in entities:
        center = entity.get("center_xy_m")
        if isinstance(center, list) and len(center) >= 2:
            points.append((float(center[0]), float(center[1])))
    if points:
        x = sum(point[0] for point in points) / len(points)
        y = sum(point[1] for point in points) / len(points)
    else:
        x, y = (x0 + x1) * 0.5, (y0 + y1) * 0.5
    x = min(x1, max(x0, x))
    y = min(y1, max(y0, y))
    return [round(x, 5), round(y, 5), round(target_height, 5)]


def _candidate_score(
    position: list[float],
    target: list[float],
    room: dict[str, Any],
    entities: list[dict[str, Any]],
    min_clearance: float,
) -> tuple[float, dict[str, Any]]:
    x0, y0, x1, y1 = [float(v) for v in room["bounds_m"]]
    x, y, _ = position
    clearance = min(x - x0, x1 - x, y - y0, y1 - y)
    distance = math.hypot(x - target[0], y - target[1])
    entity_count = len(
        [
            entity
            for entity in entities
            if isinstance(entity.get("center_xy_m"), list) and len(entity["center_xy_m"]) >= 2
        ]
    )
    inside = clearance >= 0.0
    diagnostics = []
    if not inside:
        diagnostics.append("camera_outside_room_bounds")
    if clearance < min_clearance:
        diagnostics.append("camera_clearance_below_configured_minimum")
    score = (1.0 if inside else -10.0) + min(clearance / max(min_clearance, 0.01), 4.0) * 0.25
    score += min(entity_count, 8) * 0.08
    score -= min(distance, 20.0) * 0.03
    return score, {
        "inside_room": inside,
        "boundary_clearance_m": round(clearance, 5),
        "distance_to_target_m": round(distance, 5),
        "obstruction_proxy": "not_computed_without_exported_geometry",
        "diagnostics": diagnostics,
    }


def generate_camera_candidates(
    manifest: dict[str, Any],
    geometry: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config = config or load_visual_config(None, manifest)
    camera_cfg = config.get("camera") or {}
    height = float(camera_cfg.get("height_m", 1.55))
    target_height = float(camera_cfg.get("target_height_m", 1.2))
    corner_fraction = float(camera_cfg.get("corner_fraction", 0.1))
    min_clearance = float(camera_cfg.get("min_clearance_m", 0.3))
    per_room = max(1, int(camera_cfg.get("candidate_count_per_room", 4)))
    max_cameras = max(1, int(camera_cfg.get("max_cameras_per_scene", 8)))
    items = []
    all_candidates = []
    diagnostics = []
    for room in _room_rows(manifest):
        room_id = _text(room.get("room_id"))
        x0, y0, x1, y1 = [float(v) for v in room["bounds_m"]]
        width, depth = x1 - x0, y1 - y0
        if width <= 0.0 or depth <= 0.0:
            diagnostics.append({"room_id": room_id, "status": "invalid_bounds"})
            continue
        entities = _room_entities(manifest, room_id)
        target = _target_for_room(room, entities, target_height)
        offsets = [
            (corner_fraction, corner_fraction),
            (1.0 - corner_fraction, corner_fraction),
            (corner_fraction, 1.0 - corner_fraction),
            (1.0 - corner_fraction, 1.0 - corner_fraction),
        ][:per_room]
        candidates = []
        for index, (fx, fy) in enumerate(offsets, start=1):
            position = [round(x0 + width * fx, 5), round(y0 + depth * fy, 5), round(height, 5)]
            score, validation = _candidate_score(position, target, room, entities, min_clearance)
            name = f"room_{_safe_identifier(room_id)}_view_{index:02d}"
            candidates.append(
                {
                    "name": name,
                    "room_id": room_id,
                    "position": position,
                    "look_at": target,
                    "focal_length_mm": float(
                        camera_cfg.get("small_room_focal_length_mm", 16.0)
                        if min(width, depth) <= float(camera_cfg.get("small_room_width_m", 3.2))
                        else camera_cfg.get("default_focal_length_mm", 20.0)
                    ),
                    "horizontal_aperture_mm": 20.955,
                    "vertical_aperture_mm": 15.2908,
                    "clipping_range_m": list(camera_cfg.get("clipping_range_m", [0.05, 100000.0])),
                    "projection": camera_cfg.get("projection", "perspective"),
                    "score": round(score, 6),
                    "validation": validation,
                    "usd_prim_path": f"/World/RHG_Cameras/{name}",
                }
            )
        selected = max(candidates, key=lambda item: item["score"])
        selected["candidate_count"] = len(candidates)
        items.append(selected)
        all_candidates.extend(candidates)
        diagnostics.append(
            {
                "room_id": room_id,
                "candidate_count": len(candidates),
                "selected": selected["name"],
                "selected_validation": selected["validation"],
            }
        )
    items.sort(key=lambda item: (-item["score"], item["room_id"], item["name"]))
    selected_names = {item["name"] for item in items}
    minimum = int(camera_cfg.get("min_cameras_per_scene", 3))
    if len(items) < minimum:
        for candidate in sorted(all_candidates, key=lambda item: (-item["score"], item["room_id"], item["name"])):
            if candidate["name"] in selected_names:
                continue
            candidate = dict(candidate)
            candidate["selection_reason"] = "minimum_scene_camera_coverage"
            items.append(candidate)
            selected_names.add(candidate["name"])
            if len(items) >= minimum:
                break
    items.sort(key=lambda item: (-item["score"], item["room_id"], item["name"]))
    items = items[:max_cameras]
    if len(items) < minimum:
        diagnostics.append(
            {
                "status": "camera_count_below_minimum",
                "actual": len(items),
                "required": int(camera_cfg.get("min_cameras_per_scene", 3)),
            }
        )
    default = items[0]["name"] if items else None
    return {
        "default_camera": default,
        "items": items,
        "selection_method": "room_bounds_entity_target_proxy_v17",
        "diagnostics": diagnostics,
        "fallback_policy": "isaac_renderer_must_fail_unless_allow_camera_fallback_is_enabled",
    }


def _source_mesh_names(entity: dict[str, Any]) -> list[str]:
    values = entity.get("source_mesh_names") or entity.get("asset_mesh_names") or entity.get("mesh_names") or []
    if isinstance(values, str):
        values = [values]
    return [str(value) for value in values if str(value).strip()]


def build_asset_mapping_registry(
    scene_dir: Path,
    composition_manifest: dict[str, Any],
    source_probe: Callable[[Path], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    rows = {}
    diagnostics = []
    for entity in composition_manifest.get("entities", []):
        if not isinstance(entity, dict):
            continue
        entity_id = _text(entity.get("entity_id"))
        if not entity_id:
            diagnostics.append({"reason": "missing_entity_id", "entity": entity})
            continue
        raw_path = (
            entity.get("canonical_path")
            or (entity.get("asset_semantic_contract_v16_17") or {}).get("canonical_path")
            or entity.get("runtime_path")
        )
        source_mesh_names = _source_mesh_names(entity)
        probe = {}
        if source_probe and raw_path:
            try:
                probe = source_probe(Path(str(raw_path))) or {}
            except Exception as exc:
                diagnostics.append({"entity_id": entity_id, "reason": "source_probe_failed", "error": repr(exc)})
        if not source_mesh_names:
            source_mesh_names = [str(value) for value in probe.get("mesh_names", []) if str(value).strip()]
        aliases = {
            name: [f"{entity_id}__{name}", f"{entity_id}__{_safe_identifier(name)}"]
            for name in source_mesh_names
        }
        rows[entity_id] = {
            "entity_id": entity_id,
            "asset_id": entity.get("asset_id"),
            "role": entity.get("role") or entity.get("canonical_role"),
            "room_id": entity.get("room_id"),
            "source_path": str(raw_path) if raw_path else None,
            "source_mesh_names": source_mesh_names,
            "source_materials": probe.get("materials", []),
            "uv_layers": probe.get("uv_layers", {}),
            "source_probe_status": probe.get("status", "manifest_only"),
            "exported_mesh_aliases": aliases,
            "mapping_policy": "entity_id_then_mesh_name_then_single_mesh_fallback",
        }
    return {
        "schema": "robohavengen.asset_mapping_registry.v17",
        "scene_dir": str(Path(scene_dir).resolve()),
        "entities": rows,
        "diagnostics": diagnostics,
    }


def normalize_mesh_name(value: str) -> str:
    value = _text(value).casefold()
    value = re.sub(r"[^a-z0-9]+", "_", value)
    return value.strip("_")


def mesh_name_match(exported_name: str, source_names: list[str]) -> str | None:
    exported_norm = normalize_mesh_name(exported_name)
    exact = {normalize_mesh_name(name): name for name in source_names}
    if exported_norm in exact:
        return exact[exported_norm]
    for source_name in sorted(source_names, key=len, reverse=True):
        source_norm = normalize_mesh_name(source_name)
        if source_norm and source_norm in exported_norm:
            return source_name
    if len(source_names) == 1:
        return source_names[0]
    return None
