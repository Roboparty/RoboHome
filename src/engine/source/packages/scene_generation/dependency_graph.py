from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal, cast

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, model_validator

SceneStage = Literal[
    "architecture",
    "furniture",
    "wall_mounted",
    "ceiling_mounted",
    "manipulation",
    "postprocess",
]
ExecutionMode = Literal["agent", "analytic", "native_usd", "external"]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ArchitectureNodePolicy(_StrictModel):
    node_id: str = Field(min_length=1)
    stage: Literal["architecture"] = "architecture"
    execution: ExecutionMode = "agent"
    depends_on: list[str] = Field(default_factory=list)


class DependencyInferencePolicy(_StrictModel):
    dependency_predicates: set[str]
    role_stages: dict[str, SceneStage]
    mount_stages: dict[str, SceneStage]
    stage_default_dependencies: dict[SceneStage, list[str]]
    stage_execution: dict[SceneStage, ExecutionMode]


class DependencySchedulerPolicy(_StrictModel):
    max_parallel_branches: int = Field(default=0, ge=0)
    branch_failure_policy: Literal["fail_fast", "fail_critical_skip_context"]
    merge_policy: Literal["owned_delta_only"] = "owned_delta_only"
    wave_barrier: bool = True
    final_global_validation: bool = True
    resource_class_by_stage: dict[SceneStage, str]


class DependencySchedulerOverride(_StrictModel):
    max_parallel_branches: int | None = Field(default=None, ge=0)
    branch_failure_policy: Literal["fail_fast", "fail_critical_skip_context"] | None = None
    wave_barrier: bool | None = None
    final_global_validation: bool | None = None


