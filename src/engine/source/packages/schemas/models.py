from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

Score = Annotated[float, Field(ge=0.0, le=1.0)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class ReviewStatus(StrEnum):
    CANDIDATE = "candidate"
    REVIEWED = "reviewed"
    PUBLISHED = "published"
    REJECTED = "rejected"


class DifficultyVector(StrictModel):
    """Normalized body, interaction, and horizon/cognitive difficulty."""

    body: Score
    manipulation: Score
    cognition: Score
    body_reason: str = ""
    manipulation_reason: str = ""
    cognition_reason: str = ""

    @property
    def mean(self) -> float:
        return (self.body + self.manipulation + self.cognition) / 3.0


class TaskRecord(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    record_id: str
    name: str
    description: str
    benchmark: str
    category: str
    difficulty: DifficultyVector
    tier: Literal["L0", "L1", "L2", "L3"]
    source_uri: str | None = None
    media_uri: str | None = None
    source_license: str | None = None
    review_status: ReviewStatus = ReviewStatus.CANDIDATE
    provenance: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)


class TaskEntity(StrictModel):
    entity_id: str
    role: Literal["BACKGROUND", "CONTEXT", "MANIPULATED", "TARGET", "DISTRACTOR", "ROBOT", "REGION"]
    category: str
    attributes: dict[str, Any] = Field(default_factory=dict)
    required: bool = True


class PredicateSpec(StrictModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    subject: str
    object: str | None = None
    params: dict[str, float | int | str | bool] = Field(default_factory=dict)
    hold_seconds: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def validate_temporal_parameters(self) -> PredicateSpec:
        temporal = self.params.get("temporal")
        if temporal is not None and temporal not in {"current", "ever", "always"}:
            raise ValueError("predicate params.temporal must be current, ever, or always")
        sync_group = self.params.get("synchronization_group")
        sync_window = self.params.get("synchronization_window_s")
        if sync_group is not None and (not isinstance(sync_group, str) or not sync_group.strip()):
            raise ValueError("predicate params.synchronization_group must be a non-empty string")
        if sync_window is not None and (
            isinstance(sync_window, bool)
            or not isinstance(sync_window, (int, float))
            or sync_window < 0
        ):
            raise ValueError("predicate params.synchronization_window_s must be non-negative")
        if sync_window is not None and sync_group is None:
            raise ValueError(
                "predicate params.synchronization_window_s requires synchronization_group"
            )
        unit = self.params.get("unit")
        if unit is not None and unit not in {"degrees", "radians"}:
            raise ValueError("predicate params.unit must be degrees or radians")
        if self.name == "pressed" and "joint" not in self.params:
            raise ValueError("pressed predicate requires params.joint")
        if self.name == "pressed":
            threshold = self.params.get("threshold")
            if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
                raise ValueError("pressed predicate requires a numeric params.threshold")
            if self.params.get("direction") not in {"gte", "lte"}:
                raise ValueError("pressed predicate requires params.direction gte or lte")
        if self.name == "open" and "joint" in self.params:
            threshold = self.params.get("threshold")
            if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
                raise ValueError("joint-based open predicate requires a numeric threshold")
            if self.params.get("direction") not in {"gte", "lte"}:
                raise ValueError("joint-based open predicate requires direction gte or lte")
        return self


class SkillSpec(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    skill_id: str
    description: str
    required_capabilities: set[str] = Field(default_factory=set)
    allowed_parameters: set[str] = Field(default_factory=set)
    produced_predicates: set[str] = Field(default_factory=set)


class SkillInvocation(StrictModel):
    invocation_id: str
    skill_id: str
    parameters: dict[str, str | int | float | bool] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)


class TaskPlan(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    plan_id: str
    natural_language: str
    skills: list[SkillInvocation]
    required_capabilities: set[str] = Field(default_factory=set)
    difficulty: DifficultyVector

    @field_serializer("required_capabilities")
    def serialize_required_capabilities(self, value: set[str]) -> list[str]:
        return sorted(value)

    @model_validator(mode="after")
    def validate_graph(self) -> TaskPlan:
        ids = [item.invocation_id for item in self.skills]
        if len(ids) != len(set(ids)):
            raise ValueError("skill invocation ids must be unique")
        known: set[str] = set()
        for invocation in self.skills:
            missing = set(invocation.depends_on) - known
            if missing:
                raise ValueError(f"dependencies must precede invocation: {sorted(missing)}")
            known.add(invocation.invocation_id)
        return self


class TaskStageSpec(StrictModel):
    """One independently scored phase in a task execution."""

    stage_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str
    completion_predicates: list[PredicateSpec] = Field(min_length=1)
    invariants: list[PredicateSpec] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    weight: float = Field(default=1.0, gt=0.0)


class TaskSpec(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    task_id: str
    natural_language: str
    task_type: str
    required_rooms: list[str]
    entities: list[TaskEntity]
    initial_predicates: list[PredicateSpec] = Field(default_factory=list)
    forbidden_initial_predicates: list[PredicateSpec] = Field(default_factory=list)
    goal_predicates: list[PredicateSpec]
    safety_predicates: list[PredicateSpec] = Field(default_factory=list)
    stages: list[TaskStageSpec] = Field(default_factory=list)
    plan: TaskPlan
    evaluator_template: str = "predicate_graph_v1"
    random_seed: int = 0
    parameters: dict[str, str | int | float | bool] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_entity_references(self) -> TaskSpec:
        entity_ids = {entity.entity_id for entity in self.entities}
        for predicate in (
            self.initial_predicates
            + self.forbidden_initial_predicates
            + self.goal_predicates
            + self.safety_predicates
            + [item for stage in self.stages for item in stage.completion_predicates]
            + [item for stage in self.stages for item in stage.invariants]
        ):
            for reference in (predicate.subject, predicate.object):
                if reference and reference != "robot" and reference not in entity_ids:
                    raise ValueError(f"predicate references unknown entity: {reference}")
        stage_ids = [stage.stage_id for stage in self.stages]
        if len(stage_ids) != len(set(stage_ids)):
            raise ValueError("task stage IDs must be unique")
        known: set[str] = set()
        for stage in self.stages:
            missing = set(stage.depends_on) - known
            if missing:
                raise ValueError(f"task stage dependencies must precede stage: {sorted(missing)}")
            known.add(stage.stage_id)
        return self


class RobotCapabilityProfile(StrictModel):
    task_constraints: dict[str, Any] = Field(default_factory=dict)
    schema_version: Literal["1.0"] = "1.0"
    robot_id: str
    display_name: str
    model_version: str
    embodiment_plugin: str
    capabilities: set[str]
    control_modes: set[str]
    observation_keys: set[str]
    height_m: float = Field(gt=0)
    shoulder_width_m: float = Field(gt=0)
    footprint_radius_m: float = Field(gt=0)
    payload_kg: float = Field(ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RobotSpawnSpec(StrictModel):
    """Scene-level robot placement and optional visual-asset override."""

    translation_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation_rpy_deg: tuple[float, float, float] = (0.0, 0.0, 0.0)
    asset_uri: str | None = None


class CapabilityMatch(StrictModel):
    compatible: bool
    robot_id: str
    required: set[str]
    missing: set[str]


class PredicateResult(StrictModel):
    predicate: PredicateSpec
    passed: bool
    observed: dict[str, Any] = Field(default_factory=dict)


class StageEvaluationResult(StrictModel):
    stage_id: str
    passed: bool
    score: Score
    predicate_results: list[PredicateResult]
    first_success_time_s: float | None = Field(default=None, ge=0.0)
    failure_reason: str | None = None


class EvaluationResult(StrictModel):
    success: bool
    final_score: float = Field(ge=0.0, le=1.0)
    predicate_results: list[PredicateResult]
    safety_events: list[str] = Field(default_factory=list)
    first_success_time_s: float | None = Field(default=None, ge=0.0)
    terminal_reason: str
    stage_results: list[StageEvaluationResult] = Field(default_factory=list)
    stage_progress: Score = 0.0


class BenchmarkEpisode(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    benchmark_version: str
    episode_id: str
    task_id: str
    scene_id: str
    root_usd_uri: str
    robot_profile: str
    seed: int
    evaluator_uri: str
    max_duration_s: float = Field(gt=0)
    split: Literal["train", "val", "test", "hidden_test"]
    factor_values: dict[str, Any] = Field(default_factory=dict)


class BenchmarkSuiteSpec(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    suite_id: str
    requested_episodes: int = Field(gt=0)
    robot_profiles: list[str]
    category_weights: dict[str, float] = Field(default_factory=dict)
    target_difficulty: DifficultyVector
    seed: int
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class EpisodeVariantSpec(StrictModel):
    episode_id: str
    task_family: str
    template_name: str
    level: str
    condition: str
    seed: int
    factor_values: dict[str, str | int | float | bool] = Field(default_factory=dict)
    task_uri: str
    root_usd_uri: str
    evaluator_uri: str


class BenchmarkSuiteManifest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    suite_id: str
    benchmark_version: str
    robot_profile: str
    shared_scene_uri: str
    asset_lock_uri: str
    episodes: list[EpisodeVariantSpec] = Field(min_length=1)
    metrics: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def validate_episode_ids(self) -> BenchmarkSuiteManifest:
        ids = [episode.episode_id for episode in self.episodes]
        if len(ids) != len(set(ids)):
            raise ValueError("suite episode IDs must be unique")
        return self


class SuiteEvaluationSummary(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    suite_id: str
    episode_count: int = Field(ge=0)
    successful_episodes: int = Field(ge=0)
    success_rate: Score
    atomic_macro_success_rate: Score
    extension_success_rate: Score
    mean_stage_progress: Score
    safety_failure_count: int = Field(ge=0)
    task_family_success_rates: dict[str, Score] = Field(default_factory=dict)
    missing_episode_ids: list[str] = Field(default_factory=list)


class SceneLayerPlan(StrictModel):
    root_layer: str = "root.usda"
    layers: dict[str, str]


class SceneManifest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    scene_id: str
    task_id: str
    random_seed: int
    layer_plan: SceneLayerPlan
    entity_prim_paths: dict[str, str]
    robot_prim_path: str
    source_checkpoints: dict[str, str] = Field(default_factory=dict)
    content_hash: str

    @model_validator(mode="after")
    def validate_prim_paths(self) -> SceneManifest:
        paths = [*self.entity_prim_paths.values(), self.robot_prim_path]
        if any(not path.startswith("/World/") for path in paths):
            raise ValueError("scene prim paths must be absolute children of /World")
        if len(paths) != len(set(paths)):
            raise ValueError("scene entity and robot prim paths must be unique")
        return self


class ValidationCheck(StrictModel):
    name: str
    passed: bool
    message: str = ""
    evidence_uri: str | None = None


class ValidationReport(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    scene_id: str
    robot_id: str
    passed: bool
    checks: list[ValidationCheck]
    simulator_version: str
    seed: int


class FeasibilityReport(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    task_id: str
    robot_id: str
    capability_match: CapabilityMatch
    validation: ValidationReport | None = None
