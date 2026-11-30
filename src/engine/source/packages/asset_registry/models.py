from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AssetKind(StrEnum):
    OBJECT = "OBJECT"
    ROOM = "ROOM"
    MATERIAL = "MATERIAL"
    LIGHTING = "LIGHTING"


class DimensionSource(StrEnum):
    MEASURED = "MEASURED"
    UPSTREAM = "UPSTREAM"
    CATEGORY_MEDIAN = "CATEGORY_MEDIAN"
    DEFAULT = "DEFAULT"


class AdmissionStatus(StrEnum):
    ACTIVE = "ACTIVE"
    COLD = "COLD"
    REJECTED = "REJECTED"


class MountType(StrEnum):
    FLOOR = "FLOOR"
    WALL = "WALL"
    CEILING = "CEILING"
    SURFACE = "SURFACE"
    FREE = "FREE"


class AssetFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relative_path: str
    source_url: str
    md5: str
    size_bytes: int = Field(ge=0)


class GeometryMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bbox_min_m: tuple[float, float, float] | None = None
    bbox_max_m: tuple[float, float, float] | None = None
    footprint_m: tuple[float, float] | None = None
    ground_offset_m: float | None = None
    meters_per_unit: float = Field(default=1.0, gt=0)
    up_axis: Literal["X", "Y", "Z"] = "Z"
    forward_axis: Literal["+X", "-X", "+Y", "-Y", "+Z", "-Z"] = "+Y"

    @model_validator(mode="after")
    def validate_bounds(self) -> GeometryMetadata:
        if (self.bbox_min_m is None) != (self.bbox_max_m is None):
            raise ValueError("bbox_min_m and bbox_max_m must be provided together")
        if self.bbox_min_m is not None and self.bbox_max_m is not None:
            if any(
                low >= high
                for low, high in zip(self.bbox_min_m, self.bbox_max_m, strict=True)
            ):
                raise ValueError("geometry bbox must have positive extent")
        if self.footprint_m is not None and any(value <= 0 for value in self.footprint_m):
            raise ValueError("footprint_m values must be positive")
        return self


class PlacementMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mount: MountType = MountType.FLOOR
    support_surfaces: list[str] = Field(default_factory=list)
    receptacle_dimensions_m: tuple[float, float, float] | None = None
    approach_clearance_m: tuple[float, float, float] | None = None


class JointSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    joint_count: int = Field(default=0, ge=0)
    joint_names: list[str] = Field(default_factory=list)
    joint_types: list[str] = Field(default_factory=list)


IDENTITY_MATRIX_4X4 = (
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
)


class RuntimeCompatibility(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canonical_usd_path: str | None = None
    proxy_gltf_path: str | None = None
    proxy_sdf_path: str | None = None
    proxy_to_canonical: tuple[float, ...] = IDENTITY_MATRIX_4X4
    compatible_backends: list[str] = Field(default_factory=list)
    articulation: bool = False
    joint_summary: JointSummary = Field(default_factory=JointSummary)
    has_collision: bool = False

    @model_validator(mode="after")
    def validate_transform(self) -> RuntimeCompatibility:
        if len(self.proxy_to_canonical) != 16:
            raise ValueError("proxy_to_canonical must be a row-major 4x4 matrix")
        return self


class AssetRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0", "1.1"] = "1.1"
    asset_id: str
    scene_name: str | None = None
    display_name: str
    description: str = ""
    source: str
    source_license: str
    category: str
    tags: list[str]
    files: list[AssetFile]
    usd_path: str
    dimensions_m: tuple[float, float, float] | None = None
    quality_tier: Literal["A", "B", "C", "REJECTED"] = "B"
    scoring_allowed: bool = False
    qa_status: Literal["DOWNLOADED", "CONVERTED", "ISAAC_VALIDATED", "REJECTED"] = (
        "DOWNLOADED"
    )

    asset_kind: AssetKind = AssetKind.OBJECT
    normalized_category: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    affordances: list[str] = Field(default_factory=list)
    geometry_metadata: GeometryMetadata | None = None
    dimension_source: DimensionSource | None = None
    dimension_confidence: float | None = Field(default=None, ge=0, le=1)
    placement_metadata: PlacementMetadata | None = None
    runtime_compatibility: RuntimeCompatibility | None = None
    admission_status: AdmissionStatus | None = None
    exclusion_reasons: list[str] = Field(default_factory=list)
    content_hash: str | None = None
    canonical_asset_id: str | None = None

    @model_validator(mode="after")
    def validate_record(self) -> AssetRecord:
        if self.dimensions_m is not None and any(value <= 0 for value in self.dimensions_m):
            raise ValueError("asset dimensions must be positive meters")
        if self.scene_name is not None and not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*", self.scene_name
        ):
            raise ValueError("scene_name must be a valid USD identifier")
        if self.dimension_source is not None and self.dimensions_m is None:
            raise ValueError("dimension_source requires dimensions_m")
        if self.dimension_confidence is not None and self.dimensions_m is None:
            raise ValueError("dimension_confidence requires dimensions_m")
        if self.admission_status == AdmissionStatus.ACTIVE and self.exclusion_reasons:
            raise ValueError("ACTIVE assets cannot have exclusion_reasons")
        return self

    def to_robolab_catalog_entry(self) -> RoboLabCatalogEntry:
        if self.dimensions_m is None:
            raise ValueError(
                f"asset {self.asset_id!r} has no dimensions_m and cannot be exported to RoboLab"
            )
        if self.scene_name is None:
            raise ValueError(
                f"asset {self.asset_id!r} has no scene_name and cannot be exported to RoboLab"
            )
        return RoboLabCatalogEntry.model_validate(
            {
                "name": self.scene_name,
                "usd_path": self.usd_path,
                "class": self.category,
                "description": self.description or self.display_name,
                "dims": self.dimensions_m,
            }
        )


class RoboLabCatalogEntry(BaseModel):
    """Exact object-catalog projection consumed by RoboLab scene-gen."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, serialize_by_alias=True)
    name: str
    usd_path: str
    asset_class: str = Field(alias="class")
    description: str
    dims: tuple[float, float, float]

    @model_validator(mode="after")
    def validate_dims(self) -> RoboLabCatalogEntry:
        if any(value <= 0 for value in self.dims):
            raise ValueError("RoboLab dims must contain positive meters")
        return self


class AssetCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0", "1.1"] = "1.1"
    source: str
    assets: list[AssetRecord]
