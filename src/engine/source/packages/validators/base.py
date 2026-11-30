from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ValidationDisposition(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    RUNTIME_REQUIRED = "runtime_required"


class ValidationFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    check_id: str
    disposition: ValidationDisposition
    details: str = ""
    evidence: list[str] = Field(default_factory=list)


class ValidatorReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    validator_id: str
    subject_id: str
    passed: bool
    findings: list[ValidationFinding]
    runtime_required_checks: list[str] = Field(default_factory=list)

    @classmethod
    def build(
        cls,
        *,
        validator_id: str,
        subject_id: str,
        findings: Iterable[ValidationFinding],
    ) -> ValidatorReport:
        materialized = list(findings)
        return cls(
            validator_id=validator_id,
            subject_id=subject_id,
            passed=all(
                item.disposition != ValidationDisposition.FAILED
                for item in materialized
            ),
            findings=materialized,
            runtime_required_checks=[
                item.check_id
                for item in materialized
                if item.disposition == ValidationDisposition.RUNTIME_REQUIRED
            ],
        )


class ValidatorRegistry:
    def __init__(self) -> None:
        self._validators: dict[str, object] = {}

    def register(self, validator_id: str, validator: object) -> None:
        if validator_id in self._validators:
            raise ValueError(f"duplicate validator: {validator_id}")
        self._validators[validator_id] = validator

    def require(self, validator_id: str) -> object:
        try:
            return self._validators[validator_id]
        except KeyError as error:
            raise KeyError(f"validator is not registered: {validator_id}") from error
