from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any

from packages.asset_registry.models import AdmissionStatus, AssetRecord


def load_indexed_native_asset(
    index_path: Path,
    asset_id: str,
    *,
    allow_cold_native_usd: bool = False,
) -> AssetRecord:
    uri = f"file:{index_path.resolve()}?mode=ro&immutable=1"
    with sqlite3.connect(uri, uri=True) as connection:
        row = connection.execute(
            "SELECT record_json FROM assets WHERE asset_id = ?",
            (asset_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"context asset is absent from the prepared index: {asset_id}")
        record = AssetRecord.model_validate_json(row[0])
        # Exact inputs may legitimately use a stable alias that deduplication
        # placed in the cold index. Resolve only an explicit duplicate link,
        # and only to an ACTIVE canonical record; all other cold reasons remain
        # fail-closed.
        if (
            record.admission_status == AdmissionStatus.COLD
            and "duplicate_content" in record.exclusion_reasons
            and record.canonical_asset_id
        ):
            canonical_row = connection.execute(
                "SELECT record_json FROM assets WHERE asset_id = ?",
                (record.canonical_asset_id,),
            ).fetchone()
            if canonical_row is not None:
                canonical_record = AssetRecord.model_validate_json(canonical_row[0])
                if canonical_record.admission_status == AdmissionStatus.ACTIVE:
                    record = canonical_record
    cold_native_only = (
        allow_cold_native_usd
        and record.admission_status == AdmissionStatus.COLD
        and set(record.exclusion_reasons) == {"proxy_not_prepared"}
    )
    if record.admission_status != AdmissionStatus.ACTIVE and not cold_native_only:
        raise ValueError(
            f"context asset is not admitted for native USD binding: {asset_id} "
            f"({record.admission_status}, {record.exclusion_reasons})"
        )
    runtime = record.runtime_compatibility
    canonical = Path(runtime.canonical_usd_path) if runtime and runtime.canonical_usd_path else None
    if canonical is None or not canonical.is_file():
        raise FileNotFoundError(f"context asset has no loadable canonical USD: {asset_id}")
    return record


def apply_task_asset_overrides(
    selections: dict[str, list[dict[str, Any]]],
    config: dict[str, Any],
    index_path: Path,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    """Replace retrieved first choices without mutating the retrieval provenance."""
    overrides = config.get("task_asset_overrides", {})
    if not isinstance(overrides, dict) or any(
        not isinstance(entity_id, str) or not isinstance(asset_id, str)
        for entity_id, asset_id in overrides.items()
    ):
        raise ValueError("task_asset_overrides must map entity IDs to asset IDs")
    unknown = set(overrides) - set(selections)
    if unknown:
        raise ValueError(f"task asset overrides reference unknown entities: {sorted(unknown)}")
    effective = json.loads(json.dumps(selections))
    applied: dict[str, str] = {}
    for entity_id, asset_id in overrides.items():
        record = load_indexed_native_asset(index_path, asset_id)
        replacement = record.model_dump(mode="json")
        replacement["retrieval_override"] = True
        replacement["requested_asset_id"] = asset_id
        replacement["resolved_canonical_asset_id"] = record.asset_id
        replacement["retrieval_override_reason"] = "declarative_task_asset_override"
        effective[entity_id] = [replacement, *[
            candidate
            for candidate in effective[entity_id]
            if candidate.get("asset_id") != asset_id
        ]]
        applied[entity_id] = record.asset_id
    return effective, applied


def _room_records(value: Any) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    rooms: list[tuple[dict[str, Any], dict[str, Any]]] = []
    if isinstance(value, dict):
        objects = value.get("objects")
        geometry = value.get("room_geometry")
        if isinstance(objects, dict) and isinstance(geometry, dict):
            rooms.extend(
                (record, geometry)
                for record in objects.values()
                if isinstance(record, dict)
            )
        else:
            for nested in value.values():
                rooms.extend(_room_records(nested))
    elif isinstance(value, list):
        for nested in value:
            rooms.extend(_room_records(nested))
    return rooms


def _vector3(value: Any, label: str) -> tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{label} must contain three numbers")
    return tuple(float(item) for item in value)


def _rotate_vector(
    quaternion: tuple[float, float, float, float],
    vector: tuple[float, float, float],
) -> tuple[float, float, float]:
    w, x, y, z = quaternion
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    if norm <= 1e-12:
        raise ValueError("support entity rotation quaternion has zero length")
    w, x, y, z = (item / norm for item in quaternion)
    vx, vy, vz = vector
    tx = 2 * (y * vz - z * vy)
    ty = 2 * (z * vx - x * vz)
    tz = 2 * (x * vy - y * vx)
    return (
        vx + w * tx + (y * tz - z * ty),
        vy + w * ty + (z * tx - x * tz),
        vz + w * tz + (x * ty - y * tx),
    )


def plan_task_support_translations(
    house_state: dict[str, Any],
    bindings: dict[str, str],
    config: dict[str, Any],
) -> dict[str, tuple[float, float, float]]:
    """Place task entities on the corrected top of canonical support assets."""

    specs = config.get("task_support_placements") or {}
    if not isinstance(specs, dict):
        raise ValueError("task_support_placements must be an object")
    records = {
        str(record["object_id"]): record
        for record, _geometry in _room_records(house_state)
        if isinstance(record.get("object_id"), str)
    }
    scale_overrides = config.get("canonical_scale_overrides") or {}
    planned: dict[str, tuple[float, float, float]] = {}
    for entity_id, spec in specs.items():
        if not isinstance(entity_id, str) or not isinstance(spec, dict):
            raise ValueError("each task support placement must be an object")
        support_entity = str(spec.get("support_entity_id") or "")
        if support_entity not in bindings:
            raise ValueError(
                f"task support placement references an unbound entity: "
                f"{entity_id} -> {support_entity}"
            )
        support_id = bindings[support_entity]
        if support_id.startswith("external:"):
            raise ValueError("task support placement cannot use external entity bindings")
        support = records.get(support_id)
        if support is None:
            raise ValueError(f"support object is absent from house state: {support_id}")
        bbox_min = _vector3(support.get("bbox_min"), f"{support_id}.bbox_min")
        bbox_max = _vector3(support.get("bbox_max"), f"{support_id}.bbox_max")
        transform = support.get("transform") or {}
        origin = _vector3(transform.get("translation"), f"{support_id}.translation")
        rotation_value = transform.get("rotation_wxyz")
        if not isinstance(rotation_value, list) or len(rotation_value) != 4:
            raise ValueError(f"support object has invalid rotation: {support_id}")
        rotation = tuple(float(item) for item in rotation_value)
        xy_fraction = spec.get("local_xy_fraction", [0.0, 0.0])
        if not isinstance(xy_fraction, list) or len(xy_fraction) != 2:
            raise ValueError("local_xy_fraction must contain two values")
        fx, fy = (float(item) for item in xy_fraction)
        if abs(fx) > 1 or abs(fy) > 1:
            raise ValueError("local_xy_fraction values must be within [-1, 1]")
        support_scale = scale_overrides.get(support_entity, [1.0, 1.0, 1.0])
        scale = _vector3(support_scale, f"{support_entity}.canonical scale")
        local = (
            ((bbox_min[0] + bbox_max[0]) / 2 + fx * (bbox_max[0] - bbox_min[0]) / 2)
            * scale[0],
            ((bbox_min[1] + bbox_max[1]) / 2 + fy * (bbox_max[1] - bbox_min[1]) / 2)
            * scale[1],
            bbox_max[2] * scale[2] + float(spec.get("clearance_m", 0.003)),
        )
        rotated = _rotate_vector(rotation, local)
        planned[entity_id] = tuple(origin[index] + rotated[index] for index in range(3))
    return planned


def plan_context_placements(
    house_state: dict[str, Any],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    if config.get("schema_version") != "1.0":
        raise ValueError("context asset config schema_version must be 1.0")
    groups = config.get("groups")
    if not isinstance(groups, list):
        raise ValueError("context asset config groups must be a list")
    if not groups:
        return []
    room_records = _room_records(house_state)
    by_id = {
        str(record["object_id"]): (record, geometry)
        for record, geometry in room_records
        if isinstance(record.get("object_id"), str)
    }
    placements: list[dict[str, Any]] = []
    seen_group_ids: set[str] = set()
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError("context asset group must be an object")
        group_id = str(group.get("group_id") or "")
        asset_id = str(group.get("asset_id") or "")
        parents = group.get("parent_object_ids")
        if not group_id or group_id in seen_group_ids:
            raise ValueError(f"context asset group_id must be non-empty and unique: {group_id!r}")
        seen_group_ids.add(group_id)
        if not asset_id:
            raise ValueError(f"context asset group {group_id} has no asset_id")
        if (
            not isinstance(parents, list)
            or not parents
            or any(not isinstance(item, str) for item in parents)
        ):
            raise ValueError(f"context asset group {group_id} requires parent_object_ids")
        skip_lowest = int(group.get("skip_lowest_surfaces", 0))
        maximum = int(group.get("max_surfaces_per_parent", 1))
        if skip_lowest < 0 or maximum <= 0:
            raise ValueError("surface selection counts must be non-negative/positive")
        scale_value = group.get("scale", 1.0)
        scale = (
            (float(scale_value),) * 3
            if isinstance(scale_value, (int, float))
            else _vector3(scale_value, f"{group_id}.scale")
        )
        if any(item <= 0 for item in scale):
            raise ValueError(f"context asset group {group_id} scale must be positive")
        for parent_id in parents:
            if parent_id not in by_id:
                raise ValueError(f"context asset parent is absent from house state: {parent_id}")
            parent, geometry = by_id[parent_id]
            surfaces = parent.get("support_surfaces") or []
            if not isinstance(surfaces, list):
                raise ValueError(f"context asset parent has invalid support_surfaces: {parent_id}")
            ranked = sorted(
                (surface for surface in surfaces if isinstance(surface, dict)),
                key=lambda surface: _vector3(
                    (surface.get("transform") or {}).get("translation"),
                    f"{parent_id} support translation",
                )[2],
            )
            selected = ranked[skip_lowest : skip_lowest + maximum]
            if len(selected) < maximum:
                raise ValueError(
                    f"context asset parent {parent_id} exposes only "
                    f"{len(selected)} selected surfaces"
                )
            room_offset = (
                float(geometry.get("length", 0.0)) / 2,
                float(geometry.get("width", 0.0)) / 2,
                0.0,
            )
            for surface in selected:
                transform = surface.get("transform") or {}
                translation = _vector3(transform.get("translation"), "support translation")
                rotation = transform.get("rotation_wxyz")
                if not isinstance(rotation, list) or len(rotation) != 4:
                    raise ValueError(
                        "support surface has no quaternion: "
                        f"{surface.get('surface_id')}"
                    )
                placements.append(
                    {
                        "instance_id": f"{group_id}_{parent_id}_{surface['surface_id']}",
                        "group_id": group_id,
                        "asset_id": asset_id,
                        "parent_object_id": parent_id,
                        "surface_id": str(surface["surface_id"]),
                        "translation": [
                            translation[index] + room_offset[index] for index in range(3)
                        ],
                        "rotation_wxyz": [float(item) for item in rotation],
                        "scale": list(scale),
                    }
                )
    return placements


def bind_context_usd_assets(
    root_usd: Path,
    house_state: dict[str, Any],
    config: dict[str, Any],
    index_path: Path,
) -> dict[str, dict[str, str]]:
    try:
        from pxr import Gf, Sdf, Tf, Usd, UsdGeom  # type: ignore[import-not-found]
    except ImportError as error:
        raise RuntimeError("pxr is required to bind context USD assets") from error
    stage = Usd.Stage.Open(str(root_usd))
    if stage is None:
        raise RuntimeError(f"could not open exported USD: {root_usd}")
    placements = plan_context_placements(house_state, config)
    allow_cold_native_usd = config.get("allow_cold_native_usd", False)
    if not isinstance(allow_cold_native_usd, bool):
        raise ValueError("allow_cold_native_usd must be a boolean")
    records = {
        asset_id: load_indexed_native_asset(
            index_path,
            asset_id,
            allow_cold_native_usd=allow_cold_native_usd,
        )
        for asset_id in {item["asset_id"] for item in placements}
    }
    root = stage.DefinePrim("/World/SceneSmith/NativeContextAssets", "Xform")
    root.SetCustomDataByKey("robothousegen:generated_from", "support_surfaces")
    bindings: dict[str, dict[str, str]] = {}
    for placement in placements:
        record = records[placement["asset_id"]]
        runtime = record.runtime_compatibility
        assert runtime is not None and runtime.canonical_usd_path is not None
        canonical = Path(runtime.canonical_usd_path).resolve()
        instance_name = Tf.MakeValidIdentifier(placement["instance_id"])
        instance_path = Sdf.Path("/World/SceneSmith/NativeContextAssets").AppendChild(instance_name)
        instance = stage.DefinePrim(instance_path, "Xform")
        xform = UsdGeom.Xformable(instance)
        xform.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble).Set(
            Gf.Vec3d(*placement["translation"])
        )
        rotation = placement["rotation_wxyz"]
        xform.AddOrientOp(UsdGeom.XformOp.PrecisionDouble).Set(
            Gf.Quatd(rotation[0], Gf.Vec3d(*rotation[1:]))
        )
        xform.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(*placement["scale"]))
        asset_path = instance_path.AppendChild("CanonicalAsset")
        asset_prim = stage.DefinePrim(asset_path, "Xform")
        asset_prim.GetReferences().AddReference(str(canonical))
        geometry = record.geometry_metadata
        if geometry and geometry.bbox_min_m and geometry.bbox_max_m:
            minimum = geometry.bbox_min_m
            maximum = geometry.bbox_max_m
            local_offset = Gf.Vec3d(
                -(minimum[0] + maximum[0]) / 2,
                -(minimum[1] + maximum[1]) / 2,
                -minimum[2],
            )
            UsdGeom.Xformable(asset_prim).AddTranslateOp(
                UsdGeom.XformOp.PrecisionDouble
            ).Set(local_offset)
        for prim in (instance, asset_prim):
            prim.SetCustomDataByKey("robothousegen:asset_id", record.asset_id)
            prim.SetCustomDataByKey("robothousegen:source", record.source)
        key = f"context:{placement['instance_id']}"
        bindings[key] = {
            "asset_id": record.asset_id,
            "canonical_usd": str(canonical),
            "prim_path": str(asset_path),
            "parent_object_id": placement["parent_object_id"],
            "surface_id": placement["surface_id"],
        }
    stage.GetRootLayer().Save()
    return bindings


def load_context_config(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"context asset config must be a JSON object: {path}")
    return value
