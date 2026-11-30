#!/usr/bin/env python3
from __future__ import annotations

import json
import hashlib
import math
from pathlib import Path
from typing import Any


TRACE_SCHEMA = "robohousegen.critical_asset_coverage_trace.v16_21"
ADAPTER_SCHEMA = "robohousegen.room_conditioned_slot_adapter.v16_21"

# v16.19 uses semantic room ids; v16.17 uses the layout-contract ids.
RETRIEVAL_TO_GENERATOR_SLOT: dict[str, str] = {
    "master_bedroom_bed": "master_bed",
    "master_bedroom_wardrobe": "master_wardrobe",
    "living_room_media_console": "living_media_console",
    "living_room_sofa": "living_sofa",
    "living_room_coffee_table": "living_coffee_table",
    "kitchen_counter": "kitchen_counter",
    "kitchen_sink": "kitchen_sink",
    "kitchen_oven": "kitchen_cooktop",
    "kitchen_range_hood": "kitchen_range_hood",
    "kitchen_refrigerator": "kitchen_refrigerator",
    "bath_bathtub": "bath_bathtub",
    "bath_shower": "bath_shower",
    "bath_sink": "bath_sink",
    "bath_toilet": "bath_toilet",
    "dining_dining_table": "dining_table",
    "guest_bedroom_bed": "guest_bed",
    "guest_bedroom_bookcase": "guest_bookcase",
}

# These assets are instantiated through support-aware placement rather than a
# standalone layout slot in v16.17.
RETRIEVAL_TO_REPLACED_KIND: dict[str, str] = {
    "living_room_television": "television",
    "living_room_coffee_table": "coffee_table",
    "kitchen_sink": "kitchen_sink",
    "kitchen_oven": "cooktop",
    "kitchen_range_hood": "range_hood",
    "kitchen_refrigerator": "refrigerator",
    "bath_bathtub": "bathtub",
    "bath_shower": "shower_stall",
    "bath_sink": "bath_sink",
    "bath_toilet": "toilet",
    "dining_dining_table": "dining_table",
    "dining_dining_chair": "dining_chair",
    "guest_desk_chair": "desk_chair",
    "master_bedroom_side_table_l": "bedside_table",
    "master_bedroom_bedside_lamp": "bedside_lamp",
}

GENERATOR_SLOT_KEYS = tuple(sorted(set(RETRIEVAL_TO_GENERATOR_SLOT.values())))
REPLACED_KIND_KEYS = tuple(sorted(set(RETRIEVAL_TO_REPLACED_KIND.values())))
BASISU_STRIPPED_RESCUE_MARKERS_V16_30C = (
    "#basisu_stripped_v16_30c",
    "basisu_stripped_assets_v16_30c",
)


def _empty_trace() -> dict[str, Any]:
    return {"schema": TRACE_SCHEMA, "selected_assets": {}}


def load_retrieval_trace(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return _empty_trace()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, json.JSONDecodeError):
        return _empty_trace()
    if not isinstance(raw, dict):
        return _empty_trace()
    selected = raw.get("selected_assets")
    if not isinstance(selected, dict):
        selected = {}
    return {
        "schema": str(raw.get("schema") or TRACE_SCHEMA),
        "scene_id": raw.get("scene_id"),
        "selected_assets": selected,
        "asset_index": raw.get("asset_index") or {},
        "retrieval_policy": raw.get("retrieval_policy") or {},
    }


def _valid_front_axis(value: Any) -> str | None:
    value = str(value or "").strip()
    return value if value in {"+X", "-X", "+Y", "-Y"} else None


