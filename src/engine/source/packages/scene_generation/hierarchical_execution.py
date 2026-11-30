from __future__ import annotations

import math
import os
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.scene_generation.dependency_graph import SceneDependencyGraph


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RigidTransform(_StrictModel):
    """Child pose expressed in its parent's stable local coordinate frame."""

    translation_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation_xyzw: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)

    @model_validator(mode="after")
    def normalize_rotation(self) -> RigidTransform:
        norm = math.sqrt(sum(value * value for value in self.rotation_xyzw))
        if norm <= 1.0e-12:
            raise ValueError("rotation quaternion must be non-zero")
        self.rotation_xyzw = tuple(value / norm for value in self.rotation_xyzw)
        return self


class HierarchicalExecutionTask(_StrictModel):
    task_id: str
    kind: Literal["generate_node", "fit_local_relation", "freeze_subtree", "compose_world"]
    node_id: str | None = None
    parent_id: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    resource_class: str
    preserves_local_subtree: bool = False


class HierarchicalExecutionPlan(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    graph_id: str
    coordinate_semantics: Literal["parent_local_recursive"] = "parent_local_recursive"
    tasks: list[HierarchicalExecutionTask]
    placement_parents: dict[str, str | None]
    constraint_parents: dict[str, list[str]]
    max_parallel_tasks: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_dependencies(self) -> HierarchicalExecutionPlan:
        ids = [task.task_id for task in self.tasks]
        if len(ids) != len(set(ids)):
            raise ValueError("hierarchical execution task IDs must be unique")
        missing = {
            dependency
            for task in self.tasks
            for dependency in task.depends_on
            if dependency not in set(ids)
        }
        if missing:
            raise ValueError(f"hierarchical execution plan has missing tasks: {sorted(missing)}")
        return self


class HierarchicalTaskRecord(_StrictModel):
    task_id: str
    status: Literal["pending", "running", "complete", "failed"] = "pending"
    resource_class: str
    started_unix: float | None = None
    completed_unix: float | None = None
    duration_s: float | None = None
    worker: str | None = None
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class HierarchicalExecutionLedger(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    graph_id: str
    started_unix: float
    completed_unix: float | None = None
    status: Literal["running", "complete", "failed"] = "running"
    records: dict[str, HierarchicalTaskRecord]


TaskHandler = Callable[[HierarchicalExecutionTask], dict[str, Any] | None]


def execute_hierarchical_plan(
    plan: HierarchicalExecutionPlan,
    handlers: dict[str, TaskHandler],
    *,
    ledger_path: Path,
    max_workers: int | None = None,
) -> HierarchicalExecutionLedger:
    """Execute ready local-frame tasks concurrently and persist an audit ledger."""

    worker_count = max_workers or plan.max_parallel_tasks or max(1, os.cpu_count() or 1)
    records = {
        task.task_id: HierarchicalTaskRecord(
            task_id=task.task_id,
            resource_class=task.resource_class,
        )
        for task in plan.tasks
    }
    ledger = HierarchicalExecutionLedger(
        graph_id=plan.graph_id,
        started_unix=time.time(),
        records=records,
    )
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    persist_lock = threading.Lock()

    def persist() -> None:
        with persist_lock:
            temporary = ledger_path.with_suffix(ledger_path.suffix + ".tmp")
            temporary.write_text(ledger.model_dump_json(indent=2) + "\n", encoding="utf-8")
            temporary.replace(ledger_path)

    def run(task: HierarchicalExecutionTask) -> dict[str, Any]:
        record = records[task.task_id]
        record.status = "running"
        record.started_unix = time.time()
        record.worker = threading.current_thread().name
        persist()
        handler = handlers.get(task.kind)
        if handler is None:
            raise KeyError(f"no handler registered for hierarchical task kind {task.kind}")
        return handler(task) or {}

    by_id = {task.task_id: task for task in plan.tasks}
    pending = set(by_id)
    running: dict[Future[dict[str, Any]], str] = {}
    failed = False
    persist()
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="rhg-subtree") as pool:
        while pending or running:
            ready = sorted(
                task_id
                for task_id in pending
                if all(records[item].status == "complete" for item in by_id[task_id].depends_on)
            )
            for task_id in ready[: max(0, worker_count - len(running))]:
                pending.remove(task_id)
                running[pool.submit(run, by_id[task_id])] = task_id
            if not running:
                failed = True
                break
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in done:
                task_id = running.pop(future)
                record = records[task_id]
                record.completed_unix = time.time()
                record.duration_s = round(record.completed_unix - (record.started_unix or 0.0), 6)
                try:
                    record.result = future.result()
                    record.status = "complete"
                except Exception as error:  # noqa: BLE001 - persisted before propagation
                    record.status = "failed"
                    record.error = repr(error)
                    failed = True
                persist()
            if failed:
                for future in running:
                    future.cancel()
                break
    ledger.completed_unix = time.time()
    ledger.status = "failed" if failed else "complete"
    persist()
    if failed:
        failures = {key: value.error for key, value in records.items() if value.status == "failed"}
        raise RuntimeError(f"hierarchical execution failed: {failures}")
    return ledger


def _placement_parent(node_id: str, dependencies: list[str], architecture: set[str]) -> str | None:
    non_architecture = [item for item in dependencies if item not in architecture]
    if non_architecture:
        return non_architecture[0]
    # Floor is the stable local frame for floor-mounted objects. Wall and ceiling
    # dependencies remain simultaneous geometric constraints, not transform parents.
    for preferred in ("floor", "walls", "ceiling", "room_shell"):
        if preferred in dependencies:
            return preferred
    return dependencies[0] if dependencies else None


def build_hierarchical_execution_plan(
    graph: SceneDependencyGraph,
) -> HierarchicalExecutionPlan:
    """Compile a DAG into parallel node generation and parent-local fitting tasks.

    An edge fit depends only on canonical parent/child generation. It intentionally
    does not depend on the parent's own placement, allowing ``bottle -> table`` and
    ``table subtree -> room`` fitting to run concurrently. World poses are composed
    only after every local subtree has been frozen.
    """

    architecture = {node.node_id for node in graph.nodes if node.kind == "architecture"}
    placement_parents = {
        node.node_id: _placement_parent(node.node_id, node.depends_on, architecture)
        for node in graph.nodes
    }
    constraint_parents = {
        node.node_id: [
            dependency
            for dependency in node.depends_on
            if dependency != placement_parents[node.node_id]
        ]
        for node in graph.nodes
    }
    children: dict[str, list[str]] = defaultdict(list)
    for node_id, parent_id in placement_parents.items():
        if parent_id is not None:
            children[parent_id].append(node_id)

    tasks: list[HierarchicalExecutionTask] = []
    for node in graph.nodes:
        resource = graph.scheduler.resource_class_by_stage[node.stage]
        tasks.append(
            HierarchicalExecutionTask(
                task_id=f"generate:{node.node_id}",
                kind="generate_node",
                node_id=node.node_id,
                resource_class=resource,
            )
        )
    for node in graph.nodes:
        parent_id = placement_parents[node.node_id]
        if parent_id is None:
            continue
        tasks.append(
            HierarchicalExecutionTask(
                task_id=f"fit-local:{node.node_id}",
                kind="fit_local_relation",
                node_id=node.node_id,
                parent_id=parent_id,
                depends_on=[f"generate:{parent_id}", f"generate:{node.node_id}"],
                resource_class=graph.scheduler.resource_class_by_stage[node.stage],
                preserves_local_subtree=True,
            )
        )
    # Freezing is bottom-up. Once frozen, a parent-world adjustment transforms the
    # whole owned subtree and cannot mutate any accepted child-local transform.
    for node in reversed(graph.nodes):
        dependencies = []
        if placement_parents[node.node_id] is not None:
            dependencies.append(f"fit-local:{node.node_id}")
        dependencies.extend(f"freeze:{child}" for child in children[node.node_id])
        tasks.append(
            HierarchicalExecutionTask(
                task_id=f"freeze:{node.node_id}",
                kind="freeze_subtree",
                node_id=node.node_id,
                parent_id=placement_parents[node.node_id],
                depends_on=dependencies or [f"generate:{node.node_id}"],
                resource_class="cpu_postprocess",
                preserves_local_subtree=True,
            )
        )
    roots = [node_id for node_id, parent_id in placement_parents.items() if parent_id is None]
    tasks.append(
        HierarchicalExecutionTask(
            task_id="compose:world",
            kind="compose_world",
            depends_on=[f"freeze:{node_id}" for node_id in roots],
            resource_class="cpu_postprocess",
            preserves_local_subtree=True,
        )
    )
    return HierarchicalExecutionPlan(
        graph_id=graph.graph_id,
        tasks=tasks,
        placement_parents=placement_parents,
        constraint_parents=constraint_parents,
        max_parallel_tasks=graph.scheduler.max_parallel_branches,
    )


def compose_transform(parent: RigidTransform, child_local: RigidTransform) -> RigidTransform:
    px, py, pz, pw = parent.rotation_xyzw
    cx, cy, cz, cw = child_local.rotation_xyzw
    vx, vy, vz = child_local.translation_m
    # Rotate the child-local translation by the parent quaternion.
    tx = 2.0 * (py * vz - pz * vy)
    ty = 2.0 * (pz * vx - px * vz)
    tz = 2.0 * (px * vy - py * vx)
    rx = vx + pw * tx + (py * tz - pz * ty)
    ry = vy + pw * ty + (pz * tx - px * tz)
    rz = vz + pw * tz + (px * ty - py * tx)
    qx = pw * cx + px * cw + py * cz - pz * cy
    qy = pw * cy - px * cz + py * cw + pz * cx
    qz = pw * cz + px * cy - py * cx + pz * cw
    qw = pw * cw - px * cx - py * cy - pz * cz
    return RigidTransform(
        translation_m=(
            parent.translation_m[0] + rx,
            parent.translation_m[1] + ry,
            parent.translation_m[2] + rz,
        ),
        rotation_xyzw=(qx, qy, qz, qw),
    )


def compose_world_transforms(
    placement_parents: dict[str, str | None],
    local_transforms: dict[str, RigidTransform],
) -> dict[str, RigidTransform]:
    """Resolve world transforms without changing any stored child-local transform."""

    world: dict[str, RigidTransform] = {}

    def resolve(node_id: str, trail: set[str]) -> RigidTransform:
        if node_id in world:
            return world[node_id]
        if node_id in trail:
            raise ValueError(f"placement hierarchy contains a cycle at {node_id}")
        local = local_transforms[node_id]
        parent_id = placement_parents[node_id]
        world[node_id] = (
            local
            if parent_id is None
            else compose_transform(resolve(parent_id, trail | {node_id}), local)
        )
        return world[node_id]

    for node_id in placement_parents:
        resolve(node_id, set())
    return world
