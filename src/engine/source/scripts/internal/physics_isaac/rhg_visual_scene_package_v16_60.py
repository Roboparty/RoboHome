#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import sys
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any

SCENE_GENERATION_DIR = Path(__file__).resolve().parents[1] / "scene_generation"
if str(SCENE_GENERATION_DIR) not in sys.path:
    sys.path.insert(0, str(SCENE_GENERATION_DIR))

from rhg_asset_library_v1 import (
    DEFAULT_LIBRARY_ROOT,
    asset_library_environment,
    asset_library_provenance,
    indexed_material_files,
    indexed_material_folder,
    indexed_visual_files,
    load_library_manifest,
)
from rhg_visual_pipeline_core_v17 import (
    REQUIRED_MATERIAL_ROLES,
    build_asset_mapping_registry,
    deep_merge,
    extract_windows,
    generate_camera_candidates,
    load_visual_config,
)


VISUAL_CONTRACT_SCHEMA = "robohavengen.scene_visual_contract.v16_60"
VISUAL_CONTRACT_NAME = "scene_visual_contract_v16_60.json"
VISUAL_MANIFEST_KEY = "visual_contract_v16_60"
PACKAGED_ASSET_DIR = "visual_assets/v16_60"
DEFAULT_VISUAL_ASSET_ROOT = DEFAULT_LIBRARY_ROOT
REQUIRED_SCENE_FILES = ("SceneManifest.v16.json", "composition_manifest.runtime.json")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def safe_identifier(value: str) -> str:
    out = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in value).strip("_")
    if not out:
        return "asset"
    return f"_{out}" if out[0].isdigit() else out


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_packaged_resource(scene_dir: Path, src: Path, role: str, channel: str) -> str:
    digest = file_sha256(src)
    suffix = src.suffix.lower() or ".bin"
    out = scene_dir / PACKAGED_ASSET_DIR / role / f"{safe_identifier(src.stem)}_{digest}{suffix}"
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.is_file() or file_sha256(out) != digest:
        shutil.copy2(src, out)
    return out.relative_to(scene_dir).as_posix()


