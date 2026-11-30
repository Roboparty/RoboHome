from __future__ import annotations

import json
import math
import random
import re
from typing import Protocol, get_args

from pydantic import BaseModel, ConfigDict, Field

from packages.config import GenerationPolicy, load_generation_policy
from packages.generative import GenerativeClient, RelaySettings
from packages.schemas.models import (
    DifficultyVector,
    PredicateSpec,
    SkillInvocation,
    TaskEntity,
    TaskPlan,
    TaskSpec,
)
from packages.task_agent.generator import TaskDesignError
from packages.task_agent.skills import default_skill_registry


class TextGenerator(Protocol):
    def generate_text(self, prompt: str) -> str: ...


class TaskSkillDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: str
    parameters: dict[str, str | int | float | bool] = Field(default_factory=dict)


class TaskSemanticConstraintDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    constraint_id: str
    relation: str
    subject: str
    object: str
    anchor: str | None = None
    minimum_distance_m: float | None = Field(default=None, ge=0)
    maximum_distance_m: float | None = Field(default=None, ge=0)


class TaskDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_type: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    required_rooms: list[str] = Field(min_length=1)
    entities: list[TaskEntity] = Field(min_length=1)
    skills: list[str | TaskSkillDraft] = Field(min_length=1)
    initial_predicates: list[PredicateSpec] = Field(default_factory=list)
    forbidden_initial_predicates: list[PredicateSpec] = Field(default_factory=list)
    goal_predicates: list[PredicateSpec] = Field(min_length=1)
    safety_predicates: list[PredicateSpec] = Field(default_factory=list)
    semantic_constraints: list[TaskSemanticConstraintDraft] = Field(default_factory=list)


