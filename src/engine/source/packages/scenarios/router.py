from __future__ import annotations

from pathlib import Path

from packages.scenarios.stair_room import StairRoomConfig, StairRoomScenario
from packages.schemas.models import RobotSpawnSpec, SceneManifest, TaskSpec
from packages.usd_composer.composer import USDComposer


def build_scene_for_task(
    task: TaskSpec,
    output_dir: Path,
    robot_id: str,
    *,
    stair_config: StairRoomConfig | None = None,
    robot_spawn: RobotSpawnSpec | None = None,
) -> SceneManifest:
    """Route a compiled task to its deterministic scene generator."""
    if task.task_type == "humanoid_stair_ascent":
        return StairRoomScenario(stair_config).build(task, output_dir, robot_id)
    if stair_config is not None:
        raise ValueError("stair_config is only valid for humanoid_stair_ascent tasks")
    return USDComposer().compose(task, output_dir, robot_id, robot_spawn)