def package_visual_config(scene_dir: Path, config: dict[str, Any]) -> dict[str, Any]:
    """Save the complete effective config, including manifest and style overrides."""

    source_path = config.get("config_path")
    if "schema" not in config:
        config = deep_merge(load_visual_config(Path(source_path) if source_path else None), config)
    payload = (json.dumps(config, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    out = scene_dir / PACKAGED_ASSET_DIR / "config" / f"effective_visual_pipeline_{digest}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.is_file() or file_sha256(out) != digest:
        out.write_bytes(payload)
    return {
        "source_path": str(Path(source_path).resolve()) if source_path else None,
        "package_path": out.relative_to(scene_dir).as_posix(),
        "sha256": digest,
        "status": "packaged",
        "effective": True,
    }


def load_packaged_visual_config(scene_dir: Path, contract: dict[str, Any] | None = None) -> dict[str, Any]:
    """Reload the snapshot directly, without applying source defaults or presets again."""
    contract = contract if contract is not None else load_json(scene_dir / VISUAL_CONTRACT_NAME)
    record = contract.get("config") or {}
    name = record.get("package_path")
    if not isinstance(name, str) or not name:
        raise ValueError("missing packaged effective visual config")
    path = (scene_dir / name).resolve()
    if not path.is_relative_to(scene_dir.resolve()) or not path.is_file():
        raise ValueError("invalid packaged effective visual config path")
    if record.get("sha256") and file_sha256(path) != record["sha256"]:
        raise ValueError("packaged effective visual config content changed")
    config = load_json(path)
    if not isinstance(config, dict) or not config.get("schema"):
        raise ValueError("invalid packaged effective visual config")
    return config


def match_file(folder: Path, patterns: str, indexed_files: list[Path] | None = None) -> Path | None:
    wanted = [item.lower() for item in patterns.split("|")]
    candidates = []
    for file_path in sorted(folder.rglob("*") if indexed_files is None else indexed_files):
        if not file_path.is_file():
            continue
        if file_path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".exr"}:
            continue
        name = file_path.name.lower()
        if any(token in name for token in wanted):
            candidates.append(file_path)
    return candidates[0] if candidates else None


def find_material_folder(asset_root: Path, material_id: str) -> Path | None:
    if load_library_manifest(asset_root) is not None:
        return indexed_material_folder(asset_root, material_id)
    if not asset_root.exists():
        return None
    direct = [path for path in asset_root.rglob(material_id) if path.is_dir()]
    if direct:
        return sorted(direct, key=lambda p: (len(p.parts), str(p)))[0]
    lowered = material_id.lower()
    fuzzy = [path for path in asset_root.rglob("*") if path.is_dir() and path.name.lower() == lowered]
    return sorted(fuzzy, key=lambda p: (len(p.parts), str(p)))[0] if fuzzy else None


def resolve_material(role: str, cfg: dict[str, Any], scene_dir: Path, asset_root: Path) -> dict[str, Any]:
    material_id = str(cfg["material_id"])
    folder = None if material_id == "parametric_glass" else find_material_folder(asset_root, material_id)
    indexed_files = indexed_material_files(asset_root, folder) if folder is not None else None
    missing = []
    channels = {}
    for channel_name, channel_spec in cfg.get("channels", {}).items():
        if isinstance(channel_spec, (list, tuple)) and len(channel_spec) == 2:
            pattern, color_space = channel_spec
        else:
            pattern, color_space = str(channel_spec), "raw"
        path = match_file(folder, pattern, indexed_files) if folder is not None else None
        if path is None:
            missing.append({"channel": channel_name, "pattern": pattern, "material_id": material_id})
            continue
        channels[channel_name] = {
            "source_path": str(path),
            "package_path": copy_packaged_resource(scene_dir, path, role, channel_name),
            "sha256": file_sha256(path),
            "color_space": color_space,
        }
    required_channels = set(cfg.get("required_channels", ["baseColor"] if cfg.get("channels") else []))
    status = "configured"
    if required_channels - set(channels):
        status = "failed_missing_base_color"
    elif missing:
        status = "configured_with_missing_optional_channels"
    return {
        "role": role,
        "semantic_role": cfg["semantic_role"],
        "material_id": material_id,
        "label": cfg["label"],
        "source_folder": str(folder) if folder else None,
        "uv_policy": cfg.get("uv_policy", "use_existing_st_primvar_repeat"),
        "texture_scale_m": cfg.get("texture_scale_m", cfg.get("scale_m")),
        "required_channels": sorted(required_channels),
        "roughness_default": cfg.get("roughness_default"),
        "opacity": cfg.get("opacity", 1.0),
        "channels": channels,
        "missing_channels": missing,
        "displacement_status": (
            "copied_for_renderer_if_supported"
            if "displacement" in channels
            else "not_available_or_not_connected"
        ),
        "status": status,
    }



def package_structural_material_manifest(scene_dir: Path, composition: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    reference = composition.get("structural_material_manifest")
    if not reference:
        return {}, None
    path = (scene_dir / reference["path"]).resolve()
    if not path.is_relative_to(scene_dir.resolve()) or not path.is_file() or file_sha256(path) != reference["sha256"]:
        raise ValueError("Structural material manifest unavailable or changed")
    selected = load_json(path)
    if not selected.get("application", {}).get("passed") or not selected.get("assignments"):
        raise ValueError("Structural materials were not applied to durable scene")
    from real_assets.structural_material_application import floor_assignment_failures
    if floor_assignment_failures(selected):
        raise ValueError("Selected room floor assignments are incomplete")
    materials = {}
    for role, spec in selected["roles"].items():
        channels = {}
        for name, source in spec["channels"].items():
            source_path = Path(source["source_path"])
            if not source_path.is_file() or file_sha256(source_path) != source["sha256"]:
                raise ValueError("Selected structural texture source changed")
            channels[name] = {**source, "package_path": copy_packaged_resource(scene_dir,source_path,role,name)}
            if name == 'normal':
                channels[name]['normal_convention'] = spec.get('normal_convention')
        materials[role] = {**spec,"role":role,"semantic_role":role,"label":spec["material_id"],
                           "channels":channels,"required_channels":spec.get("required_channels",["baseColor","roughness"]),
                           "opacity":1.0,"status":"configured","missing_channels":[]}
    record = {"manifest":{"package_path":reference["path"],"sha256":reference["sha256"]},
              "assignments":selected["assignments"],"assignment_sha256":selected["application"]["assignment_sha256"],
              "room_floor_roles":selected.get("room_floor_roles",{}),
              "material_ids":{role:spec["material_id"] for role,spec in selected["roles"].items()},
              "export_status":"pending_actual_export"}
    return materials, record


def structural_contract_issues(scene_dir: Path, contract: dict[str, Any]) -> list[dict[str, Any]]:
    record = contract.get("structural_material_manifest")
    if not record:
        composition = load_json(scene_dir / "composition_manifest.runtime.json") if (scene_dir / "composition_manifest.runtime.json").is_file() else {}
        return [{"kind":"missing_selected_structural_material_contract"}] if composition.get("structural_material_manifest") else []
    issues = []
    reference = record.get("manifest", {})
    path = (scene_dir / reference.get("package_path", "")).resolve()
    if not path.is_relative_to(scene_dir.resolve()) or not path.is_file() or file_sha256(path) != reference.get("sha256"):
        return [{"kind":"selected_structural_manifest_content_changed"}]
    selected = load_json(path)
    composition = load_json(scene_dir / "composition_manifest.runtime.json")
    runtime_reference = composition.get("structural_material_manifest", {})
    if runtime_reference.get("sha256") != reference.get("sha256") or runtime_reference.get("path") != reference.get("package_path"):
        issues.append({"kind":"runtime_structural_manifest_reference_mismatch"})
    if record.get("assignments") != selected.get("assignments"):
        issues.append({"kind":"structural_assignment_contract_mismatch"})
    from real_assets.structural_material_application import floor_assignment_failures
    issues.extend(floor_assignment_failures(selected))
    if record.get("room_floor_roles",{}) != selected.get("room_floor_roles",{}):
        issues.append({"kind":"room_floor_role_contract_mismatch"})
    for role,spec in selected.get("roles", {}).items():
        material = contract.get("materials", {}).get(role, {})
        if any(material.get(key) != spec.get(key) for key in ("material_id","family_id","material_revision","texture_scale_m","uv_policy","normal_convention","normal_strength","roughness_default")):
            issues.append({"kind":"selected_structural_material_identity_mismatch","role":role})
        for channel, source in spec.get("channels", {}).items():
            packaged = material.get("channels", {}).get(channel, {})
            if any(packaged.get(key) != source.get(key) for key in ("sha256","source_path","image_size","color_space")):
                issues.append({"kind":"selected_structural_channel_identity_mismatch","role":role,"channel":channel})
            texture = (scene_dir / packaged.get("package_path", "")).resolve()
            if not texture.is_relative_to(scene_dir.resolve()) or not texture.is_file() or file_sha256(texture) != source.get("sha256"):
                issues.append({"kind":"selected_structural_texture_content_changed","role":role,"channel":channel})
    return issues


def find_hdri(asset_root: Path) -> Path | None:
    explicit = os.environ.get("RHG_HDRI_PATH")
    if explicit and Path(explicit).exists():
        return Path(explicit).resolve()
    preferred = [
        "1433 Sun Blue Sky.hdr",
        "1325 Sun Clouds.hdr",
        "1224 Clear Sky.hdr",
        "421-free-hdri-skies-com.hdr",
    ]
    indexed_files = indexed_visual_files(asset_root, "hdri")
    if indexed_files is not None:
        all_hdr = [path for path in indexed_files if path.suffix.lower() in {".hdr", ".exr"} and path.is_file()]
    else:
        all_hdr = [path for ext in ("*.hdr", "*.exr") for path in asset_root.rglob(ext)] if asset_root.exists() else []
    for name in preferred:
        for path in all_hdr:
            if path.name == name:
                return path
    return sorted(all_hdr)[0] if all_hdr else None


def png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)


def write_generated_backplate(path: Path, width: int = 1024, height: int = 512) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for y in range(height):
        t = y / max(1, height - 1)
        if t < 0.62:
            sky = int(230 - 42 * t)
            rows.append(b"\x00" + bytes((sky, min(255, sky + 6), 255)) * width)
        else:
            k = (t - 0.62) / 0.38
            rows.append(b"\x00" + bytes((118 - int(22 * k), 145 - int(35 * k), 95 - int(20 * k))) * width)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", ihdr)
        + png_chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + png_chunk(b"IEND", b"")
    )


