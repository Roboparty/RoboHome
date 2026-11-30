from __future__ import annotations

import hashlib
import re

from packages.schemas.models import (
    DifficultyVector,
    PredicateSpec,
    SkillInvocation,
    TaskEntity,
    TaskPlan,
    TaskSpec,
)
from packages.task_agent.skills import default_skill_registry


def compile_declared_object_transfer(
    prompt: str,
    entities: list[TaskEntity],
    seed: int,
) -> TaskSpec | None:
    """Compile a fully declared, unarticulated one-object A-to-B task offline."""

    manipulated = [item for item in entities if item.role == "MANIPULATED" and item.required]
    targets = [item for item in entities if item.role == "TARGET" and item.required]
    if len(manipulated) != 1 or len(targets) != 1:
        return None
    item = manipulated[0]
    target = targets[0]
    entity_by_id = {entity.entity_id: entity for entity in entities}
    dependencies = item.attributes.get("depends_on") or []
    if not isinstance(dependencies, list):
        return None
    source_candidates = [
        entity_by_id[str(entity_id)]
        for entity_id in dependencies
        if str(entity_id) in entity_by_id
        and entity_by_id[str(entity_id)].role in {"CONTEXT", "TARGET"}
    ]
    if len(source_candidates) != 1 or source_candidates[0].entity_id == target.entity_id:
        return None
    source = source_candidates[0]
    if not all(
        "support_surface"
        in {str(value).casefold() for value in entity.attributes.get("required_affordances", [])}
        for entity in (source, target)
    ):
        return None

    dimensions = item.attributes.get("target_dimensions_m") or []
    bimanual = (
        "bowl" in item.category.casefold()
        or (isinstance(dimensions, list) and dimensions and max(float(x) for x in dimensions) >= 0.18)
    )
    grasp_skill = "bimanual_grasp" if bimanual else "grasp"
    place_skill = "bimanual_place" if bimanual else "place"
    skill_specs = [
        ("navigate", {"target": source.entity_id}),
        (grasp_skill, {"object": item.entity_id}),
        ("carry", {"object": item.entity_id, "target": target.entity_id}),
        ("navigate", {"target": target.entity_id}),
        (place_skill, {"object": item.entity_id, "target": target.entity_id}),
    ]
    registry = default_skill_registry()
    invocations: list[SkillInvocation] = []
    capabilities: set[str] = set()
    previous: str | None = None
    for index, (skill_id, parameters) in enumerate(skill_specs, start=1):
        invocation_id = f"s{index:02d}-{skill_id}"
        invocations.append(
            SkillInvocation(
                invocation_id=invocation_id,
                skill_id=skill_id,
                parameters=parameters,
                depends_on=[previous] if previous else [],
            )
        )
        capabilities.update(registry[skill_id].required_capabilities)
        previous = invocation_id

    token = hashlib.sha256(f"{seed}\0{prompt}".encode()).hexdigest()[:12]
    plan = TaskPlan(
        plan_id=f"plan-{token}",
        natural_language=prompt,
        skills=invocations,
        required_capabilities=capabilities,
        difficulty=DifficultyVector(
            body=0.75,
            manipulation=0.4,
            cognition=1.0,
            body_reason="three mobility stages",
            manipulation_reason="grasp and place",
            cognition_reason="ordered five-stage transfer",
        ),
    )
    contact_params = {
        "max_support_gap_m": 0.005,
        "max_penetration_m": 0.003,
        "stable_com_projection": True,
    }
    upright = any(
        term in item.category.casefold() for term in ("bowl", "cup", "mug", "bottle", "can")
    )
    initial = [
        PredicateSpec(
            name="supported_by",
            subject=item.entity_id,
            object=source.entity_id,
            params=contact_params,
        ),
        PredicateSpec(name="stable", subject=item.entity_id),
    ]
    goals = [
        PredicateSpec(
            name="supported_by",
            subject=item.entity_id,
            object=target.entity_id,
            params={**contact_params, "placement": "near_center"},
            hold_seconds=1.0,
        ),
        PredicateSpec(name="stable", subject=item.entity_id, hold_seconds=1.0),
        PredicateSpec(name="released", subject=item.entity_id, hold_seconds=1.0),
    ]
    if upright:
        initial.append(PredicateSpec(name="upright", subject=item.entity_id))
        goals.insert(1, PredicateSpec(name="upright", subject=item.entity_id, hold_seconds=1.0))

    room_terms = [
        (r"\bkitchen\b", "kitchen"),
        (r"\bdining\b", "dining_room"),
        (r"\bworkshop\b", "workshop"),
        (r"\boffice\b", "office"),
        (r"\bliving\b|\blounge\b", "living_room"),
    ]
    required_rooms = [room for pattern, room in room_terms if re.search(pattern, prompt.casefold())]
    return TaskSpec(
        task_id=f"task-{token}",
        natural_language=prompt,
        task_type="declared_object_transfer",
        required_rooms=list(dict.fromkeys(required_rooms)) or ["indoor_room"],
        entities=entities,
        initial_predicates=initial,
        forbidden_initial_predicates=[
            PredicateSpec(
                name="supported_by", subject=item.entity_id, object=target.entity_id
            )
        ],
        goal_predicates=goals,
        safety_predicates=[
            PredicateSpec(
                name="robot_stable",
                subject="robot",
                params={"temporal": "always"},
                hold_seconds=1.0,
            ),
            PredicateSpec(
                name="no_safety_event",
                subject="robot",
                params={"temporal": "always"},
            ),
        ],
        plan=plan,
        random_seed=seed,
        metadata={"task_compiler": "declared_object_transfer_v1", "llm_requests": 0},
    )
