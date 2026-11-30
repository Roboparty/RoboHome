from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class GenerationProfile(StrEnum):
    DAG_AGENTS = "dag_agents"
    EXACT_LAYOUT_FAST = "exact_layout_fast"
    AGENT_OUTLINE_FAST = "agent_outline_fast"


class ExactLayoutEligibility(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: GenerationProfile
    eligible: bool
    room_dimensions_m: tuple[float, float, float] | None = None
    floor_entity_ids: list[str] = Field(default_factory=list)
    supported_entity_ids: list[str] = Field(default_factory=list)
    skipped_agent_roles: list[str] = Field(default_factory=list)
    failures: list[str] = Field(default_factory=list)


def resolve_generation_profile(scene_config: dict[str, Any]) -> GenerationProfile:
    raw = str(scene_config.get("generation_profile") or GenerationProfile.DAG_AGENTS.value)
    try:
        return GenerationProfile(raw)
    except ValueError as error:
        raise ValueError(
            "scene_config.generation_profile must be one of: "
            + ", ".join(item.value for item in GenerationProfile)
        ) from error


def _dimensions_from_config_or_prompt(
    scene_config: dict[str, Any], natural_language: str
) -> tuple[float, float, float] | None:
    configured = scene_config.get("room_dimensions_m")
    if isinstance(configured, (list, tuple)) and len(configured) == 3:
        try:
            values = tuple(float(value) for value in configured)
        except (TypeError, ValueError):
            return None
        if all(value > 0 for value in values):
            return values  # type: ignore[return-value]
    match = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:m(?:etre)?s?)?\s*(?:by|x|×)\s*"
        r"(\d+(?:\.\d+)?)\s*(?:m(?:etre)?s?)?\s*(?:by|x|×)\s*"
        r"(\d+(?:\.\d+)?)\s*(?:m(?:etre)?s?)?",
        natural_language,
        flags=re.IGNORECASE,
    )
    if match is None:
        return None
    return tuple(float(match.group(index)) for index in (1, 2, 3))  # type: ignore[return-value]


def evaluate_exact_layout(
    task: dict[str, Any], scene_config: dict[str, Any]
) -> ExactLayoutEligibility:
    """Validate the explicit, fail-closed contract for the zero-Agent upstream path."""

    profile = resolve_generation_profile(scene_config)
    if profile is GenerationProfile.DAG_AGENTS:
        return ExactLayoutEligibility(profile=profile, eligible=False)

    failures: list[str] = []
    rooms = task.get("required_rooms") or []
    if not isinstance(rooms, list) or len(rooms) != 1:
        failures.append("exact_layout_fast_requires_exactly_one_room")
    # A declared room envelope is useful to every fast profile: exact-layout
    # consumes it as a hard authoring contract, while agent-outline forwards it
    # to the floor-plan agent and final visual preflight. Older outline requests
    # remain valid when they omit it.
    dimensions = _dimensions_from_config_or_prompt(
        scene_config, str(task.get("natural_language") or "")
    )
    if profile is GenerationProfile.EXACT_LAYOUT_FAST and dimensions is None:
        failures.append("exact_layout_fast_requires_room_dimensions_m")

    entities = task.get("entities") or []
    if not isinstance(entities, list):
        failures.append("task_entities_must_be_a_list")
        entities = []
    support_placements = scene_config.get("task_support_placements") or {}
    if not isinstance(support_placements, dict):
        failures.append("task_support_placements_must_be_an_object")
        support_placements = {}

    floor_ids: list[str] = []
    supported_ids: list[str] = []
    for entity in entities:
        if not isinstance(entity, dict) or not entity.get("entity_id"):
            failures.append("every_entity_requires_entity_id")
            continue
        entity_id = str(entity["entity_id"])
        role = str(entity.get("role") or "")
        attributes = entity.get("attributes") or {}
        if not isinstance(attributes, dict):
            failures.append(f"{entity_id}:attributes_must_be_an_object")
            continue
        mount = str(attributes.get("mount") or "").upper()
        if mount not in {"FLOOR", "SURFACE"}:
            continue
        asset_id = attributes.get("asset_id")
        dimensions_m = attributes.get("dimensions_m") or attributes.get(
            "target_dimensions_m"
        )
        if not isinstance(asset_id, str) or not asset_id.strip():
            failures.append(f"{entity_id}:asset_id_required")
        if not isinstance(dimensions_m, list) or len(dimensions_m) != 3:
            failures.append(f"{entity_id}:dimensions_m_required")
        if mount == "FLOOR":
            floor_ids.append(entity_id)
            pose = attributes.get("placement_center_m")
            if not isinstance(pose, list) or len(pose) != 2:
                failures.append(f"{entity_id}:placement_center_m_required")
            if "yaw_deg" not in attributes:
                failures.append(f"{entity_id}:yaw_deg_required")
        else:
            supported_ids.append(entity_id)
            placement = support_placements.get(entity_id)
            if not isinstance(placement, dict) or not placement.get("support_entity_id"):
                failures.append(f"{entity_id}:task_support_placement_required")
            if role == "MANIPULATED" and bool(attributes.get("kinematic_on_support")):
                failures.append(f"{entity_id}:manipulated_entity_cannot_be_kinematic")
    if not floor_ids:
        failures.append("exact_layout_fast_requires_floor_entities")

    return ExactLayoutEligibility(
        profile=profile,
        eligible=not failures,
        room_dimensions_m=dimensions,
        floor_entity_ids=sorted(floor_ids),
        supported_entity_ids=sorted(supported_ids),
        skipped_agent_roles=(
            [
                "planning",
                "floor_plan",
                "furniture",
                "wall_mounted",
                "ceiling_mounted",
            ]
            if profile is GenerationProfile.EXACT_LAYOUT_FAST
            else ["planning", "furniture", "wall_mounted", "ceiling_mounted"]
        ),
        failures=failures,
    )


def require_exact_layout(
    task: dict[str, Any], scene_config: dict[str, Any]
) -> ExactLayoutEligibility:
    result = evaluate_exact_layout(task, scene_config)
    if result.profile is not GenerationProfile.DAG_AGENTS and not result.eligible:
        raise ValueError(f"{result.profile.value}_ineligible:" + ";".join(result.failures))
    return result


def is_fast_layout_profile(profile: GenerationProfile) -> bool:
    return profile in {
        GenerationProfile.EXACT_LAYOUT_FAST,
        GenerationProfile.AGENT_OUTLINE_FAST,
    }