class GenerativeTaskSpecAgent:
    """Generate a schema-validated benchmark task graph without scenario code."""

    def __init__(
        self,
        client: TextGenerator,
        max_attempts: int = 3,
        policy: GenerationPolicy | None = None,
    ) -> None:
        if max_attempts <= 0:
            raise ValueError("max_attempts must be positive")
        self.client = client
        self.max_attempts = max_attempts
        self.skills = default_skill_registry()
        self.policy = policy or load_generation_policy()

    @classmethod
    def from_env(cls) -> GenerativeTaskSpecAgent:
        return cls(GenerativeClient(RelaySettings.from_env()))

    def generate(self, prompt: str, seed: int = 0) -> TaskSpec:
        if not prompt.strip():
            raise TaskDesignError("task prompt cannot be empty")
        request = self._request_prompt(prompt)
        error_context = ""
        last_error: Exception | None = None
        for _ in range(self.max_attempts):
            output = self.client.generate_text(request + error_context)
            try:
                draft = TaskDraft.model_validate(self._parse_object(output))
                return self._compile(draft, prompt, seed)
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                last_error = error
                error_context = (
                    "\nThe previous JSON failed validation. Return a corrected JSON object only. "
                    f"Validation error: {error}\n"
                )
        raise TaskDesignError(f"task agent could not produce a valid task graph: {last_error}")

    def _compile(self, draft: TaskDraft, prompt: str, seed: int) -> TaskSpec:
        normalized_entities: list[TaskEntity] = []
        matching_aliases = (
            "matching_set",
            "matching_group",
            "matching_set_id",
            "matching_group_id",
        )
        for entity in draft.entities:
            attributes = dict(entity.attributes)
            matching_values = {
                str(attributes[key]).strip()
                for key in matching_aliases
                if attributes.get(key) is not None and str(attributes[key]).strip()
            }
            if len(matching_values) > 1:
                raise ValueError(
                    f"entity {entity.entity_id} has conflicting matching-set identifiers: "
                    f"{sorted(matching_values)}"
                )
            for key in matching_aliases:
                attributes.pop(key, None)
            if matching_values:
                attributes["matching_set"] = next(iter(matching_values))
            normalized_entities.append(entity.model_copy(update={"attributes": attributes}))

        prompt_distance_range = self._distance_range_from_prompt(prompt)
        normalized_constraints: list[TaskSemanticConstraintDraft] = []
        for constraint in draft.semantic_constraints:
            minimum = constraint.minimum_distance_m
            maximum = constraint.maximum_distance_m
            finite_bounds = (
                minimum is not None
                and maximum is not None
                and math.isfinite(minimum)
                and math.isfinite(maximum)
            )
            if finite_bounds and maximum < minimum:
                minimum, maximum = maximum, minimum
            elif (
                constraint.relation == "center_distance"
                and not finite_bounds
                and prompt_distance_range is not None
            ):
                minimum, maximum = prompt_distance_range
            normalized_constraints.append(
                constraint.model_copy(
                    update={
                        "minimum_distance_m": minimum,
                        "maximum_distance_m": maximum,
                    }
                )
            )
        draft = draft.model_copy(
            update={
                "entities": normalized_entities,
                "semantic_constraints": normalized_constraints,
            }
        )
        self._validate_draft(draft)
        skill_ids = [item if isinstance(item, str) else item.skill_id for item in draft.skills]
        unknown = set(skill_ids) - self.skills.keys()
        if unknown:
            raise ValueError(f"unregistered skills: {sorted(unknown)}")
        required_capabilities: set[str] = set()
        invocations: list[SkillInvocation] = []
        previous: str | None = None
        for index, item in enumerate(draft.skills, start=1):
            skill_id = item if isinstance(item, str) else item.skill_id
            parameters = {} if isinstance(item, str) else item.parameters
            required_capabilities.update(self.skills[skill_id].required_capabilities)
            invocation_id = f"s{index:02d}-{skill_id}"
            invocations.append(
                SkillInvocation(
                    invocation_id=invocation_id,
                    skill_id=skill_id,
                    parameters=parameters,
                    depends_on=[previous] if previous else [],
                )
            )
            previous = invocation_id

        rng = random.Random(seed)
        token = f"{rng.getrandbits(48):012x}"
        mobility = sum(skill in {"navigate", "carry", "step_up"} for skill in skill_ids)
        manipulation = sum(
            skill
            in {
                "grasp",
                "bimanual_grasp",
                "place",
                "bimanual_place",
                "push",
                "open_door",
                "close_door",
                "press_pedal",
            }
            for skill in skill_ids
        )
        plan = TaskPlan(
            plan_id=f"plan-{token}",
            natural_language=prompt,
            skills=invocations,
            required_capabilities=required_capabilities,
            difficulty=DifficultyVector(
                body=min(1.0, mobility * 0.25),
                manipulation=min(1.0, manipulation * 0.2),
                cognition=min(1.0, max(0.0, (len(skill_ids) - 1) / 4.0)),
                body_reason=f"{mobility} mobility stages",
                manipulation_reason=f"{manipulation} manipulation stages",
                cognition_reason=f"ordered plan with {len(skill_ids)} stages",
            ),
        )
        raw_goals, raw_safety = self._normalize_predicate_roles(
            draft.goal_predicates, draft.safety_predicates
        )
        goals = self._add_temporal_constraints(raw_goals, skill_ids)
        safety = self._add_safety_constraints(raw_safety)
        return TaskSpec(
            task_id=f"task-{token}",
            natural_language=prompt,
            task_type=draft.task_type,
            required_rooms=draft.required_rooms,
            entities=draft.entities,
            initial_predicates=draft.initial_predicates,
            forbidden_initial_predicates=draft.forbidden_initial_predicates,
            goal_predicates=goals,
            safety_predicates=safety,
            plan=plan,
            random_seed=seed,
            metadata={
                "semantic_constraints": [
                    item.model_dump(exclude_none=True) for item in draft.semantic_constraints
                ]
            },
        )

    @staticmethod
    def _distance_range_from_prompt(prompt: str) -> tuple[float, float] | None:
        match = re.search(
            r"(?P<minimum>\d+(?:\.\d+)?)\s*(?:to|[-\u2013\u2014])\s*"
            r"(?P<maximum>\d+(?:\.\d+)?)\s*(?:m|meters?)\s+apart\b",
            prompt,
            flags=re.IGNORECASE,
        )
        if match is None:
            return None
        values = (float(match.group("minimum")), float(match.group("maximum")))
        return tuple(sorted(values))  # type: ignore[return-value]

    @staticmethod
    def _add_temporal_constraints(
        goals: list[PredicateSpec], skills: list[str]
    ) -> list[PredicateSpec]:
        """Make physical pedal activation require contact at the threshold crossing."""
        if "press_pedal" not in skills:
            return goals
        constrained: list[PredicateSpec] = []
        for predicate in goals:
            params = dict(predicate.params)
            if predicate.name in {"contact", "pressed"}:
                params.setdefault("temporal", "ever")
                params.setdefault("synchronization_group", "pedal_activation")
                params.setdefault("synchronization_window_s", 0.15)
                if predicate.name == "pressed":
                    params.setdefault("unit", "degrees")
            elif predicate.name == "open":
                # A spring-return pedal bin is expected to close after the robot steps away.
                params.setdefault("temporal", "ever")
                if "joint" in params:
                    params.setdefault("unit", "degrees")
            constrained.append(predicate.model_copy(update={"params": params}))
        return constrained

    @staticmethod
    def _normalize_predicate_roles(
        goals: list[PredicateSpec], safety: list[PredicateSpec]
    ) -> tuple[list[PredicateSpec], list[PredicateSpec]]:
        safety_names = {"allowed_body_contact", "no_safety_event"}
        normalized_goals = [item for item in goals if item.name not in safety_names]
        candidates = [*safety, *(item for item in goals if item.name in safety_names)]
        normalized_safety: list[PredicateSpec] = []
        seen: set[str] = set()
        for predicate in candidates:
            key = predicate.model_dump_json(exclude={"params"}) + json.dumps(
                predicate.params, sort_keys=True
            )
            if key not in seen:
                normalized_safety.append(predicate)
                seen.add(key)
        return normalized_goals, normalized_safety

    @staticmethod
    def _add_safety_constraints(safety: list[PredicateSpec]) -> list[PredicateSpec]:
        constrained: list[PredicateSpec] = []
        for predicate in safety:
            params = dict(predicate.params)
            params.setdefault("temporal", "always")
            constrained.append(predicate.model_copy(update={"params": params}))
        return constrained

    def _validate_draft(self, draft: TaskDraft) -> None:
        allowed_rooms = set(self.policy.task_agent.canonical_rooms)
        unknown_rooms = set(draft.required_rooms) - allowed_rooms
        if unknown_rooms:
            raise ValueError(f"non-canonical required_rooms: {sorted(unknown_rooms)}")
        predicates = (
            draft.initial_predicates
            + draft.forbidden_initial_predicates
            + draft.goal_predicates
            + draft.safety_predicates
        )
        entity_ids = {entity.entity_id for entity in draft.entities}
        for constraint in draft.semantic_constraints:
            references = {constraint.subject, constraint.object}
            if constraint.anchor:
                references.add(constraint.anchor)
            unknown = references - entity_ids
            if unknown:
                raise ValueError(
                    f"semantic constraint references unknown entities: {sorted(unknown)}"
                )
            if constraint.relation == "center_distance":
                if (
                    constraint.minimum_distance_m is None
                    or constraint.maximum_distance_m is None
                    or not math.isfinite(constraint.minimum_distance_m)
                    or not math.isfinite(constraint.maximum_distance_m)
                    or constraint.maximum_distance_m < constraint.minimum_distance_m
                ):
                    raise ValueError(
                        "distance constraint requires an ordered minimum/maximum range"
                    )
            elif constraint.relation == "clearance":
                if (
                    constraint.minimum_distance_m is None
                    or not math.isfinite(constraint.minimum_distance_m)
                    or (
                        constraint.maximum_distance_m is not None
                        and (
                            not math.isfinite(constraint.maximum_distance_m)
                            or constraint.maximum_distance_m < constraint.minimum_distance_m
                        )
                    )
                ):
                    raise ValueError(
                        "clearance constraint requires a finite minimum and optional "
                        "ordered maximum"
                    )
        for item in draft.skills:
            if isinstance(item, str):
                continue
            skill = self.skills.get(item.skill_id)
            if skill is None:
                continue
            unknown_parameters = set(item.parameters) - skill.allowed_parameters
            if unknown_parameters:
                raise ValueError(
                    f"unsupported parameters for {item.skill_id}: {sorted(unknown_parameters)}"
                )
            for key in {"object", "target", "region"} & item.parameters.keys():
                value = item.parameters[key]
                if not isinstance(value, str) or value not in entity_ids:
                    raise ValueError(
                        f"skill {item.skill_id} parameter {key} must name a task entity"
                    )
        self._validate_pedal_disposal_order(draft)
        referenced_entities = {
            reference
            for predicate in predicates
            for reference in (predicate.subject, predicate.object)
            if reference and reference != "robot"
        }
        support_entities = {
            predicate.object
            for predicate in predicates
            if predicate.name in {"on", "supported_by"} and predicate.object
        }
        changed_goal_entities = {
            predicate.subject
            for predicate in draft.goal_predicates
            if predicate.name in {"on", "inside", "inside_region", "released", "open", "closed"}
        }
        architectural_markers = self.policy.task_agent.architectural_markers
        for entity in draft.entities:
            if entity.role == "ROBOT" or entity.entity_id == "robot":
                raise ValueError("robot is implicit and must not be emitted as a task entity")
            if entity.role == "REGION" and not self.policy.task_agent.allow_region_entities:
                raise ValueError(
                    "REGION entities are not emitted until the scene backend can author "
                    "their geometry"
                )
            priority = entity.attributes.get("asset_priority")
            if priority is not None and (
                not isinstance(priority, list)
                or not priority
                or any(not isinstance(source, str) or not source for source in priority)
            ):
                raise ValueError(
                    "entity attributes.asset_priority must be a non-empty string array"
                )
            mount = entity.attributes.get("mount")
            if mount is not None and mount not in {
                "FLOOR",
                "SURFACE",
                "WALL",
                "CEILING",
                "FREE",
            }:
                raise ValueError(
                    "entity attributes.mount must be FLOOR, SURFACE, WALL, CEILING, or FREE"
                )
            floor_mounted = entity.attributes.get("floor_mounted")
            if floor_mounted is not None and not isinstance(floor_mounted, bool):
                raise ValueError("entity attributes.floor_mounted must be boolean")
            if (
                entity.entity_id not in referenced_entities
                and entity.attributes.get("task_relevant") is not True
            ):
                raise ValueError(
                    f"unreferenced entity {entity.entity_id} must be omitted or marked "
                    "task_relevant=true"
                )
            if (
                entity.role == "MANIPULATED"
                and entity.entity_id in support_entities
                and entity.entity_id not in changed_goal_entities
            ):
                raise ValueError(
                    f"support-only entity {entity.entity_id} cannot have role MANIPULATED"
                )
            entity_terms = set(entity.entity_id.casefold().replace("-", "_").split("_")) | set(
                entity.category.casefold().replace("-", "_").split("_")
            )
            if (
                entity_terms & architectural_markers
                and entity.entity_id not in changed_goal_entities
            ):
                raise ValueError(
                    f"architectural scene element {entity.entity_id} must not be a task entity"
                )

        unary = {
            "released",
            "stable",
            "open",
            "closed",
            "robot_stable",
            "allowed_body_contact",
            "no_safety_event",
            "pressed",
        }
        binary = {
            "on",
            "inside",
            "near",
            "held_by",
            "supported_by",
            "inside_region",
            "contact",
            "feet_in_region",
        }
        for predicate in predicates:
            if predicate.name in unary and predicate.object is not None:
                raise ValueError(f"unary predicate {predicate.name} must have object=null")
            if predicate.name in binary and predicate.object is None:
                raise ValueError(f"binary predicate {predicate.name} requires object")
            if predicate.name == "allowed_body_contact" and predicate.subject != "robot":
                raise ValueError("allowed_body_contact must use subject robot")
        for predicate in draft.initial_predicates:
            support_relation = str(predicate.params.get("support_relation", "")).casefold()
            if support_relation in {"false", "none", "not_supported", "unsupported"}:
                raise ValueError(
                    "negative support relations belong in forbidden_initial_predicates"
                )

    @staticmethod
    def _validate_pedal_disposal_order(draft: TaskDraft) -> None:
        skill_ids = [item if isinstance(item, str) else item.skill_id for item in draft.skills]
        pedal_targets = {
            predicate.subject for predicate in draft.goal_predicates if predicate.name == "pressed"
        }
        disposal_objects = {
            predicate.subject
            for predicate in draft.goal_predicates
            if predicate.name == "inside" and predicate.object in pedal_targets
        }
        if not disposal_objects:
            return
        press_indices = [
            index for index, skill_id in enumerate(skill_ids) if skill_id == "press_pedal"
        ]
        grasp_indices = [
            index
            for index, skill_id in enumerate(skill_ids)
            if skill_id in {"grasp", "bimanual_grasp"}
        ]
        carry_indices = [index for index, skill_id in enumerate(skill_ids) if skill_id == "carry"]
        place_indices = [
            index
            for index, skill_id in enumerate(skill_ids)
            if skill_id in {"place", "bimanual_place"}
        ]
        feasible = any(
            grasp < carry < press < place
            for grasp in grasp_indices
            for carry in carry_indices
            for press in press_indices
            for place in place_indices
        )
        if not feasible:
            raise ValueError(
                "pedal-bin disposal must order grasp, carry, press_pedal, then place; "
                "opening a spring-return bin before fetching the object is infeasible"
            )

    def _request_prompt(self, user_prompt: str) -> str:
        skills = ", ".join(self.skills)
        predicates = ", ".join(get_args(PredicateSpec.model_fields["name"].annotation))
        rooms = ", ".join(self.policy.task_agent.canonical_rooms)
        policy_rules = "\n".join(f"- {rule}" for rule in self.policy.task_agent.prompt_rules)
        return f"""You are the task-design Agent in a humanoid benchmark generator.
Convert the user's complete request into one simulator-independent task graph.
Return exactly one JSON object, with no markdown and no commentary.

Required JSON keys:
task_type, required_rooms, entities, skills, initial_predicates,
forbidden_initial_predicates, goal_predicates, safety_predicates, semantic_constraints.

Entity fields: entity_id, role, category, attributes, required.
Allowed emitted roles: BACKGROUND, CONTEXT, MANIPULATED, TARGET, DISTRACTOR, REGION.
Canonical required_rooms values: {rooms}.
Allowed skill_id values: {skills}.
skills must be an execution-ordered JSON array of objects. Each object has skill_id and
parameters. Allowed parameter keys are object, target, region, hand, and effector. Values
for object, target, and region must be exact entity IDs. Repeat a skill when the action is
performed more than once; for example, emit separate navigate steps for separate destinations.
Allowed predicate names: {predicates}.
Predicate fields: name, subject, object, params, hold_seconds.
semantic_constraints is an array of measurable initial scene-layout relations. Each item has
constraint_id, relation, subject, object, optional anchor, and optional numeric
minimum_distance_m/maximum_distance_m. Use stable entity IDs. Supported relations are
center_distance, clearance, facing, and opposite_sides. Emit [] when none are requested.

Rules:
- Create a separate physical entity for every required object and every requested count.
- Use semantic snake_case IDs such as source_table, target_table, sofa, transfer_box.
- All predicate references except robot must name an entity.
- Encode the actual initial state and measurable terminal goals, not visual wishes.
- Encode every requested numeric distance and every task-relevant facing/opposite-side layout
  in semantic_constraints; do not leave these requirements only in prose or attributes.
- Put absent or negated relations in forbidden_initial_predicates. Never encode negation
  inside params, such as support_relation="not_supported", on a positive initial predicate.
- Emit physical entities needed for task support, manipulation, target evaluation, navigation
  obstacles, and every explicitly requested functional furniture/fixture that makes the named
  room domain usable and visually recognizable. A requested refrigerator, sink cabinet,
  cooktop/oven, workbench, tool cabinet, bar back, shelving unit, or similar functional fixture
  is a CONTEXT or BACKGROUND entity even when it is not manipulated. Do not omit it by hiding it
  inside another entity's prose description.
- Functional fixtures requested as one coherent set must share a stable non-empty
  attributes.semantic_motif value such as "kitchen_run" or "workshop_storage". This lets one
  subtree Agent create the cluster without one expensive session per fixture. Keep purely
  decorative accessories, architecture, materials, and lighting in the natural-language scene
  request; do not turn decorations into task entities.
- An unreferenced obstacle or essential BACKGROUND entity must set attributes.task_relevant=true.
- Put source/target support objects in the graph so scene generation can bind them.
- A support-only table, shelf, floor, or container is BACKGROUND, CONTEXT, or TARGET,
  never MANIPULATED unless the task also changes that support object's state or pose.
- Preserve source priorities such as ArtVIP or Poly Haven in entity attributes.asset_priority.
- attributes.asset_priority must be a JSON string array, for example ["ArtVIP", "Poly Haven"].
- For assets that must form one matching set, give every member the same non-empty
  attributes.matching_set value. Do not invent aliases such as matching_group or
  matching_set_id.
- Set attributes.mount="FLOOR" on every freestanding floor object such as a desk, sofa,
  display stand, cabinet, or trash bin. Set mount="SURFACE" only for objects that require
  a support predicate. Never leave a floor-mounted TARGET or CONTEXT object unmarked.
- Do not create an entity for the room itself; required_rooms already carries room membership.
- The robot is implicit. Never emit a ROBOT entity or an entity with entity_id robot.
- Do not emit REGION entities; the current scene backend does not author region geometry.
- Floors, walls, ceilings, thresholds, doorways, windows, lighting, materials, and trim
  belong to the scene request, not the task graph, unless that exact element is an
  explicitly manipulated or evaluated goal object.
- released, stable, open, closed, pressed, robot_stable, allowed_body_contact and no_safety_event
  are unary predicates and must use object: null.
- For a foot-pedal task use press_pedal and emit all three measurable facts: contact
  between robot and the pedal with params.subject_body plus temporal=ever, pressed on
  the pedal joint with temporal=ever, and open on the lid joint with temporal=ever. A
  spring-return lid does not need to remain open in the terminal state.
- Put the contact and pressed facts in synchronization_group="pedal_activation" with
  synchronization_window_s=0.15. They must overlap in the simulator trace; the task
  compiler also enforces this constraint if it is omitted.
- For pedal-bin disposal, order the physical stages as grasp object, carry object to bin,
  press_pedal while retaining it, then place/release it. Never open a spring-return bin
  before walking away to fetch the object; this ordering fails semantic validation.
- For the ArtVIP 20 L pedal bin use pressed threshold 35.0 degrees with direction gte,
  and open threshold -60.0 degrees with direction lte. Set params.unit="degrees" on both;
  thresholds must be JSON numbers.
- allowed_body_contact always uses subject robot; identify the allowed target entity,
  link, and robot body in params.
- A contact goal must identify params.subject_body="left_or_right_foot" and the exact
  pedal link in params.object_link. Entity-level contact without matching body/link
  evidence is insufficient.
- Do not add a scenario-specific implementation name; task_type is a descriptive snake_case label.
- Use only registered skills and predicates. Every physical action stage must have its own
  skill entry and entity-bound parameters; repeated skill IDs are valid.
- Include robot_stable and no_safety_event when appropriate. no_safety_event uses
  params.temporal="always" because a transient safety violation cannot be erased by a
  clean terminal frame. Safety predicates belong only in safety_predicates, never in
  goal_predicates; the compiler moves and deduplicates them defensively.
Policy rules:
{policy_rules}

User request:
{user_prompt}
"""

    @staticmethod
    def _parse_object(text: str) -> dict[str, object]:
        start = text.find("{")
        if start < 0:
            raise json.JSONDecodeError("no JSON object found", text, 0)
        value, _ = json.JSONDecoder().raw_decode(text[start:])
        if not isinstance(value, dict):
            raise TypeError("task agent output must be a JSON object")
        return value
