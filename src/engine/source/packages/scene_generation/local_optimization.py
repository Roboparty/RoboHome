from __future__ import annotations

import importlib.util
import json
import math
import os
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from packages.core.files import atomic_write_text
from packages.scene_generation.agent_orchestration import LocalOptimizerPolicy


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AxisAlignedBounds(_StrictModel):
    minimum_m: tuple[float, float, float]
    maximum_m: tuple[float, float, float]

    def overlaps(self, other: AxisAlignedBounds, *, margin_m: float = 0.0) -> bool:
        return all(
            self.minimum_m[axis] - margin_m
            <= other.maximum_m[axis] + margin_m
            and other.minimum_m[axis] - margin_m
            <= self.maximum_m[axis] + margin_m
            for axis in range(3)
        )


class SupportMeasurement(_StrictModel):
    child_id: str
    support_id: str
    gap_m: float
    penetration_m: float = Field(ge=0)
    contact_coverage: float = Field(ge=0, le=1)
    center_of_mass_margin_m: float
    stable_under_gravity: bool


class MaterialMeasurement(_StrictModel):
    entity_id: str
    channels: set[str] = Field(default_factory=set)
    uv_scale_valid: bool = True
    color_space_valid: bool = True
    blank_material: bool = False


class ReachabilityCertificate(_StrictModel):
    backend: Literal["curobo_v2", "analytic_drake"]
    passed: bool
    degraded: bool = False
    collision_aware: bool
    reachable_pose_count: int = Field(default=0, ge=0)
    details: dict[str, Any] = Field(default_factory=dict)


