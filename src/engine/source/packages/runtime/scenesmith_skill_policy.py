from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Annotated, Literal, TypeAlias

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

ApiTimeout: TypeAlias = Literal["auto"] | Annotated[float, Field(gt=0)]  # noqa: UP040


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentTurnBudget(_StrictModel):
    designer: int = Field(gt=0)
    planner: int = Field(gt=0)
    critic: int = Field(gt=0)


class AgentSkillStage(_StrictModel):
    skill_id: str = Field(min_length=1)
    scope: Literal["global", "task_critical", "contextual", "local", "merge"]
    execution: Literal["agent", "analytic", "batch", "cached"]
    parallelizable: bool = False
    max_calls: int = Field(ge=0)
    quality_gate: str | None = None


class FurnitureSkillPolicy(_StrictModel):
    max_critique_rounds: int = Field(ge=0)
    early_finish_min_score: float = Field(ge=0.0, le=10.0)
    max_turns: AgentTurnBudget
    session_summarization: bool = False
    api_timeout_read_s: ApiTimeout = "auto"
    api_timeout_pool_s: ApiTimeout = "auto"
    max_contextual_instances: int = Field(ge=0)
    skills: list[AgentSkillStage] = Field(min_length=1)
    prompt_rules: list[str] = Field(default_factory=list)


class ManipulandSkillPolicy(_StrictModel):
    support_selection_mode: Literal["task_graph_first", "vlm"] = "task_graph_first"
    max_critique_rounds: int = Field(ge=0)
    early_finish_min_score: float = Field(ge=0.0, le=10.0)
    max_turns: AgentTurnBudget
    session_summarization: bool = False
    api_timeout_read_s: ApiTimeout = "auto"
    api_timeout_pool_s: ApiTimeout = "auto"
    critical_shard_timeout_s: float = Field(gt=0)
    contextual_shard_timeout_s: float = Field(gt=0)
    max_contextual_supports: int = Field(ge=0)
    max_items_per_critical_support: int = Field(gt=0)
    max_items_per_contextual_support: int = Field(ge=0)
    skills: list[AgentSkillStage] = Field(min_length=1)
    prompt_rules: list[str] = Field(default_factory=list)


class SceneSmithSkillPolicy(_StrictModel):
    schema_version: str
    furniture: FurnitureSkillPolicy
    manipuland: ManipulandSkillPolicy

    @property
    def prompt_rules(self) -> list[str]:
        furniture_plan = " -> ".join(stage.skill_id for stage in self.furniture.skills)
        manipuland_plan = " -> ".join(stage.skill_id for stage in self.manipuland.skills)
        return [
            f"Furniture execution skills: {furniture_plan}.",
            *self.furniture.prompt_rules,
            f"Manipuland execution skills: {manipuland_plan}.",
            *self.manipuland.prompt_rules,
        ]


DEFAULT_SKILL_POLICY = (
    Path(__file__).resolve().parents[2]
    / "configs"
    / "scene_generation"
    / "agent_skills_v1.yaml"
)


def load_scenesmith_skill_policy(path: Path | None = None) -> SceneSmithSkillPolicy:
    selected = path or Path(os.environ.get("RHG_SCENESMITH_SKILL_POLICY", DEFAULT_SKILL_POLICY))
    payload = yaml.safe_load(selected.expanduser().resolve().read_text(encoding="utf-8"))
    apply_attempt_budget_multiplier(payload)
    apply_repair_budget_overrides(payload)
    return SceneSmithSkillPolicy.model_validate(payload)


def apply_attempt_budget_multiplier(payload: dict[str, object]) -> None:
    """Give v1 more bounded Agent work without extending transport or wall timeouts."""
    multiplier = float(os.environ.get("RHG_ATTEMPT_BUDGET_MULTIPLIER", "1.0"))
    if not 1.0 <= multiplier <= 1.6:
        raise ValueError("attempt budget multiplier must be between 1.0 and 1.6")
    if multiplier == 1.0:
        return
    for stage_name in ("furniture", "manipuland"):
        stage = payload.get(stage_name)
        if not isinstance(stage, dict):
            raise ValueError(f"skill policy is missing {stage_name} configuration")
        turns = stage.get("max_turns")
        if not isinstance(turns, dict):
            raise ValueError(f"skill policy is missing {stage_name}.max_turns")
        for role in ("designer", "planner", "critic"):
            turns[role] = max(1, math.ceil(int(turns[role]) * multiplier))


def apply_repair_budget_overrides(payload: dict[str, object]) -> None:
    """Apply allowlisted Supervisor budget adjustments to the loaded policy."""
    raw_plan = os.environ.get("RHG_REPAIR_PLAN", "").strip()
    if not raw_plan:
        return
    try:
        plan = json.loads(raw_plan)
    except json.JSONDecodeError as error:
        raise ValueError("RHG_REPAIR_PLAN must be valid JSON") from error
    for step in plan.get("steps", []):
        if (
            step.get("action") != "adjust_stage_budget"
            or step.get("stage") != "manipuland"
        ):
            continue
        multiplier = float(step.get("parameters", {}).get("timeout_multiplier", 1.0))
        if not 1.0 <= multiplier <= 4.0:
            raise ValueError("manipuland timeout_multiplier must be between 1 and 4")
        manipuland = payload.get("manipuland")
        if not isinstance(manipuland, dict):
            raise ValueError("skill policy is missing manipuland configuration")
        for key in ("critical_shard_timeout_s", "contextual_shard_timeout_s"):
            manipuland[key] = float(manipuland[key]) * multiplier
