from __future__ import annotations

import os
from pathlib import Path

import yaml  # type: ignore[import-untyped]

from packages.schemas.models import SkillSpec


def default_skill_registry(path: Path | None = None) -> dict[str, SkillSpec]:
    declared = path or Path(
        os.environ.get("RHG_SKILL_CATALOG", "configs/task_agent/skills_v1.yaml")
    )
    if not declared.is_absolute() and not declared.is_file():
        declared = Path(__file__).resolve().parents[2] / declared
    payload = yaml.safe_load(declared.read_text(encoding="utf-8"))
    skills = [SkillSpec.model_validate(item) for item in payload["skills"]]
    registry = {item.skill_id: item for item in skills}
    if len(registry) != len(skills):
        raise ValueError(f"skill catalog contains duplicate IDs: {declared}")
    return registry
