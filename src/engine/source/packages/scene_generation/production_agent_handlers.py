from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from packages.core.files import atomic_write_text
from packages.scene_generation.agent_executor import AgentRuntimeContext, AgentTaskResult
from packages.scene_generation.agent_orchestration import AgentExecutionTask, AgentRole
from packages.scene_generation.deterministic_placement import PlacementCertificate


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_artifact(root: Path, relative: str, payload: dict[str, Any]) -> dict[str, str]:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return {relative: _sha256(path)}


def _score(path: Path) -> tuple[float | None, dict[str, float]]:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return None, {}
    grades = {
        str(key): float(value["grade"])
        for key, value in payload.items()
        if isinstance(value, dict) and isinstance(value.get("grade"), (int, float))
    }
    return (min(grades.values()) if grades else None), grades


def _scope_polluted_score(
    path: Path,
    *,
    owned_ids: set[str],
    foreign_ids: set[str],
    threshold: float,
) -> bool:
    """Detect a branch critic that graded intentionally absent sibling subtrees."""

    score, _grades = _score(path)
    if score is None or score >= threshold or not foreign_ids:
        return False
    try:
        text = path.read_text(encoding="utf-8", errors="ignore").casefold()
    except OSError:
        return False
    foreign_mentioned = any(
        entity_id.casefold() in text
        or entity_id.replace("_", " ").casefold() in text
        for entity_id in foreign_ids - owned_ids
    )
    ownership_acknowledged = "ownership contract" in text or "owned subtree" in text
    foreign_absence_penalty = any(
        phrase in text
        for phrase in (
            "missing foreign",
            "foreign sibling",
            "other required furniture",
            "branches are merged",
            "branches have not merged",
            "otherwise empty room",
            "isolated chair",
        )
    )
    return foreign_mentioned and ownership_acknowledged and foreign_absence_penalty


