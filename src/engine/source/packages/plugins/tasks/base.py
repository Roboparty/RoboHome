from __future__ import annotations

from collections.abc import Iterable
from importlib.metadata import entry_points
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

from packages.asset_registry.certification_models import CertificationProfile
from packages.core.contracts import EvaluatorSpec, SceneRequirements
from packages.schemas.models import PredicateSpec, TaskSpec


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class EntityRoleRequirement(_StrictModel):
    role_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    task_role: Literal["BACKGROUND", "CONTEXT", "MANIPULATED", "TARGET", "REGION"]
    category: str
    required_certifications: set[CertificationProfile] = Field(default_factory=set)
    required_affordances: set[str] = Field(default_factory=set)


class TaskPluginSpec(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    plugin_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    version: str
    task_type: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    implementation_status: Literal["operational", "interface_only"]
    required_robot_capabilities: set[str] = Field(default_factory=set)
    required_asset_certifications: set[CertificationProfile] = Field(default_factory=set)
    entity_roles: list[EntityRoleRequirement] = Field(min_length=1)
    initial_state: list[PredicateSpec] = Field(default_factory=list)
    goal_predicates: list[PredicateSpec] = Field(min_length=1)
    safety_predicates: list[PredicateSpec] = Field(default_factory=list)
    approach_zones: list[str] = Field(default_factory=list)
    stance_zones: list[str] = Field(default_factory=list)
    skill_graph: list[str] = Field(min_length=1)
    witness_builder: str = Field(min_length=1)
    evaluator: str = Field(min_length=1)
    negative_control_tests: list[str] = Field(min_length=1)

    @field_serializer("required_robot_capabilities")
    def serialize_robot_capabilities(self, value: set[str]) -> list[str]:
        return sorted(value)

    @field_serializer("required_asset_certifications")
    def serialize_asset_profiles(
        self, value: set[CertificationProfile]
    ) -> list[str]:
        return sorted(item.value for item in value)

    @model_validator(mode="after")
    def validate_roles_and_zones(self) -> TaskPluginSpec:
        roles = [item.role_id for item in self.entity_roles]
        if len(roles) != len(set(roles)):
            raise ValueError("task plugin entity role IDs must be unique")
        unknown_zones = (set(self.approach_zones) | set(self.stance_zones)) - set(roles)
        if unknown_zones:
            raise ValueError(f"task plugin references unknown zones: {sorted(unknown_zones)}")
        declared = {
            profile
            for role in self.entity_roles
            for profile in role.required_certifications
        }
        if not declared.issubset(self.required_asset_certifications):
            raise ValueError("entity role certification is missing from plugin requirements")
        return self


class TaskPluginCompilation(_StrictModel):
    plugin_id: str
    plugin_version: str
    task_spec: TaskSpec
    scene_requirements: SceneRequirements
    evaluator_spec: EvaluatorSpec
    witness: dict[str, Any]


class TaskPlugin(Protocol):
    spec: TaskPluginSpec

    def compile(self, parameters: dict[str, Any], *, seed: int) -> TaskPluginCompilation: ...


class InterfaceOnlyTaskPlugin:
    def __init__(self, spec: TaskPluginSpec) -> None:
        if spec.implementation_status != "interface_only":
            raise ValueError("InterfaceOnlyTaskPlugin requires interface_only status")
        self.spec = spec

    def compile(self, parameters: dict[str, Any], *, seed: int) -> TaskPluginCompilation:
        del parameters, seed
        raise NotImplementedError(
            f"task plugin {self.spec.plugin_id} declares interfaces only; no policy is promised"
        )


class TaskPluginRegistry:
    ENTRY_POINT_GROUP = "robothousegen.task_plugins"

    def __init__(self, plugins: Iterable[TaskPlugin] = ()) -> None:
        self._plugins: dict[str, TaskPlugin] = {}
        for plugin in plugins:
            self.register(plugin)

    def register(self, plugin: TaskPlugin) -> None:
        plugin_id = plugin.spec.plugin_id
        if plugin_id in self._plugins:
            raise ValueError(f"duplicate task plugin: {plugin_id}")
        self._plugins[plugin_id] = plugin

    def discover(self) -> None:
        for candidate in entry_points().select(group=self.ENTRY_POINT_GROUP):
            loaded = candidate.load()
            plugin = loaded() if isinstance(loaded, type) else loaded
            self.register(plugin)

    def require(self, plugin_id: str) -> TaskPlugin:
        try:
            return self._plugins[plugin_id]
        except KeyError as error:
            raise KeyError(f"task plugin is not registered: {plugin_id}") from error

    @property
    def specs(self) -> tuple[TaskPluginSpec, ...]:
        return tuple(self._plugins[key].spec for key in sorted(self._plugins))
