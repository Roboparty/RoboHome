from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import random
import time
import traceback
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from packages.core.files import atomic_write_text
from packages.scene_generation.agent_orchestration import (
    AgentExecutionPlan,
    AgentExecutionTask,
    AgentOrchestrationPolicy,
    AgentRole,
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentTaskResult(_StrictModel):
    accepted: bool = True
    summary: str
    artifacts: dict[str, str] = Field(default_factory=dict)
    metrics: dict[str, float | int | bool | str | None] = Field(default_factory=dict)
    critic_score: float | None = Field(default=None, ge=0, le=10)
    hard_gates_passed: bool = True
    failure_signature: str | None = None
    resource_lease: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    trace_id: str | None = None


class AgentTaskRecord(_StrictModel):
    task_id: str
    agent_id: str
    role: AgentRole
    subtree_id: str | None = None
    status: Literal["pending", "running", "complete", "failed", "blocked", "reused"] = "pending"
    model: str | None = None
    reasoning_effort: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    owned_node_ids: list[str] = Field(default_factory=list)
    resource_class: str
    resource_lease: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    started_unix: float | None = None
    completed_unix: float | None = None
    duration_s: float | None = None
    attempt_count: int = 0
    input_sha256: str
    output_sha256: str | None = None
    result: AgentTaskResult | None = None
    error: str | None = None


class AgentExecutionLedger(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    graph_id: str
    plan_sha256: str
    status: Literal["running", "complete", "failed"] = "running"
    started_unix: float
    completed_unix: float | None = None
    max_concurrent_agent_runs: int
    max_observed_concurrency: int = 0
    records: dict[str, AgentTaskRecord]


class AgentRuntimeContext(_StrictModel):
    output_root: Path
    task_payload: dict[str, Any] = Field(default_factory=dict)
    scene_payload: dict[str, Any] = Field(default_factory=dict)


AgentHandler = Callable[
    [AgentExecutionTask, AgentRuntimeContext],
    AgentTaskResult | Awaitable[AgentTaskResult],
]


class RepeatedFailureSignature(RuntimeError):
    """A deterministic local failure repeated enough times to require orchestration."""


class AgentDecisionRejected(RuntimeError):
    """A completed Agent decision rejected immutable evidence.

    Retrying the same semantic decision without changing its input cannot repair the
    scene.  It only spends another API call and can make the ledger nondeterministic
    when a later sample disagrees with the first one.  Transient transport failures
    remain covered by the API retry loop; semantic rejection returns to the DAG
    orchestrator immediately.
    """


def _json_sha256(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(payload).hexdigest()


def _plan_sha256(plan: AgentExecutionPlan) -> str:
    return _json_sha256(plan.model_dump(mode="json"))


def _task_input_sha256(
    task: AgentExecutionTask,
    plan: AgentExecutionPlan,
    context: AgentRuntimeContext,
) -> str:
    scene_payload = dict(context.scene_payload)
    if task.role is AgentRole.GLOBAL_CRITIC:
        # Eevee can produce byte-different PNGs for an unchanged USD.  Keep the
        # image hashes in the runtime payload for audit, but key checkpoint reuse
        # to stable scene evidence so an interrupted global repair does not spend
        # another model call merely because the same views were re-rendered.
        views = scene_payload.get("final_critic_views")
        if isinstance(views, list):
            scene_payload["final_critic_views"] = [
                {"path": view.get("path")} if isinstance(view, dict) and view.get("path") else view
                for view in views
            ]
    else:
        # Merged-scene images are not inputs to upstream subtree work. Excluding
        # them prevents render noise from invalidating every recovery checkpoint.
        scene_payload.pop("final_critic_views", None)
    return _json_sha256(
        {
            "task": task.model_dump(mode="json"),
            "planning_sha256": plan.planning_sha256,
            "task_payload": context.task_payload,
            "scene_payload": scene_payload,
        }
    )


def _checkpoint_path(root: Path, task_id: str) -> Path:
    safe = task_id.replace(":", "__").replace("/", "_")
    return root / "agent_checkpoints" / f"{safe}.json"


def _artifact_hashes_valid(root: Path, result: AgentTaskResult) -> bool:
    for relative, expected_hash in result.artifacts.items():
        path = root / relative
        if not path.is_file():
            return False
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != expected_hash:
            return False
    return True


def _persist_ledger(path: Path, ledger: AgentExecutionLedger) -> None:
    atomic_write_text(path, ledger.model_dump_json(indent=2) + "\n")


def _persist_checkpoint(
    path: Path,
    record: AgentTaskRecord,
) -> None:
    atomic_write_text(path, record.model_dump_json(indent=2) + "\n")


def _load_reusable_record(
    task: AgentExecutionTask,
    *,
    input_sha256: str,
    output_root: Path,
) -> AgentTaskRecord | None:
    path = _checkpoint_path(output_root, task.task_id)
    if not path.is_file():
        return None
    try:
        record = AgentTaskRecord.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    reusable_rejected_global = False
    if (
        record.result is not None
        and task.role is AgentRole.GLOBAL_CRITIC
        and not record.result.accepted
        and record.result.failure_signature
    ):
        for relative in record.result.artifacts:
            if not relative.startswith("agent_outputs/") or not relative.endswith(".json"):
                continue
            try:
                payload = json.loads((output_root / relative).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(payload, dict) and isinstance(
                payload.get("proposed_local_transform"), dict
            ):
                reusable_rejected_global = True
                break
    if (
        record.task_id != task.task_id
        or record.input_sha256 != input_sha256
        or record.status not in {"complete", "reused"}
        or record.result is None
        or (
            (not record.result.accepted or not record.result.hard_gates_passed)
            and not reusable_rejected_global
        )
        or not _artifact_hashes_valid(output_root, record.result)
    ):
        return None
    return record.model_copy(update={"status": "reused", "error": None})


async def execute_agent_plan(
    plan: AgentExecutionPlan,
    handlers: dict[AgentRole, AgentHandler],
    *,
    context: AgentRuntimeContext,
    policy: AgentOrchestrationPolicy,
    ledger_path: Path | None = None,
    resume: bool = True,
) -> AgentExecutionLedger:
    """Execute the Agent DAG with real task state, bounded concurrency and checkpoints."""

    ledger_path = ledger_path or context.output_root / "agent_execution_ledger.json"
    context.output_root.mkdir(parents=True, exist_ok=True)
    records: dict[str, AgentTaskRecord] = {}
    for task in plan.tasks:
        input_hash = _task_input_sha256(task, plan, context)
        reused = (
            _load_reusable_record(task, input_sha256=input_hash, output_root=context.output_root)
            if resume
            else None
        )
        records[task.task_id] = reused or AgentTaskRecord(
            task_id=task.task_id,
            agent_id=f"{task.role.value}:{task.subtree_id or task.task_id}",
            role=task.role,
            subtree_id=task.subtree_id,
            model=task.model,
            reasoning_effort=task.reasoning_effort,
            depends_on=task.depends_on,
            owned_node_ids=task.owned_node_ids,
            resource_class=task.resource_class,
            input_sha256=input_hash,
        )
    ledger = AgentExecutionLedger(
        graph_id=plan.graph_id,
        plan_sha256=_plan_sha256(plan),
        started_unix=time.time(),
        max_concurrent_agent_runs=plan.max_concurrent_agent_runs,
        records=records,
    )
    _persist_ledger(ledger_path, ledger)
    semaphore = asyncio.Semaphore(plan.max_concurrent_agent_runs)
    resource_semaphores = {
        name: asyncio.Semaphore(resource.slots)
        for name, resource in policy.resource_classes.items()
    }
    record_lock = asyncio.Lock()
    active = 0

    async def run_one(task: AgentExecutionTask) -> None:
        nonlocal active
        record = records[task.task_id]
        if record.status == "reused":
            return
        handler = handlers.get(task.role)
        if handler is None:
            raise KeyError(f"no Agent handler registered for role {task.role}")
        retry = policy.api
        resource_semaphore = resource_semaphores.get(task.resource_class)
        if resource_semaphore is None:
            resource_semaphore = asyncio.Semaphore(plan.max_concurrent_agent_runs)
        async with semaphore, resource_semaphore:
            async with record_lock:
                active += 1
                ledger.max_observed_concurrency = max(ledger.max_observed_concurrency, active)
                record.status = "running"
                record.started_unix = time.time()
                resource_policy = policy.resource_classes.get(task.resource_class)
                record.resource_lease = {
                    "resource_class": task.resource_class,
                    "kind": resource_policy.kind if resource_policy else "unclassified",
                    "slot_limit": (
                        resource_policy.slots if resource_policy else plan.max_concurrent_agent_runs
                    ),
                }
                _persist_ledger(ledger_path, ledger)
            try:
                last_error: BaseException | None = None
                for attempt in range(retry.max_retries + 1):
                    record.attempt_count = attempt + 1
                    try:
                        value = handler(task, context)
                        if inspect.isawaitable(value):
                            timeout_s = (
                                policy.agents[task.role].timeout_s
                                if task.role in policy.agents
                                else 900.0
                            )
                            result = await asyncio.wait_for(value, timeout=timeout_s)
                        else:
                            result = value
                        record.result = result
                        global_quality_rejection = (
                            task.role is AgentRole.GLOBAL_CRITIC and result.critic_score is not None
                        )
                        if (
                            not result.accepted or not result.hard_gates_passed
                        ) and not global_quality_rejection:
                            signature = result.failure_signature or "agent_output_rejected"
                            record.result = result
                            raise AgentDecisionRejected(
                                f"task {task.task_id} rejected with signature {signature}"
                            )
                        critic_threshold = policy.local_optimizer.critic_min_score
                        if task.role is AgentRole.GLOBAL_CRITIC:
                            configured_threshold = context.scene_payload.get(
                                "global_critic_threshold"
                            )
                            if isinstance(configured_threshold, (int, float)) and not isinstance(
                                configured_threshold, bool
                            ):
                                critic_threshold = float(configured_threshold)
                        if task.role in {AgentRole.LOCAL_CRITIC, AgentRole.GLOBAL_CRITIC} and (
                            result.critic_score is None
                            or result.critic_score < critic_threshold
                        ):
                            signature = (
                                "critic_score_missing"
                                if result.critic_score is None
                                else f"critic_below_threshold:{result.critic_score}"
                            )
                            record.result = result.model_copy(
                                update={
                                    "accepted": False,
                                    "hard_gates_passed": False,
                                    "failure_signature": signature,
                                }
                            )
                            result = record.result
                            if task.role is not AgentRole.GLOBAL_CRITIC:
                                raise AgentDecisionRejected(
                                    f"task {task.task_id} critic score "
                                    f"{result.critic_score} is missing or below "
                                    f"{critic_threshold}"
                                )
                        if result.resource_lease:
                            record.resource_lease.update(result.resource_lease)
                        record.output_sha256 = _json_sha256(result.model_dump(mode="json"))
                        record.status = "complete"
                        actual_started = result.metrics.get("actual_agent_started_unix")
                        actual_completed = result.metrics.get("actual_agent_completed_unix")
                        if isinstance(actual_started, (int, float)) and isinstance(
                            actual_completed, (int, float)
                        ):
                            record.started_unix = float(actual_started)
                            record.completed_unix = float(actual_completed)
                        else:
                            record.completed_unix = time.time()
                        record.duration_s = round(
                            record.completed_unix - (record.started_unix or 0.0), 6
                        )
                        _persist_checkpoint(
                            _checkpoint_path(context.output_root, task.task_id), record
                        )
                        return
                    except BaseException as error:  # noqa: BLE001 - persisted below
                        last_error = error
                        if (
                            isinstance(error, (AgentDecisionRejected, RepeatedFailureSignature))
                            or attempt >= retry.max_retries
                        ):
                            raise
                        delay = min(
                            retry.max_backoff_s,
                            retry.initial_backoff_s * (2**attempt),
                        ) + random.uniform(0, retry.jitter_s)
                        await asyncio.sleep(delay)
                raise AssertionError(last_error)
            except BaseException as error:  # noqa: BLE001 - ledger is the audit authority
                record.status = "failed"
                record.completed_unix = time.time()
                record.duration_s = round(record.completed_unix - (record.started_unix or 0.0), 6)
                record.error = "".join(traceback.format_exception_only(type(error), error)).strip()
                raise
            finally:
                async with record_lock:
                    active -= 1
                    _persist_ledger(ledger_path, ledger)

    by_id = {task.task_id: task for task in plan.tasks}
    pending = {
        task.task_id
        for task in plan.tasks
        if records[task.task_id].status not in {"complete", "reused"}
    }
    running: dict[str, asyncio.Task[None]] = {}
    failed = False
    while pending or running:
        ready = sorted(
            task_id
            for task_id in pending
            if all(
                records[dependency].status in {"complete", "reused"}
                for dependency in by_id[task_id].depends_on
            )
        )
        for task_id in ready:
            pending.remove(task_id)
            running[task_id] = asyncio.create_task(
                run_one(by_id[task_id]), name=f"rhg-agent-{task_id}"
            )
        if not running:
            for task_id in pending:
                records[task_id].status = "blocked"
                records[task_id].error = "dependency failed or no ready task"
            failed = bool(pending)
            break
        done, _ = await asyncio.wait(running.values(), return_when=asyncio.FIRST_COMPLETED)
        for future in done:
            task_id = next(key for key, value in running.items() if value is future)
            del running[task_id]
            try:
                await future
            except BaseException:  # noqa: BLE001 - sibling subtrees may finish cleanly
                failed = True
        if failed:
            failed_dependencies = {
                task_id for task_id, record in records.items() if record.status == "failed"
            }
            for task_id in list(pending):
                if any(
                    dependency in failed_dependencies or records[dependency].status == "blocked"
                    for dependency in by_id[task_id].depends_on
                ):
                    records[task_id].status = "blocked"
                    records[task_id].error = "upstream Agent task failed"
                    pending.remove(task_id)
    if running:
        await asyncio.gather(*running.values(), return_exceptions=True)
    ledger.completed_unix = time.time()
    unique_intervals: dict[str, tuple[float, float]] = {}
    for record in records.values():
        if record.started_unix is None or record.completed_unix is None:
            continue
        actual_ids = (
            str(record.result.metrics.get("actual_agent_run_ids", ""))
            if record.result is not None
            else ""
        )
        keys = [value for value in actual_ids.split(",") if value] or [record.task_id]
        for key in keys:
            unique_intervals[key] = (
                float(record.started_unix),
                float(record.completed_unix),
            )
    events = sorted(
        [(started, 1) for started, _ in unique_intervals.values()]
        + [(completed, -1) for _, completed in unique_intervals.values()],
        key=lambda item: (item[0], item[1]),
    )
    interval_active = 0
    for _, delta in events:
        interval_active += delta
        ledger.max_observed_concurrency = max(ledger.max_observed_concurrency, interval_active)
    ledger.status = (
        "failed"
        if any(record.status in {"failed", "blocked"} for record in records.values())
        else "complete"
    )
    _persist_ledger(ledger_path, ledger)
    if ledger.status == "failed":
        failures = {
            task_id: record.error
            for task_id, record in records.items()
            if record.status in {"failed", "blocked"}
        }
        raise RuntimeError(f"Agent execution DAG failed: {failures}")
    return ledger


def project_ledger_to_dependency_plan(
    dependency_plan: dict[str, Any],
    ledger: AgentExecutionLedger,
) -> dict[str, Any]:
    """Project actual Agent evidence without manufacturing completion statuses."""

    projected = dict(dependency_plan)
    projected["agent_execution_ledger"] = "agent_execution_ledger.json"
    projected["agent_execution_status"] = ledger.status
    for task in projected.get("tasks", []):
        task_id = str(task.get("task_id", ""))
        node_id = str(task.get("node_id") or "")
        if task_id == "compose:world":
            candidates = [ledger.records["merge:world"]] if "merge:world" in ledger.records else []
        elif task_id.startswith("fit-local:"):
            candidates = [
                record
                for record in ledger.records.values()
                if record.task_id.startswith(f"fit-local:{node_id}:to:")
            ]
        elif task_id.startswith("freeze:"):
            candidates = [
                record
                for record in ledger.records.values()
                if record.task_id.startswith("freeze:") and node_id in record.owned_node_ids
            ]
        else:
            candidates = [record for record in ledger.records.values() if record.task_id == task_id]
        if not candidates:
            task["status"] = "unmapped"
            continue
        statuses = {record.status for record in candidates}
        task["status"] = (
            "failed"
            if "failed" in statuses
            else "blocked"
            if "blocked" in statuses
            else "complete"
            if statuses <= {"complete", "reused"}
            else "running"
            if "running" in statuses
            else "pending"
        )
        task["agent_task_ids"] = [record.task_id for record in candidates]
        task["evidence_sha256"] = [record.output_sha256 for record in candidates]
    for branch in projected.get("branches", []):
        node_ids = set(branch.get("node_ids") or [])
        candidates = [
            record for record in ledger.records.values() if node_ids & set(record.owned_node_ids)
        ]
        branch["status"] = (
            "complete"
            if candidates and all(record.status in {"complete", "reused"} for record in candidates)
            else "failed"
            if any(record.status in {"failed", "blocked"} for record in candidates)
            else "pending"
        )
    projected["status"] = ledger.status
    projected["completed_unix"] = ledger.completed_unix
    return projected
