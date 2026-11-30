from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from packages.asset_registry.certification_models import (
    CertificationProfile,
    FrontConfidenceGrade,
)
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


class CabinetRetrieveParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(default="cabinet_retrieve_sample", pattern=r"^[a-z][a-z0-9_]*$")
    room: str = "kitchen"
    object_category: str = "mug"
    target_category: str = "table"
    cabinet_category: str = "articulated_cabinet"
    door_joint: str = "cabinet_door_joint"
    seed_description: str = ""


def _predicates(door_joint: str) -> dict[str, PredicateSpec]:
    return {
        "door_closed": PredicateSpec(
            name="closed",
            subject="cabinet_door",
            params={"joint": door_joint, "threshold": 0.1, "direction": "lte"},
        ),
        "door_open_ever": PredicateSpec(
            name="open",
            subject="cabinet_door",
            params={
                "joint": door_joint,
                "threshold": 0.8,
                "direction": "gte",
                "temporal": "ever",
            },
        ),
        "object_inside": PredicateSpec(
            name="inside", subject="contained_object", object="cabinet"
        ),
        "object_on_target": PredicateSpec(
            name="on", subject="contained_object", object="target_surface"
        ),
        "released": PredicateSpec(name="released", subject="contained_object"),
        "stable": PredicateSpec(
            name="stable", subject="contained_object", hold_seconds=1.0
        ),
    }


