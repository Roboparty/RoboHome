"""The production asset-selection/layout/task path, stopping before rendering/export.

This entry point never invokes Blender, a collision loader, IK, or a simulator.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from packages.asset_registry.release import load_active_descriptors
from packages.scene_generation.asset_first import (
    FurnitureAssetChoice,
    compile_asset_first_layout,
    freeze_asset_selection,
)
from packages.scene_generation.pick_move_place import build_pick_move_place_task
from packages.scene_generation.robot_constraints import RobotConstraintError

_LOCK = threading.Lock()  # Existing scenario configurator uses module-level role settings.


def generate_geometry_task(
    scenario: dict,
    descriptor_index: Path,
    output: Path,
    robot_id: str | None = None,
    enabled: bool = True,
    max_attempts: int = 24,
) -> dict:
    from scripts import run_asset_first_scenario as runner
    from scripts import run_asset_first_studio as pipeline

    output.mkdir(parents=True, exist_ok=False)
    (output / "scenario.json").write_text(
        json.dumps(scenario, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    attempts = []
    crowded_fallback = None

    def save(spec, task):
        payload = {
            "output_dir": str(output.resolve()),
            "task": task.model_dump(mode="json"),
            "layout": spec.model_dump(mode="json"),
            "robot_constraints": task.robot_constraints,
            "attempts": attempts,
        }
        (output / "task.json").write_text(task.model_dump_json(indent=2), encoding="utf-8")
        (output / "metric_layout.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
        (output / "result.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (output / "attempts.json").write_text(
            json.dumps(attempts, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return payload

    with _LOCK:
        runner._configure(
            scenario,
            {
                key: set()
                for key in ("asset_ids", "asset_hashes", "geometry_signatures", "display_names")
            },
        )
        descriptors = load_active_descriptors(descriptor_index.resolve())
        buckets = {
            role: pipeline._role_candidates(descriptors, role) for role in pipeline.ROLE_CONFIG
        }
        from packages.scene_generation.robot_constraints import constrain_candidate_buckets

        buckets = constrain_candidate_buckets(
            buckets,
            {**pipeline.TASK_CONFIG, "robot_id": robot_id, "robot_constraints_enabled": enabled},
        )
        for attempt in range(max_attempts):
            try:
                selected = pipeline._select_assets(
                    descriptors,
                    attempt + pipeline.SELECTION_VARIANT_OFFSET,
                    candidate_buckets=buckets,
                    dimension_only=True,
                )
                refs = pipeline._write_selected_descriptors(
                    selected, output / f"descriptors_{attempt:02d}"
                )
                selection_path = output / f"selection_{attempt:02d}.json"
                # Consume frozen descriptor fronts; do not run mesh-based front certification.
                choices = [
                    FurnitureAssetChoice(
                        **{
                            key: value
                            for key, value in item.items()
                            if key in FurnitureAssetChoice.model_fields
                        },
                        asset_id=selected[item["entity_id"]].asset_id,
                    )
                    for item in scenario["placements"]
                ]
                freeze_asset_selection(descriptor_index.resolve(), choices, selection_path)
                room = pipeline._room_request().model_copy(
                    update={
                        "robot_id": robot_id,
                        "robot_constraints_enabled": enabled,
                        "task_object_entity_id": pipeline.TASK_CONFIG["movable_object_entity_id"],
                    }
                )
                spec = compile_asset_first_layout(selection_path, room, descriptor_refs=refs)
                task = build_pick_move_place_task(
                    spec,
                    {d.asset_id: d for d in selected.values()},
                    {
                        **pipeline.TASK_CONFIG,
                        "robot_id": robot_id,
                        "robot_constraints_enabled": enabled,
                        "resampling_count": attempt,
                    },
                )
                attempts.append({"attempt": attempt, "passed": True})
                if "small_crowded_target" in task.robot_constraints.get("hard_reasons", []):
                    crowded_fallback = (spec, task)
                    attempts[-1]["deferred_crowded_target"] = True
                    continue
                return save(spec, task)
            except ValueError as error:
                attempts.append({"attempt": attempt, "passed": False, "reason": str(error)})
                (output / "attempts.json").write_text(
                    json.dumps(attempts, ensure_ascii=False, indent=2), encoding="utf-8"
                )
        if crowded_fallback is not None:
            spec, task = crowded_fallback
            task.robot_constraints["resampling_count"] += len(attempts) - 1
            return save(spec, task)
    raise RobotConstraintError(
        "candidate_budget_exhausted",
        robot_id=robot_id or "default_all",
        resampling_count=max_attempts,
        attempts=attempts,
    )