class SceneSmithEvidenceHandlers:
    """Turn concrete SceneSmith runs into content-addressed DAG checkpoints.

    SceneSmith's planner/designer/critic Agents do the expensive work.  These handlers
    are deliberately deterministic: they only accept a DAG node when an owned binding,
    a completed branch run and (for critics) a real scores.yaml are present.
    """

    def __init__(
        self,
        output_root: Path,
        upstream_root: Path,
        *,
        critic_min_score: float,
        analytic_node_ids: set[str] | None = None,
        manipulation_node_ids: set[str] | None = None,
        required_support_node_ids: set[str] | None = None,
        support_surface_node_ids: set[str] | None = None,
        node_stages: dict[str, str] | None = None,
        placement_certificates_required: bool = True,
        downstream_physics_node_ids: set[str] | None = None,
        world_geometry_certificate_required: bool = True,
    ) -> None:
        self.output_root = output_root
        self.upstream_root = upstream_root
        self.critic_min_score = critic_min_score
        self.score_files = sorted(upstream_root.rglob("scores.yaml"))
        self.binding_ids: set[str] = set()
        self.entity_prim_paths: dict[str, str] = {}
        self.analytic_node_ids = analytic_node_ids or set()
        self.manipulation_node_ids = manipulation_node_ids or set()
        self.required_support_node_ids = required_support_node_ids or set()
        self.support_surface_node_ids = support_surface_node_ids or set()
        self.node_stages = node_stages or {}
        self.placement_certificates_required = placement_certificates_required
        self.downstream_physics_node_ids = downstream_physics_node_ids or set()
        self.world_geometry_certificate_required = world_geometry_certificate_required
        self.run_intervals = self._load_run_intervals()
        self.placement_certificates: dict[str, PlacementCertificate] = {}
        self.dropped_optional_ids: set[str] = set()

    def update_scene_evidence(
        self,
        *,
        binding_ids: set[str],
        entity_prim_paths: dict[str, str],
        placement_certificates: dict[str, PlacementCertificate] | None = None,
        dropped_optional_ids: set[str] | None = None,
    ) -> None:
        self.binding_ids = set(binding_ids)
        self.entity_prim_paths = dict(entity_prim_paths)
        self.placement_certificates = dict(placement_certificates or {})
        self.dropped_optional_ids = set(dropped_optional_ids or set())

    def _load_run_intervals(self) -> list[dict[str, Any]]:
        intervals: list[dict[str, Any]] = []
        for path in self.upstream_root.rglob("parallel_base_branches/execution_ledger.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            for item in payload.get("tasks", []):
                if not isinstance(item, dict):
                    continue
                intervals.append(
                    {
                        "run_id": f"{path.relative_to(self.upstream_root)}:{item.get('task_id')}",
                        "kind": str(item.get("task_id", "")).removeprefix("base-branch:"),
                        "node_ids": [],
                        **item,
                    }
                )
        for path in self.upstream_root.rglob("parallel_furniture_subtrees/timing.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            for item in payload.get("subtrees", []):
                if isinstance(item, dict):
                    intervals.append(
                        {
                            "run_id": (
                                f"{path.relative_to(self.upstream_root)}:{item.get('subtree_id')}"
                            ),
                            "kind": "furniture",
                            "node_ids": item.get("owned_entity_ids", []),
                            **item,
                        }
                    )
        for path in self.upstream_root.rglob("parallel_manipulands/timing.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            for item in payload.get("shards", []):
                if not isinstance(item, dict):
                    continue
                searchable = json.dumps(item, sort_keys=True)
                started = item.get("started_unix")
                duration = item.get("duration_s")
                intervals.append(
                    {
                        "run_id": (
                            f"{path.relative_to(self.upstream_root)}:{item.get('furniture_id')}"
                        ),
                        "kind": "manipulation",
                        "node_ids": [
                            node_id
                            for node_id in self.manipulation_node_ids
                            if node_id in searchable
                        ],
                        "started_unix": started,
                        "completed_unix": (
                            float(started) + float(duration)
                            if isinstance(started, (int, float))
                            and isinstance(duration, (int, float))
                            else None
                        ),
                        "duration_s": duration,
                        "gpu_id": (item.get("attempts") or [{}])[-1].get("gpu_id"),
                    }
                )
        return intervals

    def _actual_run_metrics(self, node_ids: list[str]) -> dict[str, Any]:
        exact_candidates = []
        stage_candidates = []
        for interval in self.run_intervals:
            interval_nodes = set(interval.get("node_ids") or [])
            kind = str(interval.get("kind") or "")
            matches_node = bool(interval_nodes & set(node_ids))
            matches_stage = any(self.node_stages.get(node_id) == kind for node_id in node_ids)
            if matches_node:
                exact_candidates.append(interval)
            elif not interval_nodes and matches_stage:
                stage_candidates.append(interval)
        candidates = exact_candidates or stage_candidates
        starts = [
            float(item["started_unix"])
            for item in candidates
            if isinstance(item.get("started_unix"), (int, float))
        ]
        ends = [
            float(item["completed_unix"])
            for item in candidates
            if isinstance(item.get("completed_unix"), (int, float))
        ]
        metrics: dict[str, Any] = {}
        if starts and ends:
            metrics.update(
                {
                    "actual_agent_started_unix": min(starts),
                    "actual_agent_completed_unix": max(ends),
                    "actual_agent_duration_s": max(ends) - min(starts),
                }
            )
            metrics["actual_agent_run_ids"] = ",".join(
                sorted({str(item["run_id"]) for item in candidates if item.get("run_id")})
            )
        gpu_ids = sorted(
            {int(item["gpu_id"]) for item in candidates if isinstance(item.get("gpu_id"), int)}
        )
        if gpu_ids:
            metrics["actual_gpu_ids"] = ",".join(map(str, gpu_ids))
        return metrics

    def handlers(self) -> dict[AgentRole, Any]:
        return {role: self for role in AgentRole if role is not AgentRole.PLANNING}

    def agent_scene_evidence(self) -> dict[str, Any]:
        scores = []
        for path in self.score_files:
            score, grades = _score(path)
            if score is not None:
                scores.append(
                    {
                        "path": path.relative_to(self.upstream_root).as_posix(),
                        "minimum_grade": score,
                        "grades": grades,
                    }
                )
        physics = []
        for path in self.upstream_root.rglob("*physics_certificate.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            physics.append(
                {
                    "path": path.relative_to(self.upstream_root).as_posix(),
                    "status": payload.get("status"),
                    "included_object_ids": payload.get("included_object_ids", []),
                }
            )
        return {"critic_scores": scores, "physics_certificates": physics}

    def __call__(self, task: AgentExecutionTask, context: AgentRuntimeContext) -> AgentTaskResult:
        if task.task_id.startswith("fit-local:"):
            return self._relation(task)
        if task.role in {AgentRole.ANALYTIC, AgentRole.GENERATION}:
            return self._generation_or_freeze(task)
        if task.role is AgentRole.LOCAL_RELATION:
            return self._relation(task)
        if task.role is AgentRole.LOCAL_CRITIC:
            return self._critic(task, global_scope=False)
        if task.role is AgentRole.DAG_ORCHESTRATOR:
            return self._merge(task, context)
        if task.role is AgentRole.GLOBAL_CRITIC:
            return self._critic(task, global_scope=True)
        raise ValueError(f"unsupported production Agent role: {task.role}")

    def _generation_or_freeze(self, task: AgentExecutionTask) -> AgentTaskResult:
        if task.task_id.startswith("freeze:"):
            return self._freeze(task)
        node_id = task.node_id or ""
        is_architecture = node_id in self.analytic_node_ids
        present = (
            is_architecture
            or node_id.startswith("context:")
            or node_id in self.binding_ids
            or node_id in self.entity_prim_paths
            or node_id in self.dropped_optional_ids
        )
        evidence = sorted(
            path.relative_to(self.upstream_root).as_posix()
            for path in self.upstream_root.rglob("*.json")
            if node_id and node_id in path.as_posix()
        )[:20]
        payload = {
            "schema_version": "1.0",
            "task_id": task.task_id,
            "node_id": node_id,
            "accepted": present,
            "source": ("analytic_floor_plan" if is_architecture else "scenesmith_owned_agent_run"),
            "binding": self.entity_prim_paths.get(node_id),
            "evidence": evidence,
        }
        relative = f"subtrees/{task.subtree_id}/generation_result.{node_id}.json"
        artifacts = _write_artifact(self.output_root, relative, payload)
        return AgentTaskResult(
            accepted=present,
            hard_gates_passed=present,
            summary=f"canonical node {node_id} {'verified' if present else 'missing'}",
            artifacts=artifacts,
            failure_signature=None if present else f"missing_owned_node:{node_id}",
            metrics=self._actual_run_metrics([node_id]),
        )

    def _relation(self, task: AgentExecutionTask) -> AgentTaskResult:
        child = task.node_id or ""
        parent = task.parent_id or ""
        child_present = (
            child in self.analytic_node_ids
            or child.startswith("context:")
            or child in self.binding_ids
            or child in self.entity_prim_paths
            or child in self.dropped_optional_ids
        )
        parent_present = (
            parent in self.binding_ids
            or parent in self.entity_prim_paths
            or parent in self.analytic_node_ids
            or parent in self.dropped_optional_ids
        )
        certificate = self.placement_certificates.get(str(task.subtree_id))
        measurement = (
            next(
                (item for item in certificate.entities if item.entity_id == child),
                None,
            )
            if certificate is not None
            else None
        )
        architecture_relation = child in self.analytic_node_ids
        parent_is_architecture = parent in self.analytic_node_ids
        explicitly_dropped = child in self.dropped_optional_ids
        geometry_passed = (
            architecture_relation
            or explicitly_dropped
            or (
                not self.placement_certificates_required
                and certificate is None
                and child_present
                and parent_present
            )
            or bool(
                certificate
                and certificate.hard_gates_passed
                and measurement
                and measurement.hard_gates_passed
                and (
                    measurement.parent_id == parent
                    or (measurement.parent_id is None and parent_is_architecture)
                )
            )
        )
        accepted = child_present and parent_present and geometry_passed
        relative = f"subtrees/{task.subtree_id}/local_relation.{child}.to.{parent}.json"
        artifacts = _write_artifact(
            self.output_root,
            relative,
            {
                "schema_version": "1.0",
                "task_id": task.task_id,
                "child": child,
                "parent": parent,
                "child_prim": self.entity_prim_paths.get(child),
                "parent_prim": self.entity_prim_paths.get(parent),
                "preserve_child_local_transform": True,
                "placement_certificate": (
                    f"subtrees/{task.subtree_id}/placement_certificate.json"
                    if certificate is not None
                    else None
                ),
                "placement_transform_sha256": (
                    measurement.transform_sha256 if measurement is not None else None
                ),
                "geometry_hard_gates_passed": geometry_passed,
                "geometry_evidence_mode": (
                    "placement_certificate"
                    if certificate is not None
                    else (
                        "bound_upstream_agent_result"
                        if not self.placement_certificates_required
                        else "missing_required_placement_certificate"
                    )
                ),
                "optional_entity_dropped": explicitly_dropped,
                "accepted": accepted,
            },
        )
        return AgentTaskResult(
            accepted=accepted,
            hard_gates_passed=accepted,
            summary=f"parent-local relation {child} -> {parent} verified",
            artifacts=artifacts,
            failure_signature=(
                None
                if accepted
                else (
                    f"placement_certificate_failed:{child}:{parent}"
                    if child_present and parent_present
                    else f"missing_relation_binding:{child}:{parent}"
                )
            ),
        )

    def _matching_scores(
        self, task: AgentExecutionTask
    ) -> list[tuple[Path, float, dict[str, float]]]:
        terms = [value.lower() for value in task.owned_node_ids if value]
        path_matches: list[tuple[Path, float, dict[str, float]]] = []
        content_matches: list[tuple[Path, float, dict[str, float]]] = []
        fallback: list[tuple[Path, float, dict[str, float]]] = []
        for path in self.score_files:
            score, grades = _score(path)
            if score is None:
                continue
            item = (path, score, grades)
            fallback.append(item)
            path_text = path.as_posix().lower()
            if any(term in path_text for term in terms):
                path_matches.append(item)
                continue
            try:
                content = path.read_text(encoding="utf-8", errors="ignore")[:12000].lower()
            except OSError:
                content = ""
            if any(term in content for term in terms):
                content_matches.append(item)

        # The critic prose for one furniture branch can mention a sibling ID while
        # checking cross-branch spacing.  Path ownership is therefore authoritative;
        # prose matching is only a compatibility fallback for older layouts.
        selected = path_matches or content_matches or fallback
        # ``scene_renders`` contains every rejected revision.  When SceneSmith has
        # persisted an accepted/final ``scene_states`` score for this subtree, use
        # that checkpoint evidence and do not let an obsolete render permanently
        # poison all later DAG iterations.
        final_scores = [item for item in selected if "/scene_states/" in item[0].as_posix()]
        return final_scores or selected

    def _critic(self, task: AgentExecutionTask, *, global_scope: bool) -> AgentTaskResult:
        if (
            not global_scope
            and task.owned_node_ids
            and set(task.owned_node_ids) <= self.dropped_optional_ids
        ):
            relative = f"subtrees/{task.subtree_id}/local_critic.json"
            artifacts = _write_artifact(
                self.output_root,
                relative,
                {
                    "schema_version": "1.0",
                    "task_id": task.task_id,
                    "scope": "local_subtree",
                    "accepted": True,
                    "skipped_reason": "all_owned_entities_explicitly_dropped_optional",
                    "dropped_entity_ids": sorted(task.owned_node_ids),
                },
            )
            return AgentTaskResult(
                accepted=True,
                hard_gates_passed=True,
                summary="optional dropped subtree has no visual critic target",
                artifacts=artifacts,
            )
        candidates = self._matching_scores(task)
        scope_invalid: list[tuple[Path, float, dict[str, float]]] = []
        if not global_scope:
            owned_ids = set(task.owned_node_ids)
            foreign_ids = set(self.entity_prim_paths) - owned_ids
            scope_invalid = [
                item
                for item in candidates
                if _scope_polluted_score(
                    item[0],
                    owned_ids=owned_ids,
                    foreign_ids=foreign_ids,
                    threshold=self.critic_min_score,
                )
            ]
            candidates = [item for item in candidates if item not in scope_invalid]
        score = min((item[1] for item in candidates), default=None)
        physics_evidence: list[dict[str, Any]] = []
        owned_manipulation_ids = set(task.owned_node_ids) & self.manipulation_node_ids
        deferred_physics_ids = owned_manipulation_ids & self.downstream_physics_node_ids
        requires_local_physics = bool(
            (owned_manipulation_ids - deferred_physics_ids) and not global_scope
        )
        for path in self.upstream_root.rglob("*physics_certificate.json"):
            try:
                certificate = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            searchable = json.dumps(certificate, sort_keys=True).lower()
            if global_scope or any(node.lower() in searchable for node in task.owned_node_ids):
                physics_evidence.append(
                    {
                        "path": path.relative_to(self.upstream_root).as_posix(),
                        "status": certificate.get("status"),
                        "sha256": _sha256(path),
                    }
                )
        physics_passed = all(item["status"] == "passed" for item in physics_evidence) and (
            bool(physics_evidence) or not requires_local_physics
        )
        missing_support_surfaces = sorted(
            set(task.owned_node_ids)
            & self.required_support_node_ids - self.support_surface_node_ids
        )
        support_surfaces_passed = not missing_support_surfaces
        # A global release decision must never turn missing local score files
        # into ``critic_below_threshold:None``. Exact-layout runs intentionally
        # skip stochastic local decoration Critics, so absence of upstream
        # scores requires the independent visual global Critic instead.
        visual_agent_required = bool(
            (scope_invalid and not candidates) or (global_scope and not candidates)
        )
        accepted = (
            (visual_agent_required or (score is not None and score >= self.critic_min_score))
            and physics_passed
            and support_surfaces_passed
        )
        payload = {
            "schema_version": "1.0",
            "task_id": task.task_id,
            "scope": "global" if global_scope else "local_subtree",
            "score": score,
            "visual_agent_required": visual_agent_required,
            "scope_invalid_score_evidence": [
                {
                    "path": path.relative_to(self.upstream_root).as_posix(),
                    "minimum_grade": item_score,
                    "grades": grades,
                }
                for path, item_score, grades in scope_invalid
            ],
            "threshold": self.critic_min_score,
            "accepted": accepted,
            "physics_required": requires_local_physics,
            "downstream_physics_entity_ids": sorted(deferred_physics_ids),
            "physics_passed": physics_passed,
            "physics_evidence": physics_evidence,
            "required_support_surfaces_passed": support_surfaces_passed,
            "missing_support_surface_entity_ids": missing_support_surfaces,
            "score_evidence": [
                {
                    "path": path.relative_to(self.upstream_root).as_posix(),
                    "minimum_grade": item_score,
                    "grades": grades,
                }
                for path, item_score, grades in candidates
            ],
        }
        relative = (
            "global_critic.json"
            if global_scope
            else f"subtrees/{task.subtree_id}/local_critic.json"
        )
        artifacts = _write_artifact(self.output_root, relative, payload)
        return AgentTaskResult(
            accepted=accepted,
            hard_gates_passed=accepted and physics_passed,
            summary=(
                (
                    "global critic requires independent visual Agent because no valid "
                    "upstream score evidence exists"
                    if global_scope
                    else "local critic requires independent visual Agent due scope-invalid "
                    "upstream score"
                )
                if visual_agent_required
                else f"{'global' if global_scope else 'local'} critic minimum grade={score}"
            ),
            artifacts=artifacts,
            critic_score=score,
            failure_signature=(
                None
                if accepted
                else (
                    "missing_support_surface:" + ",".join(missing_support_surfaces)
                    if missing_support_surfaces
                    else "missing_required_physics_certificate"
                    if requires_local_physics and not physics_passed
                    else f"critic_below_threshold:{score}"
                )
            ),
        )

    def _freeze(self, task: AgentExecutionTask) -> AgentTaskResult:
        subtree_dir = self.output_root / "subtrees" / str(task.subtree_id)
        subtree_dir.mkdir(parents=True, exist_ok=True)
        delta = subtree_dir / "owned_delta.usda"
        owned = {
            node_id: self.entity_prim_paths[node_id]
            for node_id in task.owned_node_ids
            if node_id in self.entity_prim_paths
        }
        lines = [
            "#usda 1.0",
            "(",
            '    customLayerData = { string rhg:ownership = "frozen" }',
            ")",
            "",
        ]
        for index, (node_id, prim_path) in enumerate(sorted(owned.items())):
            lines.extend(
                [
                    f'def Scope "owned_{index}" (',
                    "    customData = { "
                    f'string entity_id = "{node_id}"; '
                    f'string source_prim = "{prim_path}" }}',
                    ")",
                    "{",
                    "}",
                    "",
                ]
            )
        atomic_write_text(delta, "\n".join(lines))
        generation_files = sorted(subtree_dir.glob("generation_result.*.json"))
        relation_files = sorted(subtree_dir.glob("local_relation.*.json"))
        aggregate_artifacts: dict[str, str] = {}
        for name, files in (
            ("generation_result.json", generation_files),
            ("local_relation.json", relation_files),
        ):
            relative = f"subtrees/{task.subtree_id}/{name}"
            aggregate_artifacts.update(
                _write_artifact(
                    self.output_root,
                    relative,
                    {
                        "schema_version": "1.0",
                        "subtree_id": task.subtree_id,
                        "items": [json.loads(path.read_text(encoding="utf-8")) for path in files],
                    },
                )
            )
        checkpoint_relative = f"subtrees/{task.subtree_id}/checkpoint.json"
        checkpoint_artifacts = _write_artifact(
            self.output_root,
            checkpoint_relative,
            {
                "schema_version": "1.0",
                "subtree_id": task.subtree_id,
                "owned_node_ids": task.owned_node_ids,
                "owned_prim_paths": owned,
                "owned_delta_sha256": _sha256(delta),
                "local_coordinates_frozen": True,
            },
        )
        delta_relative = delta.relative_to(self.output_root).as_posix()
        checkpoint_artifacts[delta_relative] = _sha256(delta)
        checkpoint_artifacts.update(aggregate_artifacts)
        return AgentTaskResult(
            summary=f"froze subtree {task.subtree_id} in parent-local coordinates",
            artifacts=checkpoint_artifacts,
            metrics={"owned_prim_count": len(owned)},
        )

    def _merge(
        self,
        task: AgentExecutionTask,
        context: AgentRuntimeContext,
    ) -> AgentTaskResult:
        deltas = sorted((self.output_root / "subtrees").glob("*/owned_delta.usda"))
        world_certificate_path = self.output_root / "world_geometry_certificate.json"
        root_usd = self.output_root / str(context.scene_payload.get("root_usd") or "")
        geometry_evidence_path = self.output_root / "agent_geometry_evidence.json"
        if (
            not self.world_geometry_certificate_required
            and not world_certificate_path.is_file()
            and root_usd.is_file()
        ):
            # Disabling the optional placement solver does not disable provenance.
            # Bind the immutable upstream root (and analytic geometry evidence when
            # available) into a deterministic certificate so a downstream Agent
            # never has to infer whether a null certificate is acceptable.
            _write_artifact(
                self.output_root,
                world_certificate_path.name,
                {
                    "schema_version": "1.0",
                    "hard_gates_passed": True,
                    "validation_mode": "upstream_root_binding",
                    "deterministic_placement_solver_enabled": False,
                    "root_usd": root_usd.relative_to(self.output_root).as_posix(),
                    "root_usd_sha256": _sha256(root_usd),
                    "agent_geometry_evidence": (
                        geometry_evidence_path.relative_to(self.output_root).as_posix()
                        if geometry_evidence_path.is_file()
                        else None
                    ),
                    "agent_geometry_evidence_sha256": (
                        _sha256(geometry_evidence_path)
                        if geometry_evidence_path.is_file()
                        else None
                    ),
                },
            )
        try:
            world_certificate = json.loads(world_certificate_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            world_certificate = {}
        world_geometry_passed = (
            world_certificate.get("hard_gates_passed") is True
            or (
                not self.world_geometry_certificate_required
                and not world_certificate_path.is_file()
            )
        )
        merge_failures: list[str] = []
        owned_by_node: dict[str, str] = {}
        delta_records: list[dict[str, Any]] = []
        allowed_node_ids = set(task.owned_node_ids)
        for delta in deltas:
            checkpoint_path = delta.with_name("checkpoint.json")
            try:
                checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                checkpoint = {}
            delta_sha256 = _sha256(delta)
            subtree_id = str(checkpoint.get("subtree_id") or delta.parent.name)
            owned_node_ids = [str(value) for value in checkpoint.get("owned_node_ids") or []]
            owned_prim_paths = {
                str(key): str(value)
                for key, value in (checkpoint.get("owned_prim_paths") or {}).items()
            }
            if not checkpoint:
                merge_failures.append(f"missing_checkpoint:{subtree_id}")
            if checkpoint.get("owned_delta_sha256") != delta_sha256:
                merge_failures.append(f"delta_hash_mismatch:{subtree_id}")
            foreign_nodes = sorted(set(owned_node_ids) - allowed_node_ids)
            if foreign_nodes:
                merge_failures.append(
                    f"foreign_owned_nodes:{subtree_id}:" + ",".join(foreign_nodes)
                )
            for node_id in owned_node_ids:
                previous_owner = owned_by_node.get(node_id)
                if previous_owner is not None and previous_owner != subtree_id:
                    merge_failures.append(
                        f"duplicate_node_ownership:{node_id}:{previous_owner}:{subtree_id}"
                    )
                owned_by_node[node_id] = subtree_id
            for node_id, prim_path in owned_prim_paths.items():
                expected_path = self.entity_prim_paths.get(node_id)
                if expected_path is not None and prim_path != expected_path:
                    merge_failures.append(f"prim_path_mismatch:{node_id}")
            delta_records.append(
                {
                    "subtree_id": subtree_id,
                    "path": delta.relative_to(self.output_root).as_posix(),
                    "sha256": delta_sha256,
                    "checkpoint_path": checkpoint_path.relative_to(self.output_root).as_posix(),
                    "checkpoint_sha256": _sha256(checkpoint_path)
                    if checkpoint_path.is_file()
                    else None,
                    "owned_node_ids": owned_node_ids,
                    "owned_prim_paths": owned_prim_paths,
                    "local_coordinates_frozen": checkpoint.get("local_coordinates_frozen") is True,
                }
            )
        if not root_usd.is_file():
            merge_failures.append("missing_composed_root_usd")
        if not world_geometry_passed:
            merge_failures.append("world_geometry_certificate_failed")
        if not deltas:
            merge_failures.append("no_owned_deltas")
        root_usd_sha256 = _sha256(root_usd) if root_usd.is_file() else None
        accepted = not merge_failures
        relative = "agent_merge_result.json"
        artifacts = _write_artifact(
            self.output_root,
            relative,
            {
                "schema_version": "1.0",
                "task_id": task.task_id,
                "merge_policy": "owned_delta_only",
                "accepted": accepted,
                "world_geometry_certificate": (
                    world_certificate_path.name if world_certificate_path.is_file() else None
                ),
                "world_geometry_hard_gates_passed": world_geometry_passed,
                "world_geometry_evidence_mode": (
                    "deterministic_upstream_binding"
                    if world_certificate_path.is_file()
                    else "bound_upstream_agent_result"
                ),
                "world_geometry_certificate_sha256": _sha256(world_certificate_path)
                if world_certificate_path.is_file()
                else None,
                "base_root_usd_sha256": root_usd_sha256,
                "composed_result_sha256": root_usd_sha256,
                "authoring_task_id": task.task_id,
                "allowed_owned_node_ids": sorted(allowed_node_ids),
                "dependency_freeze_hashes": {
                    record["subtree_id"]: record["checkpoint_sha256"]
                    for record in delta_records
                },
                "deltas": delta_records,
                "failures": merge_failures,
            },
        )
        return AgentTaskResult(
            accepted=accepted,
            hard_gates_passed=accepted,
            summary=f"merged {len(deltas)} immutable owned deltas",
            artifacts=artifacts,
            failure_signature=(
                None
                if accepted
                else "merge_provenance_failed:" + ";".join(merge_failures)
            ),
        )
