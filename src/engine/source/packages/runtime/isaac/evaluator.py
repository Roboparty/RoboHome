from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class CabinetTraceSample(_StrictModel):
    step: str
    door_fraction: float = Field(ge=0.0, le=1.0)
    object_state: str
    released: bool
    stable: bool
    robot_stable: bool
    safety_event: bool = False


class CabinetTraceEvaluation(_StrictModel):
    passed: bool
    checks: dict[str, bool]


def evaluate_cabinet_trace(samples: list[CabinetTraceSample]) -> CabinetTraceEvaluation:
    if not samples:
        raise ValueError("cabinet evaluator requires at least one trace sample")
    initial = samples[0]
    final = samples[-1]
    checks = {
        "goal_false_initially": not (
            initial.door_fraction >= 0.8
            and initial.object_state == "target_surface"
            and initial.door_fraction <= 0.1
        ),
        "door_open_ever": any(item.door_fraction >= 0.8 for item in samples),
        "object_on_target": final.object_state == "target_surface",
        "object_released": final.released,
        "object_stable": final.stable,
        "door_closed_finally": final.door_fraction <= 0.1,
        "robot_stable": all(item.robot_stable for item in samples),
        "no_safety_event": not any(item.safety_event for item in samples),
    }
    return CabinetTraceEvaluation(passed=all(checks.values()), checks=checks)


def cabinet_negative_control_traces() -> dict[str, list[CabinetTraceSample]]:
    closed = CabinetTraceSample(
        step="initial",
        door_fraction=0.0,
        object_state="cabinet",
        released=True,
        stable=True,
        robot_stable=True,
    )
    return {
        "no_op": [closed, closed.model_copy(update={"step": "final"})],
        "random_policy": [
            closed,
            closed.model_copy(
                update={
                    "step": "random",
                    "door_fraction": 0.37,
                    "object_state": "cabinet",
                }
            ),
        ],
        "skip_open": [
            closed,
            closed.model_copy(
                update={
                    "step": "final",
                    "object_state": "target_surface",
                }
            ),
        ],
        "skip_close": [
            closed,
            closed.model_copy(update={"step": "open", "door_fraction": 0.9}),
            closed.model_copy(
                update={
                    "step": "final",
                    "door_fraction": 0.9,
                    "object_state": "target_surface",
                }
            ),
        ],
    }
