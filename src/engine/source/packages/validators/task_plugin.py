from __future__ import annotations

import json
from typing import Any

from packages.plugins.tasks.base import TaskPluginCompilation, TaskPluginSpec
from packages.schemas.models import PredicateSpec
from packages.validators.base import (
    ValidationDisposition,
    ValidationFinding,
    ValidatorReport,
)


def _predicate_key(predicate: PredicateSpec) -> str:
    return json.dumps(
        predicate.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _finding(check_id: str, passed: bool, details: str) -> ValidationFinding:
    return ValidationFinding(
        check_id=check_id,
        disposition=(
            ValidationDisposition.PASSED if passed else ValidationDisposition.FAILED
        ),
        details=details,
    )


def validate_task_plugin_compilation(
    spec: TaskPluginSpec,
    compilation: TaskPluginCompilation,
) -> ValidatorReport:
    task = compilation.task_spec
    requirements = compilation.scene_requirements
    evaluator = compilation.evaluator_spec
    findings: list[ValidationFinding] = []
    findings.append(
        _finding(
            "plugin.identity_bound",
            compilation.plugin_id == spec.plugin_id
            and compilation.plugin_version == spec.version,
            f"compiled={compilation.plugin_id}@{compilation.plugin_version}; "
            f"declared={spec.plugin_id}@{spec.version}",
        )
    )
    findings.append(
        _finding(
            "task.truth_is_structured",
            task.metadata.get("description_source") == "TaskSpec structured parameters"
            and task.metadata.get("task_plugin", {}).get("plugin_id") == spec.plugin_id,
            "natural language must be emitted from the structured plugin compilation",
        )
    )
    findings.append(
        _finding(
            "requirements.task_id",
            requirements.task_id == task.task_id == evaluator.task_id,
            "TaskSpec, SceneRequirements and EvaluatorSpec must bind to one task_id",
        )
    )
    findings.append(
        _finding(
            "requirements.robot_capabilities",
            requirements.required_robot_capabilities
            == spec.required_robot_capabilities,
            "compiled robot capabilities must exactly match the plugin declaration",
        )
    )
    declared_profiles = {item.value for item in spec.required_asset_certifications}
    findings.append(
        _finding(
            "requirements.asset_certifications",
            requirements.required_asset_certifications == declared_profiles,
            "compiled asset profiles must exactly match the plugin declaration",
        )
    )
    initial = {_predicate_key(item) for item in task.initial_predicates}
    goals = {_predicate_key(item) for item in task.goal_predicates}
    forbidden = {_predicate_key(item) for item in task.forbidden_initial_predicates}
    findings.append(
        _finding(
            "goal.conjunction_false_initially",
            bool(goals - initial) and bool(goals & forbidden),
            "at least one goal must be absent initially and explicitly forbidden initially",
        )
    )
    findings.append(
        _finding(
            "evaluator.goal_identity",
            [_predicate_key(item) for item in evaluator.goal_predicates]
            == [_predicate_key(item) for item in task.goal_predicates],
            "evaluator goals must be byte-canonically equivalent to TaskSpec goals",
        )
    )
    witness_steps = compilation.witness.get("steps")
    witness_skills = (
        [str(item.get("skill")) for item in witness_steps if isinstance(item, dict)]
        if isinstance(witness_steps, list)
        else []
    )
    findings.append(
        _finding(
            "witness.skill_graph",
            witness_skills == spec.skill_graph,
            f"witness={witness_skills}; declared={spec.skill_graph}",
        )
    )
    controls = set(evaluator.negative_control_tests)
    findings.append(
        _finding(
            "negative_controls.declared",
            controls == set(spec.negative_control_tests)
            and {"no_op", "random_policy"}.issubset(controls),
            f"controls={sorted(controls)}",
        )
    )
    findings.append(
        _finding(
            "negative_controls.no_op_static",
            bool(goals - initial),
            "no-op cannot satisfy the full goal conjunction from the declared initial state",
        )
    )
    runtime_checks: dict[str, str] = {
        "runtime.navigation": "navigation and stance zones require a runtime occupancy map",
        "runtime.ik_collision": (
            "IK and collision feasibility require the selected assets and robot"
        ),
        "runtime.physics_stability": "mass, contact and articulation must run in Isaac",
        "runtime.oracle_replay": "the symbolic witness must be bound to a controller and replayed",
        "negative_controls.random_policy": "random-policy accidental success is empirical",
        "runtime.safety_limits": "contact force and torque limits require simulator observations",
    }
    for check_id, details in runtime_checks.items():
        findings.append(
            ValidationFinding(
                check_id=check_id,
                disposition=ValidationDisposition.RUNTIME_REQUIRED,
                details=details,
            )
        )
    return ValidatorReport.build(
        validator_id="task_plugin_static_v1",
        subject_id=task.task_id,
        findings=findings,
    )


def report_to_json(report: ValidatorReport) -> dict[str, Any]:
    return report.model_dump(mode="json")
