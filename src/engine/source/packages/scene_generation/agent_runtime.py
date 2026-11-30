from __future__ import annotations

import base64
import inspect
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from packages.core.files import atomic_write_text
from packages.scene_generation.agent_executor import (
    AgentRuntimeContext,
    AgentTaskResult,
)
from packages.scene_generation.agent_orchestration import (
    AgentExecutionTask,
    AgentOrchestrationPolicy,
    AgentRole,
    PlanningAgentOutput,
    deterministic_planning_output,
    validate_planning_output,
)
from packages.scene_generation.dependency_graph import SceneDependencyGraph


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StructuredAgentOutput(_StrictModel):
    accepted: bool
    summary: str
    hard_gates_passed: bool = True
    critic_score: float | None = Field(default=None, ge=0, le=10)
    failure_signature: str | None = None
    constraints: list[str] = Field(default_factory=list)
    proposed_local_transform: dict[str, Any] | None = None
    violations: list[str] = Field(default_factory=list)
    repair_directive: dict[str, Any] | None = None


ROLE_INSTRUCTIONS: dict[AgentRole, str] = {
    AgentRole.GENERATION: (
        "Select or generate only the owned canonical assets. Preserve immutable entity IDs, "
        "metric scale, PBR materials, collision suitability, and write no foreign subtree state."
    ),
    AgentRole.LOCAL_RELATION: (
        "Audit only the declared child-to-parent relation against the supplied deterministic "
        "placement certificate and metric scene payload. The deterministic solver has already "
        "authored the transform: do not invent or propose a different transform, and do not "
        "claim an unapplied movement occurred. Accept a passed certificate unless a supplied, "
        "in-scope structured semantic constraint is measurably violated. Do not audit cross-subtree "
        "constraints omitted from this local payload, and do not replace an exact certificate "
        "measurement with an approximate axis-aligned bbox estimate. Preserve frozen descendants."
    ),
    AgentRole.LOCAL_CRITIC: (
        "Independently judge the owned subtree using the supplied analytic certificate and local "
        "views. Reject floating, penetration, unstable contact, wrong identity, scale, PBR, or "
        "unreachable task geometry. A deterministic placement certificate plus a collision-backed "
        "inferred or authored support surface is sufficient static-support evidence; require a "
        "simulation physics certificate only for manipulated rigid bodies. Do not request an "
        "unapplied transform. Other parallel furniture subtrees are intentionally absent from "
        "local views: never penalize the owned subtree for missing foreign entities, global room "
        "completeness, or relationships owned by another subtree. Return a numeric critic_score "
        "for the owned subtree. A score below the configured threshold is a rejection."
    ),
    AgentRole.DAG_ORCHESTRATOR: (
        "Audit only the supplied deterministic merge evidence: content hashes, ownership, frozen "
        "dependency checkpoints, and the world-geometry certificate. Do not require global-critic, "
        "robot-route, preview, portable-package, or major artifacts because those are downstream of "
        "this merge task. Do not propose geometry, scaling, semantic, or layout changes here. Reject "
        "only a measurable merge-provenance or ownership violation in the supplied evidence."
    ),
    AgentRole.GLOBAL_CRITIC: (
        "Judge the merged scene for cross-subtree collision, task semantics, robot circulation, "
        "asset identity, visual coherence, domain completeness, asset detail, PBR material realism, "
        "and available physics evidence. Score geometry/contact, task clarity/circulation, "
        "room-domain completeness, asset shape/detail fidelity, material/texture realism, and "
        "lighting/composition independently; critic_score must equal the lowest dimension, not an "
        "average. Upstream branch scores are provenance only and must not override defects visible "
        "in the final views. Reject an empty or showroom-like room containing only isolated task "
        "anchors when the prompt requests a functional kitchen, workshop, bar, or similar domain. "
        "Reject blank placeholder panels, repeated low-detail boxes, stretched or missing textures, "
        "flat indistinguishable materials, weak contact shadows, missing required domain fixtures, "
        "or final views that do not make task-critical entities recognizable. Put stable affected "
        "entity IDs in repair_directive.entities when known so checkpoint repair stays local. Audit "
        "only artifacts declared available in the supplied deterministic evidence. The configured "
        "release threshold is scene_payload.global_critic_threshold; set accepted and "
        "hard_gates_passed true whenever the lowest score meets that threshold and no severe "
        "failure exists. Do not silently apply an older 7.5 threshold. Do not require "
        "preview, major, portable-package, or final robot-runtime certificates that are produced "
        "after this task."
    ),
}


