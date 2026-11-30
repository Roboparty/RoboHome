#!/usr/bin/env python3
"""Build a material precheck cache from the generic generator asset pools.

Run this with Blender Python when probing USD/GLB sources, because USD parsing
may require the Blender-bundled pxr runtime and GLB parsing requires bpy.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


SCENE_DIR = Path(__file__).resolve().parent
INTERNAL_DIR = SCENE_DIR.parent
PHYSICS_DIR = INTERNAL_DIR / "physics_isaac"
for path in (SCENE_DIR, PHYSICS_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import rhg_asset_material_precheck_v17 as precheck  # noqa: E402
os.environ.setdefault("RHG_ALLOW_HSSD_GLB_SOURCE_PROBE", "1")
import rhg_task_contract_generate_v16_1p_procedural_pure as generator  # noqa: E402
from rhg_asset_material_bridge_v17 import inspect_asset_source  # noqa: E402


DEFAULT_ROLES = [
    "bed",
    "wardrobe",
    "toilet",
    "shower",
    "sink",
    "bath_sink",
    "oven",
    "range_hood",
    "refrigerator",
    "cabinet",
    "kitchen_counter",
    "kitchen_upper_cabinet",
    "media_console",
    "bedroom_desk",
    "dining_table",
    "dining_chair",
    "sofa",
    "coffee_table",
    "television",
    "rug",
    "side_table",
    "table_lamp",
    "plant",
    "book",
    "mirror",
    "cup",
    "table_cup",
    "dining_plate",
    "small_bowl",
]


def _argv() -> list[str]:
    if "--" in sys.argv:
        return sys.argv[sys.argv.index("--") + 1 :]
    return sys.argv[1:]


def _parse_roles(raw: str | None) -> list[str]:
    if not raw:
        return list(DEFAULT_ROLES)
    if raw.strip().lower() in {"all", "*"}:
        return []
    roles = [item.strip() for item in raw.split(",") if item.strip()]
    return roles or list(DEFAULT_ROLES)


def _identity_key(record: dict[str, Any]) -> str:
    for field in ("asset_id", "canonical_path"):
        value = str(record.get(field) or "").strip()
        if value:
            return value.replace("\\", "/").casefold()
    keys = record.get("identity_keys") or []
    if keys:
        return str(keys[0])
    return ""


def _candidate_path(item: dict[str, Any]) -> Path | None:
    candidates = []
    for field in ("canonical_path", "runtime_path", "path", "asset_path", "source_path"):
        raw = str(item.get(field) or "").strip()
        if raw:
            candidates.append(Path(raw))
    return next((path for path in candidates if path.is_file()), candidates[0] if candidates else None)


def _load_existing_records(path: str | None) -> list[dict[str, Any]]:
    if not path:
        return []
    precheck_path = Path(path)
    if not precheck_path.exists():
        return []
    try:
        return list(precheck.load_material_precheck_index(precheck_path).get("records") or [])
    except Exception:
        return []


def _try_import_bpy() -> Any | None:
    try:
        import bpy  # type: ignore

        return bpy
    except Exception:
        return None


def _try_import_usd_modules() -> tuple[Any, Any, Any] | None:
    try:
        from pxr import Sdf, Usd, UsdShade  # type: ignore

        return Usd, UsdShade, Sdf
    except Exception:
        return None


def _tool_versions(blender_module: Any, usd_modules: Any) -> dict[str, Any]:
    usd = usd_modules[0] if usd_modules else None
    return {
        "blender": str(getattr(getattr(blender_module, "app", None), "version_string", "unavailable")),
        "usd": list(usd.GetVersion()) if usd and hasattr(usd, "GetVersion") else ("unknown" if usd else "unavailable"),
    }


def _source_dependencies(path: Path, usd_modules: Any) -> tuple[list[str], list[dict[str, Any]]]:
    dependencies: set[str] = set()
    diagnostics: list[dict[str, Any]] = []
    try:
        if path.suffix.lower() == ".gltf":
            payload = json.loads(path.read_text(encoding="utf-8"))
            for entry in [*payload.get("buffers", []), *payload.get("images", [])]:
                uri = str(entry.get("uri") or "")
                if uri and not urlparse(uri).scheme:
                    dependencies.add(str((path.parent / unquote(uri)).resolve()))
        elif path.suffix.lower() in {".usd", ".usda", ".usdc", ".usdz"}:
            if not usd_modules:
                diagnostics.append({"kind": "dependency_scan_unavailable", "format": "usd"})
            else:
                stage = usd_modules[0].Stage.Open(str(path))
                if stage is None:
                    raise ValueError("stage_open_failed")
                for layer in stage.GetUsedLayers():
                    raw = str(layer.realPath or layer.identifier)
                    if not raw or raw.startswith("anon:"):
                        continue
                    layer_path = Path(raw)
                    dependencies.add(str(layer_path.resolve()))
                    for sublayer in layer.subLayerPaths:
                        dependencies.add(str((layer_path.parent / sublayer).resolve()))
                try:
                    from pxr import UsdUtils  # type: ignore
                except ImportError:
                    diagnostics.append({"kind": "dependency_scan_unavailable", "format": "usd_composition_assets"})
                else:
                    layers, assets, unresolved = UsdUtils.ComputeAllDependencies(str(path))
                    dependencies.update(str(layer.realPath) for layer in layers if layer.realPath)
                    dependencies.update(str(asset) for asset in assets)
                    dependencies.update(str((path.parent / str(asset)).resolve()) for asset in unresolved)
    except Exception as exc:
        diagnostics.append({"kind": "dependency_scan_failed", "error": f"{type(exc).__name__}:{exc}"})
    dependencies.discard(str(path.resolve()))
    return sorted(dependencies), diagnostics


def _probe_item(
    pool_key: str,
    item: dict[str, Any],
    *,
    blender_module: Any | None,
    usd_modules: tuple[Any, Any, Any] | None,
) -> dict[str, Any]:
    path = _candidate_path(item)
    if path is None:
        probe = {
            "status": "source_probe_failed",
            "source_path": "",
            "materials": [],
            "diagnostics": [{"kind": "candidate_path_missing"}],
        }
    else:
        probe = inspect_asset_source(path, blender_module=blender_module, usd_modules=usd_modules)
        dependencies, diagnostics = _source_dependencies(path, usd_modules)
        probe = dict(probe)
        probe["dependencies"] = [*(probe.get("dependencies") or []), *dependencies]
        probe["diagnostics"] = [*(probe.get("diagnostics") or []), *diagnostics]
    probe["tool_versions"] = _tool_versions(blender_module, usd_modules)
    record = precheck.precheck_record_from_source_probe(
        probe,
        asset_id=str(item.get("asset_id") or ""),
        canonical_path=str(path or ""),
    )
    record["cache_identity"]["builder_code"] = precheck._file_content_identity(Path(__file__))
    record.update(
        {
            "pool_key": str(pool_key),
            "role": str(item.get("role") or generator.fallback_role_for_pool_key_v16_13b(str(pool_key))),
            "category": item.get("category"),
            "dimensions_m": item.get("dimensions_m"),
            "source": item.get("source"),
            "material_technical_valid": bool(record.get("admitted")),
            "visual_quality_gate_status": "not_evaluated_by_source_material_probe",
        }
    )
    return record


def enumerate_candidate_pools() -> dict[str, list[dict[str, Any]]]:
    pools = generator.load_asset_pools_v16_13(apply_admission=False)
    return generator.backfill_tableware_alias_pools_v16_98(pools)


def _write_checkpoint(path: str, payload: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, prefix=target.name + ".", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(payload, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def build_precheck_cache(
    *,
    roles: list[str],
    limit_per_role: int,
    merge_path: str | None,
    asset_ids: list[str] | None = None,
    checkpoint_path: str | None = None,
    checkpoint_every: int = 10,
) -> dict[str, Any]:
    pools = enumerate_candidate_pools()
    role_list = roles or sorted(pools)
    blender_module = _try_import_bpy()
    usd_modules = _try_import_usd_modules()
    tool_versions = _tool_versions(blender_module, usd_modules)
    requested_ids = set(asset_ids or [])
    explicit_selection = asset_ids is not None
    seen_ids: set[str] = set()
    merged = {_identity_key(record): record for record in _load_existing_records(merge_path) if _identity_key(record)}
    role_summary: dict[str, Any] = {}
    probe_cache: dict[str, dict[str, Any]] = {}
    fresh_count = 0
    completed_count = 0

    def payload(state: str) -> dict[str, Any]:
        all_records = list(merged.values())
        return {
            "schema": precheck.SCHEMA, "status": precheck.PRECHECK_STATUS, "status_zh": precheck.PRECHECK_STATUS_ZH,
            "build_state": state, "package_status": "not_evaluated", "source": "generator_asset_pools_source_probe_v17",
            "generator_asset_pool_source": getattr(generator, "ASSET_POOL_SOURCE", ""),
            "generator_asset_pool_load_error": getattr(generator, "ASSET_POOL_LOAD_ERROR", ""),
            "merge_path": merge_path, "roles": role_list, "limit_per_role": int(limit_per_role),
            "selected_asset_ids": sorted(requested_ids), "missing_selected_asset_ids": sorted(requested_ids - seen_ids),
            "selection_complete": not (requested_ids - seen_ids),
            "asset_record_count": len(all_records), "fresh_probe_record_count": fresh_count,
            "completed_candidate_count": completed_count, "role_summary": role_summary, "tool_versions": tool_versions,
            "failure_kind_counts": dict(sorted(Counter(str(record.get("failure_kind") or "unknown") for record in all_records).items())),
            "status_counts": dict(sorted(Counter(str(record.get("status") or "unknown") for record in all_records).items())),
            "asset_pool_filter_report": getattr(generator, "ASSET_POOL_FILTER_REPORT", {}), "assets": all_records,
        }

    try:
        if checkpoint_path:
            _write_checkpoint(checkpoint_path, payload("running"))
        for pool_key in role_list:
            items = list(pools.get(pool_key) or [])
            selected = [item for item in items if str(item.get("asset_id")) in requested_ids] if explicit_selection else items[: max(0, int(limit_per_role))]
            summary = {
                "candidate_count": len(items), "selected_count": len(selected), "probed_count": 0, "cached_count": 0,
                "uninspected_count": len(items) - len(selected), "shared_candidate_count": 0,
                "admitted_count": 0, "rejected_count": 0, "failure_kind_counts": {}, "status_counts": {}, "material_basis_counts": {},
            }
            role_summary[str(pool_key)] = summary
            for item in selected:
                item_path = _candidate_path(item)
                source_key = str(item_path.resolve()) if item_path else "missing:" + _identity_key(item)
                existing = merged.get(_identity_key(item))
                if source_key in probe_cache:
                    record = dict(probe_cache[source_key])
                    summary["shared_candidate_count"] += 1
                elif (
                    existing and item_path and existing.get("cache_identity", {}).get("source", {}).get("path") == str(item_path.resolve())
                    and existing.get("cache_identity", {}).get("builder_code") == precheck._file_content_identity(Path(__file__))
                    and precheck.material_precheck_cache_matches(existing, tool_versions=tool_versions)
                ):
                    record = dict(existing)
                    summary["cached_count"] += 1
                else:
                    record = _probe_item(pool_key, item, blender_module=blender_module, usd_modules=usd_modules)
                    summary["probed_count"] += 1
                    fresh_count += 1
                probe_cache[source_key] = dict(record)
                record.update(asset_id=str(item.get("asset_id") or ""), canonical_path=str(item_path or ""), pool_key=pool_key)
                record = precheck.normalize_precheck_record(record)
                merged[_identity_key(record)] = record
                seen_ids.add(str(item.get("asset_id") or ""))
                completed_count += 1
                summary["admitted_count" if record.get("admitted") else "rejected_count"] += 1
                for field in ("failure_kind", "status", "material_basis"):
                    counts = summary[field + "_counts"]
                    value = str(record.get(field) or "unknown")
                    counts[value] = counts.get(value, 0) + 1
                if checkpoint_path and completed_count % max(1, checkpoint_every) == 0:
                    _write_checkpoint(checkpoint_path, payload("running"))
    except BaseException:
        if checkpoint_path:
            _write_checkpoint(checkpoint_path, payload("interrupted"))
        raise
    result = payload("selection_incomplete" if requested_ids - seen_ids else "completed")
    if checkpoint_path:
        _write_checkpoint(checkpoint_path, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="Output material precheck cache JSON path.")
    parser.add_argument("--merge", default="", help="Existing precheck JSON to merge before writing fresh probe results.")
    parser.add_argument("--roles", default=",".join(DEFAULT_ROLES), help="Comma-separated pool keys to probe, or 'all'.")
    parser.add_argument("--limit-per-role", type=int, default=20)
    parser.add_argument("--asset-id", action="append", default=[], help="Probe only these IDs across the requested pools; overrides prefix limit.")
    parser.add_argument("--selected-manifest", help="Probe only real asset IDs from this scene manifest's entities.")
    parser.add_argument("--checkpoint-every", type=int, default=10)
    parser.add_argument("--dry-run", action="store_true", help="Print raw pool counts and source samples without material probes or output writes.")
    args = parser.parse_args(_argv())
    if args.dry_run:
        pools = enumerate_candidate_pools()
        roles = _parse_roles(args.roles) or sorted(pools)
        print(json.dumps({
            "status": "raw_candidates_not_admitted", "source": generator.ASSET_POOL_SOURCE,
            "load_error": generator.ASSET_POOL_LOAD_ERROR,
            "role_summary": {role: {"candidate_count": len(pools.get(role, [])), "samples": [
                {key: item.get(key) for key in ("asset_id", "display_name", "source_category_v17", "normalized_category", "tags", "canonical_path")}
                for item in pools.get(role, [])[:5]
            ]} for role in roles},
        }, indent=2, ensure_ascii=False), flush=True)
        return
    if not args.out:
        parser.error("--out is required unless --dry-run is used")
    asset_ids = list(args.asset_id) if args.asset_id or args.selected_manifest else None
    if args.selected_manifest:
        manifest = json.loads(Path(args.selected_manifest).read_text(encoding="utf-8"))
        for entity in manifest.get("entities") or []:
            asset_id = str(entity.get("asset_id") or "")
            if asset_id and not (
                entity.get("procedural_kind") or asset_id.startswith(("procedural:", "procedural_fallback:"))
                or str(entity.get("suffix")) in {".procedural", ".astra_generated"}
                or "procedural" in str(entity.get("source") or "").lower()
            ):
                asset_ids.append(asset_id)
    payload = build_precheck_cache(
        roles=_parse_roles(args.roles),
        limit_per_role=args.limit_per_role,
        merge_path=args.merge or None,
        asset_ids=asset_ids, checkpoint_path=args.out, checkpoint_every=args.checkpoint_every,
    )
    print(json.dumps({k: payload[k] for k in ("schema", "asset_record_count", "fresh_probe_record_count", "status_zh")}, indent=2, ensure_ascii=False), flush=True)
    if not payload["selection_complete"]:
        print(json.dumps({"missing_selected_asset_ids": payload["missing_selected_asset_ids"]}), file=sys.stderr, flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
