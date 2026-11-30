from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from packages.asset_registry.ingestion import SourceAccess, SourceRegistry
from packages.core.files import atomic_write_text


def _gib(value: int | None) -> float | None:
    return round(value / (1024**3), 3) if value is not None else None


def build_asset_source_report(
    registry_path: Path,
    inventory_path: Path,
) -> dict[str, Any]:
    registry = SourceRegistry.from_yaml(registry_path)
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    measured = inventory.get("sources") or {}
    rows: list[dict[str, Any]] = []
    for source in sorted(registry.sources, key=lambda item: item.ingestion_priority):
        current = measured.get(source.source_id) or {}
        current_bytes = (
            int(current["bytes"])
            if "bytes" in current
            else source.current_local_size_bytes
        )
        if source.access != SourceAccess.OPEN:
            acquisition_state = "blocked_human_authorization"
        elif not source.artifacts:
            acquisition_state = "blocked_version_pinned_artifact_manifest"
        elif not source.auto_download_allowed:
            acquisition_state = "blocked_manifest_review"
        else:
            acquisition_state = "automatable"
        known_delta = (
            max(0, source.official_size_bytes - (current_bytes or 0))
            if source.official_size_bytes is not None
            else None
        )
        rows.append(
            {
                "priority": source.ingestion_priority,
                "source_id": source.source_id,
                "display_name": source.display_name,
                "version": source.version,
                "license_id": source.license_id,
                "license_url": source.license_url,
                "access": source.access.value,
                "registration_required": source.registration_required,
                "download_method": source.download_method,
                "source_url": source.source_url,
                "current_local_path": current.get("path") or source.current_local_path,
                "current_local_bytes": current_bytes,
                "current_local_gib": _gib(current_bytes),
                "official_size_bytes": source.official_size_bytes,
                "official_size_gib": _gib(source.official_size_bytes),
                "known_remaining_bytes": known_delta,
                "known_remaining_gib": _gib(known_delta),
                "acquisition_state": acquisition_state,
                "notes": source.notes,
            }
        )
    disk = inventory["disk"]
    known_remaining = sum(
        int(item["known_remaining_bytes"] or 0) for item in rows
    )
    unknown_sizes = [
        item["source_id"] for item in rows if item["official_size_bytes"] is None
    ]
    return {
        "schema_version": "1.0",
        "captured_at": inventory["captured_at"],
        "host": inventory["host"],
        "filesystem": inventory["filesystem"],
        "disk": {
            **disk,
            "total_gib": _gib(int(disk["total_bytes"])),
            "used_gib": _gib(int(disk["used_bytes"])),
            "free_gib": _gib(int(disk["free_bytes"])),
        },
        "asset_root": inventory["asset_root"],
        "sources": rows,
        "known_remaining_bytes": known_remaining,
        "known_remaining_gib": _gib(known_remaining),
        "sources_with_unknown_official_size": unknown_sizes,
        "capacity_decision": (
            "known declared deltas fit available space; a complete-corpus capacity claim "
            "is blocked because several official sizes are unavailable"
        ),
        "deletion_performed": False,
        "automatic_download_started": False,
    }


def render_asset_source_markdown(report: dict[str, Any]) -> str:
    disk = report["disk"]
    lines = [
        "# RoboHouseGen asset source and capacity report",
        "",
        f"Snapshot: {report['captured_at']} on `{report['host']}` (`{report['filesystem']}`).",
        "",
        (
            f"Disk: {disk['total_gib']:.1f} GiB total, {disk['used_gib']:.1f} GiB used, "
            f"{disk['free_gib']:.1f} GiB free. Asset root: "
            f"{_gib(int(report['asset_root']['bytes'])):.1f} GiB."
        ),
        "",
        report["capacity_decision"],
        "",
        "| Priority | Source | Version | License | Access | Local GiB | Official GiB | State |",
        "|---:|---|---|---|---|---:|---:|---|",
    ]
    for source in report["sources"]:
        local = (
            f"{source['current_local_gib']:.3f}"
            if source["current_local_gib"] is not None
            else "unknown"
        )
        official = (
            f"{source['official_size_gib']:.3f}"
            if source["official_size_gib"] is not None
            else "unknown"
        )
        lines.append(
            f"| {source['priority']} | {source['display_name']} | {source['version']} | "
            f"[{source['license_id']}]({source['license_url']}) | {source['access']} | "
            f"{local} | {official} | {source['acquisition_state']} |"
        )
    lines.extend(
        [
            "",
            "Unknown official sizes: "
            + ", ".join(f"`{item}`" for item in report["sources_with_unknown_official_size"])
            + ".",
            "",
            "No assets were deleted. No unattended download was started from an unpinned or "
            "restricted source. Restricted sources require a local authorization record; open "
            "sources require an explicit, version-pinned artifact and checksum manifest.",
            "",
        ]
    )
    return "\n".join(lines)


def write_asset_source_report(
    registry_path: Path,
    inventory_path: Path,
    output_dir: Path,
) -> dict[str, Any]:
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite asset source report: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=False)
    report = build_asset_source_report(registry_path, inventory_path)
    atomic_write_text(
        output_dir / "asset_sources_and_capacity.json",
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    atomic_write_text(
        output_dir / "asset_sources_and_capacity.md",
        render_asset_source_markdown(report),
    )
    return report
