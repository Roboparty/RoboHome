from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.scene_generation.dependency_graph import SceneDependencyGraph
from packages.robots.task_constraints import get_task_constraints


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrchestrationMode(StrEnum):
    DAG_AGENTS = "dag_agents"
    LEGACY = "legacy"


class AgentRole(StrEnum):
    PLANNING = "planning"
    DAG_ORCHESTRATOR = "dag_orchestrator"
    GENERATION = "generation"
    LOCAL_RELATION = "local_relation"
    LOCAL_CRITIC = "local_critic"
    GLOBAL_CRITIC = "global_critic"
    ANALYTIC = "analytic"


class AgentModelPolicy(_StrictModel):
    model: str = "gpt-6-astra"
    reasoning_effort: Literal["low", "medium", "high", "xhigh"] = "medium"
    max_turns: int = Field(default=10, ge=1)
    timeout_s: float = Field(default=900.0, gt=0)


class ApiRetryPolicy(_StrictModel):
    max_retries: int = Field(default=3, ge=0)
    initial_backoff_s: float = Field(default=1.0, ge=0)
    max_backoff_s: float = Field(default=20.0, ge=0)
    jitter_s: float = Field(default=0.5, ge=0)


class CuroboPolicy(_StrictModel):
    mode: Literal["auto", "disabled", "required"] = "auto"
    fallback: Literal["analytic_drake", "fail"] = "analytic_drake"
    min_free_vram_mb: int = Field(default=16384, ge=0)
    max_gpu_utilization_percent: int = Field(default=70, ge=0, le=100)
    lease_timeout_s: float = Field(default=30.0, ge=0)


class DeterministicPlacementPolicy(_StrictModel):
    enabled: bool = True
    room_containment_tolerance_m: float = Field(default=0.003, ge=0)
    floor_gap_m: float = Field(default=0.005, ge=0)
    penetration_tolerance_m: float = Field(default=0.003, ge=0)
    free_wall_clearance_m: float = Field(default=0.03, ge=0)
    against_wall_gap_m: float = Field(default=0.01, ge=0)
    candidate_grid_m: float = Field(default=0.05, gt=0)
    narrow_phase_finalists: int = Field(default=32, ge=1)
    maximum_task_support_height_m: float = Field(
        default_factory=lambda: get_task_constraints()["support_height_range_m"][1], gt=0)
    task_asset_policy: Literal["reselect"] = "reselect"
    optional_asset_policy: Literal["drop"] = "drop"
    allow_solver_scaling: Literal[False] = False


class LocalOptimizerPolicy(_StrictModel):
    broad_phase: Literal["cluster_aabb"] = "cluster_aabb"
    narrow_phase: Literal["drake_signed_distance", "mesh_distance"] = (
        "drake_signed_distance"
    )
    support_max_gap_m: float = Field(default=0.005, ge=0)
    support_max_penetration_m: float = Field(default=0.003, ge=0)
    support_minimum_coverage: float = Field(default=0.8, ge=0, le=1)
    center_of_mass_margin_m: float = Field(default=0.01, ge=0)
    critic_min_score: float = Field(default=6.5, ge=0, le=10)
    required_views: list[Literal["top", "task_side", "oblique"]] = Field(
        default_factory=lambda: ["top", "task_side", "oblique"]
    )
    required_pbr_channels: list[str] = Field(
        default_factory=lambda: ["albedo", "roughness", "metallic", "normal"]
    )
    optional_pbr_channels: list[str] = Field(default_factory=lambda: ["height", "ao"])
    curobo: CuroboPolicy = Field(default_factory=CuroboPolicy)
    deterministic_placement: DeterministicPlacementPolicy = Field(
        default_factory=DeterministicPlacementPolicy
    )


class ResourceClassPolicy(_StrictModel):
    kind: Literal["cpu", "gpu", "llm", "mixed"]
    slots: int = Field(default=1, ge=1)


