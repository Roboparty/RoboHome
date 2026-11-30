from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping


DEFAULT_LIBRARY_ROOT = Path.home() / ".cache/robohomegen/assets"
LIBRARY_SCHEMA = "rhg.asset_library.v1"


def asset_library_root(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("RHG_LIBRARY_ROOT", "").strip() or DEFAULT_LIBRARY_ROOT).expanduser().absolute()


def asset_library_environment(env: Mapping[str, str]) -> dict[str, str]:
    result = dict(env)
    root = asset_library_root(env)
    index = root / "registry/asset_index.sqlite3"
    custom_index = bool(result.get("RHG_ASSET_INDEX", "").strip())
    defaults = {
        "RHG_LIBRARY_ROOT": root,
        "RHG_ASSET_INDEX": index,
        "RHG_VISUAL_ASSET_ROOT": root,
        "RHG_MATERIAL_LIBRARY_ROOT": root / "materials",
        "RHG_HDRI_ROOT": root / "hdri",
        "RHG_LIBRARY_MANIFEST": root / "registry/manifest.json",
        "RHG_LIBRARY_ASSET_CATALOG": root / "registry/assets.jsonl",
        "RHG_LIBRARY_FILE_CATALOG": root / "registry/supplemental_files.jsonl",
    }
    if not custom_index or Path(result["RHG_ASSET_INDEX"]).absolute() == index:
        defaults["RHG_ASSET_ROOT"] = root / "models/robohousegen"
    for name, value in defaults.items():
        if not result.get(name, "").strip():
            result[name] = str(value)
    return result


def load_library_manifest(root: Path) -> dict[str, Any] | None:
    root = root.absolute()
    path = root / "registry/manifest.json"
    if not path.is_file():
        if root == asset_library_root() or (root / "registry/supplemental_files.jsonl").exists():
            raise FileNotFoundError(f"Asset library manifest unavailable: {path}; check the NAS mount and RHG_LIBRARY_ROOT")
        return None
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("schema") != LIBRARY_SCHEMA:
        raise ValueError(f"Unsupported asset library manifest: {path}")
    return manifest


def _catalog_records(root: Path, manifest: dict[str, Any], name: str) -> list[dict[str, Any]]:
    path = root / "registry" / name
    payload = path.read_bytes()
    expected = (manifest.get("registry_sha256") or {}).get(name)
    if not expected or hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError(f"Asset library catalog checksum mismatch: {path}")
    records = [json.loads(line) for line in payload.splitlines() if line.strip()]
    count_key = "asset_count" if name == "assets.jsonl" else "supplemental_file_count"
    if len(records) != manifest.get(count_key) or any(not isinstance(row, dict) for row in records):
        raise ValueError(f"Invalid asset library catalog records: {path}")
    return records


def _local_catalog_path(root: Path, manifest: dict[str, Any], value: str) -> Path:
    declared_root = Path(manifest["library_root"])
    path = Path(value)
    if not declared_root.is_absolute() or not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Invalid asset library catalog path: {value}")
    try:
        relative = path.relative_to(declared_root)
    except ValueError as exc:
        raise ValueError(f"Asset library catalog path outside library: {value}") from exc
    return root / relative


def indexed_visual_files(root: Path, section: str) -> list[Path] | None:
    root = root.absolute()
    manifest = load_library_manifest(root)
    if manifest is None:
        return None
    paths = {
        _local_catalog_path(root, manifest, row["library_path"])
        for row in _catalog_records(root, manifest, "supplemental_files.jsonl")
    }
    return sorted(path for path in paths if path.relative_to(root).parts[0] == section)


def indexed_material_folder(root: Path, material_id: str) -> Path | None:
    paths = indexed_visual_files(root, "materials")
    if paths is None:
        return None
    candidates = {
        parent for path in paths for parent in path.parents
        if parent.is_relative_to(root / "materials") and parent.name.casefold() == material_id.casefold()
    }
    if not candidates:
        manifest = load_library_manifest(root)
        assert manifest is not None
        for row in _catalog_records(root, manifest, "assets.jsonl"):
            value = row.get("canonical_library_locator") or row.get("library_locator")
            if not isinstance(value, str) or "://" in value:
                continue
            path = _local_catalog_path(root, manifest, value)
            candidates.update(
                parent for parent in path.parents
                if parent.is_relative_to(root / "materials") and parent.name.casefold() == material_id.casefold()
            )
    existing = [path for path in candidates if path.is_dir()]
    return min(existing, key=lambda path: (len(path.parts), str(path))) if existing else None


def indexed_material_files(root: Path, folder: Path) -> list[Path] | None:
    paths = indexed_visual_files(root, "materials")
    if paths is None:
        return None
    selected = [path for path in paths if path.is_relative_to(folder)]
    if selected:
        return selected
    # Original material records identify a whole material asset, not each texture.
    if indexed_material_folder(root, folder.name) == folder:
        return sorted(folder.rglob("*"))
    return []


def asset_library_provenance(root: Path) -> dict[str, Any] | None:
    manifest = load_library_manifest(root)
    if manifest is None:
        return None
    return {
        "schema": manifest["schema"],
        "root": str(root),
        "manifest_path": str(root / "registry/manifest.json"),
        "fingerprint": manifest.get("fingerprint"),
        "asset_count": manifest.get("asset_count"),
        "supplemental_file_count": manifest.get("supplemental_file_count"),
        "registry_sha256": manifest.get("registry_sha256"),
        "catalog_presence_is_acceptance": False,
    }
