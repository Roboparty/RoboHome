from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.core.contracts.providers import (
    ProviderLock,
    ProviderRole,
    SceneRequirements,
    canonical_sha256,
)
from packages.scene_generation.metric_layout import MetricLayoutSpec
from packages.scene_generation.multi_room import MultiRoomMetricLayoutSpec
from packages.schemas.models import PredicateSpec, TaskSpec


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class EvaluatorSpec(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    evaluator_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]*$")
    task_id: str
    evaluator_template: str = "predicate_graph_v1"
    initial_state: list[PredicateSpec] = Field(default_factory=list)
    goal_predicates: list[PredicateSpec] = Field(min_length=1)
    safety_predicates: list[PredicateSpec] = Field(default_factory=list)
    goal_must_be_false_initially: bool = True
    witness_builder: str = Field(min_length=1)
    negative_control_tests: list[str] = Field(min_length=1)
    required_observation_streams: set[str] = Field(default_factory=set)
    parameters: dict[str, Any] = Field(default_factory=dict)


class AssetLockEntry(_StrictModel):
    asset_id: str
    asset_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source: str
    source_version: str
    source_license: str
    asset_uri: str | None = None
    descriptor_uri: str
    certification_uri: str | None = None
    role: str
    entity_ids: list[str] = Field(default_factory=list)
    capability_certifications: set[str] = Field(default_factory=set)


class RobotStart(_StrictModel):
    translation_m: tuple[float, float, float]
    yaw_deg: float
    stance_zone: str | None = None


class EntityPrimBinding(_StrictModel):
    entity_id: str
    scene_prim_path: str = Field(pattern=r"^/[^/].*")
    asset_id: str
    asset_prim_path: str | None = None
    physics_body_prim_path: str | None = Field(default=None, pattern=r"^/[^/].*")


class JointPrimBinding(_StrictModel):
    joint_id: str
    scene_prim_path: str = Field(pattern=r"^/[^/].*")
    joint_type: Literal["revolute", "prismatic"]
    lower_limit: float
    upper_limit: float
    handle_entity_id: str | None = None

    @model_validator(mode="after")
    def validate_limits(self) -> JointPrimBinding:
        if self.upper_limit <= self.lower_limit:
            raise ValueError("joint upper_limit must exceed lower_limit")
        return self


class SceneRuntimeBindings(_StrictModel):
    """Task IDs bound to exact composed USD prim paths for Isaac/evaluator use."""

    schema_version: Literal["1.0"] = "1.0"
    task_id: str
    entity_bindings: list[EntityPrimBinding] = Field(min_length=1)
    joint_bindings: list[JointPrimBinding] = Field(default_factory=list)
    world_anchor_entity_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_unique_ids(self) -> SceneRuntimeBindings:
        entity_ids = [item.entity_id for item in self.entity_bindings]
        if len(entity_ids) != len(set(entity_ids)):
            raise ValueError("runtime entity binding IDs must be unique")
        joint_ids = [item.joint_id for item in self.joint_bindings]
        if len(joint_ids) != len(set(joint_ids)):
            raise ValueError("runtime joint binding IDs must be unique")
        unknown_handles = {
            item.handle_entity_id
            for item in self.joint_bindings
            if item.handle_entity_id and item.handle_entity_id not in set(entity_ids)
        }
        if unknown_handles:
            raise ValueError(
                f"runtime joints reference unknown handle entities: {sorted(unknown_handles)}"
            )
        if len(self.world_anchor_entity_ids) != len(set(self.world_anchor_entity_ids)):
            raise ValueError("world anchor entity IDs must be unique")
        unknown_anchors = set(self.world_anchor_entity_ids) - set(entity_ids)
        if unknown_anchors:
            raise ValueError(f"world anchors reference unknown entities: {sorted(unknown_anchors)}")
        bindings = {item.entity_id: item for item in self.entity_bindings}
        missing_bodies = [
            entity_id
            for entity_id in self.world_anchor_entity_ids
            if bindings[entity_id].physics_body_prim_path is None
        ]
        if missing_bodies:
            raise ValueError(
                f"world anchor entities require physics body prim paths: {sorted(missing_bodies)}"
            )
        return self


class SceneBundle(_StrictModel):
    """The sealed output contract passed to the Isaac runtime."""

    schema_version: Literal["1.0"] = "1.0"
    bundle_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    scene_id: str
    task_spec: TaskSpec
    scene_requirements: SceneRequirements
    metric_layout_spec: MetricLayoutSpec | MultiRoomMetricLayoutSpec
    evaluator_spec: EvaluatorSpec
    provider_locks: list[ProviderLock] = Field(min_length=1)
    layer_uris: dict[str, str]
    asset_lock: list[AssetLockEntry]
    robot_start: RobotStart
    runtime_bindings_uri: str | None = None
    layered_scene_plan_uri: str | None = None
    validation_report_uris: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    content_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_and_seal(self) -> SceneBundle:
        if self.task_spec.task_id != self.scene_requirements.task_id:
            raise ValueError("SceneRequirements task_id does not match TaskSpec")
        if self.task_spec.task_id != self.evaluator_spec.task_id:
            raise ValueError("EvaluatorSpec task_id does not match TaskSpec")
        geometry = [lock for lock in self.provider_locks if lock.role == ProviderRole.GEOMETRY]
        if len(geometry) != 1 or geometry[0].provider_id != "metric_v2":
            raise ValueError("SceneBundle requires exactly one metric_v2 geometry provider")
        allowed_visual_layers = {"materials", "wallpaper", "lighting", "decor", "exterior"}
        for lock in self.provider_locks:
            if lock.provider_id == "scenesmith_visual":
                if lock.role != ProviderRole.VISUAL:
                    raise ValueError("SceneSmith may only be locked as a visual provider")
                forbidden = lock.allowed_layers - allowed_visual_layers
                if forbidden:
                    raise ValueError(
                        f"SceneSmith visual provider touches locked layers: {sorted(forbidden)}"
                    )
                if lock.locked_geometry_sha256 != geometry[0].config.get("metric_layout_sha256"):
                    raise ValueError("SceneSmith visual lock is not bound to Metric V2 geometry")
        if "root" not in self.layer_uris:
            raise ValueError("SceneBundle layer_uris requires a root layer")
        if self.runtime_bindings_uri is not None and (
            self.runtime_bindings_uri.startswith("/")
            or ".." in self.runtime_bindings_uri.replace("\\", "/").split("/")
        ):
            raise ValueError("SceneBundle runtime_bindings_uri must stay relative to the bundle")
        if self.layered_scene_plan_uri is not None and (
            self.layered_scene_plan_uri.startswith("/")
            or ".." in self.layered_scene_plan_uri.replace("\\", "/").split("/")
        ):
            raise ValueError("SceneBundle layered_scene_plan_uri must stay relative to the bundle")
        if "robot" in self.layer_uris or any(
            "robot" in uri.casefold() for uri in self.layer_uris.values()
        ):
            raise ValueError("base SceneBundle must not embed a robot layer or robot asset")
        calculated = canonical_sha256(self.model_dump(mode="python", exclude={"content_hash"}))
        if self.content_hash is not None and self.content_hash != calculated:
            raise ValueError("SceneBundle content_hash does not match bundle contents")
        object.__setattr__(self, "content_hash", calculated)
        return self
