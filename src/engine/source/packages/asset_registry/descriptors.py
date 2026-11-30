from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from shapely.geometry import Polygon  # type: ignore[import-untyped]

from packages.asset_registry.certification_models import (
    AssetCertification,
    FrontAxis,
    FrontConfidenceGrade,
    FrontEvidence,
    FrontMethod,
    FrontReviewStatus,
    SymmetryType,
)

Point2 = tuple[float, float]
Point3 = tuple[float, float, float]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PbrChannels(_StrictModel):
    base_color: bool = False
    normal: bool = False
    roughness: bool = False
    metallic: bool = False
    occlusion: bool = False
    emissive: bool = False


class AssetQuality(_StrictModel):
    geometry: int = Field(ge=0, le=100)
    materials: int = Field(ge=0, le=100)
    realism: int = Field(ge=0, le=100)
    overall: int = Field(ge=0, le=100)


class OrientedBoundingBox(_StrictModel):
    center_m: Point3
    size_m: Point3
    yaw_deg: float
    footprint_polygon_m: list[Point2] = Field(min_length=3)

    @model_validator(mode="after")
    def validate_geometry(self) -> OrientedBoundingBox:
        if any(not math.isfinite(value) for value in self.center_m):
            raise ValueError("OBB center must be finite")
        if any(not math.isfinite(value) or value <= 0 for value in self.size_m):
            raise ValueError("OBB size must be finite and positive")
        _validate_polygon(self.footprint_polygon_m, "OBB footprint")
        return self


class OperationalClearance(_StrictModel):
    clearance_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    operation: str = Field(min_length=1)
    polygon_m: list[Point2] = Field(min_length=3)
    height_range_m: tuple[float, float]
    source: Literal["observed", "inferred"]
    confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def validate_geometry(self) -> OperationalClearance:
        _validate_polygon(self.polygon_m, f"clearance {self.clearance_id}")
        if (
            not all(math.isfinite(value) for value in self.height_range_m)
            or self.height_range_m[0] < 0
            or self.height_range_m[1] <= self.height_range_m[0]
        ):
            raise ValueError("clearance height range must be finite and increasing")
        return self


def _validate_polygon(value: list[Point2], label: str) -> None:
    if len(value) < 3:
        raise ValueError(f"{label} requires at least three points")
    if any(
        len(point) != 2 or any(not math.isfinite(float(coordinate)) for coordinate in point)
        for point in value
    ):
        raise ValueError(f"{label} contains invalid coordinates")
    polygon = Polygon(value)
    if polygon.is_empty or not polygon.is_valid or polygon.area <= 1.0e-10:
        raise ValueError(f"{label} must be a valid non-empty polygon")


