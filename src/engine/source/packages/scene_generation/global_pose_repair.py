from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, ConfigDict


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PoseRepairUpdate(_StrictModel):
    entity_id: str
    original_translation_m: tuple[float, float, float]
    translation_m: tuple[float, float, float]
    original_rotation_wxyz: tuple[float, float, float, float]
    rotation_wxyz: tuple[float, float, float, float]
    inherited_from: str | None = None


def _finite_vector(value: Any, *, size: int, label: str) -> tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ValueError(f"{label}:expected_{size}_vector")
    result = tuple(float(item) for item in value)
    if not all(math.isfinite(item) and abs(item) < 1.0e6 for item in result):
        raise ValueError(f"{label}:non_finite")
    return result


def _canonical_front_rotation(value: Any) -> tuple[float, float, float, float] | None:
    """Convert an explicit canonical +X front cardinal directive to world yaw."""

    text = str(value or "").casefold()
    if "canonical" not in text or "front" not in text:
        return None
    directions = {
        "east": 0.0,
        "north": math.pi / 2.0,
        "west": math.pi,
        "south": -math.pi / 2.0,
    }
    matches = [direction for direction in directions if f"facing {direction}" in text]
    if len(matches) != 1:
        return None
    yaw = directions[matches[0]]
    return (math.cos(yaw / 2.0), 0.0, 0.0, math.sin(yaw / 2.0))


