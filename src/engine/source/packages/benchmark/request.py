from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.schemas.models import PredicateSpec, RobotSpawnSpec, TaskEntity, TaskStageSpec
from packages.supervisor.models import IterationPolicyRequest


class TaskSkillRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    parameters: dict[str, str | int | float | bool] = Field(default_factory=dict)


class TaskGraphRequest(BaseModel):
    """Optional H20-compatible declarative task graph."""

    model_config = ConfigDict(extra="forbid")

    task_type: str = Field(default="object_transfer", pattern=r"^[a-z][a-z0-9_]*$")
    required_rooms: list[str] = Field(default_factory=lambda: ["workshop"], min_length=1)
    initial_predicates: list[PredicateSpec] = Field(default_factory=list)
    forbidden_initial_predicates: list[PredicateSpec] = Field(default_factory=list)
    goal_predicates: list[PredicateSpec] = Field(default_factory=list)
    safety_predicates: list[PredicateSpec] = Field(default_factory=list)
    skills: list[TaskSkillRequest] = Field(default_factory=list)
    stages: list[TaskStageSpec] = Field(default_factory=list)


class SceneProfileRequest(BaseModel):
    """H20 topology envelope retained as additive benchmark input metadata."""

    model_config = ConfigDict(extra="allow")

    topology: Literal["enclosed", "open_surface"] = "enclosed"
    enclosure_mode: Literal["generated", "reusable_asset", "review_gate"] = "generated"
    floor: bool = True
    physical_walls: bool = True
    ceiling: bool = True
    furniture: bool = True
    wall_mounted: bool = True
    ceiling_mounted: bool = True
    manipuland: Literal["always", "request_driven", "disabled"] = "always"
    boundary: Literal["physical_enclosure", "logical_footprint"] = "physical_enclosure"
    footprint_margin_m: float = Field(default=0.25, ge=0.0)
    hidden_collision_barrier: bool = False


class BenchmarkBuildRequest(BaseModel):
    """Declarative input for one generated benchmark; no scenario code is required."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0", "1.1"] = "1.0"
    case_id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]*$")
    prompt: str = Field(min_length=1)
    robot: str = "unitree_g1_43dof"
    robot_spawn: RobotSpawnSpec | None = None
    scene_entities: list[TaskEntity] = Field(default_factory=list)
    task_graph: TaskGraphRequest | None = None
    scene_config: dict[str, Any] = Field(default_factory=dict)
    scene: SceneProfileRequest | None = None
    seed: int = 42
    task_seed: int | None = Field(default=None, ge=0, le=(1 << 32) - 1)
    generation_seed: int | None = Field(default=None, ge=0, le=(1 << 32) - 1)
    backend: Literal["auto", "metric_v2", "deterministic", "scenesmith"] = "metric_v2"
    iteration: IterationPolicyRequest = Field(default_factory=IterationPolicyRequest)

    @property
    def effective_seed(self) -> int:
        return self.generation_seed if self.generation_seed is not None else (
            self.task_seed if self.task_seed is not None else self.seed
        )

    @model_validator(mode="after")
    def validate_task_graph_entities(self) -> BenchmarkBuildRequest:
        if self.task_graph is not None and not self.scene_entities:
            raise ValueError("task_graph requires scene_entities")
        return self

    @classmethod
    def from_yaml(cls, path: Path) -> BenchmarkBuildRequest:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(payload)


class SuiteFactorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    values: list[str | int | float | bool] = Field(min_length=1)
    labels: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_values_and_labels(self) -> SuiteFactorRequest:
        if self.labels and len(self.labels) != len(self.values):
            raise ValueError("factor labels and values must have equal length")
        if len(self.labels) != len(set(self.labels)):
            raise ValueError("factor labels must be unique")
        return self


class SuiteVariantSetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    conditions: list[str] = Field(default_factory=list)
    factors: list[SuiteFactorRequest] = Field(default_factory=list)
    constants: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_expansion_source(self) -> SuiteVariantSetRequest:
        if not self.conditions and not self.factors:
            raise ValueError("variant set needs at least one condition or factor")
        if len(self.conditions) != len(set(self.conditions)):
            raise ValueError("variant-set conditions must be unique")
        factor_names = [factor.name for factor in self.factors]
        if len(factor_names) != len(set(factor_names)):
            raise ValueError("variant-set factor names must be unique")
        return self


class SuiteEpisodeGroupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    template: str
    variant_sets: list[SuiteVariantSetRequest] = Field(min_length=1)


class SuiteSceneRequest(BaseModel):
    """Scene-generation inputs; additions belong in config, not scenario branches."""

    model_config = ConfigDict(extra="forbid")

    backend: Literal["auto", "metric_v2", "deterministic", "scenesmith"] = "metric_v2"
    task_type: str = "composed_scene"
    prompt: str = Field(min_length=1)
    asset_lock: str = Field(min_length=1)
    asset_conversions: str | None = None
    domain_randomization_policy: str | None = None
    room_size_m: tuple[float, float, float] | None = None
    base_placements: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_room_size(self) -> SuiteSceneRequest:
        if self.room_size_m is not None and any(value <= 0 for value in self.room_size_m):
            raise ValueError("scene room_size_m values must be positive")
        return self


class SuiteEvaluationRequest(BaseModel):
    """Evaluator policy envelope with open predicate-specific thresholds."""

    model_config = ConfigDict(extra="allow")

    evaluator: str = "predicate_graph_v1"
    metrics: list[str] = Field(default_factory=list)


class SuiteRuntimeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_duration_s: float = Field(default=120.0, gt=0)
    simulator: dict[str, Any] = Field(default_factory=dict)
    arena_version: str | None = None
    gpu_policy: str | None = None
    episode_isolation: str | None = None
    oracle: dict[str, Any] = Field(default_factory=dict)


class SuiteOutputRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    split: str = "test"
    portable: dict[str, Any] = Field(default_factory=dict)
    per_episode: list[str] = Field(default_factory=list)
    suite_media: list[str] = Field(default_factory=list)


class BenchmarkSuiteBuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    suite_id: str
    robot: str = "unitree_g1_43dof"
    seed: int = 42
    benchmark_version: str = "1.0.0"
    task_library: str
    scene: SuiteSceneRequest
    evaluation: SuiteEvaluationRequest = Field(default_factory=SuiteEvaluationRequest)
    runtime: SuiteRuntimeRequest = Field(default_factory=SuiteRuntimeRequest)
    output: SuiteOutputRequest = Field(default_factory=SuiteOutputRequest)
    episode_groups: list[SuiteEpisodeGroupRequest] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_group_ids(self) -> BenchmarkSuiteBuildRequest:
        group_ids = [group.group_id for group in self.episode_groups]
        if len(group_ids) != len(set(group_ids)):
            raise ValueError("suite episode group IDs must be unique")
        return self

    @classmethod
    def from_yaml(cls, path: Path) -> BenchmarkSuiteBuildRequest:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(payload)
