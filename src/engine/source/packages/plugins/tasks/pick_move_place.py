from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from packages.asset_registry.certification_models import CertificationProfile
from packages.core.contracts import EvaluatorSpec, SceneRequirements
from packages.plugins.tasks.base import (
    EntityRoleRequirement,
    TaskPluginCompilation,
    TaskPluginSpec,
)
from packages.schemas.models import (
    DifficultyVector,
    PredicateSpec,
    SkillInvocation,
    TaskEntity,
    TaskPlan,
    TaskSpec,
    TaskStageSpec,
)


class PickMovePlaceParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(default="cross_room_pick_move_place", pattern=r"^[a-z][a-z0-9_]*$")
    source_room: str = "living_room"
    target_room: str = "study"
    object_category: str = "mug"
    source_category: str = "side_table"
    target_category: str = "desk"


class PickMovePlacePlugin:
    """Operational structured task supporting same-room and cross-room transfer."""

    spec = TaskPluginSpec(
        plugin_id="pick_move_place",
        version="2.0",
        task_type="pick_move_place",
        implementation_status="operational",
        required_robot_capabilities={"locomotion", "single_hand_grasp"},
        required_asset_certifications={
            CertificationProfile.STATIC_PHYSICS_V1,
            CertificationProfile.GRASP_V1,
        },
        entity_roles=[
            EntityRoleRequirement(
                role_id="source_surface",
                task_role="BACKGROUND",
                category="support_surface",
                required_certifications={CertificationProfile.STATIC_PHYSICS_V1},
                required_affordances={"support_surface"},
            ),
            EntityRoleRequirement(
                role_id="task_object",
                task_role="MANIPULATED",
                category="task_object",
                required_certifications={CertificationProfile.GRASP_V1},
                required_affordances={"grasp_frames"},
            ),
            EntityRoleRequirement(
                role_id="target_surface",
                task_role="TARGET",
                category="support_surface",
                required_certifications={CertificationProfile.STATIC_PHYSICS_V1},
                required_affordances={"support_surface"},
            ),
            EntityRoleRequirement(
                role_id="source_approach",
                task_role="REGION",
                category="approach_zone",
            ),
            EntityRoleRequirement(
                role_id="target_approach",
                task_role="REGION",
                category="approach_zone",
            ),
        ],
        initial_state=[
            PredicateSpec(name="on", subject="task_object", object="source_surface"),
            PredicateSpec(name="stable", subject="task_object"),
        ],
        goal_predicates=[
            PredicateSpec(name="on", subject="task_object", object="target_surface"),
            PredicateSpec(name="released", subject="task_object"),
            PredicateSpec(name="stable", subject="task_object", hold_seconds=1.0),
        ],
        safety_predicates=[
            PredicateSpec(name="no_safety_event", subject="robot"),
            PredicateSpec(name="robot_stable", subject="robot"),
        ],
        approach_zones=["source_approach", "target_approach"],
        stance_zones=["source_approach", "target_approach"],
        skill_graph=["navigate", "grasp", "navigate", "place"],
        witness_builder="pick_move_place.witness_v2",
        evaluator="predicate_graph_v1",
        negative_control_tests=["no_op", "random_policy", "skip_grasp", "wrong_room"],
    )

    def compile(self, parameters: dict[str, Any], *, seed: int) -> TaskPluginCompilation:
        declared = PickMovePlaceParameters.model_validate(parameters)
        object_on_source = PredicateSpec(
            name="on",
            subject="task_object",
            object="source_surface",
        )
        object_on_target = PredicateSpec(
            name="on",
            subject="task_object",
            object="target_surface",
        )
        released = PredicateSpec(name="released", subject="task_object")
        stable = PredicateSpec(
            name="stable",
            subject="task_object",
            hold_seconds=1.0,
        )
        safety = [
            PredicateSpec(name="no_safety_event", subject="robot"),
            PredicateSpec(name="robot_stable", subject="robot", hold_seconds=1.0),
        ]
        required_rooms = list(dict.fromkeys((declared.source_room, declared.target_room)))
        description = (
            f"在{declared.source_room}从{declared.source_category}拿起"
            f"{declared.object_category}，穿过连通房间移动到{declared.target_room}，"
            f"并将其稳定放到{declared.target_category}上。"
        )
        entities = [
            TaskEntity(
                entity_id="source_surface",
                role="BACKGROUND",
                category=declared.source_category,
                attributes={
                    "room": declared.source_room,
                    "required_certifications": ["static_physics_v1"],
                },
            ),
            TaskEntity(
                entity_id="task_object",
                role="MANIPULATED",
                category=declared.object_category,
                attributes={
                    "room": declared.source_room,
                    "required_certifications": ["grasp_v1"],
                },
            ),
            TaskEntity(
                entity_id="target_surface",
                role="TARGET",
                category=declared.target_category,
                attributes={
                    "room": declared.target_room,
                    "required_certifications": ["static_physics_v1"],
                },
            ),
            TaskEntity(
                entity_id="source_approach",
                role="REGION",
                category="approach_zone",
                attributes={"room": declared.source_room},
            ),
            TaskEntity(
                entity_id="target_approach",
                role="REGION",
                category="approach_zone",
                attributes={"room": declared.target_room},
            ),
        ]
        invocations = [
            SkillInvocation(
                invocation_id="navigate_to_source",
                skill_id="navigate",
                parameters={"region": "source_approach"},
            ),
            SkillInvocation(
                invocation_id="grasp_object",
                skill_id="grasp",
                parameters={"object": "task_object"},
                depends_on=["navigate_to_source"],
            ),
            SkillInvocation(
                invocation_id="navigate_to_target",
                skill_id="navigate",
                parameters={"region": "target_approach", "cross_room": True},
                depends_on=["grasp_object"],
            ),
            SkillInvocation(
                invocation_id="place_object",
                skill_id="place",
                parameters={"object": "task_object", "target": "target_surface"},
                depends_on=["navigate_to_target"],
            ),
        ]
        plan = TaskPlan(
            plan_id=f"plan-{declared.task_id}",
            natural_language=description,
            skills=invocations,
            required_capabilities=set(self.spec.required_robot_capabilities),
            difficulty=DifficultyVector(
                body=0.55 if len(required_rooms) > 1 else 0.35,
                manipulation=0.55,
                cognition=0.50,
                body_reason="cross-room locomotion while carrying an object",
                manipulation_reason="single-hand grasp, transport, release, and stable placement",
                cognition_reason="ordered source-to-target room and predicate sequence",
            ),
        )
        goals = [object_on_target, released, stable]
        task = TaskSpec(
            task_id=f"task-{declared.task_id}",
            natural_language=description,
            task_type=self.spec.task_type,
            required_rooms=required_rooms,
            entities=entities,
            initial_predicates=[
                object_on_source,
                PredicateSpec(name="stable", subject="task_object"),
            ],
            forbidden_initial_predicates=[object_on_target],
            goal_predicates=goals,
            safety_predicates=safety,
            stages=[
                TaskStageSpec(
                    stage_id="grasp_source",
                    name="Grasp object in source room",
                    completion_predicates=[
                        PredicateSpec(
                            name="held_by",
                            subject="task_object",
                            object="robot",
                        )
                    ],
                ),
                TaskStageSpec(
                    stage_id="place_target",
                    name="Place object in target room",
                    completion_predicates=goals,
                    depends_on=["grasp_source"],
                ),
            ],
            plan=plan,
            evaluator_template="predicate_graph_v1",
            random_seed=seed,
            parameters={
                "source_room": declared.source_room,
                "target_room": declared.target_room,
                "cross_room": len(required_rooms) > 1,
            },
            metadata={
                "task_plugin": self.spec.model_dump(mode="json"),
                "description_source": "TaskSpec structured parameters",
            },
        )
        requirements = SceneRequirements(
            task_id=task.task_id,
            required_rooms=required_rooms,
            entity_roles={entity.entity_id: entity.role for entity in entities},
            required_asset_certifications={
                profile.value for profile in self.spec.required_asset_certifications
            },
            required_robot_capabilities=set(self.spec.required_robot_capabilities),
            minimum_corridor_width_m=0.85,
            hard_constraints=[
                "connected_room_graph",
                "portal_clearance",
                "cross_room_route_clear",
                "door_sweep_clear",
                "source_and_target_reachable",
                "collision_free_carry",
            ],
            soft_preferences=["short_cross_room_route", "coherent_room_functions"],
            approach_zones=["source_approach", "target_approach"],
            stance_zones=["source_approach", "target_approach"],
        )
        evaluator = EvaluatorSpec(
            evaluator_id=f"eval.{declared.task_id}",
            task_id=task.task_id,
            evaluator_template="predicate_graph_v1",
            initial_state=task.initial_predicates,
            goal_predicates=goals,
            safety_predicates=safety,
            witness_builder=self.spec.witness_builder,
            negative_control_tests=self.spec.negative_control_tests,
            required_observation_streams={
                "object_pose",
                "contact_report",
                "robot_pose",
                "room_occupancy",
            },
            parameters={
                "source_room": declared.source_room,
                "target_room": declared.target_room,
                "require_portal_crossing": len(required_rooms) > 1,
            },
        )
        witness = {
            "schema_version": "2.0",
            "task_id": task.task_id,
            "kind": "scripted_symbolic_witness",
            "controller_required": True,
            "steps": [
                {"skill": "navigate", "target": "source_approach"},
                {"skill": "grasp", "object": "task_object"},
                {
                    "skill": "navigate",
                    "target": "target_approach",
                    "required_room_sequence": required_rooms,
                },
                {
                    "skill": "place",
                    "object": "task_object",
                    "target": "target_surface",
                },
            ],
            "required_validations": [
                "room_graph",
                "portal_sequence",
                "navigation",
                "carry_clearance",
                "ik_collision",
                "physics_stability",
                "goal_initially_false",
                "negative_controls",
            ],
        }
        return TaskPluginCompilation(
            plugin_id=self.spec.plugin_id,
            plugin_version=self.spec.version,
            task_spec=task,
            scene_requirements=requirements,
            evaluator_spec=evaluator,
            witness=witness,
        )


__all__ = [
    "PickMovePlaceParameters",
    "PickMovePlacePlugin",
]
