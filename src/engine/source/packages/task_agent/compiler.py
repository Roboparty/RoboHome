from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from packages.schemas.models import PredicateSpec, TaskEntity, TaskPlan, TaskSpec

DEFAULT_POLICY = Path(__file__).resolve().parents[2] / "configs/task_agent/compiler_v1.yaml"


class TaskCompiler:
    """Compile a verified skill graph into simulator-independent task predicates."""

    def __init__(self, policy_path: Path | None = None) -> None:
        selected = policy_path or Path(os.environ.get("RHG_TASK_COMPILER_POLICY", DEFAULT_POLICY))
        self.policy: dict[str, Any] = yaml.safe_load(selected.read_text(encoding="utf-8"))
        if self.policy.get("schema_version") != "1.0":
            raise ValueError(f"unsupported task compiler policy: {selected}")

    def compile(self, plan: TaskPlan, seed: int = 0) -> TaskSpec:
        text = plan.natural_language.casefold()
        skill_ids = {item.skill_id for item in plan.skills}
        object_category = self._first_category(text)
        profile = copy.deepcopy(self.policy["default_task"])
        for candidate in self.policy.get("task_profiles", []):
            if skill_ids & set(candidate.get("match_any_skills", [])):
                profile = _deep_merge(profile, copy.deepcopy(candidate))
                break
        profile.pop("match_any_skills", None)
        place_prefix = profile.pop("place_goal_prefix", [])
        if skill_ids & {"place", "bimanual_place"}:
            profile["goal_predicates"] = place_prefix + profile["goal_predicates"]
        profile = _render(profile, {"object_category": object_category})
        required_rooms = profile.pop("required_rooms", [self._room(text)])
        return TaskSpec(
            task_id=plan.plan_id.replace("plan-", "task-"),
            natural_language=plan.natural_language,
            task_type=profile.pop("task_type"),
            required_rooms=required_rooms,
            entities=[TaskEntity.model_validate(item) for item in profile.pop("entities")],
            initial_predicates=[
                PredicateSpec.model_validate(item) for item in profile.pop("initial_predicates", [])
            ],
            forbidden_initial_predicates=[
                PredicateSpec.model_validate(item)
                for item in profile.pop("forbidden_initial_predicates", [])
            ],
            goal_predicates=[
                PredicateSpec.model_validate(item) for item in profile.pop("goal_predicates")
            ],
            safety_predicates=[
                PredicateSpec.model_validate(item) for item in profile.pop("safety_predicates", [])
            ],
            plan=plan,
            random_seed=seed,
        )

    def _first_category(self, text: str) -> str:
        for item in self.policy.get("object_aliases", []):
            pattern, category = item["pattern"], item["category"]
            if re.search(pattern, text):
                return category
        return str(self.policy["default_object_category"])

    def _room(self, text: str) -> str:
        for item in self.policy.get("room_aliases", []):
            pattern, room = item["pattern"], item["room"]
            if re.search(pattern, text):
                return room
        return str(self.policy["default_room"])


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def _render(value: Any, context: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {key: _render(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [_render(item, context) for item in value]
    if isinstance(value, str):
        for key, replacement in context.items():
            value = value.replace(f"${{{key}}}", replacement)
    return value