class SceneDependencyPolicy(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    architecture: list[ArchitectureNodePolicy] = Field(min_length=1)
    inference: DependencyInferencePolicy
    scheduler: DependencySchedulerPolicy


class DependencyNodeOverride(_StrictModel):
    node_id: str = Field(min_length=1)
    depends_on: list[str] | None = None
    add_dependencies: list[str] = Field(default_factory=list)
    stage: SceneStage | None = None
    execution: ExecutionMode | None = None
    critical: bool | None = None


class DependencyGraphOverrides(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    nodes: list[DependencyNodeOverride] = Field(default_factory=list)
    scheduler: DependencySchedulerOverride | None = None

    @model_validator(mode="after")
    def validate_unique_nodes(self) -> DependencyGraphOverrides:
        ids = [node.node_id for node in self.nodes]
        if len(ids) != len(set(ids)):
            raise ValueError("dependency_graph override node IDs must be unique")
        return self


class SceneDependencyNode(_StrictModel):
    node_id: str = Field(min_length=1)
    kind: Literal["architecture", "entity", "context_asset"]
    stage: SceneStage
    execution: ExecutionMode
    depends_on: list[str] = Field(default_factory=list)
    critical: bool = True
    entity_id: str | None = None
    category: str | None = None
    asset_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class SceneDependencyBranch(_StrictModel):
    branch_id: str
    root_node_id: str
    node_ids: list[str]
    critical: bool
    stages: list[SceneStage]


class SceneDependencyWave(_StrictModel):
    wave_index: int = Field(ge=0)
    node_ids: list[str]
    branch_ids: list[str]
    resource_classes: list[str]


class SceneDependencyGraph(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    graph_id: str
    nodes: list[SceneDependencyNode]
    branches: list[SceneDependencyBranch]
    waves: list[SceneDependencyWave]
    scheduler: DependencySchedulerPolicy

    @model_validator(mode="after")
    def validate_graph(self) -> SceneDependencyGraph:
        ids = [node.node_id for node in self.nodes]
        if len(ids) != len(set(ids)):
            raise ValueError("scene dependency node IDs must be unique")
        known = set(ids)
        missing = {
            dependency
            for node in self.nodes
            for dependency in node.depends_on
            if dependency not in known
        }
        if missing:
            raise ValueError(f"scene dependency graph references unknown nodes: {sorted(missing)}")
        _topological_levels({node.node_id: set(node.depends_on) for node in self.nodes})
        return self


DEFAULT_DEPENDENCY_POLICY = (
    Path(__file__).resolve().parents[2]
    / "configs"
    / "scene_generation"
    / "dependency_graph_v1.yaml"
)


def load_dependency_policy(path: Path | None = None) -> SceneDependencyPolicy:
    selected = path or Path(
        os.environ.get("RHG_SCENE_DEPENDENCY_POLICY", DEFAULT_DEPENDENCY_POLICY)
    )
    payload = yaml.safe_load(selected.expanduser().resolve().read_text(encoding="utf-8"))
    return SceneDependencyPolicy.model_validate(payload)


def _topological_levels(dependencies: dict[str, set[str]]) -> list[list[str]]:
    remaining = {node_id: set(values) for node_id, values in dependencies.items()}
    levels: list[list[str]] = []
    completed: set[str] = set()
    while remaining:
        ready = sorted(
            node_id for node_id, values in remaining.items() if values <= completed
        )
        if not ready:
            cycle_nodes = sorted(remaining)
            raise ValueError(f"scene dependency graph contains a cycle: {cycle_nodes}")
        levels.append(ready)
        completed.update(ready)
        for node_id in ready:
            del remaining[node_id]
    return levels


def _entity_stage(entity: dict[str, Any], policy: SceneDependencyPolicy) -> SceneStage:
    attributes = entity.get("attributes") or {}
    declared = attributes.get("scene_stage")
    if declared is not None:
        return cast(SceneStage, str(declared))
    mount = str(attributes.get("mount", "")).upper()
    if mount in policy.inference.mount_stages:
        return policy.inference.mount_stages[mount]
    return policy.inference.role_stages.get(str(entity.get("role", "CONTEXT")), "furniture")


def _dedupe(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _branch_roots(
    nodes: dict[str, SceneDependencyNode], architecture_ids: set[str]
) -> dict[str, str]:
    roots: dict[str, str] = {}

    def resolve(node_id: str, trail: set[str]) -> str:
        if node_id in roots:
            return roots[node_id]
        if node_id in trail:
            raise ValueError(f"scene dependency graph contains a cycle at {node_id}")
        node = nodes[node_id]
        parents = [parent for parent in node.depends_on if parent not in architecture_ids]
        if not parents:
            roots[node_id] = node_id
            return node_id
        parent_roots = {resolve(parent, trail | {node_id}) for parent in parents}
        # A node joining multiple branches becomes its own merge branch.
        roots[node_id] = next(iter(parent_roots)) if len(parent_roots) == 1 else node_id
        return roots[node_id]

    for candidate in nodes:
        if candidate not in architecture_ids:
            resolve(candidate, set())
    return roots


def compile_scene_dependency_graph(
    task: dict[str, Any],
    context_config: dict[str, Any] | None = None,
    *,
    policy: SceneDependencyPolicy | None = None,
) -> SceneDependencyGraph:
    """Compile task predicates and declarative overrides into an auditable scene DAG."""

    policy = policy or load_dependency_policy()
    context_config = context_config or {}
    nodes: dict[str, SceneDependencyNode] = {}
    architecture_ids = {item.node_id for item in policy.architecture}
    for item in policy.architecture:
        nodes[item.node_id] = SceneDependencyNode(
            node_id=item.node_id,
            kind="architecture",
            stage=item.stage,
            execution=item.execution,
            depends_on=item.depends_on,
            critical=True,
        )

    entities = {
        str(entity["entity_id"]): entity
        for entity in task.get("entities", [])
        if entity.get("entity_id")
        and str(entity.get("entity_id")) not in architecture_ids
        and entity.get("role") not in {"ROBOT", "REGION"}
        and "procedural_geometry" not in (entity.get("attributes") or {})
        and entity.get("attributes", {}).get("scene_generation") != "external"
    }
    relation_dependencies: dict[str, list[str]] = defaultdict(list)
    for predicate in task.get("initial_predicates", []):
        if predicate.get("name") not in policy.inference.dependency_predicates:
            continue
        subject = predicate.get("subject")
        parent = predicate.get("object")
        if subject in entities and parent in entities:
            relation_dependencies[str(subject)].append(str(parent))

    for entity_id, entity in entities.items():
        stage = _entity_stage(entity, policy)
        declared_dependencies = (entity.get("attributes") or {}).get("depends_on", [])
        if not isinstance(declared_dependencies, list) or any(
            not isinstance(item, str) or not item for item in declared_dependencies
        ):
            raise ValueError(f"entity {entity_id} attributes.depends_on must be a string list")
        dependencies = (
            relation_dependencies.get(entity_id)
            or declared_dependencies
            or policy.inference.stage_default_dependencies.get(stage, ["room_shell"])
        )
        nodes[entity_id] = SceneDependencyNode(
            node_id=entity_id,
            entity_id=entity_id,
            kind="entity",
            stage=stage,
            execution=policy.inference.stage_execution.get(stage, "agent"),
            depends_on=_dedupe(list(dependencies)),
            critical=bool(entity.get("required", True)),
            category=str(entity.get("category") or entity_id),
            metadata={"role": entity.get("role"), "attributes": entity.get("attributes") or {}},
        )

    for group in context_config.get("groups", []):
        if not isinstance(group, dict):
            raise ValueError("context asset group must be an object")
        group_id = str(group.get("group_id") or "")
        asset_id = str(group.get("asset_id") or "")
        for parent in group.get("parent_object_ids") or []:
            parent = str(parent)
            if parent not in nodes:
                nodes[parent] = SceneDependencyNode(
                    node_id=parent,
                    kind="entity",
                    stage="furniture",
                    execution="agent",
                    depends_on=policy.inference.stage_default_dependencies["furniture"],
                    critical=bool(group.get("required", False)),
                    entity_id=parent,
                    category=parent.replace("_", " "),
                    metadata={"source": "context_asset_parent"},
                )
            node_id = f"context:{group_id}:{parent}"
            nodes[node_id] = SceneDependencyNode(
                node_id=node_id,
                kind="context_asset",
                stage="postprocess",
                execution="native_usd",
                depends_on=[parent],
                critical=bool(group.get("required", False)),
                asset_id=asset_id,
                metadata={"group_id": group_id, "parent_object_id": parent},
            )

    overrides = DependencyGraphOverrides.model_validate(
        context_config.get("dependency_graph") or {"schema_version": "1.0"}
    )
    effective_scheduler = policy.scheduler
    if overrides.scheduler is not None:
        effective_scheduler = policy.scheduler.model_copy(
            update=overrides.scheduler.model_dump(exclude_none=True)
        )
    for override in overrides.nodes:
        if override.node_id not in nodes:
            raise ValueError(
                f"dependency_graph override references unknown node: {override.node_id}"
            )
        node = nodes[override.node_id]
        update: dict[str, Any] = {}
        if override.depends_on is not None:
            update["depends_on"] = _dedupe(override.depends_on + override.add_dependencies)
        elif override.add_dependencies:
            update["depends_on"] = _dedupe(node.depends_on + override.add_dependencies)
        for field in ("stage", "execution", "critical"):
            value = getattr(override, field)
            if value is not None:
                update[field] = value
        nodes[override.node_id] = node.model_copy(update=update)

    graph_dependencies = {node_id: set(node.depends_on) for node_id, node in nodes.items()}
    levels = _topological_levels(graph_dependencies)
    roots = _branch_roots(nodes, architecture_ids)
    grouped: dict[str, list[str]] = defaultdict(list)
    for node_id, root_id in roots.items():
        grouped[root_id].append(node_id)
    branches = [
        SceneDependencyBranch(
            branch_id=f"branch:{root_id}",
            root_node_id=root_id,
            node_ids=sorted(node_ids),
            critical=any(nodes[node_id].critical for node_id in node_ids),
            stages=list(dict.fromkeys(nodes[node_id].stage for node_id in sorted(node_ids))),
        )
        for root_id, node_ids in sorted(grouped.items())
    ]
    branch_by_node = {
        node_id: branch.branch_id for branch in branches for node_id in branch.node_ids
    }
    waves = [
        SceneDependencyWave(
            wave_index=index,
            node_ids=node_ids,
            branch_ids=sorted(
                {branch_by_node[node_id] for node_id in node_ids if node_id in branch_by_node}
            ),
            resource_classes=sorted({
                effective_scheduler.resource_class_by_stage[nodes[node_id].stage]
                for node_id in node_ids
            }),
        )
        for index, node_ids in enumerate(levels)
    ]
    task_id = str(task.get("task_id") or "scene")
    return SceneDependencyGraph(
        graph_id=f"scene-dependencies:{task_id}",
        nodes=list(nodes.values()),
        branches=branches,
        waves=waves,
        scheduler=effective_scheduler,
    )


def dependency_prompt_rules(graph: SceneDependencyGraph) -> list[str]:
    by_id = {node.node_id: node for node in graph.nodes}
    children: dict[str, list[str]] = defaultdict(list)
    for node in graph.nodes:
        for parent in node.depends_on:
            children[parent].append(node.node_id)
    tree_edges = [
        f"{parent} -> {{{', '.join(sorted(node_ids))}}}"
        for parent, node_ids in sorted(children.items())
    ]
    return [
        "Follow the frozen scene dependency graph; never generate a child before its "
        "declared parents pass their quality gate.",
        "Independent branches may run concurrently, but each branch may mutate only "
        "its owned nodes.",
        "Dependency tree edges (items in braces are siblings, not a chain): "
        + " | ".join(tree_edges),
        "Required nodes: "
        + ", ".join(sorted(node.node_id for node in by_id.values() if node.critical)),
    ]


def manipulation_assignments(graph: dict[str, Any]) -> dict[str, list[str]]:
    nodes = {
        str(node["node_id"]): node
        for node in graph.get("nodes", [])
        if isinstance(node, dict) and node.get("node_id")
    }
    assignments: dict[str, list[tuple[int, str]]] = defaultdict(list)

    def root_support(node_id: str, trail: set[str]) -> tuple[str, int] | None:
        if node_id in trail:
            return None
        node = nodes[node_id]
        parents = [parent for parent in node.get("depends_on", []) if parent in nodes]
        non_architecture = [
            parent for parent in parents if nodes[parent].get("kind") != "architecture"
        ]
        if len(non_architecture) != 1:
            return None
        parent = non_architecture[0]
        if nodes[parent].get("stage") != "manipulation":
            return parent, 1
        ancestor = root_support(parent, trail | {node_id})
        if ancestor is None:
            return None
        return ancestor[0], ancestor[1] + 1

    for node_id, node in nodes.items():
        if node.get("stage") != "manipulation" or node.get("kind") != "entity":
            continue
        resolved = root_support(node_id, set())
        if resolved is not None:
            assignments[resolved[0]].append((resolved[1], node_id))
    return {
        support: [node_id for _depth, node_id in sorted(items)]
        for support, items in sorted(assignments.items())
    }