class LocalDetailCertificate(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    subtree_id: str
    broad_phase_candidates: list[tuple[str, str]] = Field(default_factory=list)
    support_measurements: list[SupportMeasurement] = Field(default_factory=list)
    material_measurements: list[MaterialMeasurement] = Field(default_factory=list)
    reachability: ReachabilityCertificate | None = None
    hard_gates_passed: bool
    failures: list[str] = Field(default_factory=list)
    metrics: dict[str, float | int | bool | str] = Field(default_factory=dict)


class CuroboReachabilityService(Protocol):
    def available(self) -> bool: ...

    def evaluate(
        self,
        *,
        robot_id: str,
        target_poses: list[dict[str, Any]],
        world: dict[str, Any],
    ) -> ReachabilityCertificate: ...


class OptionalCuroboReachability:
    """Optional cuRobo V2 boundary; it never reports a GPU pass when unavailable."""

    def available(self) -> bool:
        command = os.environ.get("RHG_CUROBO_SERVICE_COMMAND", "").strip()
        if not command:
            return False
        executable = shlex.split(command)[0]
        return bool(
            importlib.util.find_spec("curobo") is not None
            or Path(executable).is_file()
            or shutil.which(executable)
        )

    def evaluate(
        self,
        *,
        robot_id: str,
        target_poses: list[dict[str, Any]],
        world: dict[str, Any],
    ) -> ReachabilityCertificate:
        if not self.available():
            raise RuntimeError("configured cuRobo V2 service is unavailable")
        command = shlex.split(os.environ["RHG_CUROBO_SERVICE_COMMAND"])
        completed = subprocess.run(
            command,
            input=json.dumps(
                {
                    "schema_version": "1.0",
                    "robot_id": robot_id,
                    "target_poses": target_poses,
                    "world": world,
                }
            ),
            text=True,
            capture_output=True,
            timeout=float(os.environ.get("RHG_CUROBO_SERVICE_TIMEOUT_S", "120")),
            check=False,
        )
        if completed.returncode:
            raise RuntimeError(
                f"cuRobo service failed ({completed.returncode}): "
                f"{completed.stderr[-1000:]}"
            )
        payload = json.loads(completed.stdout)
        certificate = ReachabilityCertificate.model_validate(payload)
        if certificate.backend != "curobo_v2" or certificate.degraded:
            raise ValueError("cuRobo service returned a non-GPU or degraded certificate")
        return certificate


def analytic_reachability(
    *,
    target_poses: list[dict[str, Any]],
    maximum_reach_m: float = 1.1,
) -> ReachabilityCertificate:
    reachable = 0
    for pose in target_poses:
        position = pose.get("translation_m") or pose.get("position")
        if not isinstance(position, (list, tuple)) or len(position) != 3:
            continue
        distance = math.sqrt(sum(float(value) ** 2 for value in position))
        if distance <= maximum_reach_m:
            reachable += 1
    return ReachabilityCertificate(
        backend="analytic_drake",
        passed=reachable > 0,
        degraded=True,
        collision_aware=False,
        reachable_pose_count=reachable,
        details={"maximum_reach_m": maximum_reach_m},
    )


def evaluate_local_details(
    *,
    subtree_id: str,
    bounds: dict[str, AxisAlignedBounds],
    support_measurements: list[SupportMeasurement],
    material_measurements: list[MaterialMeasurement],
    policy: LocalOptimizerPolicy,
    robot_id: str | None = None,
    target_poses: list[dict[str, Any]] | None = None,
    world: dict[str, Any] | None = None,
    curobo: CuroboReachabilityService | None = None,
) -> LocalDetailCertificate:
    failures: list[str] = []
    broad_phase = [
        (left, right)
        for index, left in enumerate(sorted(bounds))
        for right in sorted(bounds)[index + 1 :]
        if bounds[left].overlaps(bounds[right])
    ]
    for item in support_measurements:
        if item.gap_m > policy.support_max_gap_m:
            failures.append(f"{item.child_id}:support_gap")
        if item.penetration_m > policy.support_max_penetration_m:
            failures.append(f"{item.child_id}:penetration")
        if item.contact_coverage < policy.support_minimum_coverage:
            failures.append(f"{item.child_id}:contact_coverage")
        if item.center_of_mass_margin_m < policy.center_of_mass_margin_m:
            failures.append(f"{item.child_id}:center_of_mass")
        if not item.stable_under_gravity:
            failures.append(f"{item.child_id}:unstable")
    required_channels = {value.casefold() for value in policy.required_pbr_channels}
    for item in material_measurements:
        channels = {value.casefold() for value in item.channels}
        missing = required_channels - channels
        if missing:
            failures.append(f"{item.entity_id}:missing_pbr:{','.join(sorted(missing))}")
        if not item.uv_scale_valid:
            failures.append(f"{item.entity_id}:uv_scale")
        if not item.color_space_valid:
            failures.append(f"{item.entity_id}:color_space")
        if item.blank_material:
            failures.append(f"{item.entity_id}:blank_material")
    reachability = None
    if target_poses is not None:
        service = curobo or OptionalCuroboReachability()
        if policy.curobo.mode != "disabled" and service.available():
            reachability = service.evaluate(
                robot_id=robot_id or "unknown",
                target_poses=target_poses,
                world=world or {},
            )
        elif policy.curobo.mode == "required" or policy.curobo.fallback == "fail":
            failures.append("reachability:curobo_unavailable")
        else:
            reachability = analytic_reachability(target_poses=target_poses)
        if reachability is not None and not reachability.passed:
            failures.append("reachability:no_valid_pose")
    failures = sorted(set(failures))
    return LocalDetailCertificate(
        subtree_id=subtree_id,
        broad_phase_candidates=broad_phase,
        support_measurements=support_measurements,
        material_measurements=material_measurements,
        reachability=reachability,
        hard_gates_passed=not failures,
        failures=failures,
        metrics={
            "broad_phase_candidate_count": len(broad_phase),
            "support_count": len(support_measurements),
            "material_count": len(material_measurements),
            "curobo_degraded": bool(reachability and reachability.degraded),
        },
    )


def write_local_detail_certificate(
    path: Path,
    certificate: LocalDetailCertificate,
) -> None:
    atomic_write_text(path, certificate.model_dump_json(indent=2) + "\n")


def load_measurements(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"local measurement payload must be an object: {path}")
    return payload
