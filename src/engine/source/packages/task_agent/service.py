from __future__ import annotations

import os

from packages.schemas.models import TaskSpec
from packages.task_agent.compiler import TaskCompiler
from packages.task_agent.generator import ConstrainedTaskAgent
from packages.task_agent.spec_agent import GenerativeTaskSpecAgent
from packages.task_catalog.repository import TaskCatalog


def generate_task_spec(
    prompt: str,
    seed: int,
    *,
    catalog: TaskCatalog | None = None,
    mode: str | None = None,
) -> TaskSpec:
    """Generate one TaskSpec through the shared CLI/API policy-selected entry point."""
    selected_mode = (mode or os.environ.get("RHG_TASK_AGENT", "rules")).strip().casefold()
    if selected_mode == "generative":
        return GenerativeTaskSpecAgent.from_env().generate(prompt, seed)
    if selected_mode != "rules":
        raise ValueError("RHG_TASK_AGENT must be rules or generative")
    selected_catalog = catalog or TaskCatalog.from_default_survey()
    plan = ConstrainedTaskAgent(selected_catalog).generate(prompt, seed)
    return TaskCompiler().compile(plan, seed)
