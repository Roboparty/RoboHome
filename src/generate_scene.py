#!/usr/bin/env python3
"""Portable VSCode entry point for compiling and preflighting a scene input."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ENGINE = Path(__file__).resolve().parent / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from scene_spec import (  # noqa: E402
    SceneSpecError,
    normalize_scene_spec,
    parse_text_scene,
    write_scene_bundle,
)


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SceneSpecError(f"cannot read JSON input {path}: {error}") from error
    if not isinstance(value, dict):
        raise SceneSpecError(f"JSON input must be an object: {path}")
    return value


def _apply_asset_map(spec: dict[str, Any], path: Path | None) -> dict[str, Any]:
    if path is None:
        return spec
    mapping = _load_json(path)
    result = copy.deepcopy(spec)
    for entity in result["entities"]:
        value = mapping.get(entity["entity_id"], mapping.get(entity["category"]))
        if value is None:
            continue
        if isinstance(value, str) and value.strip():
            entity["asset_id"] = value.strip()
            entity.pop("candidate_asset_ids", None)
        elif isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value):
            entity["candidate_asset_ids"] = list(dict.fromkeys(item.strip() for item in value))
            entity.pop("asset_id", None)
        else:
            raise SceneSpecError(f"asset map entry for {entity['entity_id']} must be a string or string list")
    return normalize_scene_spec(result)


def _merge_tasks(tasks: list[dict[str, Any]], additions: list[dict[str, Any]]) -> None:
    """Append a generated chain, retaining caller tasks and local dependencies."""
    used_ids = {row["task_id"] for row in tasks if row.get("task_id")}
    next_order = max([len(tasks)] + [row["order"] for row in tasks
                                    if type(row.get("order")) is int]) + 1
    task_id_map = {}

    def content(row):
        return {key: value for key, value in row.items() if key not in {"task_id", "order"}}

    for row in additions:
        item = copy.deepcopy(row)
        old_id = item.get("task_id")
        if "depends_on" in item:
            item["depends_on"] = [task_id_map.get(dependency, dependency) for dependency in item["depends_on"]]
        # Compare after remapping dependencies. Reattaching an identical chain
        # reuses its IDs; caller parameters/provenance remain part of equality.
        existing = next((candidate for candidate in tasks
                         if (not old_id or candidate.get("task_id")) and content(candidate) == content(item)), None)
        if existing is not None:
            if old_id:
                task_id_map[old_id] = existing["task_id"]
            continue
        item["order"] = next_order
        base_id = f"{item['kind']}_{next_order}"
        new_id = base_id
        suffix = 2
        while new_id in used_ids:
            new_id = f"{base_id}_{suffix}"
            suffix += 1
        item["task_id"] = new_id
        if old_id:
            task_id_map[old_id] = new_id
        tasks.append(item)
        used_ids.add(new_id)
        next_order += 1


def _apply_task(spec: dict[str, Any], task: str | None) -> dict[str, Any]:
    """Attach a CLI task to any source type without replacing its geometry."""
    if not task or not task.strip():
        return normalize_scene_spec(spec)
    task_text = task.strip()
    result = copy.deepcopy(spec)
    parsed = parse_text_scene(task_text, seed=result.get("seed", 0))
    entities = result.setdefault("entities", [])
    room_id = entities[0]["room_id"] if entities else result["rooms"][0]["room_id"]
    room_map = {
        row["room_id"]: next((room["room_id"] for room in result["rooms"]
                              if room["room_type"] == row["room_type"]), room_id)
        for row in parsed["rooms"]
    }
    entity_map = {}
    for row in parsed["entities"]:
        existing = next((item for item in entities if item["entity_id"] == row["entity_id"]), None)
        if existing is None:
            existing = next((item for item in entities if item["category"] == row["category"]
                             and item["room_id"] == room_map[row["room_id"]]), None)
        entity_map[row["entity_id"]] = existing["entity_id"] if existing else row["entity_id"]

    def remap(value, key=""):
        if isinstance(value, dict):
            return {name: remap(item, name) for name, item in value.items()}
        if isinstance(value, list):
            return [remap(item, key) for item in value]
        if isinstance(value, str):
            if key.endswith("_entity_id") or key == "entity_id":
                return entity_map.get(value, value)
            if key == "room_id":
                return room_map.get(value, value)
        return copy.deepcopy(value)

    def merge_missing(destination, additions):
        # Explicit caller profile/provenance and geometry take precedence over
        # parser defaults, including the unresolved execution parameters.
        for key, value in additions.items():
            if key not in destination or destination[key] is None:
                destination[key] = copy.deepcopy(value)
            elif isinstance(destination[key], dict) and isinstance(value, dict):
                merge_missing(destination[key], value)

    for row in parsed["entities"]:
        mapped = remap(row)
        existing = next((item for item in entities if item["entity_id"] == mapped["entity_id"]), None)
        if existing is None:
            entities.append(mapped)
        else:
            merge_missing(existing, mapped)
    _merge_tasks(result.setdefault("tasks", []), [remap(row) for row in parsed["tasks"]])
    merge_missing(result.setdefault("constraints", {}), remap(parsed["constraints"]))
    result["task_text"] = task_text
    result["description"] = " ".join(
        value for value in (result.get("description", "").strip(), task_text) if value
    )
    result.setdefault("source", {})["task_text"] = task_text
    return normalize_scene_spec(result)


def build_input_spec(
    *,
    description: str | None = None,
    task: str | None = None,
    scene_json: Path | None = None,
    floorplan: Path | None = None,
    floorplan_spec: Path | None = None,
    asset_map: Path | None = None,
    seed: int = 0,
) -> dict[str, Any]:
    supplied = sum(value is not None for value in (description, scene_json, floorplan))
    if supplied != 1:
        raise SceneSpecError("provide exactly one of --description, --scene-json, or --floorplan")
    if scene_json is not None:
        spec = normalize_scene_spec(_load_json(scene_json))
    elif floorplan is not None:
        if not floorplan.is_file():
            raise SceneSpecError(f"floorplan image does not exist: {floorplan}")
        if floorplan.suffix.casefold() not in {".jpg", ".jpeg", ".png"}:
            raise SceneSpecError("floorplan image must be JPG, JPEG, or PNG")
        sidecar = floorplan_spec or floorplan.with_suffix(".scene.json")
        if not sidecar.is_file():
            raise SceneSpecError(
                "floorplan image requires a companion scene JSON geometry file; "
                f"expected {sidecar}"
            )
        spec = normalize_scene_spec(_load_json(sidecar))
        digest = hashlib.sha256(floorplan.read_bytes()).hexdigest()
        spec["source"] = dict(spec.get("source") or {}, kind="floorplan_image",
                               path=str(floorplan.resolve()), sha256=digest,
                               geometry_sidecar=str(sidecar.resolve()))
    else:
        text = description.strip() if isinstance(description, str) else ""
        if task and task.strip():
            text = f"{text} {task.strip()}".strip()
        spec = parse_text_scene(text, seed=seed)
    if scene_json is not None or floorplan is not None:
        spec = _apply_task(spec, task)
    if scene_json is not None and seed != 0:
        spec["seed"] = seed
    return _apply_asset_map(spec, asset_map)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--description", help="natural-language room and furniture description")
    source.add_argument("--scene-json", type=Path, help="normalized or raw SceneSpec JSON")
    source.add_argument("--floorplan", type=Path, help="JPG/PNG floorplan with a geometry sidecar")
    parser.add_argument("--floorplan-spec", type=Path, help="SceneSpec JSON extracted from the floorplan image")
    parser.add_argument("--task", help="optional action task, for example: 把苹果放到餐桌上")
    parser.add_argument("--asset-map", type=Path, help="JSON mapping entity/category to asset ID(s)")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--output", type=Path, default=Path("results/scene"))
    parser.add_argument("--preflight", action="store_true", help="run the existing whole-house preflight")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        spec = build_input_spec(
            description=args.description,
            task=args.task,
            scene_json=args.scene_json,
            floorplan=args.floorplan,
            floorplan_spec=args.floorplan_spec,
            asset_map=args.asset_map,
            seed=args.seed,
        )
        paths = write_scene_bundle(spec, args.output)
        result = json.loads(paths["compile_result"].read_text(encoding="utf-8"))
        if args.preflight:
            try:
                from wholehouse_pipeline import run_wholehouse
            except ModuleNotFoundError as error:
                missing = error.name or "unknown module"
                raise SceneSpecError(
                    "native preflight requires the project's runtime dependencies; "
                    f"missing module: {missing}"
                ) from error

            execution = args.output / "execution"
            audit = run_wholehouse(paths["run_config"], execution, execute=False)
            result["preflight"] = audit
            paths["compile_result"].write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (SceneSpecError, OSError, ValueError, KeyError) as error:
        print(json.dumps({"status": "input_failed", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