def package_backplate(scene_dir: Path, asset_root: Path, config: dict[str, Any]) -> dict[str, Any]:
    backplate_cfg = (config.get("environment") or {}).get("backplate") or {}
    explicit = os.environ.get(str(backplate_cfg.get("source_env", "RHG_BACKPLATE_PATH")))
    if explicit and Path(explicit).exists():
        src = Path(explicit).resolve()
        return {
            "source_path": str(src),
            "package_path": copy_packaged_resource(scene_dir, src, "environment", "backplate"),
            "sha256": file_sha256(src),
            "source_status": "external_file",
            "visible_to_camera": bool(backplate_cfg.get("visible_to_camera", True)),
            "casts_shadows": bool(backplate_cfg.get("casts_shadows", False)),
            "collision_enabled": bool(backplate_cfg.get("collision_enabled", False)),
        }
    out = scene_dir / PACKAGED_ASSET_DIR / "environment" / "generated_window_backplate_v16_60.png"
    if not out.exists():
        write_generated_backplate(out)
    return {
        "source_path": None,
        "package_path": out.relative_to(scene_dir).as_posix(),
        "sha256": file_sha256(out),
        "source_status": str(backplate_cfg.get("fallback", "generated_fallback_reported")),
        "visible_to_camera": bool(backplate_cfg.get("visible_to_camera", True)),
        "casts_shadows": bool(backplate_cfg.get("casts_shadows", False)),
        "collision_enabled": bool(backplate_cfg.get("collision_enabled", False)),
    }


