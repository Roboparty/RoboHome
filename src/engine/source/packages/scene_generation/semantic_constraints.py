from __future__ import annotations

import math
import re
from typing import Any

_APART_RANGE = re.compile(
    r"(?P<minimum>\d+(?:\.\d+)?)\s*(?:to|[-~])\s*"
    r"(?P<maximum>\d+(?:\.\d+)?)\s*(?:meters?|metres?|m)\s+apart\b",
    re.IGNORECASE,
)


def compile_task_semantic_constraints(
    task: dict[str, Any],
    configured: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Compile scene-layout requirements without another model call.

    Explicit YAML/JSON constraints remain authoritative.  Task-Agent structured
    constraints and conservative attribute/predicate fallbacks fill gaps for a
    newly generated case.  The fallback intentionally recognizes only relations
    that name stable task entities and numeric ``A to B meters apart`` ranges.
    """

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    seen_relations: set[tuple[str, str, str, str]] = set()

    def add(value: Any) -> None:
        if not isinstance(value, dict):
            return
        relation = str(value.get("relation") or "")
        subject = str(value.get("subject") or "")
        object_id = str(value.get("object") or "")
        if not relation or not subject or not object_id:
            return
        normalized = dict(value)
        if relation == "opposite_sides":
            normalized.setdefault("enforce", True)
        normalized.setdefault("constraint_id", f"{relation}:{subject}:{object_id}")
        key = str(normalized["constraint_id"])
        signature = (relation, subject, object_id, str(normalized.get("anchor") or ""))
        if key not in seen and signature not in seen_relations:
            result.append(normalized)
            seen.add(key)
            seen_relations.add(signature)

    for constraint in configured or []:
        add(constraint)
    metadata = task.get("metadata") or {}
    if isinstance(metadata, dict):
        for constraint in metadata.get("semantic_constraints") or []:
            add(constraint)

    entities = {
        str(item.get("entity_id")): item
        for item in task.get("entities") or []
        if isinstance(item, dict) and item.get("entity_id")
    }
    for entity_id, entity in entities.items():
        attributes = entity.get("attributes") or {}
        target = str(attributes.get("oriented_toward") or "")
        if target in entities:
            add(
                {
                    "constraint_id": f"facing:{entity_id}:{target}",
                    "relation": "facing",
                    "subject": entity_id,
                    "object": target,
                }
            )

    opposite_groups: dict[str, list[str]] = {}
    for entity_id, entity in entities.items():
        attributes = entity.get("attributes") or {}
        placement = str(attributes.get("placement") or "").casefold()
        target = str(attributes.get("oriented_toward") or "")
        if "opposite" in placement and target in entities:
            opposite_groups.setdefault(target, []).append(entity_id)
    for anchor, members in sorted(opposite_groups.items()):
        for left, right in zip(sorted(members)[::2], sorted(members)[1::2], strict=False):
            add(
                {
                    "constraint_id": f"opposite_sides:{left}:{right}:{anchor}",
                    "relation": "opposite_sides",
                    "subject": left,
                    "object": right,
                    "anchor": anchor,
                }
            )

    # For simple A-to-B transfers, the source and target supports are already
    # unambiguous in the initial and goal predicate graphs.
    initial_supports = {
        str(item.get("subject")): str(item.get("object"))
        for item in task.get("initial_predicates") or []
        if isinstance(item, dict)
        and item.get("name") in {"on", "supported_by"}
        and item.get("subject")
        and item.get("object")
    }
    goal_supports = {
        str(item.get("subject")): str(item.get("object"))
        for item in task.get("goal_predicates") or []
        if isinstance(item, dict)
        and item.get("name") in {"on", "supported_by"}
        and item.get("subject")
        and item.get("object")
    }
    transfer_pairs = sorted(
        {
            (initial_supports[item], goal_supports[item])
            for item in set(initial_supports) & set(goal_supports)
            if initial_supports[item] != goal_supports[item]
            and initial_supports[item] in entities
            and goal_supports[item] in entities
        }
    )
    range_match = _APART_RANGE.search(str(task.get("natural_language") or ""))
    if len(transfer_pairs) == 1 and range_match:
        source, target = transfer_pairs[0]
        add(
            {
                "constraint_id": f"transfer_support_distance:{source}:{target}",
                "relation": "center_distance",
                "subject": source,
                "object": target,
                "minimum_distance_m": float(range_match.group("minimum")),
                "maximum_distance_m": float(range_match.group("maximum")),
            }
        )
    return result


def calibrate_facing_axes(
    constraints: list[dict[str, Any]],
    geometry_evidence: dict[str, Any],
) -> list[dict[str, Any]]:
    """Bind an explicit cardinal local front axis after a critic pose proposal.

    Retrieved libraries do not share one furniture-front convention. The proposed
    rotation and target direction provide a deterministic calibration signal; the
    subsequent global visual critic remains the authority on whether that axis
    corresponds to the visible front of the asset.
    """

    entities = geometry_evidence.get("entities") or {}
    result: list[dict[str, Any]] = []
    for constraint in constraints:
        updated = dict(constraint)
        if constraint.get("relation") != "facing":
            result.append(updated)
            continue
        subject = entities.get(str(constraint.get("subject") or ""))
        object_record = entities.get(str(constraint.get("object") or ""))
        if not isinstance(subject, dict) or not isinstance(object_record, dict):
            result.append(updated)
            continue
        subject_transform = subject.get("transform") or {}
        object_transform = object_record.get("transform") or {}
        subject_position = subject_transform.get("translation")
        object_position = object_transform.get("translation")
        rotation = subject_transform.get("rotation_wxyz")
        if not (
            isinstance(subject_position, (list, tuple))
            and isinstance(object_position, (list, tuple))
            and len(subject_position) >= 2
            and len(object_position) >= 2
            and isinstance(rotation, (list, tuple))
            and len(rotation) == 4
        ):
            result.append(updated)
            continue
        w, x, y, z = (float(value) for value in rotation)
        yaw = math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))
        target = (
            float(object_position[0]) - float(subject_position[0]),
            float(object_position[1]) - float(subject_position[1]),
        )
        target_norm = math.hypot(*target)
        if target_norm <= 1.0e-9:
            result.append(updated)
            continue
        axes = {
            "+x": (math.cos(yaw), math.sin(yaw)),
            "+y": (-math.sin(yaw), math.cos(yaw)),
            "-x": (-math.cos(yaw), -math.sin(yaw)),
            "-y": (math.sin(yaw), -math.cos(yaw)),
        }
        updated["forward_axis_local"] = max(
            axes,
            key=lambda name: (
                axes[name][0] * target[0] + axes[name][1] * target[1],
                name,
            ),
        )
        result.append(updated)
    return result
