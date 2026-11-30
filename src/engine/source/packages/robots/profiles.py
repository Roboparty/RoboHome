from __future__ import annotations

import os
from pathlib import Path

import yaml  # type: ignore[import-untyped]

from packages.schemas.models import CapabilityMatch, RobotCapabilityProfile, TaskPlan


def load_robot_profiles(path: Path | None = None) -> dict[str, RobotCapabilityProfile]:
    declared = path or Path(os.environ.get("RHG_ROBOT_PROFILES", "configs/robots/profiles_v1.yaml"))
    if not declared.is_absolute() and not declared.is_file():
        declared = Path(__file__).resolve().parents[2] / declared
    payload = yaml.safe_load(declared.read_text(encoding="utf-8"))
    profiles = [RobotCapabilityProfile.model_validate(item) for item in payload["robots"]]
    from packages.robots.task_constraints import get_task_constraints
    for item in profiles:
        if item.robot_id in ("unitree_g1_43dof", "rp1_3", "luna"):
            item.task_constraints = get_task_constraints(item.robot_id)
    registry = {item.robot_id: item for item in profiles}
    if len(registry) != len(profiles):
        raise ValueError(f"robot profile catalog contains duplicate IDs: {declared}")
    return registry


ROBOT_PROFILES = load_robot_profiles()


def get_robot_profile(robot_id: str) -> RobotCapabilityProfile:
    robot_id = {"g1": "unitree_g1_43dof", "rp1": "rp1_3"}.get(robot_id, robot_id)
    try:
        return ROBOT_PROFILES[robot_id]
    except KeyError as error:
        raise KeyError(f"unknown robot profile: {robot_id}") from error


class CapabilityMatcher:
    def match(self, plan: TaskPlan, robot: RobotCapabilityProfile) -> CapabilityMatch:
        missing = plan.required_capabilities - robot.capabilities
        return CapabilityMatch(
            compatible=not missing,
            robot_id=robot.robot_id,
            required=plan.required_capabilities,
            missing=missing,
        )