def apply_global_pose_repair(
    house_state: dict[str, Any],
    bindings: dict[str, str],
    proposal: dict[str, Any],
    *,
    parent_by_entity: dict[str, str | None],
    max_translation_delta_m: float = 3.0,
) -> dict[str, PoseRepairUpdate]:
    """Apply a critic's bounded pose-only patch to exact bound state records.

    Asset identity, scale, entity ownership, and robot spawn are intentionally
    outside this interface. Descendants inherit a parent translation so a frozen
    support subtree remains rigid during a global layout repair.
    """

    if not isinstance(proposal, dict):
        raise ValueError("global_pose_repair:missing_operations")
    operations = proposal.get("operations")
    if not isinstance(operations, list) and isinstance(proposal.get("transforms"), list):
        operations = proposal["transforms"]
    if isinstance(operations, list):
        normalized_operations = []
        for value in operations:
            if not isinstance(value, dict):
                normalized_operations.append(value)
                continue
            operation = dict(value)
            if not operation.get("operation") and (
                operation.get("translation_m") is not None
                or operation.get("translation") is not None
            ):
                operation["operation"] = "set_pose"
                if operation.get("translation_m") is None:
                    operation["translation_m"] = operation.get("translation")
            normalized_operations.append(operation)
        operations = normalized_operations
    else:
        operations = []
        keyed_transforms = proposal.get("transforms")
        target_transforms = proposal.get("target_transforms_world_m")
        keyed_entities = proposal.get("entities")
        candidates = (
            keyed_transforms
            if isinstance(keyed_transforms, dict)
            else target_transforms
            if isinstance(target_transforms, dict)
            else keyed_entities
            if isinstance(keyed_entities, dict)
            else proposal
        )
        for entity_id, value in candidates.items():
            if entity_id in {"coordinate_frame", "frame", "validation_note"}:
                continue
            if not isinstance(value, dict):
                continue
            translation = (
                value.get("translation")
                or value.get("translation_m")
                or value.get("translation_approx")
            )
            rotation = value.get("rotation_wxyz") or value.get(
                "rotation_wxyz_if_native_forward_is_positive_x"
            )
            orientation_directive = value.get("orientation_directive") or value.get("orientation")
            if rotation is None:
                rotation = _canonical_front_rotation(orientation_directive)
            if translation is not None and (rotation is not None or orientation_directive):
                operation = {
                    "entity_id": entity_id,
                    "operation": "set_pose",
                    "translation_m": translation,
                }
                if rotation is not None:
                    operation["rotation_wxyz"] = rotation
                operations.append(operation)
    if not operations:
        raise ValueError("global_pose_repair:missing_operations")
    frame_value = proposal.get("frame") or proposal.get("coordinate_frame")
    if frame_value is None and operations:
        frame_value = "SceneSmith world meters"
    frame = str(frame_value or "").casefold()
    if "scenesmith" not in frame or "meter" not in frame:
        raise ValueError("global_pose_repair:unsupported_frame")

    records: dict[str, dict[str, Any]] = {}
    object_to_entity = {
        object_id: entity_id
        for entity_id, object_id in bindings.items()
        if isinstance(object_id, str)
        and not object_id.startswith("external:")
        and not object_id.startswith("native-local:")
    }
    rooms = house_state.get("rooms") or {}
    room_values = rooms.values() if isinstance(rooms, dict) else []
    for room in room_values:
        if not isinstance(room, dict):
            continue
        objects = room.get("objects") or {}
        values = objects.values() if isinstance(objects, dict) else objects
        for record in values if isinstance(values, (list, tuple, type({}.values()))) else []:
            if not isinstance(record, dict):
                continue
            entity_id = object_to_entity.get(str(record.get("object_id") or ""))
            if entity_id:
                records[entity_id] = record

    explicit: dict[str, PoseRepairUpdate] = {}
    for operation in operations:
        if not isinstance(operation, dict):
            raise ValueError("global_pose_repair:invalid_operation")
        entity_id = str(operation.get("entity_id") or "")
        if entity_id not in records or entity_id in explicit:
            raise ValueError(f"global_pose_repair:invalid_entity:{entity_id}")
        kind = str(operation.get("operation") or "")
        if kind not in {"translate", "set_pose"}:
            raise ValueError(f"global_pose_repair:unsupported_operation:{kind}")
        transform = records[entity_id].get("transform") or {}
        original_translation = _finite_vector(
            transform.get("translation"), size=3, label=f"{entity_id}:translation"
        )
        original_rotation = _finite_vector(
            transform.get("rotation_wxyz", [1, 0, 0, 0]),
            size=4,
            label=f"{entity_id}:rotation",
        )
        if kind == "translate":
            delta = _finite_vector(
                operation.get("delta_translation_m"),
                size=3,
                label=f"{entity_id}:delta",
            )
            translation = tuple(original_translation[i] + delta[i] for i in range(3))
            if operation.get("resulting_translation_m") is not None:
                claimed = _finite_vector(
                    operation["resulting_translation_m"],
                    size=3,
                    label=f"{entity_id}:result",
                )
                if any(abs(claimed[i] - translation[i]) > 1.0e-4 for i in range(3)):
                    raise ValueError(f"global_pose_repair:inconsistent_result:{entity_id}")
            rotation = original_rotation
        else:
            translation = _finite_vector(
                operation.get("translation_m"),
                size=3,
                label=f"{entity_id}:translation",
            )
            rotation = (
                _finite_vector(
                    operation.get("rotation_wxyz"),
                    size=4,
                    label=f"{entity_id}:rotation",
                )
                if operation.get("rotation_wxyz") is not None
                else original_rotation
            )
        displacement = math.dist(original_translation, translation)
        if displacement > max_translation_delta_m:
            raise ValueError(f"global_pose_repair:translation_limit:{entity_id}:{displacement:.6f}")
        norm = math.sqrt(sum(value * value for value in rotation))
        if abs(norm - 1.0) > 1.0e-3:
            raise ValueError(f"global_pose_repair:non_unit_rotation:{entity_id}")
        explicit[entity_id] = PoseRepairUpdate(
            entity_id=entity_id,
            original_translation_m=original_translation,  # type: ignore[arg-type]
            translation_m=translation,  # type: ignore[arg-type]
            original_rotation_wxyz=original_rotation,  # type: ignore[arg-type]
            rotation_wxyz=rotation,  # type: ignore[arg-type]
        )

    updates = dict(explicit)
    for parent_id, parent_update in list(explicit.items()):
        delta = tuple(
            parent_update.translation_m[index] - parent_update.original_translation_m[index]
            for index in range(3)
        )
        descendants = {
            entity_id
            for entity_id in records
            if entity_id not in explicit and _has_ancestor(entity_id, parent_id, parent_by_entity)
        }
        for entity_id in sorted(descendants):
            transform = records[entity_id].get("transform") or {}
            original_translation = _finite_vector(
                transform.get("translation"), size=3, label=f"{entity_id}:translation"
            )
            original_rotation = _finite_vector(
                transform.get("rotation_wxyz", [1, 0, 0, 0]),
                size=4,
                label=f"{entity_id}:rotation",
            )
            updates[entity_id] = PoseRepairUpdate(
                entity_id=entity_id,
                original_translation_m=original_translation,  # type: ignore[arg-type]
                translation_m=tuple(
                    original_translation[index] + delta[index] for index in range(3)
                ),
                original_rotation_wxyz=original_rotation,  # type: ignore[arg-type]
                rotation_wxyz=original_rotation,  # type: ignore[arg-type]
                inherited_from=parent_id,
            )

    for entity_id, update in updates.items():
        transform = records[entity_id].setdefault("transform", {})
        transform["translation"] = list(update.translation_m)
        transform["rotation_wxyz"] = list(update.rotation_wxyz)
        metadata = records[entity_id].setdefault("metadata", {})
        if isinstance(metadata, dict):
            metadata["robothousegen_transform_source"] = "global_critic_bounded_pose_repair"
    return updates


def _has_ancestor(
    entity_id: str,
    ancestor_id: str,
    parent_by_entity: dict[str, str | None],
) -> bool:
    seen: set[str] = set()
    current = parent_by_entity.get(entity_id)
    while current is not None and current not in seen:
        if current == ancestor_id:
            return True
        seen.add(current)
        current = parent_by_entity.get(current)
    return False
