"""OpenUSD-only worker used by the RoboHouseGen RPArena exporter."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

_SCENE_ANCHOR = "/World/SceneSmith"


def _request(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("RPArena USD worker request must be an object")
    if set(value) != {"cleanup_layer", "entity_ids", "scene_usd"}:
        raise ValueError("RPArena USD worker request fields are incomplete")
    if not isinstance(value["entity_ids"], list) or not value["entity_ids"]:
        raise ValueError("RPArena USD worker entity_ids must be a non-empty list")
    return value


def inspect_scene(request: dict[str, Any]) -> dict[str, Any]:
    from pxr import Sdf, Usd, UsdGeom  # type: ignore[import-not-found]

    scene_usd_input = Path(str(request["scene_usd"]))
    cleanup_layer = Path(str(request["cleanup_layer"])).resolve(strict=False)
    if scene_usd_input.is_symlink():
        raise ValueError("RPArena exported scene must be a non-symlink regular file")
    scene_usd = scene_usd_input.resolve(strict=True)
    if not scene_usd.is_file():
        raise ValueError("RPArena exported scene must be a non-symlink regular file")
    if cleanup_layer.exists():
        raise FileExistsError(f"cleanup layer already exists: {cleanup_layer}")
    entity_ids = [str(value).strip() for value in request["entity_ids"]]
    if any(not value for value in entity_ids) or entity_ids != sorted(set(entity_ids)):
        raise ValueError("RPArena USD worker entity_ids must be sorted and unique")

    stage = Usd.Stage.Open(str(scene_usd))
    if stage is None:
        raise RuntimeError(f"OpenUSD could not open exported scene: {scene_usd}")
    anchor = Sdf.Path(_SCENE_ANCHOR)
    anchor_prim = stage.GetPrimAtPath(anchor)
    if not anchor_prim or not anchor_prim.IsValid():
        raise ValueError(f"exported scene lacks {_SCENE_ANCHOR}")

    bindings: dict[str, str] = {}
    mesh_counts: dict[str, int] = {}
    traversed = list(stage.Traverse())
    for entity_id in entity_ids:
        token = f"entity__{entity_id}__"
        roots: set[str] = set()
        for prim in traversed:
            if token not in str(prim.GetPath()):
                continue
            current = prim.GetPath()
            while current != Sdf.Path.absoluteRootPath and current.GetParentPath() != anchor:
                current = current.GetParentPath()
            if current.GetParentPath() == anchor:
                roots.add(str(current))
        if len(roots) != 1:
            raise ValueError(
                f"entity {entity_id!r} must bind to exactly one top-level USD root; "
                f"found {sorted(roots)}"
            )
        root = next(iter(roots))
        root_prim = stage.GetPrimAtPath(root)
        mesh_count = sum(
            1 for descendant in Usd.PrimRange(root_prim) if descendant.IsA(UsdGeom.Mesh)
        )
        if mesh_count < 1:
            raise ValueError(f"entity {entity_id!r} USD root has no mesh descendants")
        bindings[entity_id] = root
        mesh_counts[entity_id] = mesh_count
    if len(set(bindings.values())) != len(bindings):
        raise ValueError("multiple semantic entities bind to the same USD root")

    task_visual_roots = sorted(
        str(child.GetPath())
        for child in anchor_prim.GetChildren()
        if child.GetName().startswith("task_")
    )
    cleanup_layer.parent.mkdir(parents=True, exist_ok=True)
    layer = Sdf.Layer.CreateNew(str(cleanup_layer))
    if layer is None:
        raise RuntimeError(f"could not create cleanup layer: {cleanup_layer}")
    for prim_path in task_visual_roots:
        spec = Sdf.CreatePrimInLayer(layer, prim_path)
        spec.specifier = Sdf.SpecifierOver
        spec.active = False
    layer.Save()

    default_prim = stage.GetDefaultPrim()
    return {
        "schema_version": "robothousegen.rparena-usd-inspection/1.0",
        "scene_anchor": _SCENE_ANCHOR,
        "source_default_prim": str(default_prim.GetPath()) if default_prim else None,
        "entity_prim_paths": bindings,
        "entity_mesh_counts": mesh_counts,
        "task_visual_roots_disabled": task_visual_roots,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(inspect_scene(_request(args.request)), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
