from __future__ import annotations

import os
import random
import re
from pathlib import Path
from uuid import uuid4

import yaml  # type: ignore[import-untyped]

from packages.schemas.models import DifficultyVector, SkillInvocation, TaskPlan
from packages.task_agent.compiler import DEFAULT_POLICY
from packages.task_agent.skills import default_skill_registry
from packages.task_catalog.repository import TaskCatalog


class TaskDesignError(ValueError):
    pass


class ConstrainedTaskAgent:
    """Retrieval-guided task composer that can only emit registered skills."""

    def __init__(self, catalog: TaskCatalog) -> None:
        self.catalog = catalog
        self.skills = default_skill_registry()
        policy_path = Path(os.environ.get("RHG_TASK_COMPILER_POLICY", DEFAULT_POLICY))
        self.policy = yaml.safe_load(policy_path.read_text(encoding="utf-8"))

    def generate(self, prompt: str, seed: int = 0) -> TaskPlan:
        normalized = prompt.casefold().strip()
        if not normalized:
            raise TaskDesignError("task prompt cannot be empty")
        selected = self._select_skills(normalized)
        if not selected:
            retrieved = self.catalog.search(prompt, limit=1)
            if not retrieved:
                raise TaskDesignError("prompt cannot be mapped to registered skills")
            selected = self._skills_from_category(retrieved[0].category.casefold())
        if not selected:
            raise TaskDesignError("retrieved task requires unregistered skills")

        rng = random.Random(seed)
        plan_token = uuid4().hex[:12] if seed == 0 else f"{rng.getrandbits(48):012x}"
        invocations: list[SkillInvocation] = []
        previous: str | None = None
        required: set[str] = set()
        for index, skill_id in enumerate(selected, start=1):
            invocation_id = f"s{index:02d}-{skill_id}"
            invocations.append(
                SkillInvocation(
                    invocation_id=invocation_id,
                    skill_id=skill_id,
                    depends_on=[previous] if previous else [],
                )
            )
            previous = invocation_id
            required.update(self.skills[skill_id].required_capabilities)

        body = min(1.0, 0.25 * sum(skill in {"navigate", "carry", "step_up"} for skill in selected))
        manipulation = min(
            1.0,
            0.2
            * sum(
                skill
                in {
                    "grasp",
                    "bimanual_grasp",
                    "place",
                    "bimanual_place",
                    "push",
                    "open_door",
                    "close_door",
                }
                for skill in selected
            ),
        )
        cognition = min(1.0, max(0.0, (len(selected) - 1) / 4.0))
        mobility_stages = sum(skill in {"navigate", "carry", "step_up"} for skill in selected)
        return TaskPlan(
            plan_id=f"plan-{plan_token}",
            natural_language=prompt,
            skills=invocations,
            required_capabilities=required,
            difficulty=DifficultyVector(
                body=body,
                manipulation=manipulation,
                cognition=cognition,
                body_reason=f"{mobility_stages} mobility stages",
                manipulation_reason=f"{len(selected)} verified skill stages",
                cognition_reason=f"ordered plan with {len(selected)} stages",
            ),
        )

    def validate(self, plan: TaskPlan) -> None:
        for invocation in plan.skills:
            skill = self.skills.get(invocation.skill_id)
            if skill is None:
                raise TaskDesignError(f"unregistered skill: {invocation.skill_id}")
            unknown = set(invocation.parameters) - skill.allowed_parameters
            if unknown:
                raise TaskDesignError(
                    f"unsupported parameters for {skill.skill_id}: {sorted(unknown)}"
                )

    def _select_skills(self, prompt: str) -> list[str]:
        return [
            skill
            for item in self.policy.get("skill_patterns", [])
            if re.search(item["pattern"], prompt)
            for skill in item["skills"]
        ]

    def _skills_from_category(self, category: str) -> list[str]:
        for item in self.policy.get("category_skill_patterns", []):
            if re.search(item["pattern"], category):
                return list(item["skills"])
        return []
