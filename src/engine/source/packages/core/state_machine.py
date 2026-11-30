from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class JobState(StrEnum):
    CREATED = "CREATED"
    TASK_RETRIEVED = "TASK_RETRIEVED"
    TASK_DESIGNED = "TASK_DESIGNED"
    CAPABILITY_MATCHED = "CAPABILITY_MATCHED"
    SCENE_AUTHORED = "SCENE_AUTHORED"
    USD_COMPOSED = "USD_COMPOSED"
    ISAAC_VALIDATED = "ISAAC_VALIDATED"
    EVALUATOR_COMPILED = "EVALUATOR_COMPILED"
    BENCHMARK_PACKAGED = "BENCHMARK_PACKAGED"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"
    FAILED = "FAILED"


TRANSITIONS: dict[JobState, set[JobState]] = {
    JobState.CREATED: {JobState.TASK_RETRIEVED, JobState.FAILED},
    JobState.TASK_RETRIEVED: {JobState.TASK_DESIGNED, JobState.REQUIRES_REVIEW, JobState.FAILED},
    JobState.TASK_DESIGNED: {
        JobState.CAPABILITY_MATCHED,
        JobState.REQUIRES_REVIEW,
        JobState.FAILED,
    },
    JobState.CAPABILITY_MATCHED: {JobState.SCENE_AUTHORED, JobState.FAILED},
    JobState.SCENE_AUTHORED: {JobState.USD_COMPOSED, JobState.FAILED},
    JobState.USD_COMPOSED: {JobState.ISAAC_VALIDATED, JobState.FAILED},
    JobState.ISAAC_VALIDATED: {JobState.EVALUATOR_COMPILED, JobState.FAILED},
    JobState.EVALUATOR_COMPILED: {JobState.BENCHMARK_PACKAGED, JobState.FAILED},
    JobState.REQUIRES_REVIEW: {JobState.TASK_DESIGNED, JobState.FAILED},
    JobState.FAILED: set(),
    JobState.BENCHMARK_PACKAGED: set(),
}


class InvalidTransitionError(ValueError):
    pass


@dataclass
class JobStateMachine:
    state: JobState = JobState.CREATED
    history: list[JobState] = field(default_factory=lambda: [JobState.CREATED])

    def transition(self, target: JobState) -> None:
        if target not in TRANSITIONS[self.state]:
            raise InvalidTransitionError(f"invalid transition: {self.state} -> {target}")
        self.state = target
        self.history.append(target)
