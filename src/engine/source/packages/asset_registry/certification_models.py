from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

Score100 = Annotated[float, Field(ge=0.0, le=100.0)]
CardinalAxis = Literal["+X", "-X", "+Y", "-Y"]
FrontAxis = Literal["+X", "-X", "+Y", "-Y", "NONE", "AMBIGUOUS"]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class FrontConfidenceGrade(StrEnum):
    VERIFIED = "VERIFIED"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    UNKNOWN = "UNKNOWN"
    AMBIGUOUS = "AMBIGUOUS"


class FrontMethod(StrEnum):
    HUMAN_REVIEW = "human_review"
    MULTIVIEW_CONSENSUS = "multiview_consensus"
    AFFORDANCE_CONSENSUS = "affordance_consensus"
    DATASET_AND_GEOMETRY = "dataset_and_geometry"
    DATASET_CONVENTION = "dataset_convention"
    GEOMETRY_HEURISTIC = "geometry_heuristic"
    SYMMETRY = "symmetry"
    UNKNOWN = "unknown"


class SymmetryType(StrEnum):
    NONE = "NONE"
    ROTATIONAL = "ROTATIONAL"
    MIRROR = "MIRROR"
    ROTATIONAL_AND_MIRROR = "ROTATIONAL_AND_MIRROR"
    UNKNOWN = "UNKNOWN"


class FrontReviewStatus(StrEnum):
    UNREVIEWED = "UNREVIEWED"
    AUTO_REVIEWED = "AUTO_REVIEWED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    HUMAN_VERIFIED = "HUMAN_VERIFIED"
    REJECTED = "REJECTED"


class QualityTier(StrEnum):
    HQ_A = "HQ-A"
    HQ_B = "HQ-B"
    SIM_A = "SIM-A"
    VISUAL_ONLY = "VISUAL-ONLY"
    PROXY = "PROXY"
    QUARANTINED = "QUARANTINED"


class CertificationProfile(StrEnum):
    STATIC_PHYSICS_V1 = "static_physics_v1"
    GRASP_V1 = "grasp_v1"
    HINGE_DOOR_V1 = "hinge_door_v1"
    DRAWER_V1 = "drawer_v1"
    BIMANUAL_V1 = "bimanual_v1"
    LOW_PICK_V1 = "low_pick_v1"
    FOOT_PEDAL_V1 = "foot_pedal_v1"


class FrontEvidence(_StrictModel):
    """One immutable observation used to infer visual or functional front."""

    evidence_id: str = Field(min_length=1)
    kind: Literal[
        "source_metadata",
        "dataset_convention",
        "geometry",
        "multiview",
        "vlm_vote",
        "embedding_vote",
        "articulation",
        "handle",
        "affordance",
        "wall_clearance",
        "human_review",
        "symmetry",
    ]
    target: Literal["visual_front", "functional_front", "back_axis", "symmetry"]
    axis: FrontAxis
    confidence: float = Field(ge=0.0, le=1.0)
    source_uri: str | None = None
    source_hash: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    note: str = ""

    @model_validator(mode="after")
    def validate_human_provenance(self) -> FrontEvidence:
        if self.kind == "human_review" and (
            not self.reviewed_by or self.reviewed_at is None
        ):
            raise ValueError("human_review evidence requires reviewed_by and reviewed_at")
        return self


class FidelityScores(_StrictModel):
    """Independent quality axes; no single total score is a certification."""

    geometry_fidelity: Score100
    material_fidelity: Score100
    texture_fidelity: Score100
    scale_fidelity: Score100
    render_fidelity: Score100
    collision_fidelity: Score100
    physics_fidelity: Score100
    articulation_fidelity: Score100
    semantic_fidelity: Score100
    front_fidelity: Score100
    task_fidelity: Score100

    @property
    def mean(self) -> float:
        values = [
            self.geometry_fidelity,
            self.material_fidelity,
            self.texture_fidelity,
            self.scale_fidelity,
            self.render_fidelity,
            self.collision_fidelity,
            self.physics_fidelity,
            self.articulation_fidelity,
            self.semantic_fidelity,
            self.front_fidelity,
            self.task_fidelity,
        ]
        return sum(values) / len(values)


class CertificationCheck(_StrictModel):
    check_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]*$")
    passed: bool
    method: str
    evidence_uri: str | None = None
    details: str = ""


class AssetCertification(_StrictModel):
    """Hash-bound release decision for one immutable asset payload."""

    schema_version: Literal["1.0"] = "1.0"
    asset_id: str = Field(min_length=1)
    asset_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source: str = Field(min_length=1)
    source_version: str = Field(min_length=1)
    source_license: str = Field(min_length=1)
    quality_tier: QualityTier
    fidelity: FidelityScores
    capability_profiles: set[CertificationProfile] = Field(default_factory=set)
    checks: list[CertificationCheck] = Field(default_factory=list)
    certified_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    certifier: str = "robothousegen"
    policy_version: str = "asset-certification-v1"
    production_eligible: bool = False
    blocking_reasons: list[str] = Field(default_factory=list)

    @field_serializer("capability_profiles")
    def serialize_profiles(self, value: set[CertificationProfile]) -> list[str]:
        return sorted(item.value for item in value)

    @model_validator(mode="after")
    def validate_release_decision(self) -> AssetCertification:
        failed = [check.check_id for check in self.checks if not check.passed]
        if self.quality_tier == QualityTier.QUARANTINED:
            if self.production_eligible:
                raise ValueError("QUARANTINED assets cannot be production eligible")
            if not self.blocking_reasons:
                raise ValueError("QUARANTINED certification requires blocking_reasons")
        if self.production_eligible and (failed or self.blocking_reasons):
            raise ValueError("production eligible certification cannot contain failed checks")
        return self