def room_bounds(manifest: dict[str, Any]) -> dict[str, tuple[float, float, float, float]]:
    rooms = {}
    for room in manifest.get("rooms") or manifest.get("floor_plan", {}).get("rooms", []):
        bounds = room.get("bounds_m")
        room_id = room.get("room_id")
        if room_id and isinstance(bounds, list) and len(bounds) == 4:
            rooms[str(room_id)] = tuple(float(value) for value in bounds)
    return rooms


def point(bounds: tuple[float, float, float, float], fx: float, fy: float, z: float = 1.45) -> list[float]:
    x0, y0, x1, y1 = bounds
    return [round(x0 + (x1 - x0) * fx, 4), round(y0 + (y1 - y0) * fy, 4), z]


def camera_item(name: str, position: list[float], look_at: list[float], focal_length: float) -> dict[str, Any]:
    return {
        "name": name,
        "usd_prim_path": f"/World/RHG_Cameras/{safe_identifier(name)}",
        "position": position,
        "look_at": look_at,
        "focal_length_mm": float(focal_length),
        "horizontal_aperture_mm": 20.955,
        "vertical_aperture_mm": 15.2908,
        "clipping_range_m": [0.05, 100000.0],
        "projection": "perspective",
    }


def generate_authored_cameras(manifest: dict[str, Any]) -> dict[str, Any]:
    rooms = room_bounds(manifest)
    items: list[dict[str, Any]] = []
    if "living" in rooms:
        items.append(camera_item("living_wide", point(rooms["living"], 0.12, 0.16), point(rooms["living"], 0.64, 0.54), 18.0))
    if "dining" in rooms:
        items.append(camera_item("dining_table", point(rooms["dining"], 0.90, 0.18), point(rooms["dining"], 0.52, 0.50), 17.0))
    if "kitchen" in rooms:
        ref_bounds = rooms.get("dining", rooms["kitchen"])
        items.append(camera_item("kitchen_counter", point(ref_bounds, 0.50, 0.88), point(rooms["kitchen"], 0.50, 0.58), 16.0))
    if "master" in rooms:
        items.append(camera_item("master_bedroom", point(rooms["master"], 0.12, 0.86), point(rooms["master"], 0.68, 0.45), 20.0))
    if not items and rooms:
        room_id, bounds = sorted(rooms.items())[0]
        items.append(camera_item(f"{room_id}_wide", point(bounds, 0.15, 0.15), point(bounds, 0.60, 0.55), 20.0))
    while len(items) < 3 and rooms:
        room_id, bounds = sorted(rooms.items())[len(items) % len(rooms)]
        name = f"{room_id}_context_{len(items) + 1}"
        if all(item["name"] != name for item in items):
            items.append(camera_item(name, point(bounds, 0.18, 0.82), point(bounds, 0.58, 0.42), 21.0))
        else:
            break
    return {
        "default_camera": items[0]["name"] if items else None,
        "items": items,
        "fallback_policy": "isaac_renderer_must_fail_unless_allow_camera_fallback_is_enabled",
    }