def _agents_sdk() -> tuple[Any, Any, Any]:
    try:
        from agents import (
            Agent,
            ModelSettings,
            RunConfig,
            Runner,
            set_default_openai_api,
            trace,
        )
    except ImportError as error:  # pragma: no cover - core dev env intentionally excludes SDK
        raise RuntimeError(
            "dag_agents mode requires the SceneSmith runtime with openai-agents installed"
        ) from error
    agents_api = os.environ.get("RHG_OPENAI_AGENTS_API", "responses").strip().lower()
    if agents_api == "chat_completions":
        set_default_openai_api("chat_completions")
    elif agents_api != "responses":
        raise ValueError(
            "RHG_OPENAI_AGENTS_API must be 'responses' or 'chat_completions'"
        )
    return Agent, ModelSettings, (RunConfig, Runner, trace)


def _compatible_output_schema(output_type: type[BaseModel]) -> Any:
    """Allow mapping-valued fields with Agents SDK strict structured outputs.

    ``StructuredAgentOutput`` intentionally carries extensible transform and repair
    mappings.  Those cannot be represented by the SDK's strict JSON-schema subset,
    so make the relaxation explicit instead of failing every DAG role at startup.
    Pydantic still validates the returned value before it is persisted.
    """

    try:
        from agents import AgentOutputSchema
    except ImportError as error:  # pragma: no cover - guarded by _agents_sdk in runtime
        raise RuntimeError(
            "dag_agents mode requires AgentOutputSchema from openai-agents"
        ) from error
    return AgentOutputSchema(output_type, strict_json_schema=False)