class AssetDescriptor(_StrictModel):
    """The machine-readable source of truth for one released local asset.

    All geometry is expressed in the canonical Z-up, metre frame.  Semantic
    front is recorded separately by ``front_axis`` because real assets do not
    consistently use the same authored front direction.  The source file is
    never modified.  ``canonical_transform`` and ``native_to_meter_scale``
    describe the reversible normalization applied by loaders before placement.
    """

    schema_version: Literal["2.0", "2.1"] = "2.1"
    asset_id: str = Field(min_length=1)
    source: str = Field(min_length=1)
    source_version: str = "unknown"
    source_license: str = Field(min_length=1)
    source_path: str = Field(min_length=1)
    canonical_path: str = Field(min_length=1)
    sha256: str
    category: str = Field(min_length=1)
    subcategory: str = ""
    display_name: str = Field(min_length=1)
    semantic_tags: list[str] = Field(default_factory=list)
    synonyms: list[str] = Field(default_factory=list)
    style_tags: list[str] = Field(default_factory=list)
    color_tags: list[str] = Field(default_factory=list)
    material_tags: list[str] = Field(default_factory=list)
    pbr_channels: PbrChannels = Field(default_factory=PbrChannels)
    units: Literal["meter"] = "meter"
    native_units: str = "meter"
    native_to_meter_scale: float = Field(default=1.0, gt=0)
    up_axis: Literal["Z"] = "Z"
    front_axis: Literal["+X", "-X", "+Y", "-Y"] = "+Y"
    front_axis_source: Literal[
        "source_metadata",
        "dataset_convention",
        "geometry_heuristic",
        "multiview_verified",
        "manual_override",
        "unknown",
    ] = "unknown"
    front_axis_evidence: list[str] = Field(default_factory=list)
    # ``front_axis`` above is retained as the v2.0 compatibility field.  New
    # producers must keep the following visual/functional concepts separate.
    visual_front_axis: FrontAxis = "AMBIGUOUS"
    functional_front_axis: FrontAxis = "AMBIGUOUS"
    back_axis: FrontAxis = "AMBIGUOUS"
    head_axis: FrontAxis = "AMBIGUOUS"
    foot_axis: FrontAxis = "AMBIGUOUS"
    front_yaw_deg: float = 0.0
    front_method: FrontMethod = FrontMethod.UNKNOWN
    front_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    front_confidence_grade: FrontConfidenceGrade = FrontConfidenceGrade.UNKNOWN
    front_evidence: list[FrontEvidence] = Field(default_factory=list)
    symmetry_type: SymmetryType = SymmetryType.UNKNOWN
    category_front_definition_version: str = "front-definitions-v1"
    review_status: FrontReviewStatus = FrontReviewStatus.UNREVIEWED
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    native_up_vector: Point3 = (0.0, 0.0, 1.0)
    native_front_vector: Point3 = (0.0, 1.0, 0.0)
    canonical_transform: tuple[float, ...] = Field(min_length=16, max_length=16)
    native_bbox_m: Point3
    source_bbox_min_m: Point3
    source_bbox_max_m: Point3
    visual_footprint_polygon_m: list[Point2] = Field(default_factory=list)
    collision_footprint_polygon_m: list[Point2] = Field(default_factory=list)
    support_footprint_polygon_m: list[Point2] = Field(default_factory=list)
    layout_reserve_envelope_polygon_m: list[Point2] = Field(default_factory=list)
    obb_m: OrientedBoundingBox | None = None
    height_m: float = Field(default=0.0, ge=0)
    support_type: Literal["floor", "wall", "ceiling", "surface"] = "floor"
    wall_affinity: Literal["none", "preferred", "required"] = "none"
    articulated: bool = False
    movable_parts: list[dict[str, Any]] = Field(default_factory=list)
    operational_clearance: list[OperationalClearance] = Field(default_factory=list)
    affordances: list[str] = Field(default_factory=list)
    uniform_scale_range: tuple[float, float] = (1.0, 1.0)
    quality: AssetQuality
    thumbnail: str = ""
    multiview_images: list[str] = Field(default_factory=list)
    geometry_format: str = ""
    format_extensions: list[str] = Field(default_factory=list)
    loader_compatibility: dict[
        str, Literal["verified", "compatible", "unsupported", "not_tested"]
    ] = Field(default_factory=dict)
    vertex_count: int = Field(default=0, ge=0)
    triangle_count: int = Field(default=0, ge=0)
    material_count: int = Field(default=0, ge=0)
    collision_source: Literal["explicit", "visual_conservative", "none"] = "none"
    texture_dependencies: list[str] = Field(default_factory=list)
    missing_dependencies: list[str] = Field(default_factory=list)
    canonical_asset_id: str | None = None
    near_duplicate_asset_ids: list[str] = Field(default_factory=list)
    geometry_signature: str = ""
    status: Literal["ACTIVE", "QUARANTINED"]
    status_reason: str = ""
    observed_fields: list[str] = Field(default_factory=list)
    inferred_fields: list[str] = Field(default_factory=list)
    confidence: dict[str, float] = Field(default_factory=dict)
    certification: AssetCertification | None = None

    @field_validator("sha256")
    @classmethod
    def validate_sha256(cls, value: str) -> str:
        normalized = value.casefold()
        if not re.fullmatch(r"[0-9a-f]{64}", normalized):
            raise ValueError("sha256 must contain 64 hexadecimal characters")
        return normalized

    @model_validator(mode="after")
    def validate_descriptor(self) -> AssetDescriptor:
        if (
            self.uniform_scale_range[0] <= 0
            or self.uniform_scale_range[1] < self.uniform_scale_range[0]
        ):
            raise ValueError("uniform scale range must be positive and increasing")
        if any(not math.isfinite(value) or value < 0 for value in self.native_bbox_m):
            raise ValueError("native bbox dimensions must be finite and non-negative")
        for key, value in self.confidence.items():
            if not 0 <= value <= 1:
                raise ValueError(f"confidence {key!r} must be in [0, 1]")
        overlap = set(self.observed_fields) & set(self.inferred_fields)
        if overlap:
            raise ValueError(f"fields cannot be both observed and inferred: {sorted(overlap)}")
        if not math.isfinite(self.front_yaw_deg):
            raise ValueError("front_yaw_deg must be finite")
        if self.front_confidence_grade == FrontConfidenceGrade.VERIFIED:
            if self.front_confidence < 0.9:
                raise ValueError("VERIFIED front requires confidence >= 0.9")
            if self.review_status not in {
                FrontReviewStatus.HUMAN_VERIFIED,
                FrontReviewStatus.AUTO_REVIEWED,
            }:
                raise ValueError("VERIFIED front requires a completed review status")
            if not self.front_evidence:
                raise ValueError("VERIFIED front requires structured evidence")
        if self.review_status == FrontReviewStatus.HUMAN_VERIFIED:
            if not self.reviewed_by or self.reviewed_at is None:
                raise ValueError("human review requires reviewed_by and reviewed_at")
        if self.certification is not None:
            if self.certification.asset_id != self.asset_id:
                raise ValueError("asset certification ID does not match descriptor")
            if self.certification.asset_sha256 != self.sha256:
                raise ValueError("asset certification hash does not match descriptor")
        if self.front_axis_source in {"multiview_verified", "manual_override"}:
            if self.confidence.get("front_axis", 0.0) < 0.9:
                raise ValueError("verified front_axis requires confidence >= 0.9")
            if not self.front_axis_evidence:
                raise ValueError("verified front_axis requires evidence")
            if "front_axis" not in self.observed_fields:
                raise ValueError("verified front_axis must be recorded as observed")
        if self.status == "ACTIVE":
            if self.status_reason:
                raise ValueError("ACTIVE descriptors cannot have status_reason")
            if self.vertex_count < 3 or self.triangle_count < 1:
                raise ValueError("ACTIVE descriptors require non-empty triangle geometry")
            if self.height_m <= 0 or any(value <= 0 for value in self.native_bbox_m):
                raise ValueError("ACTIVE descriptors require positive measured dimensions")
            if self.obb_m is None:
                raise ValueError("ACTIVE descriptors require an OBB")
            for label, polygon in (
                ("visual footprint", self.visual_footprint_polygon_m),
                ("collision footprint", self.collision_footprint_polygon_m),
                ("support footprint", self.support_footprint_polygon_m),
                ("layout reserve envelope", self.layout_reserve_envelope_polygon_m),
            ):
                _validate_polygon(polygon, label)
            if not self.thumbnail or len(self.multiview_images) < 4:
                raise ValueError("ACTIVE descriptors require thumbnail and four multiview images")
            if self.missing_dependencies:
                raise ValueError("ACTIVE descriptors cannot have missing dependencies")
        elif not self.status_reason:
            raise ValueError("QUARANTINED descriptors require a concrete status reason")
        return self