def load_scene_visual_inputs(scene_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest_path = scene_dir / "SceneManifest.v16.json"
    composition_path = scene_dir / "composition_manifest.runtime.json"
    manifest = load_json(manifest_path) if manifest_path.exists() else {}
    composition = load_json(composition_path) if composition_path.exists() else {}
    merged = dict(manifest)
    floor_plan = composition.get("floor_plan")
    if isinstance(floor_plan, dict) and "floor_plan" not in merged:
        merged["floor_plan"] = floor_plan
    if not merged.get("windows") and isinstance(floor_plan, dict) and isinstance(floor_plan.get("windows"), list):
        merged["windows"] = floor_plan["windows"]
    if not merged.get("entities") and isinstance(composition.get("entities"), list):
        merged["entities"] = composition["entities"]
    if not merged.get("structure_semantics") and isinstance(composition.get("structure_semantics"), dict):
        merged["structure_semantics"] = composition["structure_semantics"]
    return merged, composition


def validate_visual_contract(scene_dir: Path, contract: dict[str, Any] | None = None) -> dict[str, Any]:
    contract_path = scene_dir / VISUAL_CONTRACT_NAME
    result: dict[str, Any] = {
        "contract_path": str(contract_path), "exists": contract_path.is_file(), "passed": False,
        "missing_resources": [], "material_roles": [], "missing_material_roles": [],
        "default_camera": None, "camera_count": 0, "window_count": 0,
        "asset_mapping": None, "diagnostics": [], "issues": [],
    }
    issues = result["issues"]
    if contract is None:
        try:
            contract = load_json(contract_path)
        except (OSError, ValueError) as exc:
            issues.append({"kind": "invalid_visual_contract", "error": str(exc)})
            return result
    if not isinstance(contract, dict):
        issues.append({"kind": "invalid_visual_contract", "reason": "expected_object"})
        return result
    if contract.get("schema") != VISUAL_CONTRACT_SCHEMA:
        issues.append({"kind": "invalid_visual_contract_schema"})
    issues.extend(structural_contract_issues(scene_dir, contract))
    if "passed" in contract and contract["passed"] is not True:
        issues.append({"kind": "visual_contract_not_passed"})
    if str(contract.get("status", "")).startswith("failed"):
        issues.append({"kind": "visual_contract_failed_status"})
    declared_issues = contract.get("issues", [])
    if not isinstance(declared_issues, list) or any(not isinstance(issue, dict) for issue in declared_issues):
        issues.append({"kind": "invalid_visual_contract_issues"})
    else:
        result["diagnostics"] = list(declared_issues)
        issues.extend(declared_issues)

    def object_field(parent: dict[str, Any], key: str) -> dict[str, Any]:
        value = parent.get(key, {})
        if not isinstance(value, dict):
            issues.append({"kind": "invalid_contract_field", "field": key})
            return {}
        return value

    def resource(record: Any, kind: str, **context: Any) -> Path | None:
        record = record if isinstance(record, dict) else {}
        name = record.get("package_path")
        path = (scene_dir / name).resolve() if isinstance(name, str) and name else None
        if path is None or not path.is_relative_to(scene_dir.resolve()) or not path.is_file():
            row = {"kind": kind, **context, "path": name}
            result["missing_resources"].append(row)
            issues.append({**row, "kind": "missing_packaged_resource", "resource_kind": kind})
            return None
        if record.get("sha256") and file_sha256(path) != record["sha256"]:
            issues.append({"kind": "packaged_resource_content_changed", "resource_kind": kind, **context, "path": name})
        return path

    materials = object_field(contract, "materials")
    result["material_roles"] = sorted(materials)
    result["missing_material_roles"] = sorted(REQUIRED_MATERIAL_ROLES - set(materials))
    issues.extend({"kind": "missing_required_material_role", "role": role} for role in result["missing_material_roles"])
    for role, material in materials.items():
        if not isinstance(material, dict):
            issues.append({"kind": "invalid_material", "role": role})
            continue
        channels = object_field(material, "channels")
        required = material.get("required_channels", ["baseColor"] if channels else [])
        if not isinstance(required, list) or any(not isinstance(name, str) for name in required):
            issues.append({"kind": "invalid_required_channels", "role": role})
            required = []
        for channel in sorted(set(required) - set(channels)):
            issues.append({"kind": "missing_required_material_channel", "role": role, "channel": channel})
        if str(material.get("status", "")).startswith("failed"):
            issues.append({"kind": "failed_material", "role": role})
        for name, channel in channels.items():
            resource(channel, "material_channel", role=role, channel=name)
    environment = object_field(contract, "environment")
    for kind in ("hdri", "backplate"):
        resource(environment.get(kind), kind)
    windows = environment.get("windows") or []
    result["window_count"] = len(windows) if isinstance(windows, list) else 0

    config = object_field(contract, "config")
    config_path = resource(config, "effective_config")
    if config_path:
        try:
            effective = load_packaged_visual_config(scene_dir, contract)
            if config.get("effective") and any(config.get(key) != value for key, value in effective.items()):
                issues.append({"kind": "effective_config_snapshot_mismatch"})
        except (OSError, ValueError) as exc:
            issues.append({"kind": "invalid_effective_config", "error": str(exc)})
    cameras = object_field(contract, "cameras")
    items = cameras.get("items") or []
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        issues.append({"kind": "invalid_authored_cameras"})
        items = []
    result["camera_count"] = len(items)
    result["default_camera"] = cameras.get("default_camera")
    names = [item.get("name") for item in items]
    if not result["default_camera"] or result["default_camera"] not in names:
        issues.append({"kind": "default_camera_not_authored", "camera": result["default_camera"]})
    if any(not isinstance(name, str) or not name for name in names) or len(set(map(str, names))) != len(names):
        issues.append({"kind": "invalid_camera_names"})
    try:
        minimum = max(1, int(object_field(config, "camera").get("min_cameras_per_scene", 3)))
    except (TypeError, ValueError):
        minimum = 3
        issues.append({"kind": "invalid_minimum_camera_count"})
    if len(items) < minimum:
        issues.append({"kind": "missing_authored_cameras", "required": minimum, "actual": len(items)})

    mapping_ref = object_field(contract, "asset_mapping")
    mapping_path = resource({"package_path": mapping_ref.get("path")}, "asset_mapping")
    result["asset_mapping"] = {"path": str(mapping_path) if mapping_path else None, "exists": mapping_path is not None}
    if mapping_path:
        try:
            mapping = load_json(mapping_path)
            if not isinstance(mapping, dict) or mapping.get("schema") != "robohavengen.asset_mapping_registry.v17" or not isinstance(mapping.get("entities"), dict):
                raise ValueError("expected asset mapping schema and entities object")
            mapped = mapping["entities"]
            expected = {}
            for filename in REQUIRED_SCENE_FILES:
                inputs = load_json(scene_dir / filename)
                entities = inputs.get("entities", [])
                if not isinstance(entities, list):
                    raise ValueError(f"invalid entities in {filename}")
                seen = set()
                for entity in entities:
                    entity_id = entity.get("entity_id") if isinstance(entity, dict) else None
                    if not isinstance(entity_id, str) or not entity_id.strip() or entity_id in seen:
                        raise ValueError(f"missing or duplicate entity_id in {filename}")
                    expected[entity_id] = entity
                    seen.add(entity_id)
            missing = sorted(set(expected) - set(mapped))
            if missing:
                issues.append({"kind": "missing_asset_mapping_entities", "entity_ids": missing})
            for entity_id, row in mapped.items():
                if not isinstance(row, dict) or row.get("entity_id") != entity_id or entity_id not in expected:
                    issues.append({"kind": "invalid_asset_mapping_entity", "entity_id": entity_id})
                    continue
                entity = expected[entity_id]
                source = entity.get("canonical_path") or (entity.get("asset_semantic_contract_v16_17") or {}).get("canonical_path") or entity.get("runtime_path")
                if source and row.get("source_path") != str(source):
                    issues.append({"kind": "asset_mapping_source_mismatch", "entity_id": entity_id})
            if mapping_ref.get("entity_count") != len(mapped):
                issues.append({"kind": "asset_mapping_count_mismatch"})
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            issues.append({"kind": "invalid_asset_mapping", "error": str(exc)})
    result["blend_export"] = object_field(contract, "usd_export").get("blend")
    result["passed"] = not any(issue.get("severity") not in {"warning", "info"} for issue in issues)
    return result


def validate_scene_package(
    scene_dir: Path, contract: dict[str, Any] | None = None, *, require_visual_contract: bool = True,
) -> dict[str, Any]:
    missing = [name for name in REQUIRED_SCENE_FILES if not (scene_dir / name).is_file()]
    invalid = []
    for name in REQUIRED_SCENE_FILES:
        if name in missing:
            continue
        try:
            if not isinstance(load_json(scene_dir / name), dict):
                raise ValueError("expected object")
        except (OSError, ValueError) as exc:
            invalid.append({"name": name, "error": str(exc)})
    visual = validate_visual_contract(scene_dir, contract) if require_visual_contract else {"passed": False, "skipped": True}
    metadata_ready = not missing and not invalid and (visual["passed"] or not require_visual_contract)
    blend = scene_dir / f"{scene_dir.name}.blend"
    has_blend = blend.is_file() and blend.stat().st_size > 0
    export_blockers = [] if metadata_ready and visual["passed"] else ["metadata_or_visual_contract_invalid"]
    if not has_blend:
        export_blockers.append("missing_packaged_blend")
    blend_record = visual.get("blend_export")
    if blend_record is not None:
        if not isinstance(blend_record, dict) or blend_record.get("package_path") != blend.name:
            export_blockers.append("blend_not_packaged_for_export")
        elif has_blend and file_sha256(blend) != blend_record.get("sha256"):
            export_blockers.append("packaged_blend_content_changed")
    return {
        "missing_required_files": missing, "invalid_required_files": invalid,
        "visual_contract": visual, "passed": metadata_ready,
        "capabilities": {
            "metadata_ready": metadata_ready,
            "usd_export_ready": not export_blockers,
            "sim_ready": False,
        },
        "usd_export_blockers": export_blockers,
        "sim_blockers": ["same_entry_runtime_not_verified"],
    }


def ensure_visual_contract(
    scene_dir: Path,
    visual_asset_root: Path | None = None,
    visual_config: Path | dict[str, Any] | None = None,
    *,
    use_packaged_config: bool = True,
    allow_blend_export: bool = True,
) -> dict[str, Any]:
    scene_dir = scene_dir.resolve()
    asset_env = asset_library_environment(os.environ)
    asset_root = (visual_asset_root or Path(asset_env["RHG_VISUAL_ASSET_ROOT"])).resolve()
    library_provenance = asset_library_provenance(asset_root)
    manifest_path = scene_dir / "SceneManifest.v16.json"
    manifest, composition = load_scene_visual_inputs(scene_dir)
    existing_path = scene_dir / VISUAL_CONTRACT_NAME
    existing = load_json(existing_path) if use_packaged_config and visual_config is None and existing_path.is_file() else {}
    loaded_snapshot = bool(visual_config is None and (existing.get("config") or {}).get("effective"))
    if not loaded_snapshot and visual_config is None and os.environ.get("RHG_VISUAL_CONFIG"):
        visual_config = Path(os.environ["RHG_VISUAL_CONFIG"])
    if loaded_snapshot:
        config = load_packaged_visual_config(scene_dir, existing)
    elif isinstance(visual_config, dict):
        override = deep_merge(manifest.get("visual_pipeline") or {}, visual_config)
        config = load_visual_config(None, {**manifest, "visual_pipeline": override})
    else:
        config = load_visual_config(visual_config, manifest)
    hdri_effective = config.setdefault("environment", {}).setdefault("hdri", {})
    for key, env_name, default in (
        ("rotation_deg", "RHG_HDRI_ROTATION_DEG", 35.0),
        ("intensity", "RHG_HDRI_INTENSITY", 420.0),
        ("exposure", "RHG_HDRI_EXPOSURE", 0.0),
    ):
        value = hdri_effective.get(key, default)
        hdri_effective[key] = float(value if loaded_snapshot else os.environ.get(env_name, value))

    materials = {
        role: resolve_material(role, cfg, scene_dir, asset_root)
        for role, cfg in (config.get("materials") or {}).items()
    }
    selected_materials, structural_manifest = package_structural_material_manifest(scene_dir, composition)
    materials.update(selected_materials)
    environment_cfg = config.get("environment") or {}
    hdri_cfg = environment_cfg.get("hdri") or {}
    sun_cfg = environment_cfg.get("sun") or {}
    window_area_cfg = environment_cfg.get("window_area_lights") or {}
    room_fill_cfg = environment_cfg.get("room_fill_lights") or {}
    hdri_path = find_hdri(asset_root)
    windows = extract_windows(manifest)
    cameras = generate_camera_candidates(manifest, config=config)
    asset_mapping = build_asset_mapping_registry(scene_dir, composition)
    asset_mapping_path = scene_dir / "asset_mapping_registry_v17.json"
    write_json(asset_mapping_path, asset_mapping)
    packaged_config = package_visual_config(scene_dir, config)
    environment = {
        "hdri": {
            "source_path": str(hdri_path) if hdri_path else None,
            "package_path": copy_packaged_resource(scene_dir, hdri_path, "environment", "hdri") if hdri_path else None,
            "sha256": file_sha256(hdri_path) if hdri_path else None,
            "rotation_deg": hdri_cfg["rotation_deg"],
            "intensity": hdri_cfg["intensity"],
            "exposure": hdri_cfg["exposure"],
            "status": "configured" if hdri_path else "missing",
        },
        "backplate": package_backplate(scene_dir, asset_root, config),
        "windows": windows,
        "sun": {
            "prim_path": sun_cfg.get("prim_path", "/World/RHG_Environment/Sun"),
            "enabled": bool(sun_cfg.get("enabled", True)),
            "intensity": float(sun_cfg.get("intensity", 1800.0)),
            "angle_deg": float(sun_cfg.get("angle_deg", 1.6)),
            "rotation_xyz_deg": list(sun_cfg.get("rotation_xyz_deg", [52.0, 0.0, -38.0])),
            "derive_from_windows": bool(sun_cfg.get("derive_from_windows", True)),
        },
        "window_area_lights": {
            "enabled": bool(window_area_cfg.get("enabled", True)),
            "intensity_per_m2": float(window_area_cfg.get("intensity_per_m2", 850.0)),
            "height_m": float(window_area_cfg.get("height_m", 2.8)),
            "offset_m": float(window_area_cfg.get("offset_m", 0.65)),
            "collision_enabled": False,
            "purpose": "lighting_only",
        },
        "room_fill_lights": {
            "enabled": bool(room_fill_cfg.get("enabled", True)),
            "z_fraction": float(room_fill_cfg.get("z_fraction", 0.89)),
            "intensity_per_m2": float(room_fill_cfg.get("intensity_per_m2", 42.0)),
            "radius_m": float(room_fill_cfg.get("radius_m", 0.55)),
            "collision_enabled": False,
        },
    }
    blend = scene_dir / f"{scene_dir.name}.blend"
    export_blend = allow_blend_export and blend.is_file() and blend.stat().st_size > 0
    contract = {
        "schema": VISUAL_CONTRACT_SCHEMA,
        "pipeline_core_schema": "robohavengen.visual_pipeline_core.v17",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "scene_id": manifest.get("scene_id", scene_dir.name),
        "visual_asset_root": str(asset_root),
        "config": {
            **config,
            **packaged_config,
            "path": packaged_config["package_path"],
        },
        "materials": materials,
        "structure_semantics": manifest.get("structure_semantics") or {},
        "asset_mapping": {
            "path": asset_mapping_path.name,
            "schema": asset_mapping.get("schema"),
            "entity_count": len(asset_mapping.get("entities", {})),
            "diagnostics": asset_mapping.get("diagnostics", []),
        },
        "environment": environment,
        "cameras": cameras,
        "usd_export": {
            "blend": {"package_path": blend.name if export_blend else None, "sha256": file_sha256(blend) if export_blend else None},
            "structural_material_scope": "/World/_materials/RHG_structural_v16_60",
            "environment_scope": "/World/RHG_Environment",
            "camera_scope": "/World/RHG_Cameras",
            "backplate_scope": "/World/RHG_Backplates",
            "displacement_policy": "copy_and_report; USD PreviewSurface path tracing may use normal/bump fallback",
        },
        "status": "configured",
        "issues": [],
    }
    if library_provenance is not None:
        contract["asset_library"] = library_provenance
    if structural_manifest:
        contract["structural_material_manifest"] = structural_manifest
    if environment["backplate"]["source_status"] != "external_file":
        contract["issues"].append({"kind": "generated_backplate_fallback", "severity": "warning"})
    for diagnostic in contract["cameras"].get("diagnostics", []):
        if diagnostic.get("status") == "camera_count_below_minimum":
            contract["issues"].append({"kind": "camera_count_below_minimum", **diagnostic})
    if asset_mapping.get("diagnostics"):
        contract["issues"].append(
            {
                "kind": "asset_mapping_diagnostics",
                "severity": "warning",
                "count": len(asset_mapping["diagnostics"]),
            }
        )
    validation = validate_visual_contract(scene_dir, contract)
    contract["issues"] = validation["issues"]
    contract["passed"] = validation["passed"]
    contract["status"] = "configured" if contract["passed"] else "failed"
    contract["capabilities"] = validate_scene_package(scene_dir, contract)["capabilities"]

    write_json(scene_dir / VISUAL_CONTRACT_NAME, contract)
    manifest[VISUAL_MANIFEST_KEY] = {
        "schema": VISUAL_CONTRACT_SCHEMA,
        "contract_path": VISUAL_CONTRACT_NAME,
        "default_camera": contract["cameras"]["default_camera"],
        "material_roles": sorted(materials),
        "asset_mapping": asset_mapping_path.name,
        "environment": {
            "hdri": environment["hdri"]["package_path"],
            "backplate": environment["backplate"]["package_path"],
            "window_count": len(windows),
        },
        "passed": contract["passed"],
        "capabilities": contract["capabilities"],
        "issues": contract["issues"],
    }
    write_json(manifest_path, manifest)
    return contract


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Write RoboHavenGen v16.60 visual Scene Package contract for each scene.")
    parser.add_argument("--scene", type=Path, help="Single fullhome_asset_v16_* scene directory.")
    parser.add_argument("--root", type=Path, help="Root containing fullhome_asset_v16_* scene directories.")
    parser.add_argument("--visual-asset-root", type=Path, default=None)
    parser.add_argument("--visual-config", type=Path, default=None)
    args = parser.parse_args()
    scenes = [args.scene.resolve()] if args.scene else sorted(args.root.resolve().glob("fullhome_asset_v16_*"))
    report = {"schema": VISUAL_CONTRACT_SCHEMA + ".batch_report", "scenes": []}
    for scene in scenes:
        contract = ensure_visual_contract(scene, args.visual_asset_root, args.visual_config, use_packaged_config=False)
        report["scenes"].append(
            {
                "scene_id": scene.name,
                "contract_path": str(scene / VISUAL_CONTRACT_NAME),
                "passed": contract["passed"],
                "capabilities": contract["capabilities"],
                "issues": contract["issues"],
            }
        )
    report["passed"] = bool(report["scenes"]) and all(item["passed"] for item in report["scenes"])
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