async def run_planning_agent(
    graph: SceneDependencyGraph,
    policy: AgentOrchestrationPolicy,
    *,
    output_path: Path,
    design_prompt: str | None = None,
    blueprint_path: Path | None = None,
    blueprint_analysis: dict[str, Any] | None = None,
) -> PlanningAgentOutput:
    """Run the high-reasoning planner with a deterministic, immutable partition seed."""

    Agent, ModelSettings, runtime = _agents_sdk()
    RunConfig, Runner, trace = runtime
    seed = deterministic_planning_output(graph, policy)
    model_policy = policy.agents[AgentRole.PLANNING]
    agent = Agent(
        name="RoboHouseGen Planning Agent",
        model=model_policy.model,
        model_settings=ModelSettings(
            reasoning={"effort": model_policy.reasoning_effort},
            parallel_tool_calls=True,
        ),
        output_type=PlanningAgentOutput,
        instructions=(
            "Partition the immutable scene dependency graph into hybrid support/motif subtrees. "
            "You may improve motif labels and hard constraints, but must preserve graph_id, every "
            "entity ID, every graph node exactly once, dependency semantics, and subtree "
            "ownership. Entities sharing attributes.matching_set are one repeated-instance motif "
            "and must remain together in the seeded motif subtree; do not split them into one "
            "Agent session per instance. Entities sharing attributes.semantic_motif are one "
            "functional cluster and must also remain in one seeded subtree. "
            "Return only the structured output."
        ),
    )
    planning_text = (
        "Immutable graph:\n"
        + graph.model_dump_json(indent=2)
        + "\nValidated partition seed:\n"
        + seed.model_dump_json(indent=2)
    )
    if design_prompt is not None or blueprint_analysis is not None:
        planning_text += (
            "\nFrozen top-level design context. Use it to refine constraints and motif labels; "
            "it does not authorize any graph topology change.\n"
            + json.dumps(
                {
                    "original_prompt": design_prompt,
                    "blueprint_analysis": blueprint_analysis,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    planning_input: str | list[dict[str, Any]] = planning_text
    if blueprint_path is not None:
        suffix = blueprint_path.suffix.casefold()
        mime_type = "image/png" if suffix == ".png" else "image/jpeg"
        image_url = (
            f"data:{mime_type};base64,"
            + base64.b64encode(blueprint_path.read_bytes()).decode("ascii")
        )
        planning_input = [
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": planning_text},
                    {
                        "type": "input_image",
                        "image_url": image_url,
                        "detail": "high",
                    },
                ],
            }
        ]
    with trace(
        "RoboHouseGen Planning Agent",
        metadata={"graph_id": graph.graph_id, "role": "planning"},
    ) as workflow_trace:
        result = await Runner.run(
            agent,
            input=planning_input,
            max_turns=model_policy.max_turns,
            run_config=RunConfig(
                workflow_name="RoboHouseGen Planning Agent",
                trace_include_sensitive_data=False,
                trace_metadata={"graph_id": graph.graph_id, "role": "planning"},
            ),
        )
    output = result.final_output
    if not isinstance(output, PlanningAgentOutput):
        output = PlanningAgentOutput.model_validate(output)
    output = output.model_copy(
        update={
            "planner_model": model_policy.model,
            "reasoning_effort": "high",
            "source": "agent",
            "trace_id": workflow_trace.trace_id,
        }
    )
    validate_planning_output(graph, output)
    atomic_write_text(output_path, output.model_dump_json(indent=2) + "\n")
    return output


class OpenAIAgentRoleHandler:
    """Independent Runner handler for one DAG task; no session is shared across tasks."""

    def __init__(self, policy: AgentOrchestrationPolicy) -> None:
        self.policy = policy

    @staticmethod
    def _runner_input(
        task: AgentExecutionTask,
        context: AgentRuntimeContext,
    ) -> str | list[dict[str, Any]]:
        payload = json.dumps(
            {
                "task": task.model_dump(mode="json"),
                "task_payload": context.task_payload,
                "scene_payload": context.scene_payload,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        if task.role not in {AgentRole.LOCAL_CRITIC, AgentRole.GLOBAL_CRITIC}:
            return payload
        if task.role is AgentRole.GLOBAL_CRITIC:
            views = context.scene_payload.get("final_critic_views") or []
        else:
            views = []
            evidence = context.scene_payload.get("deterministic_task_evidence") or {}
            artifact_payloads = evidence.get("artifact_payloads") or {}
            seen: set[Path] = set()
            for artifact in artifact_payloads.values():
                if not isinstance(artifact, dict):
                    continue
                for record in artifact.get("score_evidence") or []:
                    if not isinstance(record, dict) or not isinstance(record.get("path"), str):
                        continue
                    score_path = context.output_root / "upstream" / record["path"]
                    image_paths = sorted(
                        score_path.parent.glob("*.png"),
                        key=lambda path: (
                            "top" not in path.name.casefold(),
                            "side" not in path.name.casefold(),
                            path.name,
                        ),
                    )
                    for image_path in image_paths:
                        resolved = image_path.resolve()
                        if resolved in seen:
                            continue
                        seen.add(resolved)
                        views.append(
                            {
                                "path": resolved.relative_to(context.output_root.resolve()).as_posix()
                            }
                        )
                        if len(views) >= 3:
                            break
                    if len(views) >= 3:
                        break
                if len(views) >= 3:
                    break
        content: list[dict[str, Any]] = [{"type": "input_text", "text": payload}]
        output_root = context.output_root.resolve()
        for record in views:
            if not isinstance(record, dict) or not isinstance(record.get("path"), str):
                continue
            path = (context.output_root / record["path"]).resolve()
            try:
                path.relative_to(output_root)
            except ValueError as error:
                raise ValueError(f"critic view escapes output root: {path}") from error
            if not path.is_file() or path.suffix.casefold() not in {".png", ".jpg", ".jpeg"}:
                raise FileNotFoundError(f"missing final critic view: {path}")
            media_type = "image/png" if path.suffix.casefold() == ".png" else "image/jpeg"
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            content.append(
                {
                    "type": "input_image",
                    "image_url": f"data:{media_type};base64,{encoded}",
                    "detail": "high",
                }
            )
        if len(content) == 1:
            raise RuntimeError(f"{task.role.value} requires critic views")
        return [{"role": "user", "content": content}]

    async def __call__(
        self,
        task: AgentExecutionTask,
        context: AgentRuntimeContext,
    ) -> AgentTaskResult:
        if task.role == AgentRole.ANALYTIC:
            raise ValueError("analytic tasks require deterministic tool handlers")
        Agent, ModelSettings, runtime = _agents_sdk()
        RunConfig, Runner, trace = runtime
        model_policy = self.policy.agents[task.role]
        agent = Agent(
            name=f"RoboHouseGen {task.role.value} {task.task_id}",
            model=model_policy.model,
            model_settings=ModelSettings(
                reasoning={"effort": model_policy.reasoning_effort},
                parallel_tool_calls=True,
            ),
            output_type=_compatible_output_schema(StructuredAgentOutput),
            instructions=ROLE_INSTRUCTIONS[task.role],
        )
        with trace(
            f"RoboHouseGen {task.role.value}",
            metadata={
                "task_id": task.task_id,
                "subtree_id": task.subtree_id or "global",
            },
        ) as workflow_trace:
            result = await Runner.run(
                agent,
                input=self._runner_input(task, context),
                max_turns=model_policy.max_turns,
                run_config=RunConfig(
                    workflow_name=f"RoboHouseGen {task.role.value}",
                    trace_include_sensitive_data=False,
                    trace_metadata={
                        "task_id": task.task_id,
                        "subtree_id": task.subtree_id or "global",
                    },
                ),
            )
        output = result.final_output
        if not isinstance(output, StructuredAgentOutput):
            output = StructuredAgentOutput.model_validate(output)
        artifact_dir = context.output_root / "agent_outputs"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        artifact = artifact_dir / f"{task.task_id.replace(':', '__')}.json"
        atomic_write_text(artifact, output.model_dump_json(indent=2) + "\n")
        import hashlib

        relative = artifact.relative_to(context.output_root).as_posix()
        usage = getattr(getattr(result, "context_wrapper", None), "usage", None)
        return AgentTaskResult(
            accepted=output.accepted,
            summary=output.summary,
            artifacts={relative: hashlib.sha256(artifact.read_bytes()).hexdigest()},
            critic_score=output.critic_score,
            hard_gates_passed=output.hard_gates_passed,
            failure_signature=output.failure_signature,
            metrics={
                "violation_count": len(output.violations),
                "llm_requests": int(getattr(usage, "requests", 0) or 0),
                "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
                "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
            },
            trace_id=workflow_trace.trace_id,
        )


class EvidenceBoundAgentHandler:
    """Require both an independent Agent decision and deterministic scene evidence."""

    def __init__(
        self,
        policy: AgentOrchestrationPolicy,
        evidence_handler: Callable[[AgentExecutionTask, AgentRuntimeContext], AgentTaskResult],
        *,
        agent_handler: Callable[
            [AgentExecutionTask, AgentRuntimeContext], AgentTaskResult | Any
        ]
        | None = None,
    ) -> None:
        self.agent = agent_handler or OpenAIAgentRoleHandler(policy)
        self.evidence_handler = evidence_handler

    async def __call__(
        self,
        task: AgentExecutionTask,
        context: AgentRuntimeContext,
    ) -> AgentTaskResult:
        evidence_result = self.evidence_handler(task, context)
        if not evidence_result.accepted or not evidence_result.hard_gates_passed:
            return evidence_result.model_copy(
                update={
                    "metrics": {
                        **evidence_result.metrics,
                        "deterministic_short_circuit": True,
                        "llm_requests": 0,
                    }
                }
            )

        evidence_payloads: dict[str, Any] = {}
        for relative in evidence_result.artifacts:
            artifact = context.output_root / relative
            if artifact.suffix != ".json" or not artifact.is_file():
                continue
            try:
                evidence_payloads[relative] = json.loads(artifact.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
        audit_context = context.model_copy(deep=True)
        if task.role in {AgentRole.LOCAL_RELATION, AgentRole.LOCAL_CRITIC}:
            relevant_ids = {
                value
                for value in [task.node_id, task.parent_id, *task.owned_node_ids]
                if value
            }
            constraints = audit_context.scene_payload.get("semantic_constraints") or []
            audit_context.scene_payload["semantic_constraints"] = [
                constraint
                for constraint in constraints
                if isinstance(constraint, dict)
                and {
                    str(constraint.get("subject") or ""),
                    str(constraint.get("object") or ""),
                }
                <= relevant_ids
            ]
            world_certificate = audit_context.scene_payload.get(
                "world_geometry_certificate"
            )
            if isinstance(world_certificate, dict):
                world_certificate["semantic_constraints"] = [
                    constraint
                    for constraint in world_certificate.get("semantic_constraints") or []
                    if isinstance(constraint, dict)
                    and {
                        str(constraint.get("subject") or ""),
                        str(constraint.get("object") or ""),
                    }
                    <= relevant_ids
                ]
        audit_context.scene_payload["deterministic_task_evidence"] = {
            "result": evidence_result.model_dump(mode="json"),
            "artifact_payloads": evidence_payloads,
            "contract": (
                "This evidence was generated before the Agent audit and is authoritative for the "
                "current DAG task. Do not require artifacts produced by downstream tasks. "
                "Entities listed in downstream_physics_entity_ids intentionally receive rigid-body, "
                "mass and convex-hull collision authoring in BenchmarkPackager after this DAG; "
                "their missing upstream physics certificate is not a current-task failure."
            ),
        }
        agent_value = self.agent(task, audit_context)
        agent_result = await agent_value if inspect.isawaitable(agent_value) else agent_value
        accepted = agent_result.accepted and evidence_result.accepted
        hard_gates = agent_result.hard_gates_passed and evidence_result.hard_gates_passed
        # The structured Agent can correctly describe acceptance at a per-case
        # threshold yet an SDK coercion from an older prompt/schema may retain a
        # stale rejection boolean. Reconcile only this narrow, auditable case.
        configured_threshold = context.scene_payload.get("global_critic_threshold")
        threshold_acceptance = bool(
            task.role is AgentRole.GLOBAL_CRITIC
            and isinstance(configured_threshold, (int, float))
            and agent_result.critic_score is not None
            and agent_result.critic_score >= float(configured_threshold)
            and evidence_result.accepted
            and evidence_result.hard_gates_passed
            and not agent_result.failure_signature
            and agent_result.summary.lstrip().casefold().startswith("accepted")
        )
        if threshold_acceptance:
            accepted = True
            hard_gates = True
        artifacts = {**agent_result.artifacts, **evidence_result.artifacts}
        scores = [
            value
            for value in (evidence_result.critic_score, agent_result.critic_score)
            if value is not None
        ]
        score = min(scores) if scores else None
        signature = None if threshold_acceptance else (
            evidence_result.failure_signature or agent_result.failure_signature
        )
        return AgentTaskResult(
            accepted=accepted,
            hard_gates_passed=hard_gates,
            summary=f"Agent: {agent_result.summary}; deterministic gate: {evidence_result.summary}",
            artifacts=artifacts,
            metrics={
                **agent_result.metrics,
                **evidence_result.metrics,
            },
            critic_score=score,
            failure_signature=signature,
            resource_lease=agent_result.resource_lease,
            trace_id=agent_result.trace_id,
        )
