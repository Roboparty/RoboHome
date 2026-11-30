"""Generic generation-time material precheck for real asset admission.

This module is intentionally Blender/USD independent.  The generation step can
consume reports from earlier probes and reject assets whose source materials are
known unrecoverable before those assets are imported into a scene blend.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


SCHEMA = "robohavengen.asset_material_precheck.v17"
CACHE_SCHEMA = "robohavengen.asset_material_precheck_cache.v17"
PRECHECK_CACHE_VERSION = "material_admission_v17_1"
PRECHECK_STATUS = "material_precheck_completed"
PRECHECK_STATUS_ZH = "材质预检已完成，Scene Package/strict USD/Isaac 尚未验证"

PASS_STATUSES = {
    "pass",
    "passed",
    "ok",
    "admit",
    "admitted",
    "material_recoverable",
    "source_material_recoverable",
    "strict_usd_ready",
    "parsed",
    "pass_textured_material",
    "pass_constant_material",
    "explicit_admit",
}

SOURCE_MISSING_STATUSES = {
    "source_asset_has_no_recoverable_material_channels",
    "source_mesh_has_no_recoverable_material",
    "source_material_missing_basecolor",
    "source_material_missing_texture",
    "source_texture_missing",
    "no_recoverable_material",
    "missing_recoverable_material",
    "placeholder_or_empty_material",
}

COVERAGE_FAILURE_STATUSES = {
    "source_mesh_material_coverage_incomplete",
}

BRIDGE_FAILURE_STATUSES = {
    "bridge_probe_failed",
    "source_probe_failed",
    "source_asset_open_failed",
    "source_asset_parse_failed",
    "source_mesh_match_failed",
    "mesh_lineage_match_failed",
    "material_bridge_failed",
    "unsupported_source_format",
    "unsupported_without_usd",
    "unsupported_without_blender",
    "source_probe_failed",
    "source_read_failed",
}

GATE_MISJUDGE_STATUSES = {
    "gate_rule_misclassified",
    "gate_false_positive",
    "manual_gate_override_admit",
    "gate_misjudge",
}

POLICY_REJECT_STATUSES = {
    "blocked",
    "failed",
    "reject",
    "rejected",
    "black_material_gate_failed",
    "dark_preview_gate_failed",
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _norm_key(value: Any) -> str:
    text = _text(value)
    if not text:
        return ""
    return text.replace("\\", "/").casefold()


def asset_identity_keys(item: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    for field in (
        "asset_id",
        "canonical_path",
        "runtime_path",
        "path",
        "source_path",
        "resolved_path",
        "asset_path",
    ):
        value = item.get(field)
        key = _norm_key(value)
        if key and key not in keys:
            keys.append(key)
    return keys


def classify_material_precheck_status(status: Any, admitted: Any | None = None) -> tuple[bool, str, str]:
    status_text = _text(status).casefold()
    if status_text in COVERAGE_FAILURE_STATUSES:
        return False, "source_material_coverage_incomplete", status_text
    if status_text in SOURCE_MISSING_STATUSES:
        return False, "source_asset_missing_material", status_text
    if status_text in BRIDGE_FAILURE_STATUSES:
        return False, "material_bridge_failed", status_text
    if status_text in POLICY_REJECT_STATUSES:
        return False, "policy_gate_rejected", status_text
    if any(token in status_text for token in ("no_recoverable_material", "missing_texture", "missing_basecolor")):
        return False, "source_asset_missing_material", status_text
    if any(token in status_text for token in ("bridge", "probe_failed", "mesh_match_failed", "parse_failed")):
        return False, "material_bridge_failed", status_text
    if admitted is False:
        return False, "policy_gate_rejected", status_text or "explicit_reject"
    if status_text in PASS_STATUSES:
        return True, "none", status_text
    if status_text in GATE_MISJUDGE_STATUSES:
        return True, "gate_rule_misclassified", status_text
    if not status_text:
        if admitted is True:
            return True, "none", "explicit_admit"
        return False, "not_prechecked", "unspecified"
    return False, "material_gate_rejected", status_text


def _file_content_identity(path: Path) -> dict[str, Any]:
    identity: dict[str, Any] = {"path": str(path.resolve()), "sha256": None}
    try:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        identity["sha256"] = digest.hexdigest()
    except OSError as exc:
        identity["read_error"] = type(exc).__name__
    return identity


def _probe_code_identity() -> dict[str, Any]:
    path = Path(__file__).resolve().parent.parent / "physics_isaac" / "rhg_asset_material_bridge_v17.py"
    return _file_content_identity(path)


def _cache_identity_from_probe(probe: dict[str, Any], source_path: str) -> dict[str, Any]:
    source = Path(source_path)
    dependencies: set[Path] = set()
    raw_dependencies = list(probe.get("dependencies") or [])
    for material in probe.get("materials") or []:
        if isinstance(material, dict):
            raw_dependencies.extend(material.get("textures") or [])
    for dependency in raw_dependencies:
        if isinstance(dependency, dict):
            raw_path = dependency.get("path") or dependency.get("resolved_path")
        else:
            raw_path = dependency
        if not raw_path:
            continue
        path = Path(str(raw_path))
        dependencies.add((path if path.is_absolute() else source.parent / path).resolve())
    return {
        "schema": CACHE_SCHEMA,
        "precheck_version": PRECHECK_CACHE_VERSION,
        "precheck_code": _file_content_identity(Path(__file__)),
        "probe_code": _probe_code_identity(),
        "source": _file_content_identity(source),
        "dependencies": [_file_content_identity(path) for path in sorted(dependencies)],
        "tool_versions": dict(probe.get("tool_versions") or {}),
    }


def material_precheck_cache_matches(
    record: dict[str, Any], *, tool_versions: dict[str, Any] | None = None,
) -> bool:
    identity = record.get("cache_identity")
    if not isinstance(identity, dict) or identity.get("schema") != CACHE_SCHEMA:
        return False
    if identity.get("precheck_version") != PRECHECK_CACHE_VERSION:
        return False
    if identity.get("precheck_code") != _file_content_identity(Path(__file__)) or identity.get("probe_code") != _probe_code_identity():
        return False
    if tool_versions is not None and identity.get("tool_versions") != tool_versions:
        return False
    if "builder_code" in identity and identity["builder_code"] != _file_content_identity(Path(__file__).with_name("rhg_build_material_precheck_from_generator_pools_v17.py")):
        return False
    files = [identity.get("source"), *(identity.get("dependencies") or [])]
    return all(
        isinstance(item, dict) and bool(item.get("path")) and bool(item.get("sha256"))
        and item == _file_content_identity(Path(item["path"]))
        for item in files
    )


def normalize_precheck_record(record: dict[str, Any]) -> dict[str, Any]:
    status = record.get("status") or record.get("source_texture_status") or record.get("reason")
    admitted, failure_kind, normalized_status = classify_material_precheck_status(status, record.get("admitted"))
    if record.get("schema") == SCHEMA and not admitted and record.get("failure_kind") not in (None, "", "none", "gate_rule_misclassified"):
        failure_kind = record["failure_kind"]
    normalized = dict(record)
    normalized.update(
        {
            "schema": SCHEMA,
            "admitted": admitted,
            "failure_kind": failure_kind,
            "status": normalized_status,
            "identity_keys": asset_identity_keys(record),
        }
    )
    return normalized


def _has_real_texture(material: dict[str, Any]) -> bool:
    textures = material.get("textures") or []
    if not isinstance(textures, list):
        return False
    for texture in textures:
        if not isinstance(texture, dict):
            continue
        # A raw USD/GLTF reference is not evidence that a texture was resolved.
        # Source probes must provide the resolved path before this can pass.
        if not _text(texture.get("path")):
            continue
        channels = texture.get("channels") or []
        if isinstance(channels, str):
            channels = [channels]
        channel_text = " ".join(str(channel) for channel in channels).casefold()
        if not channel_text or any(token in channel_text for token in ("basecolor", "diffuse", "albedo", "roughness", "normal", "metallic")):
            return True
    return False


def _material_is_recoverable(material: dict[str, Any]) -> bool:
    return _has_real_texture(material) or _valid_constant_base_color(material)


def _material_keys(material: dict[str, Any]) -> set[str]:
    return {
        _norm_key(material.get("name")),
        _norm_key(material.get("material_name")),
        _norm_key(material.get("material_path")),
    } - {""}


def _is_renderable_mesh(mesh: dict[str, Any]) -> bool:
    purpose = _text(mesh.get("purpose") or mesh.get("render_purpose")).casefold()
    return purpose not in {"guide", "proxy", "collision"}


def _mesh_material_coverage(
    mesh_records: list[dict[str, Any]],
    materials: list[dict[str, Any]],
) -> dict[str, Any]:
    material_by_key: dict[str, dict[str, Any]] = {}
    for material in materials:
        for key in _material_keys(material):
            material_by_key[key] = material

    renderable_meshes = [mesh for mesh in mesh_records if isinstance(mesh, dict) and _is_renderable_mesh(mesh)]
    uncovered: list[dict[str, Any]] = []
    covered_count = 0
    for mesh in renderable_meshes:
        slots = [slot for slot in (mesh.get("material_slots") or []) if isinstance(slot, dict)]
        resolved_materials = []
        missing_slots = []
        for slot in slots:
            key = _norm_key(slot.get("material_name") or slot.get("material_path"))
            material = material_by_key.get(key)
            if material is None:
                missing_slots.append(
                    {
                        "slot_index": slot.get("slot_index"),
                        "material_name": slot.get("material_name"),
                        "material_path": slot.get("material_path"),
                        "subset_path": slot.get("subset_path"),
                    }
                )
            else:
                resolved_materials.append(material)
        if slots and not missing_slots and all(_material_is_recoverable(material) for material in resolved_materials):
            covered_count += 1
            continue
        uncovered.append(
            {
                "mesh_name": mesh.get("mesh_name") or mesh.get("object_name"),
                "purpose": mesh.get("purpose") or mesh.get("render_purpose") or "default",
                "reason": "missing_material_binding" if not slots or missing_slots else "unrecoverable_material",
                "missing_slots": missing_slots,
            }
        )
    return {
        "renderable_mesh_count": len(renderable_meshes),
        "covered_mesh_count": covered_count,
        "uncovered_mesh_count": len(uncovered),
        "uncovered_meshes": uncovered[:50],
    }


def _has_unresolved_texture_reference(materials: list[dict[str, Any]]) -> bool:
    for material in materials:
        for texture in material.get("textures") or []:
            if not isinstance(texture, dict):
                continue
            if _text(texture.get("raw_asset_path")) and not _text(texture.get("path")):
                return True
    return False


def _valid_constant_base_color(material: dict[str, Any]) -> bool:
    name = _text(material.get("name")).casefold()
    if "worldgrid" in name or "placeholder" in name or name in {"default", "material"}:
        return False
    raw = material.get("base_color")
    if not isinstance(raw, list) or len(raw) < 3:
        return False
    try:
        rgb = [float(value) for value in raw[:3]]
    except (TypeError, ValueError):
        return False
    if any(value < 0.0 or value > 1.0 for value in rgb):
        return False
    return sum(rgb) / 3.0 >= 0.04


def precheck_record_from_source_probe(
    probe: dict[str, Any],
    *,
    asset_id: str | None = None,
    canonical_path: str | None = None,
) -> dict[str, Any]:
    status = _text(probe.get("status")).casefold()
    source_path = canonical_path or _text(probe.get("source_path"))
    base = {
        "asset_id": asset_id,
        "canonical_path": source_path,
        "source_probe_status": status,
        "source_probe_diagnostics": probe.get("diagnostics") or [],
        "cache_identity": _cache_identity_from_probe(probe, source_path),
    }
    if status != "parsed":
        base.update(
            {
                "status": status or "source_probe_failed",
                "admitted": False,
                "failure_kind": "material_bridge_failed",
                "material_basis": "source_read_failed",
            }
        )
        return normalize_precheck_record(base)
    materials = [material for material in (probe.get("materials") or []) if isinstance(material, dict)]
    if not materials:
        base.update(
            {
                "status": "source_asset_has_no_recoverable_material_channels",
                "admitted": False,
                "failure_kind": "source_asset_missing_material",
                "material_basis": "no_materials",
            }
        )
        return normalize_precheck_record(base)
    mesh_records = [mesh for mesh in (probe.get("mesh_records") or []) if isinstance(mesh, dict)]
    coverage = _mesh_material_coverage(mesh_records, materials) if mesh_records else None
    if _has_unresolved_texture_reference(materials):
        base.update(
            {
                "status": "source_material_missing_texture",
                "admitted": False,
                "failure_kind": "source_asset_missing_material",
                "material_basis": "unresolved_texture_reference",
            }
        )
        if coverage is not None:
            base["coverage"] = coverage
        return normalize_precheck_record(base)
    if coverage and coverage["renderable_mesh_count"] > 0 and coverage["uncovered_mesh_count"] > 0:
        base.update(
            {
                "status": "source_mesh_material_coverage_incomplete",
                "admitted": False,
                "failure_kind": "source_material_coverage_incomplete",
                "material_basis": "partial_material_coverage",
                "coverage": coverage,
            }
        )
        return normalize_precheck_record(base)
    if coverage is not None:
        base["coverage"] = coverage
    if any(_has_real_texture(material) for material in materials):
        base.update(
            {
                "status": "pass_textured_material",
                "admitted": True,
                "failure_kind": "none",
                "material_basis": "real_texture",
            }
        )
        return normalize_precheck_record(base)
    if any(_valid_constant_base_color(material) for material in materials):
        base.update(
            {
                "status": "pass_constant_material",
                "admitted": True,
                "failure_kind": "none",
                "material_basis": "constant_preview_surface",
            }
        )
        return normalize_precheck_record(base)
    base.update(
        {
            "status": (
                "source_material_missing_texture"
                if any(material.get("textures") for material in materials)
                else "placeholder_or_empty_material"
            ),
            "admitted": False,
            "failure_kind": "source_asset_missing_material",
            "material_basis": "placeholder_or_empty_material",
        }
    )
    return normalize_precheck_record(base)


def _iter_records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("assets", "records", "items", "asset_records"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            return [item for item in value.values() if isinstance(item, dict)]
    if all(isinstance(value, dict) for value in payload.values()):
        return [item for item in payload.values() if isinstance(item, dict)]
    return []


def load_material_precheck_index(path: str | Path | None) -> dict[str, Any]:
    if not path:
        return {
            "schema": SCHEMA,
            "enabled": False,
            "path": None,
            "by_key": {},
            "records": [],
            "diagnostics": [{"status": "no_precheck_path"}],
        }
    precheck_path = Path(path)
    try:
        content = precheck_path.read_bytes()
        payload = json.loads(content)
    except (OSError, ValueError, UnicodeError) as exc:
        return {
            "schema": SCHEMA, "enabled": True, "path": str(precheck_path),
            "by_key": {}, "records": [],
            "diagnostics": [{"status": "precheck_read_failed", "error": repr(exc)}],
        }
    records = [normalize_precheck_record(record) for record in _iter_records(payload)]
    by_key: dict[str, dict[str, Any]] = {}
    duplicates: list[str] = []
    for record in records:
        for key in record.get("identity_keys") or []:
            if key in by_key and by_key[key] != record:
                duplicates.append(key)
                if not by_key[key]["admitted"]:
                    continue
            by_key[key] = record
    return {
        "schema": SCHEMA,
        "enabled": True,
        "path": str(precheck_path),
        "by_key": by_key,
        "records": records,
        "content_sha256": hashlib.sha256(content).hexdigest(),
        "diagnostics": [{"status": "duplicate_identity_key", "key": key} for key in sorted(set(duplicates))],
    }


def material_precheck_decision_for_asset(
    item: dict[str, Any],
    index: dict[str, Any] | None,
    *,
    require_known: bool = True,
) -> dict[str, Any]:
    if not index or not index.get("enabled"):
        return {
            "admitted": False,
            "failure_kind": "not_prechecked",
            "status": "precheck_not_configured",
            "matched_key": None,
            "record": None,
        }
    by_key = index.get("by_key") or {}
    decisions = []
    for key in asset_identity_keys(item):
        record = by_key.get(key)
        if record:
            record = normalize_precheck_record(record)
            decision = {
                "admitted": record["admitted"],
                "failure_kind": record["failure_kind"],
                "status": record["status"],
                "matched_key": key,
                "record": record,
            }
            if decision["admitted"]:
                source_path = item.get("canonical_path") or item.get("source_path")
                recorded_path = record.get("canonical_path") or record.get("source_path")
                path_changed = bool(source_path and recorded_path and Path(source_path).resolve() != Path(recorded_path).resolve())
                cache_stale = "cache_identity" in record and not material_precheck_cache_matches(record, tool_versions=item.get("material_probe_tool_versions"))
                if path_changed or cache_stale:
                    decision.update(admitted=False, failure_kind="not_prechecked", status="stale_precheck_cache")
            decisions.append(decision)
    if decisions:
        return next((decision for decision in decisions if not decision["admitted"]), decisions[0])
    return {
        "admitted": False,
        "failure_kind": "not_prechecked",
        "status": "not_prechecked",
        "matched_key": None,
        "record": None,
    }


def filter_asset_pools_by_material_precheck(
    pools: dict[str, list[dict[str, Any]]],
    precheck_path: str | Path | None,
    *,
    require_known: bool = True,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    index = load_material_precheck_index(precheck_path)
    filtered: dict[str, list[dict[str, Any]]] = {}
    removed_by_pool_key: dict[str, int] = {}
    removed_by_failure_kind: Counter[str] = Counter()
    removed_by_status: Counter[str] = Counter()
    removed_examples: dict[str, list[dict[str, Any]]] = defaultdict(list)
    not_prechecked_by_pool_key: Counter[str] = Counter()
    for pool_key, items in pools.items():
        kept: list[dict[str, Any]] = []
        for item in items:
            decision = material_precheck_decision_for_asset(item, index, require_known=require_known)
            if decision["admitted"]:
                kept.append(item)
                if decision["status"] == "not_prechecked":
                    not_prechecked_by_pool_key[str(pool_key)] += 1
                continue
            removed_by_pool_key[str(pool_key)] = removed_by_pool_key.get(str(pool_key), 0) + 1
            removed_by_failure_kind[str(decision["failure_kind"])] += 1
            removed_by_status[str(decision["status"])] += 1
            if len(removed_examples[str(pool_key)]) < 5:
                removed_examples[str(pool_key)].append(
                    {
                        "asset_id": item.get("asset_id"),
                        "canonical_path": item.get("canonical_path") or item.get("runtime_path") or item.get("path"),
                        "failure_kind": decision["failure_kind"],
                        "status": decision["status"],
                        "matched_key": decision["matched_key"],
                    }
                )
        filtered[pool_key] = kept
    return filtered, {
        "schema": "robohavengen.asset_material_pool_filter.v17",
        "enabled": bool(index.get("enabled")),
        "precheck_path": index.get("path"),
        "status": PRECHECK_STATUS,
        "status_zh": PRECHECK_STATUS_ZH,
        "package_status": "not_evaluated",
        "removed_count": sum(removed_by_pool_key.values()),
        "removed_by_pool_key": dict(sorted(removed_by_pool_key.items())),
        "removed_by_failure_kind": dict(sorted(removed_by_failure_kind.items())),
        "removed_by_status": dict(sorted(removed_by_status.items())),
        "removed_examples": dict(sorted(removed_examples.items())),
        "not_prechecked_by_pool_key": dict(sorted(not_prechecked_by_pool_key.items())),
        "require_known": bool(require_known),
        "index_diagnostics": index.get("diagnostics") or [],
    }


def _records_from_author_report(payload: dict[str, Any]) -> list[dict[str, Any]]:
    mapping_entities = {}
    mapping_path = payload.get("asset_mapping_registry")
    if mapping_path:
        path = Path(str(mapping_path))
        if path.exists():
            try:
                mapping_payload = json.loads(path.read_text(encoding="utf-8"))
                mapping_entities = mapping_payload.get("entities") or {}
            except (OSError, json.JSONDecodeError):
                mapping_entities = {}
    records: list[dict[str, Any]] = []
    entity_failures = payload.get("entity_material_failure_summary") or {}
    for entity_id, failures in entity_failures.items():
        if not isinstance(failures, dict) or not failures:
            continue
        mapping = mapping_entities.get(entity_id) or {}
        ordered_statuses = [
            *SOURCE_MISSING_STATUSES,
            *BRIDGE_FAILURE_STATUSES,
            "unmapped_mesh_fallback_blocked_by_policy",
            "solid_fallback_blocked_by_policy",
        ]
        status = next((value for value in ordered_statuses if value in failures), None)
        if not status:
            status = max(failures.items(), key=lambda item: int(item[1] or 0))[0]
        records.append(
            {
                "entity_id": entity_id,
                "asset_id": mapping.get("asset_id"),
                "canonical_path": mapping.get("source_path"),
                "role": mapping.get("role"),
                "room_id": mapping.get("room_id"),
                "status": status,
                "failure_counts": failures,
                "source_report": "usd_author_report",
            }
        )
    for report in payload.get("source_asset_reports") or []:
        if not isinstance(report, dict):
            continue
        status = report.get("status")
        if status and str(status).casefold() not in PASS_STATUSES:
            records.append(
                {
                    "canonical_path": report.get("asset_path") or report.get("source_path"),
                    "status": status,
                    "source_report": "source_asset_report",
                    "diagnostics": report,
                }
            )
    return records


def _collect_author_reports(payload: Any) -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        if "entity_material_failure_summary" in payload:
            reports.append(payload)
        for key in ("usd_authoring", "strict_usd_report", "source_texture_report"):
            value = payload.get(key)
            if isinstance(value, dict):
                reports.extend(_collect_author_reports(value))
            elif isinstance(value, str) and Path(value).exists():
                try:
                    reports.extend(_collect_author_reports(json.loads(Path(value).read_text(encoding="utf-8"))))
                except (OSError, json.JSONDecodeError):
                    pass
        for key in ("scenes", "usd_author_reports", "reports", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                for item in value:
                    reports.extend(_collect_author_reports(item))
    elif isinstance(payload, list):
        for item in payload:
            reports.extend(_collect_author_reports(item))
    return reports


def build_index_from_reports(paths: list[Path]) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    for path in paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            diagnostics.append({"path": str(path), "status": "read_failed", "error": repr(exc)})
            continue
        for report in _collect_author_reports(payload):
            records.extend(_records_from_author_report(report))
    normalized_records = [normalize_precheck_record(record) for record in records if asset_identity_keys(record)]
    return {
        "schema": SCHEMA,
        "status": PRECHECK_STATUS,
        "status_zh": PRECHECK_STATUS_ZH,
        "assets": normalized_records,
        "summary": {
            "input_report_count": len(paths),
            "asset_record_count": len(normalized_records),
            "failure_kind_counts": dict(Counter(record["failure_kind"] for record in normalized_records)),
        },
        "diagnostics": diagnostics,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-report", action="append", default=[], help="USD author or regression report JSON")
    parser.add_argument("--out", required=True, help="Output material precheck JSON")
    args = parser.parse_args(argv)
    output = build_index_from_reports([Path(value) for value in args.from_report])
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