def _orientation_front_axis(asset: dict[str, Any]) -> tuple[str, str | None]:
    explicit=_valid_front_axis(asset.get('canonical_front_axis'))
    if explicit:
        return explicit,'canonical_front_axis'
    orientation = asset.get("orientation")
    orientation = orientation if isinstance(orientation, dict) else {}
    for field in (
        "functional_front_axis",
        "screen_front_axis",
        "door_front_axis",
        "head_axis",
        "front_axis",
    ):
        axis = _valid_front_axis(orientation.get(field))
        if axis:
            return axis, field
    if asset.get('annotation_status'):
        raise ValueError('annotation placement direction is unresolved')
    return "+Y", None


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _asset_sha256(asset: dict[str, Any], canonical_path: str) -> tuple[str, str]:
    provided = str(asset.get("asset_sha256") or "").strip()
    if len(provided) == 64:
        try:
            int(provided, 16)
            return provided, "trace"
        except ValueError:
            pass
    computed = _sha256_file(Path(canonical_path)) if canonical_path else None
    if computed:
        return computed, "canonical_path"
    return str(asset.get("asset_id") or ""), "asset_id_fallback"


def normalize_retrieval_asset(source_slot_id: str, asset: dict[str, Any]) -> dict[str, Any]:
    role = str(asset.get("canonical_role") or asset.get("role") or "").strip()
    display_name = str(asset.get("display_name") or "").strip()
    raw_label = str(asset.get("raw_label") or "").strip()
    category = " ".join(
        item for item in (role, raw_label, display_name) if item
    ).strip() or role
    path = str(asset.get("canonical_path") or "").strip()
    suffix = Path(path).suffix.lower() or ".usd"
    asset_sha256, asset_sha256_source = _asset_sha256(asset, path)
    dimensions = asset.get("dimensions_m") or [0.6, 0.6, 0.8]
    dimensions = [round(float(value), 5) for value in dimensions[:3]]
    canonical_front_axis, orientation_field = _orientation_front_axis(asset)
    review_signals = [str(value) for value in asset.get("review_signals") or []]
    review_fields = [str(value) for value in asset.get("orientation_review_fields") or []]
    review_required = bool(
        review_signals
        or review_fields
        or "orientation_review_required" in review_signals
    )
    score_components = asset.get("components")
    score_components = dict(score_components) if isinstance(score_components, dict) else {}
    selected_orientation = asset.get("orientation")
    selected_orientation = dict(selected_orientation) if isinstance(selected_orientation, dict) else {}
    embedded_contract = asset.get("asset_semantic_contract_v16_17")
    embedded_contract = dict(embedded_contract) if isinstance(embedded_contract, dict) else None
    requires_pool_resolution = bool(asset.get("requires_pool_resolution")) or not bool(path)
    transform=asset.get('canonical_transform')
    if transform is None and asset.get('annotation_status'):
        raise ValueError('annotation canonical transform is unresolved')
    if transform is not None and (not isinstance(transform,list) or len(transform)!=16
        or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in transform)):
        raise ValueError('invalid canonical transform')
    return {
        "role": role,
        "asset_id": str(asset.get("asset_id") or ""),
        "asset_sha256": asset_sha256,
        "source": str(asset.get("source") or "critical_asset_coverage_v16_21"),
        "category": category,
        "display_name": display_name,
        "quality_overall": asset.get("quality_overall", 0.0),
        "canonical_path": path,
        "suffix": suffix,
        "dimensions_m": dimensions,
        "requires_pool_resolution": requires_pool_resolution,
        "canonical_transform": list(transform) if transform is not None else [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        "annotation_status": dict(asset.get('annotation_status') or {}),
        "annotation_source": asset.get('annotation_source'),
        "annotation_import_contract": asset.get('annotation_import_contract'),
        "canonical_front_axis": canonical_front_axis,
        "functional_front_axis": _valid_front_axis(selected_orientation.get("functional_front_axis")),
        "asset_semantic_contract_v16_17": embedded_contract,
        "style_tags": list(asset.get("style_tags") or []),
        "color_tags": list(asset.get("color_tags") or []),
        "room_conditioned_retrieval_v16_19": {
            "source_slot_id": source_slot_id,
            "generator_slot_id": RETRIEVAL_TO_GENERATOR_SLOT.get(source_slot_id),
            "replaced_kind": RETRIEVAL_TO_REPLACED_KIND.get(source_slot_id),
            "requires_pool_resolution": requires_pool_resolution,
            "total_score": asset.get("total_score"),
            "score_components": score_components,
            "review_required": review_required,
            "review_signals": review_signals,
            "orientation_review_fields": review_fields,
            "orientation_field_used_for_runtime_yaw": orientation_field,
            "orientation_metadata": selected_orientation,
            "asset_sha256_source": asset_sha256_source,
        },
        "critical_asset_coverage_v16_21": {
            "source_slot_id": source_slot_id,
            "generator_slot_id": RETRIEVAL_TO_GENERATOR_SLOT.get(source_slot_id),
            "replaced_kind": RETRIEVAL_TO_REPLACED_KIND.get(source_slot_id),
            "total_score": asset.get("total_score"),
            "score_components": score_components,
            "asset_sha256_source": asset_sha256_source,
        },
    }


def build_slot_override_index(trace: dict[str, Any]) -> dict[str, Any]:
    selected_assets = trace.get("selected_assets") if isinstance(trace, dict) else {}
    selected_assets = selected_assets if isinstance(selected_assets, dict) else {}
    by_source_slot: dict[str, dict[str, Any]] = {}
    by_generator_slot: dict[str, dict[str, Any] | None] = {
        slot_id: None for slot_id in GENERATOR_SLOT_KEYS
    }
    by_replaced_kind: dict[str, dict[str, Any] | None] = {
        kind: None for kind in REPLACED_KIND_KEYS
    }
    unmapped_source_slots: list[str] = []
    invalid_source_slots: list[str] = []
    invalid_source_slot_reasons: dict[str, str] = {}

    for source_slot_id, raw_asset in sorted(selected_assets.items()):
        if not isinstance(raw_asset, dict):
            invalid_source_slots.append(str(source_slot_id))
            continue
        try:
            normalized = normalize_retrieval_asset(str(source_slot_id), raw_asset)
        except ValueError as error:
            invalid_source_slots.append(str(source_slot_id))
            invalid_source_slot_reasons[str(source_slot_id)] = str(error)
            continue
        contract = normalized.get("asset_semantic_contract_v16_17")
        contract = contract if isinstance(contract, dict) else {}
        certification = str(contract.get("certification_level") or contract.get("certification") or "").lower()
        certified_contract_only = bool(normalized.get("requires_pool_resolution")) and certification in {"certified", "certified_seed"}
        if not normalized["asset_id"] or not normalized["role"] or (not normalized["canonical_path"] and not certified_contract_only):
            invalid_source_slots.append(str(source_slot_id))
            continue
        source_slot_id = str(source_slot_id)
        by_source_slot[source_slot_id] = normalized
        generator_slot = RETRIEVAL_TO_GENERATOR_SLOT.get(source_slot_id)
        replaced_kind = RETRIEVAL_TO_REPLACED_KIND.get(source_slot_id)
        if generator_slot:
            by_generator_slot[generator_slot] = normalized
        if replaced_kind:
            by_replaced_kind[replaced_kind] = normalized
        if not generator_slot and not replaced_kind:
            unmapped_source_slots.append(source_slot_id)

    mapped_count = sum(
        value is not None for value in by_generator_slot.values()
    ) + sum(
        value is not None
        for kind, value in by_replaced_kind.items()
        if kind not in {RETRIEVAL_TO_REPLACED_KIND.get(slot) for slot in RETRIEVAL_TO_GENERATOR_SLOT}
    )
    return {
        "schema": ADAPTER_SCHEMA,
        "source_schema": trace.get("schema") if isinstance(trace, dict) else TRACE_SCHEMA,
        "by_source_slot": by_source_slot,
        "by_generator_slot": by_generator_slot,
        "by_replaced_kind": by_replaced_kind,
        "selected_count": len(by_source_slot),
        "mapped_count": mapped_count,
        "unmapped_source_slots": unmapped_source_slots,
        "invalid_source_slots": invalid_source_slots,
        "invalid_source_slot_reasons": invalid_source_slot_reasons,
    }


def is_basisu_stripped_rescue_asset_v16_30c(item: dict[str, Any]) -> bool:
    path_text = " ".join(
        str(item.get(key) or "")
        for key in ("asset_id", "source", "category", "canonical_path", "runtime_path", "path")
    ).lower()
    return any(marker in path_text for marker in BASISU_STRIPPED_RESCUE_MARKERS_V16_30C)


def retrieval_asset_render_safe_v16_24(item: dict[str, Any]) -> tuple[bool, str | None]:
    suffix = str(item.get("suffix") or Path(str(item.get("canonical_path") or "")).suffix).lower()
    path_text = " ".join(
        str(item.get(key) or "")
        for key in ("asset_id", "source", "category", "canonical_path", "runtime_path", "path")
    ).lower()
    is_hssd = "hssd:" in path_text or "hssd-hab" in path_text or "source': 'hssd" in path_text
    if suffix in {".glb", ".gltf"} and is_hssd and not is_basisu_stripped_rescue_asset_v16_30c(item):
        return False, "hssd_glb_basisu_blender_import_blocked"
    return True, None


def inject_retrieval_assets(
    pools: dict[str, list[dict[str, Any]]],
    trace_or_index: dict[str, Any],
) -> dict[str, Any]:
    if "by_source_slot" in trace_or_index and "by_generator_slot" in trace_or_index:
        index = trace_or_index
    else:
        index = build_slot_override_index(trace_or_index)
    injected_by_role: dict[str, int] = {}
    injected_asset_ids: list[str] = []
    render_unsafe_assets: list[dict[str, Any]] = []
    for item in index.get("by_source_slot", {}).values():
        role = str(item.get("role") or "")
        asset_id = str(item.get("asset_id") or "")
        if not role or not asset_id:
            continue
        if item.get("requires_pool_resolution"):
            continue
        is_render_safe, render_unsafe_reason = retrieval_asset_render_safe_v16_24(item)
        if not is_render_safe:
            metadata = item.get("room_conditioned_retrieval_v16_19")
            metadata = metadata if isinstance(metadata, dict) else {}
            render_unsafe_assets.append({
                "source_slot_id": str(metadata.get("source_slot_id") or ""),
                "asset_id": asset_id,
                "role": role,
                "suffix": str(item.get("suffix") or ""),
                "reason": str(render_unsafe_reason or "render_unsafe"),
            })
            continue
        pool = pools.setdefault(role, [])
        pool[:] = [
            existing for existing in pool
            if str(existing.get("asset_id") or "") != asset_id
        ]
        pool.insert(0, dict(item))
        injected_by_role[role] = injected_by_role.get(role, 0) + 1
        injected_asset_ids.append(asset_id)
    return {
        "schema": ADAPTER_SCHEMA,
        "selected_count": int(index.get("selected_count", 0) or 0),
        "mapped_count": int(index.get("mapped_count", 0) or 0),
        "injected_count": len(injected_asset_ids),
        "injected_asset_ids": sorted(injected_asset_ids),
        "injected_by_role": dict(sorted(injected_by_role.items())),
        "render_unsafe_count": len(render_unsafe_assets),
        "render_unsafe_source_slots": sorted(
            item["source_slot_id"] for item in render_unsafe_assets if item.get("source_slot_id")
        ),
        "render_unsafe_asset_ids": sorted(
            item["asset_id"] for item in render_unsafe_assets if item.get("asset_id")
        ),
        "render_unsafe_assets": render_unsafe_assets,
        "unmapped_source_slots": list(index.get("unmapped_source_slots") or []),
        "invalid_source_slots": list(index.get("invalid_source_slots") or []),
    }


def selected_asset_for_generator_slot(
    index: dict[str, Any],
    slot_id: str,
) -> dict[str, Any] | None:
    item = (index.get("by_generator_slot") or {}).get(str(slot_id))
    if not isinstance(item, dict):
        return None
    is_render_safe, _ = retrieval_asset_render_safe_v16_24(item)
    return dict(item) if is_render_safe else None


def selected_asset_for_replaced_kind(
    index: dict[str, Any],
    replaced_kind: str,
) -> dict[str, Any] | None:
    item = (index.get("by_replaced_kind") or {}).get(str(replaced_kind))
    if not isinstance(item, dict):
        return None
    is_render_safe, _ = retrieval_asset_render_safe_v16_24(item)
    return dict(item) if is_render_safe else None