class CabinetOpenClosePlugin:
    """Vertical sample: open cabinet, retrieve object, place it, close cabinet."""

    spec = TaskPluginSpec(
        plugin_id="cabinet_open_close",
        version="1.0",
        task_type="cabinet_retrieve_and_close",
        implementation_status="operational",
        required_robot_capabilities={
            "locomotion",
            "single_hand_grasp",
            "articulated_interaction",
        },
        required_asset_certifications={
            CertificationProfile.STATIC_PHYSICS_V1,
            CertificationProfile.GRASP_V1,
            CertificationProfile.HINGE_DOOR_V1,
        },
        entity_roles=[
            EntityRoleRequirement(
                role_id="cabinet",
                task_role="BACKGROUND",
                category="articulated_cabinet",
                required_certifications={
                    CertificationProfile.STATIC_PHYSICS_V1,
                    CertificationProfile.HINGE_DOOR_V1,
                },
                required_affordances={"door_sweep", "operation_clearance"},
            ),
            EntityRoleRequirement(
                role_id="cabinet_door",
                task_role="CONTEXT",
                category="cabinet_door",
                required_certifications={CertificationProfile.HINGE_DOOR_V1},
                required_affordances={"revolute_joint", "joint_limits"},
            ),
            EntityRoleRequirement(
                role_id="handle",
                task_role="CONTEXT",
                category="handle",
                required_certifications={CertificationProfile.HINGE_DOOR_V1},
                required_affordances={"grasp_frame"},
            ),
            EntityRoleRequirement(
                role_id="contained_object",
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
                role_id="cabinet_approach",
                task_role="REGION",
                category="approach_zone",
            ),
            EntityRoleRequirement(
                role_id="cabinet_stance",
                task_role="REGION",
                category="stance_zone",
            ),
        ],
        initial_state=[
            PredicateSpec(name="closed", subject="cabinet_door"),
            PredicateSpec(name="inside", subject="contained_object", object="cabinet"),
        ],
        goal_predicates=[
            PredicateSpec(name="open", subject="cabinet_door"),
            PredicateSpec(name="on", subject="contained_object", object="target_surface"),
            PredicateSpec(name="closed", subject="cabinet_door"),
        ],
        safety_predicates=[
            PredicateSpec(name="no_safety_event", subject="robot"),
            PredicateSpec(name="robot_stable", subject="robot"),
        ],
        approach_zones=["cabinet_approach"],
        stance_zones=["cabinet_stance"],
        skill_graph=["navigate", "open_door", "grasp", "place", "close_door"],
        witness_builder="cabinet_open_close.witness_v1",
        evaluator="predicate_graph_v1",
        negative_control_tests=["no_op", "random_policy", "skip_open", "skip_close"],
    )

    def compile(self, parameters: dict[str, Any], *, seed: int) -> TaskPluginCompilation:
        declared = CabinetRetrieveParameters.model_validate(parameters)
        predicates = _predicates(declared.door_joint)
        description = (
            f"在{declared.room}中打开柜门，从柜内取出{declared.object_category}，"
            f"放到{declared.target_category}上，然后关闭柜门。"
        )
        entities = [
            TaskEntity(
                entity_id="cabinet",
                role="BACKGROUND",
                category=declared.cabinet_category,
                attributes={
                    "required_certifications": ["static_physics_v1", "hinge_door_v1"],
                    "functional_front_required": True,
                },
            ),
            TaskEntity(
                entity_id="cabinet_door",
                role="CONTEXT",
                category="cabinet_door",
                attributes={"parent": "cabinet", "joint": declared.door_joint},
            ),
            TaskEntity(
                entity_id="handle",
                role="CONTEXT",
                category="handle",
                attributes={"parent": "cabinet_door", "requires_grasp_frame": True},
            ),
            TaskEntity(
                entity_id="contained_object",
                role="MANIPULATED",
                category=declared.object_category,
                attributes={"required_certifications": ["grasp_v1"]},
            ),
            TaskEntity(
                entity_id="target_surface",
                role="TARGET",
                category=declared.target_category,
                attributes={"required_certifications": ["static_physics_v1"]},
            ),
            TaskEntity(entity_id="cabinet_approach", role="REGION", category="approach_zone"),
            TaskEntity(entity_id="cabinet_stance", role="REGION", category="stance_zone"),
        ]
        invocations = [
            SkillInvocation(
                invocation_id="approach_cabinet",
                skill_id="navigate",
                parameters={"region": "cabinet_approach"},
            ),
            SkillInvocation(
                invocation_id="open_cabinet",
                skill_id="open_door",
                parameters={"object": "cabinet_door", "target": "handle"},
                depends_on=["approach_cabinet"],
            ),
            SkillInvocation(
                invocation_id="retrieve_object",
                skill_id="grasp",
                parameters={"object": "contained_object"},
                depends_on=["open_cabinet"],
            ),
            SkillInvocation(
                invocation_id="place_object",
                skill_id="place",
                parameters={"object": "contained_object", "target": "target_surface"},
                depends_on=["retrieve_object"],
            ),
            SkillInvocation(
                invocation_id="close_cabinet",
                skill_id="close_door",
                parameters={"object": "cabinet_door", "target": "handle"},
                depends_on=["place_object"],
            ),
        ]
        plan = TaskPlan(
            plan_id=f"plan-{declared.task_id}",
            natural_language=description,
            skills=invocations,
            required_capabilities=set(self.spec.required_robot_capabilities),
            difficulty=DifficultyVector(
                body=0.45,
                manipulation=0.75,
                cognition=0.45,
                body_reason="navigate and maintain a cabinet-side stance",
                manipulation_reason="hinged interaction followed by grasp and placement",
                cognition_reason="ordered open-retrieve-place-close state machine",
            ),
        )
        goals = [
            predicates["door_open_ever"],
            predicates["object_on_target"],
            predicates["released"],
            predicates["stable"],
            predicates["door_closed"],
        ]
        safety = [
            PredicateSpec(name="no_safety_event", subject="robot"),
            PredicateSpec(name="robot_stable", subject="robot", hold_seconds=1.0),
            PredicateSpec(name="door_sweep_clear", subject="cabinet_door"),
            PredicateSpec(name="torque_within_limits", subject="robot"),
        ]
        task = TaskSpec(
            task_id=f"task-{declared.task_id}",
            natural_language=description,
            task_type=self.spec.task_type,
            required_rooms=[declared.room],
            entities=entities,
            initial_predicates=[predicates["door_closed"], predicates["object_inside"]],
            forbidden_initial_predicates=[
                predicates["door_open_ever"],
                predicates["object_on_target"],
            ],
            goal_predicates=goals,
            safety_predicates=safety,
            stages=[
                TaskStageSpec(
                    stage_id="open_cabinet",
                    name="Open cabinet",
                    completion_predicates=[predicates["door_open_ever"]],
                    invariants=[PredicateSpec(name="robot_stable", subject="robot")],
                ),
                TaskStageSpec(
                    stage_id="retrieve_object",
                    name="Retrieve object",
                    completion_predicates=[
                        PredicateSpec(name="held_by", subject="contained_object", object="robot")
                    ],
                    depends_on=["open_cabinet"],
                ),
                TaskStageSpec(
                    stage_id="place_object",
                    name="Place object",
                    completion_predicates=[
                        predicates["object_on_target"],
                        predicates["released"],
                    ],
                    depends_on=["retrieve_object"],
                ),
                TaskStageSpec(
                    stage_id="close_cabinet",
                    name="Close cabinet",
                    completion_predicates=[predicates["door_closed"]],
                    depends_on=["place_object"],
                ),
            ],
            plan=plan,
            random_seed=seed,
            parameters={
                "task_plugin": self.spec.plugin_id,
                "task_plugin_version": self.spec.version,
                "door_joint": declared.door_joint,
            },
            metadata={
                "task_plugin": self.spec.model_dump(mode="json"),
                "description_source": "TaskSpec structured parameters",
            },
        )
        requirements = SceneRequirements(
            task_id=task.task_id,
            required_rooms=task.required_rooms,
            entity_roles={item.entity_id: item.role for item in task.entities},
            required_asset_certifications={
                item.value for item in self.spec.required_asset_certifications
            },
            required_robot_capabilities=set(self.spec.required_robot_capabilities),
            minimum_corridor_width_m=1.0,
            hard_constraints=[
                "door_sweep_clear",
                "operation_clearance",
                "cabinet_stance_reachable",
                "object_grasp_reachable",
                "collision_free_navigation",
            ],
            soft_preferences=["cabinet_near_target_surface", "coherent_kitchen_motif"],
            approach_zones=self.spec.approach_zones,
            stance_zones=self.spec.stance_zones,
            minimum_front_confidence_by_role={
                "cabinet": FrontConfidenceGrade.VERIFIED,
                "cabinet_door": FrontConfidenceGrade.VERIFIED,
                "handle": FrontConfidenceGrade.HIGH,
            },
        )
        evaluator = EvaluatorSpec(
            evaluator_id=f"evaluator.{declared.task_id}",
            task_id=task.task_id,
            initial_state=task.initial_predicates,
            goal_predicates=task.goal_predicates,
            safety_predicates=task.safety_predicates,
            witness_builder=self.spec.witness_builder,
            negative_control_tests=self.spec.negative_control_tests,
            required_observation_streams={
                "joint_position",
                "contact_report",
                "object_pose",
                "robot_stability",
            },
            parameters={"door_joint": declared.door_joint},
        )
        witness = build_witness(task, declared.door_joint)
        return TaskPluginCompilation(
            plugin_id=self.spec.plugin_id,
            plugin_version=self.spec.version,
            task_spec=task,
            scene_requirements=requirements,
            evaluator_spec=evaluator,
            witness=witness,
        )


def build_witness(task: TaskSpec, door_joint: str) -> dict[str, Any]:
    """Deterministic oracle outline; controllers bind these symbolic steps in Isaac."""

    return {
        "schema_version": "1.0",
        "task_id": task.task_id,
        "kind": "scripted_symbolic_witness",
        "controller_required": True,
        "steps": [
            {"skill": "navigate", "target": "cabinet_approach"},
            {"skill": "open_door", "joint": door_joint, "target_fraction": 0.8},
            {"skill": "grasp", "object": "contained_object"},
            {"skill": "place", "object": "contained_object", "target": "target_surface"},
            {"skill": "close_door", "joint": door_joint, "target_fraction": 0.1},
        ],
        "required_validations": [
            "navigation",
            "stance",
            "ik_collision",
            "articulation",
            "physics_stability",
            "goal_initially_false",
            "negative_controls",
        ],
    }