class AgentOrchestrationPolicy(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    mode: OrchestrationMode = OrchestrationMode.DAG_AGENTS
    partition: Literal["hybrid_subtree"] = "hybrid_subtree"
    max_concurrent_agent_runs: int | Literal["auto"] = 8
    local_repair_rounds: int = Field(default=1, ge=0)
    same_failure_signature_limit: int = Field(default=2, ge=1)
    planning_failure_fallback: Literal["fail", "legacy"] = "fail"
    api: ApiRetryPolicy = Field(default_factory=ApiRetryPolicy)
    agents: dict[AgentRole, AgentModelPolicy]
    local_optimizer: LocalOptimizerPolicy = Field(default_factory=LocalOptimizerPolicy)
    resource_classes: dict[str, ResourceClassPolicy] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_agent_roles(self) -> AgentOrchestrationPolicy:
        required = {
            AgentRole.PLANNING,
            AgentRole.DAG_ORCHESTRATOR,
            AgentRole.GENERATION,
            AgentRole.LOCAL_RELATION,
            AgentRole.LOCAL_CRITIC,
            AgentRole.GLOBAL_CRITIC,
        }
        missing = required - set(self.agents)
        if missing:
            raise ValueError(f"agent policies missing roles: {sorted(missing)}")
        return self

    def concurrency(self) -> int:
        if self.max_concurrent_agent_runs != "auto":
            return self.max_concurrent_agent_runs
        return max(1, min(8, max(1, (os.cpu_count() or 1) // 8)))


DEFAULT_AGENT_ORCHESTRATION_POLICY = (
    Path(__file__).resolve().parents[2]
    / "configs"
    / "scene_generation"
    / "agent_orchestration_v1.yaml"
)


def load_agent_orchestration_policy(
    path: Path | None = None,
    *,
    overrides: dict[str, Any] | None = None,
) -> AgentOrchestrationPolicy:
    selected = path or Path(
        os.environ.get(
            "RHG_AGENT_ORCHESTRATION_POLICY", DEFAULT_AGENT_ORCHESTRATION_POLICY
        )
    )
    payload = yaml.safe_load(selected.expanduser().resolve().read_text(encoding="utf-8"))
    overrides = overrides or {}
    allowed = {
        "mode",
        "max_concurrent_agent_runs",
        "local_detail_profile",
        "deterministic_placement_enabled",
    }
    unknown = set(overrides) - allowed
    if unknown:
        raise ValueError(f"unsupported agent_orchestration overrides: {sorted(unknown)}")
    payload.update(
        {
            key: value
            for key, value in overrides.items()
            if key not in {"local_detail_profile", "deterministic_placement_enabled"}
        }
    )
    if "deterministic_placement_enabled" in overrides:
        payload["local_optimizer"]["deterministic_placement"]["enabled"] = bool(
            overrides["deterministic_placement_enabled"]
        )
    if overrides.get("local_detail_profile", "full") != "full":
        raise ValueError("only local_detail_profile=full is supported in schema 1.0")
    return AgentOrchestrationPolicy.model_validate(payload)


class PlanningSubtree(_StrictModel):
    subtree_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    root_node_id: str
    node_ids: list[str] = Field(min_length=1)
    motif: str
    critical: bool = True
    hard_constraints: list[str] = Field(default_factory=list)


class PlanningAgentOutput(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    graph_id: str
    entity_ids: list[str]
    subtrees: list[PlanningSubtree]
    cross_subtree_constraints: list[str] = Field(default_factory=list)
    planner_model: str
    reasoning_effort: Literal["high"] = "high"
    source: Literal["agent", "deterministic_fallback"] = "agent"
    trace_id: str | None = None

    @model_validator(mode="after")
    def validate_partition(self) -> PlanningAgentOutput:
        flattened = [node for subtree in self.subtrees for node in subtree.node_ids]
        duplicates = {node for node in flattened if flattened.count(node) > 1}
        if duplicates:
            raise ValueError(f"nodes assigned to multiple subtrees: {sorted(duplicates)}")
        return self


class AgentExecutionTask(_StrictModel):
    task_id: str
    role: AgentRole
    subtree_id: str | None = None
    node_id: str | None = None
    parent_id: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    resource_class: str
    owned_node_ids: list[str] = Field(default_factory=list)
    preserves_local_subtree: bool = False
    model: str | None = None
    reasoning_effort: Literal["low", "medium", "high", "xhigh"] | None = None
    max_turns: int | None = None


class AgentExecutionPlan(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    graph_id: str
    planning_sha256: str
    mode: Literal["dag_agents"] = "dag_agents"
    tasks: list[AgentExecutionTask]
    max_concurrent_agent_runs: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_dependencies(self) -> AgentExecutionPlan:
        task_ids = [task.task_id for task in self.tasks]
        if len(task_ids) != len(set(task_ids)):
            raise ValueError("agent execution task IDs must be unique")
        known = set(task_ids)
        missing = {
            dependency
            for task in self.tasks
            for dependency in task.depends_on
            if dependency not in known
        }
        if missing:
            raise ValueError(f"agent execution plan references missing tasks: {sorted(missing)}")
        completed: set[str] = set()
        remaining = {task.task_id: set(task.depends_on) for task in self.tasks}
        while remaining:
            ready = {task_id for task_id, deps in remaining.items() if deps <= completed}
            if not ready:
                raise ValueError(f"agent execution plan contains a cycle: {sorted(remaining)}")
            completed.update(ready)
            for task_id in ready:
                del remaining[task_id]
        return self


def _safe_id(value: str) -> str:
    return "".join(char if char.isalnum() or char in "_.-" else "-" for char in value)


def _matching_set_nodes(graph: SceneDependencyGraph) -> dict[str, set[str]]:
    """Return declarative repeated-instance motifs from immutable graph metadata."""

    groups: dict[str, set[str]] = defaultdict(set)
    for node in graph.nodes:
        attributes = node.metadata.get("attributes") if isinstance(node.metadata, dict) else None
        if not isinstance(attributes, dict):
            continue
        group = str(attributes.get("matching_set") or "").strip()
        if group and node.entity_id:
            groups[group].add(node.node_id)
    return {group: nodes for group, nodes in groups.items() if len(nodes) >= 2}


def _semantic_motif_nodes(graph: SceneDependencyGraph) -> dict[str, set[str]]:
    groups: dict[str, set[str]] = defaultdict(set)
    for node in graph.nodes:
        attributes = node.metadata.get("attributes") if isinstance(node.metadata, dict) else None
        if not isinstance(attributes, dict):
            continue
        motif = str(attributes.get("semantic_motif") or "").strip()
        if motif and node.entity_id:
            groups[motif].add(node.node_id)
    return {motif: nodes for motif, nodes in groups.items() if len(nodes) >= 2}


def deterministic_planning_output(
    graph: SceneDependencyGraph,
    policy: AgentOrchestrationPolicy,
) -> PlanningAgentOutput:
    """Create the validated fallback/seed partition that constrains the Planning Agent."""

    architecture = {node.node_id for node in graph.nodes if node.kind == "architecture"}
    subtrees = [
        PlanningSubtree(
            subtree_id="architecture",
            root_node_id="room_shell" if "room_shell" in architecture else sorted(architecture)[0],
            node_ids=sorted(architecture),
            motif="room_architecture",
            critical=True,
            hard_constraints=["preserve metric room-local frame"],
        )
    ]
    matching_sets = _matching_set_nodes(graph)
    semantic_motifs = _semantic_motif_nodes(graph)
    matched_nodes: set[str] = set()
    node_by_id = {node.node_id: node for node in graph.nodes}
    branch_by_node = {
        node_id: branch
        for branch in graph.branches
        for node_id in branch.node_ids
        if node_id not in architecture
    }
    def add_motif_subtree(
        motif_label: str,
        group: str,
        member_nodes: set[str],
        motif_constraint: str,
    ) -> None:
        if member_nodes & matched_nodes:
            overlap = sorted(member_nodes & matched_nodes)
            raise ValueError(
                f"entities cannot belong to overlapping planning motifs: {overlap}"
            )
        # Include descendants owned by each repeated support so one motif Agent
        # can preserve their local coordinates and reuse the shared canonical
        # asset preparation. A node may only belong to one immutable branch.
        owned = sorted(
            {
                node_id
                for member in member_nodes
                for node_id in branch_by_node[member].node_ids
                if node_id not in architecture
            }
        )
        matched_nodes.update(owned)
        subtrees.append(
            PlanningSubtree(
                subtree_id=f"motif-{_safe_id(group)}",
                root_node_id=sorted(member_nodes)[0],
                node_ids=owned,
                motif=motif_label,
                critical=any(branch_by_node[member].critical for member in member_nodes),
                hard_constraints=[
                    "owned_delta_only",
                    "preserve_child_local_transforms",
                    motif_constraint,
                ],
            )
        )

    # Repeated canonical instances have the stronger ownership requirement, so
    # freeze those complete dependency branches before considering broader
    # semantic motifs. Building both lists eagerly made matched_nodes appear
    # empty to the semantic filter and assigned dining sets twice.
    for group, member_nodes in sorted(matching_sets.items()):
        add_motif_subtree(
            f"matching_set:{group}",
            group,
            member_nodes,
            "reuse_one_canonical_asset_for_matching_set",
        )
    for motif, member_nodes in sorted(semantic_motifs.items()):
        if member_nodes & matched_nodes:
            continue
        add_motif_subtree(
            f"semantic_motif:{motif}",
            motif,
            member_nodes,
            "compose_coherent_functional_cluster",
        )
    for branch in graph.branches:
        nodes = sorted(node_id for node_id in branch.node_ids if node_id not in architecture)
        if not nodes or set(nodes) <= matched_nodes:
            continue
        root = node_by_id[branch.root_node_id]
        motif = "support_subtree" if any(
            node_by_id[node].stage == "manipulation" for node in nodes
        ) else f"{root.stage}_motif"
        subtrees.append(
            PlanningSubtree(
                subtree_id=_safe_id(branch.branch_id),
                root_node_id=branch.root_node_id,
                node_ids=nodes,
                motif=motif,
                critical=branch.critical,
                hard_constraints=["owned_delta_only", "preserve_child_local_transforms"],
            )
        )
    return PlanningAgentOutput(
        graph_id=graph.graph_id,
        entity_ids=sorted(
            node.entity_id for node in graph.nodes if node.entity_id is not None
        ),
        subtrees=subtrees,
        planner_model=policy.agents[AgentRole.PLANNING].model,
        reasoning_effort="high",
        source="deterministic_fallback",
    )


def validate_planning_output(
    graph: SceneDependencyGraph,
    output: PlanningAgentOutput,
) -> PlanningAgentOutput:
    known = {node.node_id for node in graph.nodes}
    expected_entities = sorted(
        node.entity_id for node in graph.nodes if node.entity_id is not None
    )
    if output.graph_id != graph.graph_id:
        raise ValueError("Planning Agent changed graph_id")
    if sorted(output.entity_ids) != expected_entities:
        raise ValueError("Planning Agent changed the immutable task entity set")
    assigned = {node for subtree in output.subtrees for node in subtree.node_ids}
    if assigned != known:
        raise ValueError(
            "Planning Agent partition must cover the graph exactly; "
            f"missing={sorted(known - assigned)} foreign={sorted(assigned - known)}"
        )
    for subtree in output.subtrees:
        if subtree.root_node_id not in subtree.node_ids:
            raise ValueError(f"subtree {subtree.subtree_id} root is not owned by the subtree")
    owner = {
        node_id: subtree.subtree_id
        for subtree in output.subtrees
        for node_id in subtree.node_ids
    }
    architecture = {node.node_id for node in graph.nodes if node.kind == "architecture"}
    architecture_owners = {owner[node_id] for node_id in architecture}
    if len(architecture_owners) != 1:
        raise ValueError("architecture nodes must remain in one initial barrier subtree")
    architecture_owner = next(iter(architecture_owners))
    if any(
        node_id not in architecture and owner[node_id] == architecture_owner
        for node_id in known
    ):
        raise ValueError("the architecture barrier cannot own generated entity nodes")
    for node in graph.nodes:
        for parent_id in node.depends_on:
            if parent_id in architecture:
                continue
            if owner[node.node_id] != owner[parent_id]:
                raise ValueError(
                    "support dependency cannot cross ownership subtrees: "
                    f"{node.node_id} -> {parent_id}"
                )
    for group, members in _matching_set_nodes(graph).items():
        matching_owners = {owner[node_id] for node_id in members}
        if len(matching_owners) != 1:
            raise ValueError(
                f"matching_set {group} must remain in one motif ownership subtree"
            )
    for motif, members in _semantic_motif_nodes(graph).items():
        motif_owners = {owner[node_id] for node_id in members}
        if len(motif_owners) != 1:
            raise ValueError(
                f"semantic_motif {motif} must remain in one functional ownership subtree"
            )
    return output


def _planning_hash(output: PlanningAgentOutput) -> str:
    payload = json.dumps(output.model_dump(mode="json"), sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def build_agent_execution_plan(
    graph: SceneDependencyGraph,
    planning: PlanningAgentOutput,
    policy: AgentOrchestrationPolicy,
) -> AgentExecutionPlan:
    validate_planning_output(graph, planning)
    nodes = {node.node_id: node for node in graph.nodes}
    subtree_by_node = {
        node_id: subtree
        for subtree in planning.subtrees
        for node_id in subtree.node_ids
    }
    architecture_subtree_id = next(
        subtree.subtree_id
        for subtree in planning.subtrees
        if any(nodes[node_id].kind == "architecture" for node_id in subtree.node_ids)
    )
    tasks: list[AgentExecutionTask] = []
    for node in graph.nodes:
        subtree = subtree_by_node[node.node_id]
        if node.kind == "architecture" or node.execution in {"analytic", "native_usd", "external"}:
            role = AgentRole.ANALYTIC
            model_policy = None
        else:
            role = AgentRole.GENERATION
            model_policy = policy.agents[role]
        generation_dependencies = (
            [f"freeze:{architecture_subtree_id}"]
            if node.kind != "architecture"
            else [
                f"generate:{parent}"
                for parent in node.depends_on
                if nodes[parent].kind == "architecture"
            ]
        )
        tasks.append(
            AgentExecutionTask(
                task_id=f"generate:{node.node_id}",
                role=role,
                subtree_id=subtree.subtree_id,
                node_id=node.node_id,
                depends_on=generation_dependencies,
                resource_class=graph.scheduler.resource_class_by_stage[node.stage],
                owned_node_ids=[node.node_id],
                model=model_policy.model if model_policy else None,
                reasoning_effort=model_policy.reasoning_effort if model_policy else None,
                max_turns=model_policy.max_turns if model_policy else None,
            )
        )
    relation_ids_by_subtree: dict[str, list[str]] = defaultdict(list)
    for node in graph.nodes:
        subtree = subtree_by_node[node.node_id]
        for parent in node.depends_on:
            task_id = f"fit-local:{node.node_id}:to:{parent}"
            relation_ids_by_subtree[subtree.subtree_id].append(task_id)
            relation_role = (
                AgentRole.ANALYTIC
                if node.kind == "architecture" or node.execution == "native_usd"
                else AgentRole.LOCAL_RELATION
            )
            model_policy = (
                policy.agents[AgentRole.LOCAL_RELATION]
                if relation_role is AgentRole.LOCAL_RELATION
                else None
            )
            tasks.append(
                AgentExecutionTask(
                    task_id=task_id,
                    role=relation_role,
                    subtree_id=subtree.subtree_id,
                    node_id=node.node_id,
                    parent_id=parent,
                    depends_on=[f"generate:{parent}", f"generate:{node.node_id}"],
                    resource_class="local_relation",
                    owned_node_ids=[node.node_id],
                    preserves_local_subtree=True,
                    model=model_policy.model if model_policy else None,
                    reasoning_effort=model_policy.reasoning_effort if model_policy else None,
                    max_turns=model_policy.max_turns if model_policy else None,
                )
            )
    freeze_ids: list[str] = []
    for subtree in planning.subtrees:
        prerequisites = relation_ids_by_subtree[subtree.subtree_id] or [
            f"generate:{node_id}" for node_id in subtree.node_ids
        ]
        freeze_id = f"freeze:{subtree.subtree_id}"
        if subtree.subtree_id == "architecture":
            # The room shell is the initial deterministic barrier.  Its topology,
            # dimensions and connectivity are checked by the floor-plan tools; an
            # extra LLM critic here would add cost without owning a visual subtree.
            tasks.append(
                AgentExecutionTask(
                    task_id=freeze_id,
                    role=AgentRole.ANALYTIC,
                    subtree_id=subtree.subtree_id,
                    depends_on=sorted(prerequisites),
                    resource_class="cpu_postprocess",
                    owned_node_ids=subtree.node_ids,
                    preserves_local_subtree=True,
                )
            )
        else:
            critic_policy = policy.agents[AgentRole.LOCAL_CRITIC]
            critic_id = f"local-critic:{subtree.subtree_id}"
            tasks.extend([
                AgentExecutionTask(
                    task_id=critic_id,
                    role=AgentRole.LOCAL_CRITIC,
                    subtree_id=subtree.subtree_id,
                    depends_on=sorted(prerequisites),
                    resource_class="local_critic",
                    owned_node_ids=subtree.node_ids,
                    model=critic_policy.model,
                    reasoning_effort=critic_policy.reasoning_effort,
                    max_turns=critic_policy.max_turns,
                ),
                AgentExecutionTask(
                    task_id=freeze_id,
                    role=AgentRole.ANALYTIC,
                    subtree_id=subtree.subtree_id,
                    depends_on=[critic_id],
                    resource_class="cpu_postprocess",
                    owned_node_ids=subtree.node_ids,
                    preserves_local_subtree=True,
                ),
            ])
        freeze_ids.append(freeze_id)
    tasks.append(
        AgentExecutionTask(
            task_id="merge:world",
            role=AgentRole.DAG_ORCHESTRATOR,
            depends_on=sorted(freeze_ids),
            resource_class="cpu_postprocess",
            owned_node_ids=sorted(nodes),
            model=policy.agents[AgentRole.DAG_ORCHESTRATOR].model,
            reasoning_effort=policy.agents[AgentRole.DAG_ORCHESTRATOR].reasoning_effort,
            max_turns=policy.agents[AgentRole.DAG_ORCHESTRATOR].max_turns,
        )
    )
    global_policy = policy.agents[AgentRole.GLOBAL_CRITIC]
    tasks.append(
        AgentExecutionTask(
            task_id="global-critic:scene",
            role=AgentRole.GLOBAL_CRITIC,
            depends_on=["merge:world"],
            resource_class="local_critic",
            owned_node_ids=sorted(nodes),
            model=global_policy.model,
            reasoning_effort=global_policy.reasoning_effort,
            max_turns=global_policy.max_turns,
        )
    )
    return AgentExecutionPlan(
        graph_id=graph.graph_id,
        planning_sha256=_planning_hash(planning),
        tasks=tasks,
        max_concurrent_agent_runs=policy.concurrency(),
    )


def resolve_orchestration_mode(
    context_config: dict[str, Any],
    *,
    resuming_legacy_checkpoint: bool,
) -> tuple[AgentOrchestrationPolicy, dict[str, Any]]:
    overrides = context_config.get("agent_orchestration") or {}
    if not isinstance(overrides, dict):
        raise ValueError("scene_config.agent_orchestration must be an object")
    explicit = "mode" in overrides
    if resuming_legacy_checkpoint and not explicit:
        overrides = {**overrides, "mode": "legacy"}
    policy = load_agent_orchestration_policy(overrides=overrides)
    return policy, overrides
