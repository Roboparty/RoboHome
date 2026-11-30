from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.asset_registry.certification_models import FrontConfidenceGrade


def _canonical_value(value: Any) -> Any:
    if isinstance(value, BaseModel):
        # Preserve sets and enums until the recursive normalizer sees them.
        # ``mode="json"`` turns sets into iteration-ordered lists, making a
        # sealed model hash change after a JSON round trip.
        return _canonical_value(value.model_dump(mode="python"))
    if isinstance(value, dict):
        return {str(key): _canonical_value(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        normalized = [_canonical_value(item) for item in value]
        return sorted(
            normalized,
            key=lambda item: json.dumps(
                item, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ),
        )
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("canonical hashes do not permit NaN or infinity")
    return value


def canonical_sha256(value: Any) -> str:
    encoded = json.dumps(
        _canonical_value(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class ProviderRole(StrEnum):
    GEOMETRY = "geometry"
    VISUAL = "visual"
    ASSET = "asset"
    RUNTIME = "runtime"


class ProviderLock(_StrictModel):
    """Immutable provider selection written into every production manifest."""

    schema_version: Literal["1.0"] = "1.0"
    provider_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]*$")
    role: ProviderRole
    version: str = Field(min_length=1)
    implementation_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    config: dict[str, Any] = Field(default_factory=dict)
    config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    allowed_layers: set[str] = Field(default_factory=set)
    locked_geometry_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    fallback_allowed: Literal[False] = False

    @classmethod
    def create(
        cls,
        *,
        provider_id: str,
        role: ProviderRole,
        version: str,
        implementation_sha256: str,
        config: dict[str, Any] | None = None,
        allowed_layers: set[str] | None = None,
        locked_geometry_sha256: str | None = None,
    ) -> ProviderLock:
        selected = config or {}
        return cls(
            provider_id=provider_id,
            role=role,
            version=version,
            implementation_sha256=implementation_sha256,
            config=selected,
            config_sha256=canonical_sha256(selected),
            allowed_layers=allowed_layers or set(),
            locked_geometry_sha256=locked_geometry_sha256,
        )

    @model_validator(mode="after")
    def verify_config_hash(self) -> ProviderLock:
        if canonical_sha256(self.config) != self.config_sha256:
            raise ValueError("provider config_sha256 does not match canonical config")
        if self.provider_id == "auto":
            raise ValueError("production manifests cannot lock the auto provider")
        if self.role == ProviderRole.VISUAL and self.locked_geometry_sha256 is None:
            raise ValueError("visual providers must bind to the locked geometry hash")
        return self


class SceneRequirements(_StrictModel):
    """Task-derived requirements consumed by scene providers and validators."""

    schema_version: Literal["1.0"] = "1.0"
    task_id: str
    required_rooms: list[str] = Field(min_length=1)
    entity_roles: dict[str, str] = Field(default_factory=dict)
    required_asset_certifications: set[str] = Field(default_factory=set)
    required_robot_capabilities: set[str] = Field(default_factory=set)
    minimum_corridor_width_m: float = Field(default=1.0, gt=0.0)
    hard_constraints: list[str] = Field(default_factory=list)
    soft_preferences: list[str] = Field(default_factory=list)
    approach_zones: list[str] = Field(default_factory=list)
    stance_zones: list[str] = Field(default_factory=list)
    minimum_front_confidence_by_role: dict[str, FrontConfidenceGrade] = Field(
        default_factory=dict
    )
